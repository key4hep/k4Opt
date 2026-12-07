"""One coordinator at a time works on a run directory, from before its first task is handed out
until its candidate ended; an evaluation of a candidate again where an interrupted one left its
attempts names its own alone, and is refused where it would write into the geometry's source."""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from k4opt.errors import K4OptError
from k4opt.evaluation import EvaluationContractError
from k4opt.execution import EvaluationSession, RunError, RunOutcome, RunRequest
from k4opt.execution._process import ProcessBackend
from k4opt.execution._tasks import Observations, TaskSpec
from k4opt.problem import load_problem
from k4opt.record import SUMMARY_NAME, CheckedRecord, RecordError
from tests.support import stack
from tests.support.common import tree_digest
from tests.support.geometry import MINI_GEO
from tests.support.problems import evaluated, statistics
from tests.unit.execution.test_parallel import (
    GAMMA_CELLS,
    RADIUS,
    classes_of,
    probe,
    verified,
    write_problem,
)


@pytest.fixture(autouse=True)
def mini_k4geo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("K4GEO", str(MINI_GEO))


@pytest.fixture
def problem(tmp_path: Path, doc: dict[str, Any]) -> Path:
    return write_problem(tmp_path / "probe.yaml", doc, ("p",))


@pytest.fixture
def sessions() -> Iterator[list[EvaluationSession]]:
    opened: list[EvaluationSession] = []
    yield opened
    for session in opened:
        session.close()
    assert stack.workers() == []


def opened(problem: Path, sessions: list[EvaluationSession]) -> EvaluationSession:
    session = EvaluationSession.open(
        problem, classes_of(problem), judgings=[GAMMA_CELLS], workers=1, observe="none"
    )
    sessions.append(session)
    return session


def again(session: EvaluationSession, candidate: dict[str, Any], output: Path) -> Any:
    """``candidate`` evaluated again into ``output``, which an interrupted evaluation left: its
    outcome, or the exception that stopped it."""
    request = RunRequest(candidate, output, statistics(session.spec), again=True)
    with session.evaluate_each([request]) as evaluations:
        for _, result in evaluations:
            return result
    raise AssertionError("never evaluated")


def acceptances(run: Path) -> dict[str, str]:
    """The attempt each ``accepted.json`` below ``run`` names, by its task's directory."""
    return {
        path.parent.relative_to(run).as_posix(): json.loads(path.read_text())["attempt"]
        for path in run.rglob("accepted.json")
    }


def attempts_of(summary: dict[str, Any]) -> dict[str, str]:
    """The attempt the summary names of each task that ran, by its task's directory."""
    named = {"geometry": summary["geometry"].get("attempt")}
    for sample, held in summary["samples"].items():
        for stage, part in held["stages"].items():
            named[f"samples/{sample}/{stage}"] = part.get("attempt")
        for binding, entry in held["evaluations"].items():
            named[f"samples/{sample}/evaluators/{binding}"] = entry.get("attempt")
    return {directory: attempt for directory, attempt in named.items() if attempt is not None}


def on_first_submit(session: EvaluationSession, monkeypatch: pytest.MonkeyPatch, act: Any) -> None:
    """Call ``act()`` once, as ``session`` hands out its first task, before the task is run."""
    backend = session._backend
    assert isinstance(backend, ProcessBackend)
    submit = backend.submit
    called: list[bool] = []

    def first(spec: TaskSpec, seen: Observations) -> Any:
        if not called:
            called.append(True)
            act()
        return submit(spec, seen)

    monkeypatch.setattr(backend, "submit", first)


