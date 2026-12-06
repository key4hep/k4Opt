"""Where the machine or its filesystem fails a task's own work, inside the task: a program that
could not be started, a record of it that could not be written, an output that cannot be read, a
directory that cannot be made. None of it says anything about the candidate: the attempt is lost,
never recorded as failed. What the program or an evaluator did itself stays its own."""

from __future__ import annotations

import errno
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from k4opt import program
from k4opt.execution import EvaluationSession, RunOutcome, _work
from k4opt.execution.errors import InfrastructureLossError, LostError, UnfencedLossError
from k4opt.record import SUMMARY_NAME
from tests.support import stack
from tests.support.geometry import MINI_GEO
from tests.support.problems import evaluated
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
def session(
    tmp_path: Path, doc: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> Iterator[EvaluationSession]:
    """A session whose tasks run in this process, where a test can fail what they do."""
    stack.install(monkeypatch)
    probe(monkeypatch)
    problem = write_problem(tmp_path / "probe.yaml", doc, ("p",))
    with EvaluationSession.open(
        problem, classes_of(problem), judgings=[GAMMA_CELLS], observe="none"
    ) as opened:
        yield opened


def once(monkeypatch: pytest.MonkeyPatch, where: Any, name: str, error: OSError) -> list[int]:
    """Have ``where.name`` raise ``error`` the first time it is called; how often it did."""
    real, failed = getattr(where, name), []

    def failing(*args: Any, **more: Any) -> Any:
        if not failed:
            failed.append(1)
            raise error
        return real(*args, **more)

    monkeypatch.setattr(where, name, failing)
    return failed


def test_a_program_that_could_not_be_started_is_typed_apart_from_one_that_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    logs = {"stdout": "out", "stderr": "err", "command": "cmd"}

    def run(name: str, *arguments: str, **more: Any) -> program.ProgramRun:
        workdir = tmp_path / f"run-{len(list(tmp_path.iterdir()))}"  # each in its own
        workdir.mkdir()
        return program.run(name, list(arguments), workdir=workdir, logs=logs, **more)

    ran = run("false")
    assert ran.returncode == 1 and ran.error is not None and not ran.infrastructure
    missing = run("no-such-program-of-k4opt")
    assert missing.returncode is None and missing.infrastructure
    once(monkeypatch, program, "execute", BlockingIOError(errno.EAGAIN, "Resource unavailable"))
    unstarted = run("true")
    assert unstarted.returncode is None and unstarted.infrastructure
    assert "could not be started" in (unstarted.error or "")
    once(monkeypatch, program, "write_json", OSError(errno.EIO, "Input/output error"))
    unkept = run("true")
    assert unkept.returncode == 0 and unkept.infrastructure  # it ran: its record was not kept
    assert "cannot record" in (unkept.error or "")
    slow = run("sleep", "30", timeout=0.2)
    assert slow.returncode is None and not slow.infrastructure  # its time limit: its own
    assert "ran longer than" in (slow.error or "")


@pytest.mark.parametrize(
    ("where", "name", "error", "says"),
    [
        (program, "execute", BlockingIOError(errno.EAGAIN, "Resource unavailable"), "started"),
        (program, "write_json", OSError(errno.EIO, "Input/output error"), "cannot record"),
        (_work.Made, "file", OSError(errno.EIO, "Input/output error"), "cannot be read"),
    ],
)
def test_a_stage_the_machine_failed_is_lost_never_failed(
    tmp_path: Path,
    session: EvaluationSession,
    monkeypatch: pytest.MonkeyPatch,
    where: Any,
    name: str,
    error: OSError,
    says: str,
) -> None:
    failed = once(monkeypatch, where, name, error)
    with pytest.raises(InfrastructureLossError, match=says) as raised:
        evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    assert failed and isinstance(raised.value, LostError)
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()  # no record, no verdict
    again = evaluated(session, {RADIUS: 450.0}, tmp_path / "b")
    assert isinstance(again, RunOutcome) and again.candidate.status == "valid"


def test_an_output_a_stage_said_it_made_and_did_not_fails_the_stage(
    tmp_path: Path, session: EvaluationSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    # not there at all: the stage's own doing, recorded, unlike one that is there and unread
    once(monkeypatch, _work.Made, "file", FileNotFoundError(errno.ENOENT, "No such file"))
    outcome = evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    assert outcome.candidate.status == "failed"
    failed = [
        stage
        for sample in verified(outcome)["samples"].values()
        for stage in sample["stages"].values()
        if stage["status"] == "failed"
    ]
    assert failed and "cannot read its output" in failed[0]["message"]


def test_a_simulation_whose_directory_cannot_be_made_is_lost_never_failed(
    tmp_path: Path, session: EvaluationSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    real, failed = Path.mkdir, []

    def mkdir(self: Path, *args: Any, **more: Any) -> None:
        # the simulation's own directory: that of the attempt it runs as
        if self.parent.name == "attempts" and "simulation" in self.parts and not failed:
            failed.append(self)
            raise OSError(errno.EIO, "Input/output error")
        real(self, *args, **more)

    monkeypatch.setattr(Path, "mkdir", mkdir)
    with pytest.raises(InfrastructureLossError, match="cannot create simulation directory"):
        evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    assert failed and not (tmp_path / "a" / SUMMARY_NAME).exists()


def test_an_evaluator_whose_directory_cannot_be_made_is_never_called_and_fails_nothing(
    tmp_path: Path, session: EvaluationSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    real, failed = Path.mkdir, []

    def mkdir(self: Path, *args: Any, **more: Any) -> None:
        # the evaluator's own directory: that of the attempt it runs as
        if self.parent.name == "attempts" and "evaluators" in self.parts and not failed:
            failed.append(self)
            raise OSError(errno.EIO, "Input/output error")
        real(self, *args, **more)

    monkeypatch.setattr(Path, "mkdir", mkdir)
    with pytest.raises(UnfencedLossError, match="cannot create evaluator directory"):
        evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    assert failed and not (tmp_path / "a" / SUMMARY_NAME).exists()


def test_an_error_of_an_evaluators_own_stays_its_own(
    tmp_path: Path, doc: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    # an OSError an evaluator raises is the evaluator's: nothing of its code is taken for the
    # machine's failure
    stack.install(monkeypatch)
    probe(monkeypatch, p={"raise": "the evaluator read a file that is not there"})
    problem = write_problem(tmp_path / "probe.yaml", doc, ("p",))
    with (
        EvaluationSession.open(
            problem, classes_of(problem), judgings=[GAMMA_CELLS], observe="none"
        ) as opened,
        pytest.raises(Exception, match="a file that is not there") as raised,
    ):
        evaluated(opened, {RADIUS: 450.0}, tmp_path / "a")
    assert not isinstance(raised.value, LostError)
