"""Several evaluators, several samples and combined evaluators of one candidate."""

from __future__ import annotations

import copy
import hashlib
import io
import json
import math
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt import program
from k4opt.cli import main
from k4opt.evaluation import (
    EvaluationContractError,
    EvaluationRequest,
    Evaluator,
    Events,
    Result,
    Results,
    Returned,
    RoleInput,
    Setting,
    Value,
    edm4hep,
    load_evaluator,
)
from k4opt.evaluation.inputs import Input
from k4opt.event_files import EventFile
from k4opt.execution import EvaluationSession, RunError, RunOutcome
from k4opt.frozen import thaw
from k4opt.problem import Criteria, Objective, load_problem
from k4opt.problem.plan import Judging, Kind, TaskId
from k4opt.problem.statistics import stage_seed
from k4opt.record import SUMMARY_NAME, CheckedRecord, RecordError
from tests.support import simulation, stack
from tests.support.common import accepted, counted_hashes, scientific
from tests.support.evaluators import (
    CELL_COUNT,
    HIT_ENERGY,
    PARAMETER_ECHO,
    TOY_SIGNIFICANCE,
    YIELDS,
    cell_count,
    hit_energy,
    parameter_echo,
    toy_significance,
    yields,
)
from tests.support.geometry import MINI_COMPACT
from tests.support.given import request_of
from tests.support.problems import EVENTS, SEED, statistics
from tests.support.simulation import COLLECTION, events_with
from tests.support.studies import evaluation_study
from tests.unit.execution.session.conftest import (
    CELLS,
    EACH_SAMPLE,
    ECHO,
    ENERGY,
    RADIUS,
    SIGNIFICANCE,
    SIGNIFICANT,
    UNEXPECTED,
    change,
    combined,
    combined_classes,
    declare,
    echo,
    errors,
    evaluate,
    judged,
    particle,
    run_candidate,
    two_samples,
)

# --- several evaluators of one candidate ---------------------------------------------------


BINDINGS = {
    CELL_COUNT: "test.cell_count",
    HIT_ENERGY: "test.hit_energy",
    PARAMETER_ECHO: "test.parameter_echo",
    YIELDS: "test.yields",
    TOY_SIGNIFICANCE: "significance",
}
"""The binding each test evaluator is given for, unless a test says another."""