@pytest.mark.parametrize("resumed", [False, True])
def test_a_second_coordinator_never_evaluates_into_a_run_directory_another_works_on(
    tmp_path: Path,
    problem: Path,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
    resumed: bool,
) -> None:
    stack.install(monkeypatch)
    output = tmp_path / "run"
    if resumed:  # what an interruption left: a directory without a record
        output.mkdir()
    first, second = opened(problem, sessions), opened(problem, sessions)
    refused: list[Any] = []

    def meanwhile() -> None:  # another coordinator, given the same run directory
        if resumed:
            refused.append(again(second, {RADIUS: 500.0}, output))
        else:
            try:
                refused.append(evaluated(second, {RADIUS: 500.0}, output))
            except RunError as exc:
                refused.append(exc)

    on_first_submit(first, monkeypatch, meanwhile)
    ran = (
        again(first, {RADIUS: 450.0}, output)
        if resumed
        else evaluated(first, {RADIUS: 450.0}, output)
    )
    ((other,),) = [refused]
    assert isinstance(other, RunError)
    assert ("is in use" if resumed else "already exists") in str(other)
    assert isinstance(ran, RunOutcome) and ran.candidate.status == "valid"
    summary = verified(ran)
    assert summary["candidate"][RADIUS] == 450.0
    # every acceptance is the first coordinator's, and names what its record names
    assert acceptances(output) == attempts_of(summary)
    assert not (output / "owner.json").exists()


