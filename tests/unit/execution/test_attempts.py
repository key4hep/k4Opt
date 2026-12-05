"""The attempts of a task: claimed once, their outcome written once as plain JSON, one of them
accepted by the coordinator alone."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from k4opt.evaluation import (
    Artifact,
    EvaluationContractError,
    EvaluationResult,
    Measurement,
    Status,
)
from k4opt.execution import ProvenanceError, RunError
from k4opt.execution._attempts import (
    ClaimedError,
    accept,
    accepted,
    claim,
    decode,
    encode,
    new_attempt,
    publish_outcome,
    read_outcome,
)
from k4opt.execution._tasks import Observations, TaskOutcome, TaskSpec
from k4opt.execution._worker import RemoteTraceback, TaskError
from k4opt.frozen import FrozenMap, same_json
from k4opt.problem.plan import ATTEMPT_ID, GEOMETRY, Kind, Task, TaskId, attempt_directory
from k4opt.record.results import PeakMemory

STAGE = TaskId(Kind.STAGE, "simulation", "gamma")
EVALUATION = TaskId(Kind.EVALUATOR, "test.cell_count", "gamma")
DIRECTORY = "samples/gamma/simulation"
SHA = "0" * 64


def stage_outcome() -> TaskOutcome:
    """An outcome of a stage, with every kind of value an outcome holds."""
    output = Path(f"{DIRECTORY}/attempts/{'a' * 16}/events.edm4hep.root")
    return TaskOutcome(
        STAGE,
        "done",
        None,
        output,
        FrozenMap({"stdout": output.parent / "ddsim.out"}),
        {
            "argv": ("ddsim", "--steeringFile", "x"),
            "events_read": 1000,
            "observed": {"level": "files", "complete": True, "undeclared": {}},
            "files": {"steering": {"path": "/abs/steer.py", "bytes": 3, "sha256": SHA}},
        },
        12.5,
        FrozenMap({"events": Artifact("gamma/simulation#events", output, 1234, SHA)}),
        memory=PeakMemory(1_000_000, 2_000_000),
    )


def evaluation_outcome() -> TaskOutcome:
    workdir = Path(f"samples/gamma/evaluators/test.cell_count/attempts/{'b' * 16}")
    result = EvaluationResult.invalid(
        "too few cells",
        [Measurement("simulation", "cells", 3), Measurement("simulation", "r", 0.1, "mm", 0.01)],
        artifacts={"histogram": workdir / "h.json"},
        provenance={"version": [1, 2], "note": None},
    )
    return TaskOutcome(
        EVALUATION,
        Status.INVALID,
        "too few cells",
        made=FrozenMap(
            {"histogram": Artifact("gamma/test.cell_count#histogram", workdir / "h.json", 7, SHA)}
        ),
        result=result,
        workdir=workdir,
        call_seconds=0.25,
        memory=PeakMemory(None, None),
    )


@pytest.mark.parametrize("outcome", [stage_outcome(), evaluation_outcome()])
def test_an_outcome_reads_back_as_it_was_written(tmp_path: Path, outcome: TaskOutcome) -> None:
    observed = Observations(
        FrozenMap({"gamma/simulation#events": (1234, 1, 2, 3)}), FrozenMap({"a.xml": (5, 6, 7, 8)})
    )
    encoded = encode(outcome.task, outcome, observed)
    attempt = new_attempt()
    sha256 = publish_outcome(tmp_path, DIRECTORY, attempt, encoded)
    held, read_sha = read_outcome(tmp_path, DIRECTORY, attempt)
    assert read_sha == sha256 and same_json(held, encoded)
    taken, seen = decode(held)
    assert isinstance(taken, TaskOutcome)
    assert same_json(encode(outcome.task, taken, seen), encoded)
    assert taken.task == outcome.task and taken.made == outcome.made and seen == observed
    if outcome.result is not None:
        assert taken.result == outcome.result
    assert same_json(taken.provenance, outcome.provenance)


def test_an_outcome_is_plain_json_and_written_once(tmp_path: Path) -> None:
    attempt = new_attempt()
    encoded = encode(STAGE, stage_outcome(), Observations())
    publish_outcome(tmp_path, DIRECTORY, attempt, encoded)
    path = tmp_path / DIRECTORY / "attempts" / f"{attempt}.outcome.json"
    assert json.loads(path.read_text())["schema"] == "k4opt.outcome/1"
    with pytest.raises(FileExistsError):
        publish_outcome(tmp_path, DIRECTORY, attempt, encoded)


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (ProvenanceError("k4opt's code changed"), ProvenanceError),
        (EvaluationContractError("no metric"), EvaluationContractError),
        (RunError("a worker refused"), RunError),
        (ZeroDivisionError("an evaluator's own"), TaskError),
    ],
)
def test_an_exception_is_raised_again_as_the_k4opt_error_it_was(
    error: Exception, kind: type[Exception]
) -> None:
    try:
        raise error
    except Exception as exc:  # with its traceback
        encoded = encode(STAGE, exc, Observations())
    raised, observed = decode(json.loads(json.dumps(encoded)))
    assert type(raised) is kind and str(error) in str(raised)
    assert isinstance(raised.__cause__, RemoteTraceback)
    assert "Traceback" in str(raised.__cause__) and observed == Observations()


def test_an_outcome_imports_no_code_but_k4opt_s_own_errors() -> None:
    encoded = encode(STAGE, RunError("x"), Observations())
    for named in ("os.system", "k4opt.execution._job.run_job", "subprocess.Popen"):
        encoded["error"]["type"] = named
        raised, _ = decode(encoded)
        assert type(raised) is TaskError and named in str(raised)


def test_an_attempt_is_claimed_once(tmp_path: Path) -> None:
    attempt = new_attempt()
    assert ATTEMPT_ID.fullmatch(attempt) and attempt != new_attempt()
    claim(tmp_path, DIRECTORY, attempt)
    with pytest.raises(ClaimedError, match="claimed already"):
        claim(tmp_path, DIRECTORY, attempt)
    holder = json.loads((tmp_path / DIRECTORY / "attempts" / f"{attempt}.claim").read_text())
    assert holder["attempt"] == attempt and isinstance(holder["pid"], int)
    claim(tmp_path, DIRECTORY, new_attempt())  # another attempt of the same task


def test_the_coordinator_names_the_accepted_attempt(tmp_path: Path) -> None:
    assert accepted(tmp_path, DIRECTORY) is None
    first, second = new_attempt(), new_attempt()
    accept(tmp_path, DIRECTORY, STAGE, first, SHA)
    assert accepted(tmp_path, DIRECTORY) == first
    held = json.loads((tmp_path / DIRECTORY / "accepted.json").read_text())
    assert held == {"task": "gamma/simulation", "attempt": first, "outcome": SHA}
    # a later evaluation of the candidate in the same directory accepts its own
    accept(tmp_path, DIRECTORY, STAGE, second, SHA)
    assert accepted(tmp_path, DIRECTORY) == second


def test_a_task_writes_in_its_attempt_s_own_directory() -> None:
    attempt = new_attempt()
    spec = TaskSpec("w", Task(STAGE, (GEOMETRY,), DIRECTORY), attempt=attempt)
    assert spec.own == attempt_directory(DIRECTORY, attempt) == f"{DIRECTORY}/attempts/{attempt}"
    assert TaskSpec("w", Task(STAGE, (), None)).own is None  # a stage that writes nothing
    with pytest.raises(ValueError, match="no attempt id"):
        attempt_directory(DIRECTORY, "../../elsewhere")
    with pytest.raises(RunError, match="no attempt id"):
        claim(Path("/nonexistent"), DIRECTORY, "../x")
