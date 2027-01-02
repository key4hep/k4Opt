"""What a candidate is evaluated with, a study's statistics: checked against a problem, made into
each stage's events and seed, and the seeds derived the same everywhere."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from k4opt.execution.candidate import configure, validate_candidate
from k4opt.execution.errors import ProblemConfigError
from k4opt.execution.spec import Sample, Stage
from k4opt.execution.statistics import (
    SEEDS,
    Statistics,
    check_statistics,
    probing,
    stage_seed,
)
from k4opt.frozen import thaw
from tests.support.problems import GAMMA, PION, document, two_samples
from tests.support.specs import spec_of

REPOSITORY = Path(__file__).resolve().parents[3]


SETTING = {"evaluators": {"calo.single_particle_shower": "size"}}


def spec(doc: dict[str, Any] | None = None) -> Any:
    return spec_of(document() if doc is None else doc)


def measured(doc: dict[str, Any]) -> dict[str, Any]:
    """``doc`` whose parameter sets a setting of its evaluator alone: a stage may be a file."""
    doc["parameters"]["ecal_cell_size"]["targets"] = SETTING
    return doc


@pytest.mark.parametrize(
    ("statistics", "message"),
    [
        (Statistics(42, {}), "events: how many events of gamma each candidate is evaluated on"),
        (Statistics(42, {"gamma": 0}), "events.gamma: must be a positive integer, got 0"),
        (Statistics(42, {"gamma": -5}), "events.gamma: must be a positive integer, got -5"),
        (Statistics(42, {"gamma": True}), "events.gamma: must be a positive integer, got True"),
        (Statistics(42, {"gamma": 2.0}), "events.gamma: must be a positive integer, got 2.0"),
        (Statistics(42, {"gamma": "3"}), "events.gamma: must be a positive integer, got '3'"),
        (
            Statistics(42, {"gamma": 3, "pion": 3}),
            "events.pion: the problem has no sample 'pion'; its samples are gamma",
        ),
        (Statistics(None, {"gamma": 3}), "seed: required, since gamma/simulation draw random"),
        (Statistics(-1, {"gamma": 3}), "seed: must be a non-negative integer, got -1"),
        (Statistics(True, {"gamma": 3}), "seed: must be a non-negative integer, got True"),
    ],
)
def test_statistics_that_do_not_fit_the_problem_are_refused_where_a_study_writes_them(
    statistics: Statistics, message: str
) -> None:
    with pytest.raises(ProblemConfigError, match=re.escape(message)):
        check_statistics(spec(), statistics)


def test_a_sample_read_from_files_takes_events_and_no_seed() -> None:
    doc = measured(document())
    doc["samples"]["gamma"] = {"simulation": {"files": "zbb_*.root"}}
    given = spec(doc)
    check_statistics(given, Statistics(None, {"gamma": 3}))  # nothing that draws
    with pytest.raises(ProblemConfigError, match="events: how many events of gamma"):
        check_statistics(given, Statistics())
    with pytest.raises(ProblemConfigError, match="seed: no stage of the problem that runs draws"):
        check_statistics(given, Statistics(42, {"gamma": 3}))


def test_a_generation_file_alone_takes_no_events() -> None:
    doc = measured(document())
    doc["samples"]["gamma"] = {"generation": {"file": "zh.hepmc"}}
    doc["evaluators"]["calo.single_particle_shower"]["stage"] = "generation"  # type: ignore[index]
    given = spec(doc)
    check_statistics(given, Statistics())
    with pytest.raises(ProblemConfigError, match=r"events\.gamma: the sample simulates no events"):
        check_statistics(given, Statistics(None, {"gamma": 3}))


@pytest.mark.parametrize("data", [None, {}, {"seed": 1}, {"seed": 1, "events": []}, [1, 2]])
def test_statistics_a_record_holds_have_their_form(data: object) -> None:
    with pytest.raises(ProblemConfigError):
        Statistics.of(data)
    assert Statistics.of({"seed": 1, "events": {"gamma": 2}}) == Statistics(1, {"gamma": 2})


def test_each_stage_is_given_the_events_and_its_own_seed_of_the_study_s() -> None:
    doc = two_samples(document())
    doc["samples"]["gamma"]["reconstruction"] = {"executor": "k4run", "options": "reco.py"}
    doc["samples"]["pion"]["reconstruction"] = {"executor": "k4run", "options": "reco.py"}
    doc["evaluators"]["calo.single_particle_shower"]["stage"] = "reconstruction"
    given = spec(doc)
    values, _ = validate_candidate(given, {"ecal_cell_size": 6.0})
    statistics = Statistics(42, {"gamma": 10, "pion": 20})
    samples = configure(given, values, statistics).samples
    gamma, pion = samples["gamma"].stages, samples["pion"].stages
    assert (gamma["simulation"].events, pion["simulation"].events) == (10, 20)
    assert gamma["simulation"].seed == stage_seed(42, given.samples["gamma"], "simulation")
    assert gamma["reconstruction"].seed == stage_seed(42, given.samples["gamma"], "reconstruction")
    assert gamma["reconstruction"].events is None  # every event of the simulation it reads
    assert (gamma["generation"].events, gamma["generation"].seed) == (None, None)  # ddsim's
    seeds = {gamma["simulation"].seed, pion["simulation"].seed, gamma["reconstruction"].seed}
    assert len(seeds) == 3
    # nothing of the problem changes: its stages hold no statistics
    assert given.samples["gamma"].stages["simulation"].seed is None


def test_statistics_that_do_not_fit_are_refused_by_every_configuration() -> None:
    given = spec()
    values, _ = validate_candidate(given, {"ecal_cell_size": 6.0})
    from k4opt.problem import CandidateError

    with pytest.raises(CandidateError, match="seed: required"):
        configure(given, values, Statistics(None, {"gamma": 3}))


def test_a_seed_is_the_same_in_every_process_and_lies_where_every_program_takes_it() -> None:
    seeds = [
        stage_seed(seed, sample, stage)
        for seed in (0, 42)
        for sample in (GAMMA, PION)
        for stage in ("simulation", "reconstruction")
    ]
    assert len(set(seeds)) == len(seeds)
    assert all(1 <= seed <= SEEDS for seed in seeds)  # never 0, within 31 bits
    code = (
        "import json, sys; from k4opt.execution.spec import Sample, Stage; "
        "from k4opt.execution.statistics import stage_seed; "
        "gun = Stage('generation', 'gun', options=json.loads(sys.argv[1])); "
        "print(stage_seed(42, Sample('any', {'generation': gun}), 'simulation'))"
    )
    gun = json.dumps(thaw(GAMMA.stages["generation"].options))
    for hashing in ("0", "12345"):  # Python's own hashing plays no part
        path = os.pathsep.join([str(REPOSITORY), os.environ.get("PYTHONPATH", "")])
        environment = os.environ | {"PYTHONHASHSEED": hashing, "PYTHONPATH": path}
        done = subprocess.run(
            [sys.executable, "-c", code, gun],
            env=environment,
            capture_output=True,
            text=True,
            check=True,
        )
        # pinned: a record made today reads back with the seeds it holds
        assert int(done.stdout) == stage_seed(42, GAMMA, "simulation") == 199269151


def test_a_seed_follows_the_events_of_a_sample_and_nothing_else_of_it() -> None:
    def seeds(name: str = "gamma", stage: str = "simulation", **changes: Any) -> int:
        doc = measured(document())
        doc["samples"] = {name: doc["samples"]["gamma"] | changes}
        doc["evaluators"]["calo.single_particle_shower"].pop("samples", None)
        return stage_seed(42, spec(doc).samples[name], stage)

    gun: dict[str, Any] = document()["samples"]["gamma"]["generation"]  # type: ignore[index]
    first = seeds()
    # its name, title and properties, and how the events are simulated, play no part
    assert seeds("photons", title="photons", properties={"origin": "gun"}) == first
    assert seeds(simulation={"executor": "ddsim", "physics.list": "QGSP_BERT"}) == first
    # the gun does, whatever the order of its keys and the form of its numbers
    assert seeds(generation=dict(reversed(gun.items()))) == first
    assert seeds(generation=gun | {"energy": {"value": 10.0, "unit": "GeV"}}) == first
    assert seeds(generation=gun | {"energy": {"value": 20, "unit": "GeV"}}) != first
    # and so does the file that holds the events, however its path is spelled
    file = seeds(generation={"file": "zh.hepmc"})
    assert seeds(generation={"file": "./zh.hepmc"}) == file != first
    assert seeds(generation={"file": "zz.hepmc"}) != file

    def read(files: object) -> int:  # of a reconstruction of events read from files
        stage = Stage("simulation", executor="files", options={"files": files})  # type: ignore[dict-item]
        return stage_seed(42, Sample("a", {"simulation": stage}), "reconstruction")

    assert read("a.root") == read(["./a.root"]) != read("b.root")
    assert read(["a.root", "b.root"]) != read(["b.root", "a.root"])


def test_the_candidates_that_vary_the_energy_of_the_gun_have_one_seed() -> None:
    doc = measured(document())
    del doc["samples"]["gamma"]["generation"]["energy"]
    doc["parameters"]["energy"] = {
        "type": "continuous",
        "unit": "GeV",
        "targets": {"generation": "energy"},
    }
    given = spec(doc)
    statistics = Statistics(42, {"gamma": 3})
    made = [
        configure(given, {"ecal_cell_size": 6.0, "energy": energy}, statistics).samples["gamma"]
        for energy in (5.0, 50.0)
    ]
    assert made[0].stages["generation"] != made[1].stages["generation"]
    assert made[0].stages["simulation"] == made[1].stages["simulation"]


def test_a_dry_run_is_given_statistics_that_seed_every_stage_that_draws() -> None:
    given = spec()
    assert probing(given) == Statistics(0, {"gamma": 1})
    check_statistics(given, probing(given))