def evaluate_with(references: list[str], *argv: str) -> tuple[int, str, str]:
    """``k4opt evaluate`` with each of ``references``, ``BINDING=FILE.py:Class`` or a reference
    of :data:`BINDINGS`, given for its binding there."""
    out, err = io.StringIO(), io.StringIO()
    flags = [
        arg
        for reference in references
        for arg in (
            "--evaluator",
            reference if "=" in reference else f"{BINDINGS[reference]}={reference}",
        )
    ]
    # a problem file stands for the study beside it that fixes nothing
    given = [str(evaluation_study(a)) if a.endswith("problem.yaml") else a for a in argv]
    code = main(["evaluate", *flags, *given], stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


def test_the_command_measures_with_several_evaluators_on_one_simulation(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    declare(problem_file, ["test.cell_count", "test.hit_energy"], [CELLS, ENERGY])
    output = tmp_path / "a"
    # in any order on the command line; reported in the order of the problem
    code, out, err = evaluate_with(
        [HIT_ENERGY, CELL_COUNT],
        str(problem_file),
        "--param",
        f"{RADIUS}=450",
        "--output",
        str(output),
    )
    assert code == 0, err
    assert len(fake.calls) == 1  # one simulation for both
    assert sorted(p.name for p in output.iterdir()) == ["geometry", "samples", SUMMARY_NAME]
    assert sorted(p.name for p in (output / "samples" / "gamma").iterdir()) == [
        "evaluators",
        "simulation",
    ]
    assert sorted(p.name for p in (output / "samples" / "gamma" / "evaluators").iterdir()) == [
        "test.cell_count",
        "test.hit_energy",
    ]
    assert out.index("evaluator:   test.cell_count on gamma: valid") < out.index(
        "evaluator:   test.hit_energy on gamma: valid"
    )
    summary = json.loads((output / SUMMARY_NAME).read_text())
    assert summary["status"] == "valid"
    evaluations = summary["samples"]["gamma"]["evaluations"]
    assert list(evaluations) == ["test.cell_count", "test.hit_energy"]
    (energy,) = evaluations["test.hit_energy"]["measurements"]
    assert energy["metric"] == "ecal_barrel.mean_hit_energy"
    assert energy["value"] == pytest.approx(10 / 3)  # 4, 2 and 4 hits of 1 GeV
    assert list(summary["samples"]["gamma"]["stages"]) == ["generation", "simulation"]


def test_the_command_reports_each_binding_of_an_implementation_given_once(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    doc = yaml.safe_load(problem_file.read_text())
    doc["evaluators"]["cells_again"] = doc["evaluators"]["test.cell_count"]
    problem_file.write_text(yaml.safe_dump(doc, sort_keys=False))  # in this order
    output = tmp_path / "a"
    code, out, err = evaluate_with(
        [CELL_COUNT, f"cells_again={CELL_COUNT}"],
        str(problem_file),
        "--param",
        f"{RADIUS}=450",
        "--output",
        str(output),
    )
    assert code == 0, err
    assert len(fake.calls) == 1
    assert "evaluator:   test.cell_count on gamma: valid" in out
    assert "evaluator:   cells_again on gamma: valid" in out
    # two bindings that measure the same twice are worth a word, not a refusal
    assert "evaluators 'test.cell_count' and 'cells_again' bind CellCount" in err
    summary = json.loads((output / SUMMARY_NAME).read_text())
    assert list(summary["samples"]["gamma"]["evaluations"]) == ["test.cell_count", "cells_again"]
    assert sorted(p.name for p in (output / "samples" / "gamma" / "evaluators").iterdir()) == [
        "cells_again",
        "test.cell_count",
    ]


def test_a_failed_simulation_keeps_the_result_of_an_evaluator_that_needs_none(
    tmp_path: Path, problem_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch, returncode=2, stderr="G4Exception: bad volume")
    declare(problem_file, ["test.cell_count", "test.parameter_echo"], [CELLS, ECHO])
    output = tmp_path / "a"
    code, out, err = evaluate_with(
        [CELL_COUNT, PARAMETER_ECHO],
        str(problem_file),
        "--param",
        f"{RADIUS}=450",
        "--output",
        str(output),
    )
    assert code == 1
    assert errors(err).startswith("k4opt: evaluation failed: gamma/simulation failed: ddsim exited")
    assert "evaluator:   test.parameter_echo: valid" in out
    summary = json.loads((output / SUMMARY_NAME).read_text())
    assert summary["status"] == "failed"
    (cells,) = summary["samples"]["gamma"]["evaluations"].values()
    (echo,) = summary["evaluations"].values()
    assert (cells["status"], cells["elapsed_seconds"], cells["workdir"]) == ("blocked", None, None)
    assert echo["status"] == "valid" and echo["measurements"][0]["value"] == 450.0
    # the measurement that was made is kept; the missing one is missing, not made up
    assert cells["measurements"] == []
    assert summary["samples"]["gamma"]["stages"]["simulation"]["message"].startswith(
        "ddsim exited with status 2"
    )


@pytest.mark.parametrize(
    ("declared", "given", "message"),
    [
        (
            ["test.cell_count", "test.hit_energy"],
            [CELL_COUNT],
            "no evaluator given for 'test.hit_energy': its entry names no implementation",
        ),
        (
            ["test.cell_count"],
            [CELL_COUNT, HIT_ENERGY],
            "a class is given for 'test.hit_energy', but the problem binds no evaluator so",
        ),
        (["test.cell_count"], [CELL_COUNT, CELL_COUNT], "'test.cell_count' is given twice"),
    ],
)
def test_evaluators_that_do_not_fit_the_problem_are_refused_before_any_side_effect(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    guard: list[str],
    declared: list[str],
    given: list[str],
    message: str,
) -> None:
    declare(problem_file, declared, [CELLS])
    output = tmp_path / "a"
    code, out, err = evaluate_with(
        given, str(problem_file), "--param", f"{RADIUS}=450", "--output", str(output)
    )
    assert (code, out) == (1, "")
    assert err.startswith("k4opt: error: ") and message in err
    assert not output.exists() and fake.calls == [] and "materialize" not in guard


def test_the_summary_is_the_same_for_the_same_candidate(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    declare(
        problem_file,
        ["test.cell_count", "test.hit_energy", "test.parameter_echo"],
        [CELLS, ENERGY, ECHO],
    )
    first = run_candidate(
        problem_file,
        [f"{RADIUS}=450"],
        tmp_path / "a",
        evaluators={
            "test.cell_count": cell_count(),
            "test.hit_energy": hit_energy(),
            "test.parameter_echo": parameter_echo(),
        },
    )
    second = run_candidate(
        problem_file,
        [f"{RADIUS}=450"],
        tmp_path / "b",
        evaluators={
            "test.parameter_echo": parameter_echo(),
            "test.hit_energy": hit_energy(),
            "test.cell_count": cell_count(),
        },
    )

    def normalized(outcome: RunOutcome) -> str:
        """The summary as written, without its directory, its times, peak memory and own id."""
        return json.dumps(scientific(json.loads(outcome.summary_path.read_text())))  # key order

    assert normalized(first) == normalized(second)
    assert first.summary["id"] != second.summary["id"]  # two records, each its own identity


def test_a_misspelled_collection_warns_before_the_run_and_fails_after_it(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    doc = yaml.safe_load(problem_file.read_text())
    doc["evaluators"]["test.cell_count"]["collections"] = {"hits": "InnerTrackerBarelCollection"}
    problem_file.write_text(yaml.safe_dump(doc))
    code, _, err = evaluate(
        str(problem_file), "--param", f"{RADIUS}=450", "--output", str(tmp_path / "a")
    )
    # the geometry suggests the readout meant, but only the simulation's output decides
    assert err.startswith(
        "k4opt: warning: evaluator 'test.cell_count': ddsim is not expected to write the "
        "collection 'InnerTrackerBarelCollection' (hits) for "
        f"{MINI_COMPACT}; did you mean 'InnerTrackerBarrelCollection'?"
    )
    assert code == 1 and len(fake.calls) == 1
    summary = json.loads((tmp_path / "a" / SUMMARY_NAME).read_text())
    (evaluator,) = summary["samples"]["gamma"]["evaluations"].values()
    assert (evaluator["status"], evaluator["elapsed_seconds"]) == ("failed", None)
    assert evaluator["message"] == (
        "collection 'InnerTrackerBarelCollection' (hits) is not in events.edm4hep.root, which "
        f"holds: {COLLECTION}"
    )
    assert len(summary["warnings"]) == 1


def test_a_setting_with_a_unit_is_recorded_as_written_and_as_received(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    doc = yaml.safe_load(problem_file.read_text())
    doc["evaluators"]["test.cell_count"]["settings"] = {"threshold": {"value": 70, "unit": "keV"}}
    problem_file.write_text(yaml.safe_dump(doc))

    class Gated(cell_count()):  # type: ignore[misc]
        threshold: float = Setting(unit="GeV")

    outcome = run_candidate(
        problem_file, [f"{RADIUS}=450"], tmp_path / "a", evaluators={"test.cell_count": Gated}
    )
    on_disk = json.loads(outcome.summary_path.read_text())
    (evaluator,) = on_disk["samples"]["gamma"]["evaluations"].values()
    assert evaluator["settings"] == {
        "declared": {"threshold": {"value": 70, "unit": "keV"}},
        "used": {"threshold": 70e-6},
    }


# --- several samples: each simulated once, on one geometry, measured on its own -------------


def test_each_sample_is_simulated_once_on_the_one_geometry_and_measured_on_its_own(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim, guard: list[str]
) -> None:
    two_samples(problem_file)
    session = EvaluationSession.open(
        problem_file, {"test.cell_count": cell_count()}, judgings=[EACH_SAMPLE]
    )
    outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    assert guard == ["discover", "materialize"]  # one geometry for both
    assert [particle(argv) for argv, _ in fake.calls] == ["gamma", "pi-"]
    compact = str(accepted(tmp_path / "a", "geometry") / MINI_COMPACT)
    assert all(f"--compactFile={compact}" in argv for argv, _ in fake.calls)
    # each sample's stages and evaluations in a directory of its own
    for sample in ("gamma", "pion"):
        made = tmp_path / "a" / "samples" / sample
        assert sorted(p.name for p in made.iterdir()) == ["evaluators", "simulation"]
        assert (made / "evaluators" / "test.cell_count").is_dir()
    record = outcome.candidate
    assert record.status == "valid"
    assert list(record.evaluations) == ["gamma/test.cell_count", "pion/test.cell_count"]
    gamma, pion = record.records
    # each the seed of its own sample's simulation, derived from the study's
    assert gamma.request.seed == stage_seed(SEED, session.spec.samples["gamma"], "simulation")
    assert pion.request.seed == stage_seed(SEED, session.spec.samples["pion"], "simulation")
    assert gamma.request.inputs["simulation"] != pion.request.inputs["simulation"]
    summary = outcome.summary
    assert list(summary["samples"]) == ["gamma", "pion"]  # type: ignore[call-overload]
    assert [m["label"] for m in summary["metrics"]] == [  # type: ignore[attr-defined]
        "gamma/test.cell_count/ecal_barrel.mean_hit_cells",
        "pion/test.cell_count/ecal_barrel.mean_hit_cells",
    ]
    assert [o.label for o in outcome.assessment.objectives or ()] == [
        m["label"]
        for m in summary["metrics"]  # type: ignore[attr-defined]
    ]
    assert outcome.events == {"gamma": (3, 3), "pion": (3, 3)}
    written = json.loads(outcome.summary_path.read_text())
    assert CheckedRecord.from_summary(session.spec, written).assessment == outcome.assessment
    # one warning for the binding, however many samples ddsim simulates for it
    assert len([w for w in session.warnings if w.startswith(UNEXPECTED)]) == 1


def test_the_command_reports_each_evaluation_with_its_sample(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    two_samples(problem_file)
    code, out, err = evaluate(
        str(problem_file), "--param", f"{RADIUS}=450", "--output", str(tmp_path / "a")
    )
    assert code == 0, err
    assert out.index("evaluator:   test.cell_count on gamma: valid") < out.index(
        "evaluator:   test.cell_count on pion: valid"
    )
    assert "events:      gamma: 3 of 3" in out and "events:      pion: 3 of 3" in out
    stdout = accepted(tmp_path / "a", "samples/pion/simulation") / "ddsim.stdout.log"
    assert f"stdout:      pion/simulation: {stdout}" in out


def test_a_sample_whose_simulation_fails_blocks_only_its_own_evaluations(
    tmp_path: Path, problem_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch, events_with([1, 1, 2, 3], [4, 5], [6, 7, 8, 9]))

    def pions_crash(argv: list[str], **kwargs: Any) -> Any:
        code = fake(argv, **kwargs)
        return 2 if particle(argv) == "pi-" else code

    monkeypatch.setattr(program, "execute", pions_crash)
    doc = echo(two_samples(problem_file))
    doc["evaluators"]["test.parameter_echo"] = {}
    problem_file.write_text(yaml.safe_dump(doc))
    assert EACH_SAMPLE.criteria is not None
    echoed = Objective("test.parameter_echo", ECHO, "minimize")
    judging = Judging(Criteria((*EACH_SAMPLE.criteria.objectives, echoed)))
    session = EvaluationSession.open(
        problem_file,
        {"test.cell_count": cell_count(), "test.parameter_echo": parameter_echo()},
        judgings=[judging],
    )
    outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    record = outcome.candidate
    statuses = {label: r.result.status for label, r in record.evaluations.items()}
    assert statuses == {
        "gamma/test.cell_count": "valid",
        "pion/test.cell_count": "blocked",
        "test.parameter_echo": "valid",
    }
    assert record.status == "failed"
    message = record.message or ""
    assert message.startswith("pion/simulation failed: ddsim exited with status 2")
    assert message.endswith("; blocked: pion/test.cell_count")
    # what was measured is kept, and nothing stands in for what was not
    assert [m["value"] for m in outcome.summary["metrics"]] == [3.0, None, 450.0]  # type: ignore[attr-defined]
    assert outcome.assessment.objectives is None
    written = json.loads(outcome.summary_path.read_text())
    assert written["samples"]["pion"]["evaluations"]["test.cell_count"]["blocked_by"] == [
        "pion/simulation"
    ]
    assert written["samples"]["gamma"]["stages"]["simulation"]["status"] == "done"
    CheckedRecord.from_summary(session.spec, written)  # and the record holds up


def test_a_file_read_by_two_samples_is_hashed_once_and_named_for_each(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim, monkeypatch: pytest.MonkeyPatch
) -> None:
    hepmc = tmp_path / "zh.hepmc"  # next to the problem file
    hepmc.write_bytes(b"HepMC::Version 3\n")
    doc = yaml.safe_load(problem_file.read_text())
    doc["samples"]["gamma"]["generation"] = {"file": hepmc.name}
    pion = copy.deepcopy(doc["samples"]["gamma"]) | {"simulation": {"executor": "ddsim"}}
    problem_file.write_text(yaml.safe_dump(doc))
    two_samples(problem_file, **pion)
    hashed = counted_hashes(monkeypatch, tmp_path)
    session = EvaluationSession.open(problem_file, {"test.cell_count": cell_count()})
    inputs = session.identity()["inputs"]
    assert list(inputs) == ["samples.gamma.generation.file", "samples.pion.generation.file"]
    assert inputs["samples.gamma.generation.file"] == inputs["samples.pion.generation.file"]
    assert hashed.count(str(hepmc)) == 1  # read once
    outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    assert [f"--inputFiles={hepmc}" in argv for argv, _ in fake.calls] == [True, True]
    assert outcome.candidate.status == "valid"


def test_a_supplied_stage_of_one_sample_leaves_the_other_simulated(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    two_samples(problem_file)
    events_file = tmp_path / "earlier.edm4hep.root"
    events_file.write_bytes(b"fake")
    supplied = {"pion/simulation": events_file}
    with EvaluationSession.open(
        problem_file, {"test.cell_count": cell_count()}, judgings=[EACH_SAMPLE], inputs=supplied
    ) as session:
        outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    assert [particle(argv) for argv, _ in fake.calls] == ["gamma"]
    summary = outcome.summary
    assert (summary["represents_candidate"], summary["supplied"]) == (False, ["pion/simulation"])
    assert list(summary["samples"]["pion"]["stages"]) == ["simulation"]  # type: ignore[index]
    gamma = summary["samples"]["gamma"]["stages"]  # type: ignore[index]
    assert list(gamma) == ["generation", "simulation"]
    assert outcome.assessment.feasible is None  # measured, but not judged
    # read back, it says so itself: valid and measured, yet no evaluation of its candidate
    checked = CheckedRecord.from_summary(load_problem(problem_file), dict(summary))
    assert (checked.status, checked.represents_candidate) == ("valid", False)
    assert checked.assessment is not None
    assert checked.assessment.feasible is None and checked.measurements
    assert checked.tasks["pion/simulation"].status == "done"


def test_a_file_that_changes_while_the_second_sample_runs_leaves_no_record(
    tmp_path: Path, problem_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch, events_with([1], [2], [3]))
    hepmc = tmp_path / "zh.hepmc"
    hepmc.write_bytes(b"HepMC::Version 3\n")
    doc = two_samples(problem_file)
    doc["samples"]["gamma"]["generation"] = {"file": hepmc.name}
    problem_file.write_text(yaml.safe_dump(doc))

    def rewriting(argv: list[str], **kwargs: Any) -> Any:
        if len(fake.calls) == 1:  # the second simulation, of pion, after gamma read the file
            hepmc.write_bytes(b"HepMC::Version 3\nE 1\n")
        return fake(argv, **kwargs)

    monkeypatch.setattr(program, "execute", rewriting)
    session = EvaluationSession.open(problem_file, {"test.cell_count": cell_count()})
    with pytest.raises(RunError, match=r"samples\.gamma\.generation\.file: .* changed after"):
        session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    assert len(fake.calls) == 2
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()
    for sample in ("gamma", "pion"):  # what ran is kept, to look at
        assert (tmp_path / "a" / "samples" / sample / "simulation").is_dir()


def test_samples_with_identical_stages_are_a_warning_and_simulated_once(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    doc = yaml.safe_load(problem_file.read_text())
    two_samples(problem_file, **doc["samples"]["gamma"])
    session = EvaluationSession.open(problem_file, {"test.cell_count": cell_count()})
    assert (
        "samples gamma and pion have identical stages: they measure the same events, "
        "not independent ones" in session.warnings
    )
    outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    assert len(fake.calls) == 1
    assert outcome.candidate.status == "valid"
    samples = outcome.summary["samples"]  # type: ignore[index]
    gamma, pion = (samples[name]["stages"]["simulation"] for name in ("gamma", "pion"))
    assert "reused" not in gamma and "reused" in pion
    assert gamma["signature"]["sha256"] == pion["signature"]["sha256"]


def test_samples_alike_but_for_the_parameter_that_sets_an_option_are_no_warning(
    problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    # one parameter the range cut of gamma, another that of pion: simulated alike for no candidate
    doc = yaml.safe_load(problem_file.read_text())
    two_samples(problem_file, **doc["samples"]["gamma"])
    doc = yaml.safe_load(problem_file.read_text())
    cut = {"type": "continuous", "unit": "mm"}
    for name, sample in (("cut_a", "gamma"), ("cut_b", "pion")):
        target = {"option": "physics.rangecut", "samples": [sample]}
        doc["parameters"][name] = cut | {"targets": {"simulation": target}}
    problem_file.write_text(yaml.safe_dump(doc))
    session = EvaluationSession.open(problem_file, {"test.cell_count": cell_count()})
    assert not [w for w in session.warnings if "identical stages" in w]
    # one parameter that sets the option of both: alike for every candidate
    del doc["parameters"]["cut_b"]
    doc["parameters"]["cut_a"]["targets"]["simulation"]["samples"] = ["gamma", "pion"]
    problem_file.write_text(yaml.safe_dump(doc))
    session = EvaluationSession.open(problem_file, {"test.cell_count": cell_count()})
    assert (
        "samples gamma and pion have identical stages: they measure the same events, "
        "not independent ones" in session.warnings
    )


# --- combined evaluators: the evaluations of several samples, read by role -------------------


def toy(signal: float, *backgrounds: float) -> float:
    """The toy significance of ``signal`` over the sum of ``backgrounds``."""
    b = sum(backgrounds)
    return math.sqrt(2 * ((signal + b) * math.log1p(signal / b) - signal))


def test_a_combined_evaluator_reads_the_evaluations_of_its_samples_by_role(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    combined(problem_file)
    session = EvaluationSession.open(problem_file, combined_classes(), judgings=[SIGNIFICANT])
    outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    record = outcome.candidate
    assert record.status == "valid", record.message
    assert list(record.evaluations) == [
        "sig/test.yields",
        "zz/test.yields",
        "ww/test.yields",
        "significance",
    ]
    # every event is selected, so each sample is expected as often as its cross section says
    luminosity = 1e3 * 10.8
    expected = toy(200 * luminosity, 1360 * luminosity, 16400 * luminosity)
    (objective,) = outcome.assessment.objectives or ()
    assert objective.label == "significance/expected_significance"
    assert objective.value == pytest.approx(expected)
    plan = record.plan[TaskId(Kind.EVALUATOR, "significance")]
    assert [need.label for need in plan.needs] == [  # in the order the roles name them
        "geometry",
        "zz/test.yields",
        "ww/test.yields",
        "sig/test.yields",
    ]
    assert plan.directory == "evaluators/significance"
    summary = json.loads(outcome.summary_path.read_text())
    evaluation = summary["evaluations"]["significance"]
    assert evaluation["roles"] == {
        "signal": ["sig/test.yields"],
        "backgrounds": ["zz/test.yields", "ww/test.yields"],
    }
    assert evaluation["reads"] == [need.label for need in plan.needs]
    assert summary["implementations"]["significance"]["class"] == "ToySignificance"
    assert summary["implementations"]["significance"]["roles"] == {
        "signal": {
            "many": False,
            "stage": None,
            "metrics": {"selected.sum_weights": "1", "generated.sum_weights": "1"},
            "artifacts": [],
        },
        "backgrounds": {
            "many": True,
            "stage": None,
            "metrics": {"selected.sum_weights": "1", "generated.sum_weights": "1"},
            "artifacts": [],
        },
    }
    assert summary["implementations"]["test.yields"]["roles"] is None
    assert summary["problem"]["definition"]["samples"]["zz"]["properties"] == {
        "cross_section": {"value": 1360, "unit": "fb"}
    }
    assert CheckedRecord.from_summary(session.spec, summary).assessment == outcome.assessment


def test_each_item_of_a_role_holds_what_its_task_made_and_the_sample_it_is_of(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    combined(problem_file)
    seen: dict[str, EvaluationRequest] = {}

    class Watched(toy_significance()):  # type: ignore[misc]
        def check(self) -> None:
            seen["check"] = request_of(self)

        def evaluate(self) -> Any:
            seen["evaluate"] = request_of(self)
            return super().evaluate()

    session = EvaluationSession.open(
        problem_file, {"test.yields": yields(), "significance": Watched}, judgings=[SIGNIFICANT]
    )
    outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    # nothing exists to read before the candidate runs: what is known of each item, no more
    assert all(
        not item.measurements and not item.artifacts
        for items in seen["check"].roles.values()
        for item in items
    )
    request = seen["evaluate"]
    run_dir = tmp_path / "a"
    assert dict(request.inputs) == {"geometry": accepted(run_dir, "geometry") / MINI_COMPACT}
    assert request.properties == {}  # it measures no sample of its own
    (signal,) = request.roles["signal"]
    zz, ww = request.roles["backgrounds"]
    assert [item.label for item in (signal, zz, ww)] == [
        "sig/test.yields",
        "zz/test.yields",
        "ww/test.yields",
    ]
    upstream = outcome.candidate.record("zz/test.yields")
    assert zz.measurements == upstream.result.measurements
    assert (zz.events, zz.seed) == (
        EVENTS,
        stage_seed(SEED, session.spec.samples["zz"], "simulation"),
    )
    assert zz.properties == {"cross_section": {"value": 1360, "unit": "fb"}}
    assert zz.settings == {"min_energy": 0.0}  # as it received them
    histogram = zz.artifacts["histogram"]
    written = accepted(run_dir, "samples/zz/evaluators/test.yields") / "histogram.json"
    assert (histogram.ref, histogram.path) == ("zz/test.yields#histogram", written)
    summary = json.loads(outcome.summary_path.read_text())
    recorded = summary["samples"]["zz"]["evaluations"]["test.yields"]["artifacts"]["histogram"]
    assert histogram.sha256 == recorded["sha256"] and histogram.bytes == recorded["bytes"]


def merits(problem_file: Path) -> dict[str, type[Any]]:
    """:func:`combined` with ``total``, which reads ``half`` and ``double``, which both read
    ``significance``; the classes of its bindings."""
    doc = combined(problem_file)
    doc["evaluators"] |= {
        "total": {"inputs": {"merits": [{"evaluator": "half"}, {"evaluator": "double"}]}},
        **{
            name: {
                "inputs": {"significance": {"evaluator": "significance"}},
                "settings": {"weight": weight},
            }
            for name, weight in (("half", 0.5), ("double", 2.0))
        },
    }
    problem_file.write_text(yaml.safe_dump(doc, sort_keys=False))
    merit = Path(simulation.__file__).with_name("merit.py")
    one = load_evaluator(f"{merit}:Merit")
    total = load_evaluator(f"{merit}:Total")
    return combined_classes() | {"half": one, "double": one, "total": total}


@pytest.mark.parametrize("workers", ["inline", 2])
def test_evaluators_read_evaluations_of_the_candidate_to_any_depth(
    tmp_path: Path, problem_file: Path, monkeypatch: pytest.MonkeyPatch, workers: Any
) -> None:
    if workers == "inline":
        simulation.install(monkeypatch)
    else:
        stack.install(monkeypatch)
    classes = merits(problem_file)
    judging = judged(
        problem_file, [{"evaluator": "total", "metric": "total"} | {"direction": "maximize"}]
    )
    with EvaluationSession.open(
        problem_file, classes, judgings=[judging], workers=workers, observe="none"
    ) as session:
        outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    record = outcome.candidate
    assert record.status == "valid", record.message
    (significance, _) = record.evaluations["significance"].result.measurements
    (total,) = record.evaluations["total"].result.measurements
    assert total.value == pytest.approx(2.5 * significance.value)
    summary = json.loads(outcome.summary_path.read_text())
    assert summary["evaluations"]["total"]["roles"] == {"merits": ["half", "double"]}
    assert CheckedRecord.from_summary(session.spec, summary).assessment == outcome.assessment


def test_what_reads_a_blocked_evaluation_of_the_candidate_is_blocked(
    tmp_path: Path, problem_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch, returncode=2)
    session = EvaluationSession.open(problem_file, merits(problem_file))
    outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    results = outcome.candidate.evaluations
    assert {results[name].result.status for name in ("significance", "half", "total")} == {
        "blocked"
    }


def test_only_what_reads_an_invalid_evaluation_of_the_candidate_is_blocked(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    classes = merits(problem_file)

    class Unusable(classes["half"]):  # type: ignore[misc,name-defined]
        def evaluate(self) -> Any:
            self.invalid("no merit")

    session = EvaluationSession.open(problem_file, classes | {"half": Unusable})
    outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    results = outcome.candidate.evaluations
    assert {name: str(results[name].result.status) for name in ("half", "double", "total")} == {
        "half": "invalid",
        "double": "valid",
        "total": "blocked",
    }


def test_evaluators_that_read_no_stage_are_combined(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    class Cost(Evaluator):
        name = "test.cost"
        metrics = {"merit": "1"}

        def evaluate(self) -> Any:
            return {"merit": 3.0}

    classes = merits(problem_file) | {"cost": Cost}
    doc = yaml.safe_load(problem_file.read_text())
    doc["evaluators"]["cost"] = {}
    doc["evaluators"]["total"]["inputs"]["merits"] = {"evaluator": "cost"}
    problem_file.write_text(yaml.safe_dump(doc, sort_keys=False))
    session = EvaluationSession.open(problem_file, classes)
    outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    (total,) = outcome.candidate.evaluations["total"].result.measurements
    assert total.value == 3.0


def test_a_combined_evaluator_is_blocked_by_an_input_that_did_not_succeed(
    tmp_path: Path, problem_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch, events_with([1, 1, 2, 3], [4, 5], [6, 7, 8, 9]))

    def ww_crashes(argv: list[str], **kwargs: Any) -> Any:
        code = fake(argv, **kwargs)
        return 2 if particle(argv) == "pi+" else code

    monkeypatch.setattr(program, "execute", ww_crashes)
    doc = echo(combined(problem_file), "readout")
    doc["evaluators"]["readout"] = {}
    problem_file.write_text(yaml.safe_dump(doc, sort_keys=False))
    limit = {"evaluator": "readout", "metric": ECHO, "max": 1000}
    significance = {"evaluator": "significance", "metric": SIGNIFICANCE}
    judging = judged(problem_file, [significance | {"direction": "maximize"}], [limit])
    session = EvaluationSession.open(
        problem_file, combined_classes() | {"readout": parameter_echo()}, judgings=[judging]
    )
    outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    record = outcome.candidate
    statuses = {label: r.result.status for label, r in record.evaluations.items()}
    assert statuses == {
        "sig/test.yields": "valid",
        "zz/test.yields": "valid",
        "ww/test.yields": "blocked",
        "significance": "blocked",  # never called with a background missing
        "readout": "valid",  # reads neither, so keeps its result
    }
    assert record.results[TaskId(Kind.EVALUATOR, "significance")].blocked_by == (
        TaskId(Kind.STAGE, "simulation", "ww"),
    )
    assert record.status == "failed"
    assert (record.message or "").endswith("; blocked: ww/test.yields, significance")
    assert outcome.assessment.objectives is None
    written = json.loads(outcome.summary_path.read_text())
    blocked_record = written["evaluations"]["significance"]
    assert blocked_record["message"] == "not run: ww/simulation failed"
    assert blocked_record["workdir"] is None
    assert not (tmp_path / "a" / "evaluators" / "significance").exists()
    CheckedRecord.from_summary(session.spec, written)


def test_an_invalid_input_blocks_a_combined_evaluator_and_an_empty_background_is_invalid(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    doc = combined(problem_file)
    plain = copy.deepcopy(doc)
    # the same class with other settings on the backgrounds: nothing of them is selected
    signal = doc["evaluators"]["test.yields"]
    tight = {"samples": ["zz", "ww"], "settings": {"min_energy": {"value": 1e3, "unit": "GeV"}}}
    doc["evaluators"]["tight"] = signal | tight
    signal["samples"] = ["sig"]
    doc["evaluators"]["significance"]["inputs"]["backgrounds"]["evaluator"] = "tight"
    problem_file.write_text(yaml.safe_dump(doc, sort_keys=False))
    session = EvaluationSession.open(
        problem_file, combined_classes() | {"tight": yields()}, judgings=[SIGNIFICANT]
    )
    outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    significance = outcome.candidate.record("significance").result
    assert significance.status == "invalid"
    assert significance.message == "no expected background: the toy significance is undefined"
    assert outcome.candidate.status == "invalid"

    class Invalid(yields()):  # type: ignore[misc]
        def evaluate(self) -> Any:
            if self.seed == stage_seed(SEED, session.spec.samples["ww"], "simulation"):  # ww
                self.invalid("too few events selected")
            return super().evaluate()

    problem_file.write_text(yaml.safe_dump(plain, sort_keys=False))
    session = EvaluationSession.open(
        problem_file, {"test.yields": Invalid, "significance": toy_significance()}
    )
    outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "b", statistics(session.spec))
    held = outcome.candidate.record("significance").result
    assert (held.status, held.message) == ("blocked", "not run: ww/test.yields invalid")
    # a background that ran but is unusable: nothing failed, and the candidate is invalid
    assert outcome.candidate.status == "invalid"
    assert outcome.candidate.message == (
        "ww/test.yields invalid: too few events selected; blocked: significance"
    )
    CheckedRecord.from_summary(session.spec, json.loads(outcome.summary_path.read_text()))


def test_what_a_role_reads_reaches_the_evaluator_unchanged_and_k4opt_computes_nothing(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    """Signed weights summing below zero, opaque properties and a covariance file are the
    evaluators' to interpret: delivered and recorded as they are."""
    covariance = [[4.0, -1.5], [-1.5, 9.0]]

    class Signed(yields()):  # type: ignore[misc]
        artifacts = (*yields().artifacts, "covariance")

        def evaluate(self) -> Any:
            measured = super().evaluate()
            assert self.workdir is not None
            path = self.workdir / "covariance.json"
            path.write_text(json.dumps(covariance))
            return Result(
                {"selected.sum_weights": 1.5, "generated.sum_weights": Value(-7.25, 0.5)},
                artifacts={**measured.artifacts, "covariance": path},
            )

    seen: list[RoleInput] = []

    class Echo(Evaluator):
        name = "test.echo"
        inputs = Results(many=True, artifacts=["covariance"])
        metrics = {"seen": "1"}

        def evaluate(self) -> Any:
            seen.extend(request_of(self).roles["inputs"])
            return {"seen": len(seen)}

    doc = combined(problem_file)
    properties = {"process": "e+e- -> ZZ", "weights": [-1, 1], "k_factor": None}
    doc["samples"]["zz"]["properties"] = properties
    del doc["evaluators"]["significance"]
    doc["evaluators"]["test.echo"] = {
        "inputs": {"inputs": {"samples": ["zz", "ww"], "evaluator": "test.yields"}},
    }
    problem_file.write_text(yaml.safe_dump(doc, sort_keys=False))
    seen_all = {"evaluator": "test.echo", "metric": "seen"}
    judging = judged(problem_file, [seen_all | {"direction": "maximize"}])
    session = EvaluationSession.open(
        problem_file, {"test.echo": Echo, "test.yields": Signed}, judgings=[judging]
    )
    outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    assert outcome.candidate.status == "valid"
    zz, _ = seen
    assert zz.measurement("generated.sum_weights").value == -7.25
    assert zz.measurement("generated.sum_weights").uncertainty == 0.5
    assert thaw(zz.properties) == properties
    assert json.loads(zz.artifacts["covariance"].path.read_text()) == covariance
    summary = json.loads(outcome.summary_path.read_text())
    recorded = summary["samples"]["zz"]["evaluations"]["test.yields"]
    assert {m["metric"]: m["value"] for m in recorded["measurements"]} == {
        "selected.sum_weights": 1.5,
        "generated.sum_weights": -7.25,
    }
    assert recorded["artifacts"]["covariance"]["sha256"] == zz.artifacts["covariance"].sha256
    assert summary["problem"]["definition"]["samples"]["zz"]["properties"] == properties
    # the combined evaluation records what it read by reference, nothing of it twice
    assert summary["evaluations"]["test.echo"]["roles"] == {
        "inputs": ["zz/test.yields", "ww/test.yields"]
    }
    assert "measurements" not in json.dumps(summary["evaluations"]["test.echo"]["roles"])
    CheckedRecord.from_summary(session.spec, summary)


def test_a_role_that_reads_a_stage_gets_its_file_hashed_once(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim, monkeypatch: pytest.MonkeyPatch
) -> None:
    hashed = counted_hashes(monkeypatch, tmp_path)  # uncached: every hash is counted
    seen: list[RoleInput] = []

    class Files(Evaluator):
        name = "test.files"
        events = Events("simulation", many=True)
        metrics = {"bytes": "1"}

        def evaluate(self) -> Any:
            seen.extend(request_of(self).roles["events"])
            return {"bytes": sum(i.artifacts["simulation"].bytes for i in seen)}

    doc = combined(problem_file)
    doc["evaluators"]["test.yields"]["samples"] = ["sig"]  # zz and ww are read by the role alone
    del doc["evaluators"]["significance"]
    doc["evaluators"]["test.files"] = {
        "inputs": {"events": {"samples": ["zz", "ww"], "stage": "simulation"}},
    }
    problem_file.write_text(yaml.safe_dump(doc, sort_keys=False))
    size = {"evaluator": "test.files", "metric": "bytes"}
    judging = judged(problem_file, [size | {"direction": "minimize"}])
    session = EvaluationSession.open(
        problem_file, {"test.files": Files, "test.yields": yields()}, judgings=[judging]
    )
    outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    assert outcome.candidate.status == "valid"
    assert [particle(argv) for argv, _ in fake.calls] == ["gamma", "pi-", "pi+"]
    zz, _ww = seen
    assert (zz.label, zz.stage, zz.binding, (zz.events, zz.seed)) == (
        "zz/simulation",
        "simulation",
        None,
        (EVENTS, stage_seed(SEED, session.spec.samples["zz"], "simulation")),
    )
    events = zz.artifacts["simulation"]
    assert events.ref == "zz/simulation#events"
    simulated = accepted(tmp_path / "a", "samples/zz/simulation")
    assert events.path == simulated / "events.edm4hep.root"
    # hashed once, when the simulation ended, not again for the role that reads it
    assert events.sha256 == hashlib.sha256(events.path.read_bytes()).hexdigest()
    assert hashed.count(str(events.path)) == 1
    summary = json.loads(outcome.summary_path.read_text())
    assert summary["evaluations"]["test.files"]["reads"] == [
        "geometry",
        "zz/simulation",
        "ww/simulation",
    ]
    assert list(summary["samples"]["zz"]["evaluations"]) == []
    CheckedRecord.from_summary(session.spec, summary)


def reads_all(problem_file: Path, hits: str) -> tuple[type[Evaluator], Judging]:
    """An evaluator that reads the hits, the collection ``hits``, of two samples together."""

    class All(Evaluator):
        name = "test.all"
        events = Events("simulation", many=True, hits="SimCalorimeterHit")
        metrics = {"zz": "1", "ww": "1"}

        def evaluate(self) -> Any:
            return {sample.name: sum(len(event.hits) for event in sample) for sample in self.events}

    doc = combined(problem_file)
    doc["evaluators"]["test.yields"]["samples"] = ["sig"]
    del doc["evaluators"]["significance"]
    doc["evaluators"]["test.all"] = {
        "collections": {"hits": hits},
        "inputs": {"events": {"samples": ["zz", "ww"], "stage": "simulation"}},
    }
    problem_file.write_text(yaml.safe_dump(doc, sort_keys=False))
    hits_of_zz = {"evaluator": "test.all", "metric": "zz"}
    return All, judged(problem_file, [hits_of_zz | {"direction": "minimize"}])


def frames_by_sample(monkeypatch: pytest.MonkeyPatch, **events: list[Any]) -> None:
    """Make k4opt read the ``events`` given for a sample, one hit in each event of any other."""

    def read(path: Path) -> list[Any]:
        sample = next((name for name in events if name in path.parts), None)
        return events_with(*[[1]] * EVENTS) if sample is None else events[sample]

    monkeypatch.setattr(edm4hep, "_frames", read)


def test_one_evaluator_reads_the_collections_of_several_samples(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim, monkeypatch: pytest.MonkeyPatch
) -> None:
    frames_by_sample(
        monkeypatch,
        zz=events_with(*[[1, 2]] * EVENTS),
        ww=events_with(*[[1, 2, 3, 4, 5]] * EVENTS),
    )
    cls, judging = reads_all(problem_file, COLLECTION)
    session = EvaluationSession.open(
        problem_file, {"test.all": cls, "test.yields": yields()}, judgings=[judging]
    )
    outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    assert outcome.candidate.status == "valid"
    summary = json.loads(outcome.summary_path.read_text())
    recorded = summary["evaluations"]["test.all"]
    assert recorded["collections"] == {"hits": COLLECTION}
    # each sample's own file
    assert {m["metric"]: m["value"] for m in recorded["measurements"]} == {
        "zz": 2 * EVENTS,
        "ww": 5 * EVENTS,
    }
    CheckedRecord.from_summary(session.spec, summary)


def test_an_event_of_a_sample_of_a_role_that_cannot_be_read_names_the_sample(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = events_with(*[[1]] * EVENTS)
    broken[-1] = simulation.Event()  # the last event lacks the collection
    frames_by_sample(monkeypatch, ww=broken)
    cls, judging = reads_all(problem_file, COLLECTION)
    session = EvaluationSession.open(
        problem_file, {"test.all": cls, "test.yields": yields()}, judgings=[judging]
    )
    outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    recorded = json.loads(outcome.summary_path.read_text())["evaluations"]["test.all"]
    assert recorded["status"] == "failed"
    assert recorded["message"].startswith(
        f"ww/simulation: collection {COLLECTION!r} is missing in event {EVENTS - 1} of"
    )


def test_a_collection_missing_in_a_sample_of_a_role_fails_and_names_the_sample(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    cls, judging = reads_all(problem_file, "InnerTrackerBarelCollection")
    session = EvaluationSession.open(
        problem_file, {"test.all": cls, "test.yields": yields()}, judgings=[judging]
    )
    assert any(
        "'test.all': ddsim is not expected to write the collection 'InnerTrackerBarelCollection'"
        in warning
        for warning in session.warnings
    )
    outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    summary = json.loads(outcome.summary_path.read_text())
    recorded = summary["evaluations"]["test.all"]
    assert recorded["status"] == "failed"
    assert recorded["message"].startswith(
        "zz/simulation: collection 'InnerTrackerBarelCollection' (hits) is not in"
    )


def test_a_record_whose_roles_disagree_with_its_problem_is_refused(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    combined(problem_file)
    session = EvaluationSession.open(problem_file, combined_classes(), judgings=[SIGNIFICANT])
    outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    written = json.loads(outcome.summary_path.read_text())
    roles = "implementations/significance/roles"
    for path, value, message in [
        (
            "evaluations/significance/roles/backgrounds",
            ["zz/test.yields"],
            "evaluator 'significance': roles {'backgrounds': ['zz/test.yields'], 'signal': "
            "['sig/test.yields']}, but the problem's are",
        ),
        (
            f"{roles}/signal/many",
            "no",
            "implementation of 'significance': roles.signal: many must be True or False, got 'no'",
        ),
        (
            f"{roles}/backgrounds/many",
            False,
            "evaluator 'significance': input 'backgrounds' reads one item, but the problem gives "
            "2: zz/test.yields, ww/test.yields",
        ),
        (
            roles,
            None,
            "evaluator 'significance' has no inputs the problem names; remove inputs: from its "
            "entry",
        ),
        (
            f"{roles}/signal/metrics",
            {"selected.sum_weights": "1", "other": "1"},
            "evaluator 'significance': input 'signal' reads other of sig/test.yields, but "
            "test.yields does not declare it",
        ),
        (
            f"{roles}/signal/metrics",
            {"selected.sum_weights": "GeV"},
            "evaluator 'significance': input 'signal' reads selected.sum_weights of "
            "sig/test.yields in 'GeV'",
        ),
        (
            f"{roles}/signal/metrics",
            {" ": "1"},
            "implementation of 'significance': roles.signal: metrics: ' ' must start with",
        ),
        (
            "samples/sig/evaluations/test.yields/measurements",
            [],
            "evaluator 'sig/test.yields' returned a valid result without its declared metric(s) "
            "selected.sum_weights, generated.sum_weights",
        ),
    ]:
        tampered = copy.deepcopy(written)
        change(tampered, path, value)
        with pytest.raises(RecordError, match=re.escape(message)):
            CheckedRecord.from_summary(session.spec, tampered)


_SELECTED = "selected.sum_weights"
_GENERATED = "generated.sum_weights"


@pytest.mark.parametrize(
    ("roles", "path", "value"),
    [
        (  # a role that reads a metric its upstream evaluator does not declare
            {
                "signal": Results(metrics={_SELECTED: "1", "other": "1"}),
                "backgrounds": Results(many=True, metrics={_SELECTED: "1", _GENERATED: "1"}),
            },
            "implementations/significance/roles/signal/metrics",
            {_SELECTED: "1", "other": "1"},
        ),
        (  # one item for a role the problem gives two
            {
                "signal": Results(metrics={_SELECTED: "1", _GENERATED: "1"}),
                "backgrounds": Results(metrics={_SELECTED: "1", _GENERATED: "1"}),
            },
            "implementations/significance/roles/backgrounds/many",
            False,
        ),
        (  # roles the problem gives to an evaluator that declares none
            {},
            "implementations/significance/roles",
            None,
        ),
        (  # a role the problem does not give
            {
                "signal": Results(metrics={_SELECTED: "1", _GENERATED: "1"}),
                "backgrounds": Results(many=True, metrics={_SELECTED: "1", _GENERATED: "1"}),
                "control": Results(metrics={_SELECTED: "1"}),
            },
            "implementations/significance/roles/control",
            {"many": False, "stage": None, "metrics": {_SELECTED: "1"}, "artifacts": []},
        ),
    ],
)
def test_a_record_of_roles_is_refused_as_a_live_session_refuses_them(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    roles: dict[str, Input[Any]],
    path: str,
    value: Any,
) -> None:
    # the same rules, with the same words, whether the session sees the implementation's roles
    # or a record says it declared them
    combined(problem_file)
    significance = toy_significance()
    kept = {name: vars(significance)[name] for name in ("metrics", "evaluate")}
    settings = {"luminosity_invab": 1.0, "__annotations__": {"luminosity_invab": float}}
    declaring = type("Declaring", (Evaluator,), kept | settings | roles)
    with pytest.raises(EvaluationContractError) as live:
        EvaluationSession.open(
            problem_file,
            {"test.yields": yields(), "significance": declaring},
            judgings=[SIGNIFICANT],
        )
    session = EvaluationSession.open(problem_file, combined_classes(), judgings=[SIGNIFICANT])
    written = json.loads(
        session.evaluate(
            {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec)
        ).summary_path.read_text()
    )
    change(written, path, value)
    with pytest.raises(RecordError) as recorded:
        CheckedRecord.from_summary(session.spec, written)
    assert str(recorded.value) == str(live.value)


def test_a_record_without_what_a_role_reads_is_refused_as_a_live_session_refuses_it(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    combined(problem_file)
    sums = yields()

    class Empty(yields()):  # type: ignore[misc]
        def evaluate(self) -> Returned:
            return {}

    with pytest.raises(EvaluationContractError) as live:
        EvaluationSession.open(
            problem_file,
            {"test.yields": Empty, "significance": toy_significance()},
            judgings=[SIGNIFICANT],
        ).evaluate({RADIUS: 450.0}, tmp_path / "live", statistics(problem_file))
    session = EvaluationSession.open(
        problem_file,
        {"test.yields": sums, "significance": toy_significance()},
        judgings=[SIGNIFICANT],
    )
    written = json.loads(
        session.evaluate(
            {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec)
        ).summary_path.read_text()
    )
    change(written, "samples/sig/evaluations/test.yields/measurements", [])
    with pytest.raises(RecordError) as recorded:
        CheckedRecord.from_summary(session.spec, written)
    assert str(recorded.value) == str(live.value)


def test_the_command_reports_what_each_role_of_a_combined_evaluator_read(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    combined(problem_file)
    out, err = io.StringIO(), io.StringIO()
    references = ["--evaluator", f"significance={TOY_SIGNIFICANCE}"]
    references += ["--evaluator", f"test.yields={YIELDS}"]
    study = evaluation_study(problem_file)
    argv = [str(study), "--param", f"{RADIUS}=450", "--output", str(tmp_path / "a")]
    code = main(["evaluate", *references, *argv], stdout=out, stderr=err)
    assert code == 0, err.getvalue()
    report = out.getvalue()
    assert "evaluator:   test.yields on ww: valid\n" in report
    assert (
        "evaluator:   significance: valid\n"
        "inputs:      backgrounds zz/test.yields, ww/test.yields; signal sig/test.yields\n"
        "metric:      expected_significance = "
    ) in report


def test_a_threshold_alone_is_evaluated_on_events_that_exist_already(
    tmp_path: Path, problem_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # nothing the events come of depends on the candidate: the session opens, every candidate
    # reads the same events, gets its own threshold and represents the candidate
    stack.install(monkeypatch)
    events_file = tmp_path / "earlier.edm4hep.root"
    events_file.write_text(json.dumps({"events": [[1, 2], [3], [4]], "compact": MINI_COMPACT}))
    doc = yaml.safe_load(problem_file.read_text())
    doc["samples"]["gamma"] = {"simulation": {"files": events_file.name}}
    doc["parameters"] = {
        "threshold": {
            "type": "continuous",
            "unit": "keV",
            "targets": {"evaluators": {"test.cell_count": "threshold"}},
        }
    }
    problem_file.write_text(yaml.safe_dump(doc))
    seen: list[float] = []

    class Thresholded(cell_count()):  # type: ignore[misc]
        threshold: float = Setting(unit="GeV")

        def evaluate(self) -> Any:
            seen.append(self.threshold)
            return super().evaluate()

    held = {"gamma": [EventFile(events_file, 3, (Path(MINI_COMPACT).name,))]}
    with EvaluationSession.open(
        problem_file, {"test.cell_count": Thresholded}, event_files=held
    ) as session:
        two = statistics(session.spec, events=2)
        assert two.seed is None
        first = session.evaluate({"threshold": 70.0}, tmp_path / "a", two)
        second = session.evaluate({"threshold": 120.0}, tmp_path / "b", two)
    assert seen == [70e-6, 120e-6]
    for outcome in (first, second):
        assert outcome.candidate.status == "valid"
        assert outcome.candidate.represents_candidate
        assert outcome.summary["supplied"] == []
        stage = outcome.summary["samples"]["gamma"]["stages"]["simulation"]  # type: ignore[index]
        assert (stage["events_read"], stage["varies"]) == (2, [])
        evaluation = outcome.summary["samples"]["gamma"]["evaluations"]["test.cell_count"]  # type: ignore[index]
        assert evaluation["varies"] == ["threshold"]
        assert (
            CheckedRecord.from_summary(session.spec, outcome.summary).assessment
            == outcome.assessment
        )
    read = first.summary["samples"]["gamma"]["stages"]["simulation"]["files"]  # type: ignore[index]
    assert (read["files[0]"]["path"], read["files[0]"]["events"]) == (str(events_file), [0, 2])
