"""One candidate evaluated alone, and the stage files a caller supplies."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.errors import K4OptError
from k4opt.evaluation import (
    EvaluationContractError,
    Evaluator,
    Events,
    Setting,
)
from k4opt.execution import RunError
from k4opt.execution.errors import UnfencedLossError
from k4opt.geometry import GeometrySource
from k4opt.problem import load_problem
from k4opt.problem.statistics import stage_seed
from k4opt.record import SUMMARY_NAME
from tests.support import simulation
from tests.support.evaluators import (
    cell_count,
    fresh,
)
from tests.support.problems import EVENTS, GAMMA, SEED, add_targets
from tests.unit.execution.session.conftest import (
    RADIUS,
    Spy,
    run_candidate,
)


def test_a_setting_a_parameter_cannot_set_names_that_parameter(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    doc = yaml.safe_load(problem_file.read_text())
    add_targets(doc["parameters"][RADIUS], evaluators={"test.cell_count": "threshold"})
    problem_file.write_text(yaml.safe_dump(doc))

    class Thresholded(cell_count()):  # type: ignore[misc]
        threshold: float = Setting(unit="GeV")

    with pytest.raises(EvaluationContractError) as info:
        run_candidate(
            problem_file,
            [f"{RADIUS}=450"],
            tmp_path / "a",
            evaluators={"test.cell_count": Thresholded},
        )
    assert str(info.value) == (
        f"parameters.{RADIUS}.targets.evaluators.test.cell_count: 'threshold' needs a unit of "
        "energy (eV, keV, MeV, GeV, TeV), but the parameter's values are numbers in mm"
    )
    assert not (tmp_path / "a").exists()


def test_a_generation_file_is_simulated_and_its_hash_recorded(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    hepmc = tmp_path / "zh.hepmc"
    hepmc.write_bytes(b"HepMC::Version 3\n")
    doc = yaml.safe_load(problem_file.read_text(encoding="utf-8"))
    doc["samples"]["gamma"]["generation"] = {"file": "zh.hepmc"}  # next to the problem file
    problem_file.write_text(yaml.safe_dump(doc), encoding="utf-8")

    outcome = run_candidate(problem_file, [f"{RADIUS}=450.0"], tmp_path / "runs" / "s")

    ((argv, _),) = fake.calls
    assert f"--inputFiles={hepmc}" in argv and not any(a.startswith("--gun") for a in argv)
    generation = outcome.summary["samples"]["gamma"]["stages"]["generation"]  # type: ignore[index]
    assert generation["file"] == str(hepmc)
    assert generation["sha256"] == hashlib.sha256(hepmc.read_bytes()).hexdigest()
    assert outcome.candidate.status == "valid" and outcome.candidate.represents_candidate


def test_a_missing_generation_file_is_a_clean_error_before_any_side_effect(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    doc = yaml.safe_load(problem_file.read_text(encoding="utf-8"))
    doc["samples"]["gamma"]["generation"] = {"file": "gone.hepmc"}
    problem_file.write_text(yaml.safe_dump(doc), encoding="utf-8")
    output = tmp_path / "runs" / "s"
    with pytest.raises(EvaluationContractError, match=r"samples\.gamma\.generation\.file"):
        run_candidate(problem_file, [f"{RADIUS}=450.0"], output)
    assert not output.exists() and fake.calls == []


# --- stage files that the caller supplies ---------------------------------------------------


def test_a_supplied_simulation_is_evaluated_but_never_counts_as_the_candidate(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    events_file = tmp_path / "earlier.edm4hep.root"
    events_file.write_bytes(b"fake")
    supplied_file = [f"gamma/simulation={events_file}"]
    run_candidate(problem_file, [f"{RADIUS}=450"], tmp_path / "a", inputs=supplied_file)
    assert fake.calls == []  # nothing was simulated
    summary = json.loads((tmp_path / "a" / SUMMARY_NAME).read_text())
    supplied = (False, ["gamma/simulation"])
    assert (summary["represents_candidate"], summary["supplied"]) == supplied
    assert summary["samples"]["gamma"]["stages"] == {
        "simulation": {
            "status": "done",
            "message": None,
            # what it stands for, as the problem defines it for the candidate
            # with the events the file must hold, and no seed: not made from one k4opt knows
            "definition": {"executor": "ddsim", "events": 3, "physics.list": "FTFP_BERT"},
            "provided": str(events_file),
            "bytes": 4,
            "sha256": hashlib.sha256(b"fake").hexdigest(),
            "events_read": 3,
            # it ran nowhere and made nothing: the file is the caller's, by its path
            "directory": None,
            "outputs": {},
            "logs": {},
            "reads": [],  # it is given, so it reads nothing
            "blocked_by": [],
            "varies": [RADIUS],  # what the stage it stands for depends on
            "elapsed_seconds": summary["samples"]["gamma"]["stages"]["simulation"][
                "elapsed_seconds"
            ],
            # what k4opt held while it read the file; no program ran
            "peak_memory_bytes": {
                "process": summary["samples"]["gamma"]["stages"]["simulation"]["peak_memory_bytes"][
                    "process"
                ],
                "program": None,
            },
        }
    }
    (measured,) = summary["samples"]["gamma"]["evaluations"]["test.cell_count"]["measurements"]
    assert measured["value"] == 3.0


@pytest.mark.parametrize(
    ("given", "message"),
    [
        ("gamma/analysis={file}", "unknown stage; use generation, simulation, reconstruction"),
        ("gamma/simulation={missing}", "is not a file"),
        ("gamma/generation={file}", "no evaluator of the problem reads that stage of gamma"),
        # a stage of which sample: the problem says, even with only one
        (
            "simulation={file}",
            "input 'simulation': name the sample too, as SAMPLE/simulation; the problem's "
            "samples are gamma",
        ),
        ("pion/simulation={file}", "unknown sample 'pion'; the samples are gamma"),
    ],
)
def test_unusable_inputs_are_rejected_before_any_side_effect(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    guard: list[str],
    given: str,
    message: str,
) -> None:
    supplied = tmp_path / "mine.root"
    supplied.write_bytes(b"fake")
    argument = given.format(file=supplied, missing=tmp_path / "gone.root")
    if message.startswith("no evaluator"):
        # the evaluator reads the simulation, which the caller supplies too: generation is unused
        argument = [argument, f"gamma/simulation={supplied}"]
    output = tmp_path / "a"
    with pytest.raises(K4OptError, match=message):  # read by the command, or by the session
        run_candidate(
            problem_file,
            [f"{RADIUS}=450"],
            output,
            inputs=argument if isinstance(argument, list) else [argument],
        )
    assert not output.exists() and fake.calls == [] and "materialize" not in guard


def test_the_preflight_request_has_the_conditions_the_evaluation_gets(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    spy = fresh(Spy)
    run_candidate(
        problem_file,
        [f"{RADIUS}=450.0"],
        tmp_path / "runs" / "a",
        evaluators={"test.cell_count": spy},
    )
    (evaluated,) = spy.evaluated
    # The validated request is reused after materialization; check() runs exactly once.
    assert len(spy.checked) == 1
    for checked in spy.checked:
        # those of the simulation it reads: the study's events, its seed of the study's
        assert (checked.events, checked.seed) == (EVENTS, stage_seed(SEED, GAMMA, "simulation"))
        for field in ("settings", "events", "seed"):
            assert getattr(checked, field) == getattr(evaluated, field)


@pytest.mark.parametrize("invalid", ["settings", "collections"])
def test_a_plain_evaluator_is_validated_before_materialization(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim, invalid: str
) -> None:
    class Plain(Evaluator):
        name = "test.cell_count"
        events = Events("simulation", hits="SimCalorimeterHit")
        metrics = cell_count().metrics
        threshold: float = Setting(1, unit="GeV")

        def evaluate(self) -> Any:
            pytest.fail("invalid requests must be rejected before execution")

    doc = yaml.safe_load(problem_file.read_text())
    if invalid == "settings":
        doc["evaluators"]["test.cell_count"]["settings"] = {
            "threshold": {"value": 1, "unit": "bananas"}
        }
    else:
        doc["evaluators"]["test.cell_count"]["collections"] = {}
    problem_file.write_text(yaml.safe_dump(doc))
    supplied = tmp_path / "events.root"
    supplied.write_bytes(b"fake")
    with pytest.raises(EvaluationContractError, match=invalid):
        run_candidate(
            problem_file,
            [f"{RADIUS}=450"],
            tmp_path / "a",
            evaluators={"test.cell_count": Plain},
            inputs=[f"gamma/simulation={supplied}"],
        )
    assert not (tmp_path / "a").exists() and fake.calls == []


def test_summary_preserves_the_definition_loaded_before_execution(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    definition = load_problem(problem_file).to_dict()

    class Editing(Spy):
        def evaluate(self) -> Any:
            problem_file.write_text("replaced while evaluating")
            return super().evaluate()

    outcome = run_candidate(
        problem_file, [f"{RADIUS}=450"], tmp_path / "a", evaluators={"test.cell_count": Editing}
    )
    assert outcome.summary["problem"]["definition"] == definition
    assert json.loads(outcome.summary_path.read_text())["problem"]["definition"] == definition


def test_summary_write_failure_is_a_controlled_error(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from k4opt.execution import _publish

    def denied(*args: Any, **kwargs: Any) -> None:
        raise PermissionError("summary is not writable")

    monkeypatch.setattr(_publish, "write_json", denied)
    with pytest.raises(RunError, match="cannot write summary"):
        run_candidate(problem_file, [f"{RADIUS}=450"], tmp_path / "a")
    assert len(fake.calls) == 1
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()


def test_the_candidate_time_counts_the_checks_and_every_task_the_geometry_too(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from k4opt.execution import _drive, _session, _work

    class Clock:
        now = 0.0

        def perf_counter(self) -> float:
            return self.now

        def time_ns(self) -> int:  # the files of the tests are stamped with the real one
            return time.time_ns()

    clock = Clock()
    for module in (_drive, _session, _work):
        monkeypatch.setattr(module, "time", clock)
    materialize = GeometrySource.materialize

    def slow_materialize(self: GeometrySource, *args: Any, **kwargs: Any) -> Any:
        clock.now += 100.0
        return materialize(self, *args, **kwargs)

    class Checking(Spy):
        def check(self) -> None:
            clock.now += 0.5

    monkeypatch.setattr(GeometrySource, "materialize", slow_materialize)
    outcome = run_candidate(
        problem_file,
        [f"{RADIUS}=450"],
        tmp_path / "a",
        evaluators={"test.cell_count": fresh(Checking)},
    )
    assert outcome.summary["elapsed_seconds"] == 100.5
    assert outcome.summary["geometry"]["elapsed_seconds"] == 100.0  # type: ignore[index]


def test_an_unwritable_evaluator_directory_is_no_failure_of_the_candidate(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mkdir = Path.mkdir

    def denied(self: Path, *args: Any, **kwargs: Any) -> None:
        # the evaluator's own directory: that of the attempt it runs as
        if self.parent.name == "attempts" and self.parent.parent.name == "test.cell_count":
            raise PermissionError("evaluator directory is not writable")
        mkdir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", denied)
    # the evaluator was never called: where it was to write cannot be written, which is the run
    # directory's failure. No record says the candidate failed
    with pytest.raises(UnfencedLossError, match="cannot create evaluator directory"):
        run_candidate(problem_file, [f"{RADIUS}=450"], tmp_path / "a")
    assert not (tmp_path / "a" / "summary.json").exists()