def test_a_coordinator_that_stopped_gives_its_run_directory_up(
    tmp_path: Path,
    problem: Path,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stack.install(monkeypatch)
    session = opened(problem, sessions)
    output = tmp_path / "run"

    def interrupt() -> None:
        raise KeyboardInterrupt

    on_first_submit(session, monkeypatch, interrupt)
    with pytest.raises(KeyboardInterrupt):
        evaluated(session, {RADIUS: 450.0}, output)
    # stopped as its first attempt was handed out: the directory is given back, nothing of the
    # candidate was published or accepted, and the attempt it gave up says so in its outcome
    # file, so that nothing that starts late could run it, and nobody accept it
    assert not (output / "owner.json").exists()
    assert not (output / SUMMARY_NAME).exists() and acceptances(output) == {}
    (given_up,) = output.rglob("*.outcome.json")
    assert "abandoned" in json.loads(given_up.read_text())
    assert not list(output.rglob("*.claim"))  # it never ran
    monkeypatch.undo()
    stack.install(monkeypatch)
    monkeypatch.setenv("K4GEO", str(MINI_GEO))
    # the candidate is evaluated again there, each task in a new attempt
    outcome = again(opened(problem, sessions), {RADIUS: 450.0}, output)
    assert isinstance(outcome, RunOutcome) and outcome.candidate.status == "valid"
    assert given_up.name.split(".")[0] not in acceptances(output).values()


def test_an_evaluation_again_names_none_of_what_an_interrupted_one_accepted(
    tmp_path: Path,
    problem: Path,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stack.install(monkeypatch)
    output = tmp_path / "run"
    # an evaluation whose tasks all ended, interrupted before its record was published
    session = opened(problem, sessions)
    monkeypatch.setattr(
        "k4opt.execution._session.publish",
        lambda *args: (_ for _ in ()).throw(KeyboardInterrupt),
    )
    with pytest.raises(KeyboardInterrupt):
        evaluated(session, {RADIUS: 450.0}, output)
    monkeypatch.undo()
    monkeypatch.setenv("K4GEO", str(MINI_GEO))
    earlier = acceptances(output)
    assert "samples/gamma/evaluators/p" in earlier and not (output / SUMMARY_NAME).exists()
    left = tree_digest(output)
    # evaluated again, its simulation now fails: the evaluations that read it are blocked
    stack.install(monkeypatch, gamma={"exit": 1})
    ran = again(opened(problem, sessions), {RADIUS: 450.0}, output)
    assert isinstance(ran, RunOutcome) and ran.candidate.status == "failed"
    summary = verified(ran)
    assert summary["samples"]["gamma"]["evaluations"]["p"]["status"] == "blocked"
    named = attempts_of(summary)
    assert "samples/gamma/evaluators/p" not in named
    # each acceptance is of this evaluation and names what its record names; none is left of
    # the earlier one, whose attempts all stay
    assert acceptances(output) == named
    assert not set(named.values()) & set(earlier.values())
    kept = tree_digest(output)
    assert all(kept.get(path) == digest for path, digest in left.items() if "attempts/" in path)


def test_an_evaluation_again_inside_the_geometry_s_source_creates_nothing(
    tmp_path: Path,
    problem: Path,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stack.install(monkeypatch)
    source = tmp_path / "k4geo"
    shutil.copytree(MINI_GEO, source)
    monkeypatch.setenv("K4GEO", str(source))
    output = source / "run"
    output.mkdir()  # as an interruption would have left it
    before = tree_digest(source)
    ran = again(opened(problem, sessions), {RADIUS: 450.0}, output)
    assert isinstance(ran, K4OptError) and "inside the source tree" in str(ran)
    assert tree_digest(source) == before
    assert list(output.iterdir()) == []


def test_a_run_directory_with_a_record_is_never_evaluated_again(
    tmp_path: Path,
    problem: Path,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stack.install(monkeypatch)
    session = opened(problem, sessions)
    output = tmp_path / "run"
    assert isinstance(evaluated(session, {RADIUS: 450.0}, output), RunOutcome)
    before = tree_digest(output)
    ran = again(session, {RADIUS: 450.0}, output)
    assert isinstance(ran, RunError) and "holds a record already" in str(ran)
    assert tree_digest(output) == before


def test_a_run_directory_below_a_symlinked_directory_is_evaluated(
    tmp_path: Path,
    problem: Path,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # /eos/user/... reached through a link in one's home, say
    stack.install(monkeypatch)
    (tmp_path / "real").mkdir()
    (tmp_path / "alias").symlink_to(tmp_path / "real")
    ran = evaluated(opened(problem, sessions), {RADIUS: 450.0}, tmp_path / "alias" / "run")
    assert isinstance(ran, RunOutcome) and ran.candidate.status == "valid", ran.candidate.message
    summary = verified(ran)
    assert acceptances(tmp_path / "real" / "run") == attempts_of(summary)


def test_an_error_an_inline_evaluation_raised_is_its_attempt_s_outcome(
    tmp_path: Path, problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stack.install(monkeypatch)
    probe(monkeypatch, p={"contract": "the probe breaks its contract"})
    session = EvaluationSession.open(
        problem, classes_of(problem), judgings=[GAMMA_CELLS], workers="inline", observe="none"
    )
    with session, pytest.raises(EvaluationContractError, match="breaks its contract"):
        evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    # on disk as a worker's would be: claimed, and the outcome holds the error
    attempts = tmp_path / "a" / "samples" / "gamma" / "evaluators" / "p" / "attempts"
    (claimed,) = attempts.glob("*.claim")
    held = json.loads(claimed.with_name(claimed.stem + ".outcome.json").read_text())
    assert held["error"]["type"] == "k4opt.evaluation.errors.EvaluationContractError"
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()


def test_a_record_whose_evaluation_log_is_another_attempt_s_is_refused(
    tmp_path: Path,
    problem: Path,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stack.install(monkeypatch)
    ran = evaluated(opened(problem, sessions), {RADIUS: 450.0}, tmp_path / "a")
    summary = verified(ran)
    entry = summary["samples"]["gamma"]["evaluations"]["p"]
    assert entry["log"].startswith(f"samples/gamma/evaluators/p/attempts/{entry['attempt']}/")
    entry["log"] = f"samples/gamma/evaluators/p/attempts/{'f' * 16}/evaluator.log"
    spec = load_problem(Path(summary["problem"]["path"]))
    with pytest.raises(RecordError, match=r"log: .* is not in the task's own directory"):
        CheckedRecord.from_summary(spec, summary)


def test_a_record_that_names_files_of_an_attempt_without_naming_it_is_refused(
    tmp_path: Path,
    problem: Path,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stack.install(monkeypatch)
    ran = evaluated(opened(problem, sessions), {RADIUS: 450.0}, tmp_path / "a")
    summary = verified(ran)
    spec = load_problem(Path(summary["problem"]["path"]))
    # its attempt left out, and its output an attempt nobody accepted: the check against the
    # attempt is not bypassed, since a task named without one has no file in any attempt
    simulated = summary["samples"]["gamma"]["stages"]["simulation"]
    del simulated["attempt"]
    events = simulated["outputs"]["events"]
    events["path"] = f"samples/gamma/simulation/attempts/{'f' * 16}/events.edm4hep.root"
    with pytest.raises(RecordError, match="is a file of an attempt, but the task names no attempt"):
        CheckedRecord.from_summary(spec, summary)


def test_an_attempt_of_a_task_without_a_directory_is_refused() -> None:
    from k4opt.record.read import _own

    assert _own("samples/gamma/simulation", None, "x") == "samples/gamma/simulation"  # legacy
    with pytest.raises(RecordError, match="has no directory to run in"):
        _own(None, "a" * 16, "x")
