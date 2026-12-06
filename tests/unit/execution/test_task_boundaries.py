"""Where the machine or its filesystem fails a task's own work, inside the task: a program that
could not be started, a record of it that could not be written, an output that cannot be read, a
directory that cannot be made. None of it says anything about the candidate: the attempt is lost,
never recorded as failed. What the program or an evaluator did itself stays its own."""

from __future__ import annotations

import errno
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from k4opt import program
from k4opt.evaluation import EvaluationFailed, ReaderUnavailable
from k4opt.execution import EvaluationSession, RunOutcome, _files, _stages, _work, _worker
from k4opt.execution.errors import (
    EnvironmentLossError,
    InfrastructureLossError,
    LostError,
    UnfencedLossError,
)
from k4opt.geometry import materialize
from k4opt.record import SUMMARY_NAME
from tests.support import stack
from tests.support.geometry import MINI_GEO
from tests.support.problems import evaluated
from tests.support.tracing import needs_tracing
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


def once(monkeypatch: pytest.MonkeyPatch, where: Any, name: str, error: Exception) -> list[int]:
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


# --- a program that never ran, behind something that ended in its place ---

LOGS = {"stdout": "out", "stderr": "err", "command": "cmd"}


def started(tmp_path: Path, executable: Path, **more: Any) -> program.ProgramRun:
    """Run ``executable`` as a stage would run its program, in a directory of its own."""
    workdir = tmp_path / f"run-{len(list(tmp_path.iterdir()))}"
    workdir.mkdir()
    return program.run("ddsim", [], workdir=workdir, logs=LOGS, executable=executable, **more)


def script(path: Path, text: str) -> Path:
    path.write_text(text)
    path.chmod(0o755)
    return path


@pytest.mark.parametrize("die_with_parent", [False, True])
def test_a_program_that_could_not_be_started_is_the_machine_s_however_it_is_started(
    tmp_path: Path, die_with_parent: bool
) -> None:
    # a worker starts its programs through a launcher that becomes them: a launcher that cannot
    # (the executable went since it was found, its interpreter is not there) used to end with
    # status 1, which read as the program's own failure, and so as its candidate's
    more = {"die_with_parent": die_with_parent}
    gone = started(tmp_path, tmp_path / "gone", **more)
    assert gone.returncode is None and gone.infrastructure
    assert "ddsim could not be started" in (gone.error or "") and "No such file" in gone.error
    headless = script(tmp_path / "headless", "#!/no/such/interpreter-of-k4opt\n")
    unrun = started(tmp_path, headless, **more)
    assert unrun.returncode is None and unrun.infrastructure
    assert "could not be started" in (unrun.error or "")
    # found by env, which finds no interpreter for it: env's status, not the program's
    lost = script(tmp_path / "lost", "#!/usr/bin/env no-such-interpreter-of-k4opt\n")
    unfound = started(tmp_path, lost, **more)
    assert unfound.returncode is None and unfound.infrastructure
    assert "PATH finds no no-such-interpreter-of-k4opt" in (unfound.error or "")
    # a program that ran and ended with a status of its own is the program's, whatever status
    for status in (1, 127):
        own = started(
            tmp_path, script(tmp_path / f"own{status}", f"#!/bin/sh\nexit {status}\n"), **more
        )
        assert own.returncode == status and not own.infrastructure
        assert f"exited with status {status}" in (own.error or "")
    fine = started(tmp_path, script(tmp_path / "fine", "#!/bin/sh\nexit 0\n"), **more)
    assert fine.returncode == 0 and fine.error is None and not fine.infrastructure


def test_a_launcher_that_never_got_to_the_program_is_no_exit_status_of_the_program(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the launcher itself fails before it reports anything (its Python cannot start): its exit
    # status 1 is nobody's verdict
    broken = script(tmp_path / "launcher.py", "raise SystemExit(1)\n")
    monkeypatch.setattr(program, "_LAUNCHER", broken)
    fine = script(tmp_path / "fine", "#!/bin/sh\nexit 0\n")
    unstarted = started(tmp_path, fine, die_with_parent=True)
    assert unstarted.returncode is None and unstarted.infrastructure
    assert "its launcher ended before it started it" in (unstarted.error or "")


@needs_tracing
@pytest.mark.parametrize("die_with_parent", [False, True])
def test_a_program_strace_could_not_start_is_the_machine_s(
    tmp_path: Path, die_with_parent: bool
) -> None:
    more: dict[str, Any] = {"die_with_parent": die_with_parent, "observe": "files"}
    gone = started(tmp_path, tmp_path / "gone", **more)
    assert gone.returncode is None and gone.infrastructure
    assert "not started under strace" in (gone.error or "")
    own = started(tmp_path, script(tmp_path / "own", "#!/bin/sh\nexit 1\n"), **more)
    assert own.returncode == 1 and not own.infrastructure and own.observed == "files"


@pytest.mark.parametrize("die_with_parent", [False, True])
def test_a_stage_whose_program_went_is_lost_never_failed(
    tmp_path: Path,
    session: EvaluationSession,
    monkeypatch: pytest.MonkeyPatch,
    die_with_parent: bool,
) -> None:
    # the session found ddsim when it opened; it is gone when the stage starts it (a node whose
    # software is not there for a moment). Through a worker's launcher too, the stage is lost
    real, failed = program.execute, []

    def gone(argv: list[str], **more: Any) -> int | None:
        if not failed:
            failed.append(1)
            argv = [str(tmp_path / "gone"), *argv[1:]]
        return real(argv, **{**more, "die_with_parent": die_with_parent})

    monkeypatch.setattr(program, "execute", gone)
    with pytest.raises(InfrastructureLossError, match="ddsim could not be started") as raised:
        evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    assert failed and isinstance(raised.value, LostError)
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()
    again = evaluated(session, {RADIUS: 450.0}, tmp_path / "b")
    assert isinstance(again, RunOutcome) and again.candidate.status == "valid"


# --- the geometry: a filesystem that fails is no geometry that is wrong ---


@pytest.mark.parametrize(
    ("where", "name", "error"),
    [
        (materialize.tempfile, "mkdtemp", OSError(errno.ENOSPC, "No space left on device")),
        (materialize.shutil, "copy2", OSError(errno.EIO, "Input/output error")),
        (materialize, "sha256_file", OSError(errno.ESTALE, "Stale file handle")),
        (materialize, "_publish", PermissionError(errno.EACCES, "Permission denied")),
    ],
)
def test_a_geometry_the_filesystem_failed_is_lost_never_an_error_of_the_candidate(
    tmp_path: Path,
    session: EvaluationSession,
    monkeypatch: pytest.MonkeyPatch,
    where: Any,
    name: str,
    error: OSError,
) -> None:
    # the geometry component wraps what stops it in its own errors: a full disk read as a
    # geometry that cannot be made, and ended its trial for good
    failed = once(monkeypatch, where, name, error)
    with pytest.raises(InfrastructureLossError, match=f"geometry: .*{error.strerror}") as raised:
        evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    assert failed and isinstance(raised.value, LostError)
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()
    again = evaluated(session, {RADIUS: 450.0}, tmp_path / "b")
    assert isinstance(again, RunOutcome) and again.candidate.status == "valid"


def test_a_geometry_that_is_wrong_is_still_the_geometry_s(
    tmp_path: Path, session: EvaluationSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    # what the geometry itself says (its files changed since they were discovered) is no loss
    from k4opt.geometry import MaterializationError

    once(monkeypatch, materialize, "_verify_copies", MaterializationError("x changed"))
    with pytest.raises(MaterializationError, match="x changed") as raised:
        evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    assert not isinstance(raised.value, LostError)


# --- k4opt's own look into an EDM4hep file, before any evaluator is called ---


def unread(error: BaseException | None = None) -> EvaluationFailed:
    """What the EDM4hep readers raise for a file the reader could not read (``error``: what it
    raised, a C++ exception that is no :class:`OSError` if ``None``)."""
    failed = EvaluationFailed("cannot read events.edm4hep.root: runtime_error: cannot open")
    failed.__cause__ = error
    return failed


@pytest.mark.parametrize(
    ("where", "name"),
    [
        (_stages, "count_events"),  # the simulation's own output, counted when it ended
        (_work, "available_collections"),  # the collections an evaluator declares, listed
        (_work, "collection_types"),
    ],
)
def test_an_edm4hep_file_the_filesystem_cannot_give_is_lost_never_failed(
    tmp_path: Path,
    session: EvaluationSession,
    monkeypatch: pytest.MonkeyPatch,
    where: Any,
    name: str,
) -> None:
    # the reader says only that it cannot read the file. Whether the file is unusable or the
    # filesystem failed is asked of the filesystem: where it cannot give the bytes, nothing
    # says anything about the candidate, and no evaluator was called
    eio = OSError(errno.EIO, "Input/output error")
    failed = once(monkeypatch, where, name, unread(eio))  # the reader was told so itself
    with pytest.raises(InfrastructureLossError, match="Input/output error") as raised:
        evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    assert failed and isinstance(raised.value, LostError)
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()
    monkeypatch.undo()
    stack.install(monkeypatch)
    probe(monkeypatch)
    monkeypatch.setenv("K4GEO", str(MINI_GEO))
    failed = once(monkeypatch, where, name, unread())  # a C++ exception: no more is known
    monkeypatch.setattr(_files, "read_sha256", lambda path: (_ for _ in ()).throw(eio))
    with pytest.raises(InfrastructureLossError, match="Input/output error"):
        evaluated(session, {RADIUS: 450.0}, tmp_path / "b")
    assert failed and not (tmp_path / "b" / SUMMARY_NAME).exists()


def test_an_edm4hep_file_read_at_the_second_look_is_no_failure(
    tmp_path: Path, session: EvaluationSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the reader failed once, and the filesystem gives the file's bytes: looked into again, it
    # reads, and the candidate is evaluated as if nothing had happened
    counted = once(monkeypatch, _stages, "count_events", unread())
    listed = once(monkeypatch, _work, "available_collections", unread())
    outcome = evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    assert counted and listed
    assert isinstance(outcome, RunOutcome) and outcome.candidate.status == "valid"


def test_an_edm4hep_file_no_reader_reads_though_its_bytes_are_there_fails_its_task(
    tmp_path: Path, session: EvaluationSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    # read whole, as bytes, and unread by the reader a second time: the file is unusable, which
    # is what its stage made, and recorded
    def never(path: Path) -> int:
        raise unread()

    monkeypatch.setattr(_stages, "count_events", never)
    outcome = evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    assert isinstance(outcome, RunOutcome) and outcome.candidate.status == "failed"
    failed = [
        stage
        for sample in verified(outcome)["samples"].values()
        for stage in sample["stages"].values()
        if stage["status"] == "failed"
    ]
    assert failed and all("cannot read events.edm4hep.root" in s["message"] for s in failed)


def test_a_file_whose_bytes_are_others_than_its_task_made_is_lost_never_failed(
    tmp_path: Path, session: EvaluationSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the stat still vouches for the file, and it reads as other bytes: the filesystem's doing
    once(monkeypatch, _work, "available_collections", unread())
    monkeypatch.setattr(_files, "read_sha256", lambda path: "0" * 64)
    with pytest.raises(InfrastructureLossError, match="reads as other bytes than its task made"):
        evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()


# --- around an evaluator's call: the files it reads, its log, what it returned ---


def test_files_an_evaluation_reads_that_cannot_be_checked_are_lost_never_changed(
    tmp_path: Path, session: EvaluationSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    # "changed after it was made" fails an evaluation that was never called: a filesystem that
    # cannot say whether a file changed says no such thing
    real, failed = _work.changed_reads, []

    def unsure(spec: Any, root: Any, seen: Any) -> list[str]:
        if spec.task.id.kind.value == "evaluator" and not failed:
            failed.append(1)
            raise OSError(errno.EIO, "Input/output error", "events.edm4hep.root")
        return real(spec, root, seen)

    monkeypatch.setattr(_work, "changed_reads", unsure)
    with pytest.raises(InfrastructureLossError, match=r"cannot be checked: Input/output error"):
        evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    assert failed and not (tmp_path / "a" / SUMMARY_NAME).exists()


def test_an_artifact_the_filesystem_cannot_read_is_lost_and_one_not_there_breaks_the_contract(
    tmp_path: Path,
) -> None:
    from k4opt.evaluation import EvaluationContractError, EvaluationResult
    from k4opt.problem.plan import evaluator_task

    task = evaluator_task("plot", "gamma")
    path = tmp_path / "histogram.json"
    path.write_text("{}")
    result = EvaluationResult.valid([], artifacts={"histogram": path})
    assert set(_files.artifacts(task, result, tmp_path)) == {"histogram"}
    with pytest.MonkeyPatch.context() as patched:
        once(patched, _files.Made, "file", OSError(errno.EIO, "Input/output error"))
        with pytest.raises(InfrastructureLossError, match="cannot be read: Input/output error"):
            _files.artifacts(task, result, tmp_path)
    path.unlink()  # the evaluator named a file it did not write: its own doing
    with pytest.raises(EvaluationContractError, match="is no file it can read"):
        _files.artifacts(task, result, tmp_path)
    with pytest.raises(EvaluationContractError, match="is no file it can read"):
        _files.artifacts(
            task, EvaluationResult.valid([], artifacts={"histogram": tmp_path / "sub"}), tmp_path
        )


def test_an_evaluator_log_that_cannot_be_opened_is_the_machine_s_and_an_error_inside_is_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = Path.open

    def unopened(self: Path, *args: Any, **more: Any) -> Any:
        if self.name == _worker.LOG_NAME:
            raise OSError(errno.EDQUOT, "Disk quota exceeded")
        return real(self, *args, **more)

    called = []
    refused = pytest.raises(InfrastructureLossError, match="cannot be opened: Disk quota")
    with monkeypatch.context() as patched:
        patched.setattr(Path, "open", unopened)
        with refused, _worker._logged(tmp_path):
            called.append(1)  # the evaluator's call: never reached
    assert not called
    own = pytest.raises(FileNotFoundError, match="the evaluator's own")  # passes through
    with own, _worker._logged(tmp_path):
        raise FileNotFoundError("the evaluator's own")
    with _worker._logged(tmp_path):
        os.write(1, b"printed\n")
    assert (tmp_path / _worker.LOG_NAME).read_text() == "printed\n"


def failing_twice(
    monkeypatch: pytest.MonkeyPatch, where: Any, name: str, *errors: Exception
) -> list[int]:
    """Have ``where.name`` raise each of ``errors`` in turn, then do what it does."""
    real, raised = getattr(where, name), []

    def failing(*args: Any, **more: Any) -> Any:
        if len(raised) < len(errors):
            raised.append(1)
            raise errors[len(raised) - 1]
        return real(*args, **more)

    monkeypatch.setattr(where, name, failing)
    return raised


@pytest.mark.parametrize(
    ("where", "name"),
    [(_stages, "count_events"), (_work, "available_collections"), (_work, "collection_types")],
)
def test_the_second_look_into_an_edm4hep_file_is_classified_as_the_first(
    tmp_path: Path,
    session: EvaluationSession,
    monkeypatch: pytest.MonkeyPatch,
    where: Any,
    name: str,
) -> None:
    # a C++ exception first, the bytes there, then the filesystem failing the second look: that
    # is the filesystem's, never a file found unusable (it used to escape as EvaluationFailed)
    eio = OSError(errno.EIO, "Input/output error")
    failed = failing_twice(monkeypatch, where, name, unread(), unread(eio))
    with pytest.raises(InfrastructureLossError, match="Input/output error") as raised:
        evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    assert len(failed) == 2 and isinstance(raised.value, LostError)
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()


@pytest.mark.parametrize(
    ("where", "name"),
    [(_stages, "count_events"), (_work, "available_collections"), (_work, "collection_types")],
)
@pytest.mark.parametrize("look", [1, 2])
def test_an_edm4hep_reader_that_cannot_be_loaded_is_the_environment_s_never_a_failure(
    tmp_path: Path,
    session: EvaluationSession,
    monkeypatch: pytest.MonkeyPatch,
    where: Any,
    name: str,
    look: int,
) -> None:
    # a worker without a working podio, at either look: the file says nothing, nor its candidate
    missing = ReaderUnavailable("podio is not available (is the Key4hep environment set up?)")
    failed = failing_twice(monkeypatch, where, name, *([unread()] * (look - 1)), missing)
    with pytest.raises(EnvironmentLossError, match="podio is not available") as raised:
        evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    assert len(failed) == look and raised.value.cause == "environment"
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()


def test_an_evaluator_whose_reader_cannot_be_loaded_is_lost_never_failed(
    tmp_path: Path, doc: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    # k4opt's reader, which the evaluator reads with, cannot be loaded where it runs: the
    # environment's failure, never the evaluator's verdict
    stack.install(monkeypatch)
    probe(monkeypatch)
    problem = write_problem(tmp_path / "probe.yaml", doc, ("p",))

    def unavailable(path: Path) -> Any:
        raise ReaderUnavailable("podio is not available (is the Key4hep environment set up?)")

    from k4opt.evaluation import edm4hep

    with EvaluationSession.open(
        problem, classes_of(problem), judgings=[GAMMA_CELLS], observe="none"
    ) as opened:
        # k4opt's own looks pass (the stage's count, the collections listed): only the
        # evaluator's read, inside its evaluate(), finds no reader
        monkeypatch.setattr(edm4hep, "_frames", unavailable)
        monkeypatch.setattr(_stages, "count_events", lambda path: 3)
        monkeypatch.setattr(_work, "available_collections", lambda path: ("ECalBarrelCollection",))
        monkeypatch.setattr(
            _work,
            "collection_types",
            lambda path, names: dict.fromkeys(names, "edm4hep::SimCalorimeterHit"),
        )
        with pytest.raises(EnvironmentLossError, match="podio is not available"):
            evaluated(opened, {RADIUS: 450.0}, tmp_path / "a")
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()


def test_a_launcher_that_stalls_before_the_program_runs_is_no_program_out_of_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the program would succeed at once; its launcher never gets to it within its limit: that
    # was a "ran longer than" its timeout, a verdict on what it was given
    stalled = script(tmp_path / "launcher.py", "import time\ntime.sleep(30)\n")
    monkeypatch.setattr(program, "_LAUNCHER", stalled)
    monkeypatch.setattr(program, "LAUNCH_LIMIT", 0.5)
    fine = script(tmp_path / "fine", "#!/bin/sh\nexit 0\n")
    unstarted = started(tmp_path, fine, die_with_parent=True, timeout=0.3)
    assert unstarted.returncode is None and unstarted.infrastructure
    assert "did not get to start it within 0.5 s" in (unstarted.error or "")
    assert "ran longer than" not in (unstarted.error or "")


def test_a_program_s_time_limit_counts_from_when_it_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # a slow launcher takes none of the program's time; a program that runs out of it is its own
    slow = script(
        tmp_path / "launcher.py",
        "import sys, time\ntime.sleep(0.6)\n"
        f"sys.path.insert(0, {str(Path(program.__file__).parent)!r})\n"
        "import _launch\nsys.exit(_launch.main(sys.argv[1:]))\n",
    )
    monkeypatch.setattr(program, "_LAUNCHER", slow)
    quick = script(tmp_path / "quick", "#!/bin/sh\nsleep 0.2\nexit 0\n")
    ran = started(tmp_path, quick, die_with_parent=True, timeout=0.5)
    assert ran.returncode == 0 and ran.error is None
    slept = script(tmp_path / "slept", "#!/bin/sh\nsleep 30\n")
    late = started(tmp_path, slept, die_with_parent=True, timeout=0.3)
    assert late.returncode is None and not late.infrastructure
    assert "ran longer than 0.3 s" in (late.error or "")


@pytest.mark.parametrize(
    ("where", "name", "error"),
    [
        ("_publish", "candidate_externals", "include"),
        ("_publish", "looked_for", "oserror"),
        ("_session", "publish", "materialization"),
    ],
)
def test_a_record_the_machine_failed_to_check_or_write_is_lost_never_an_error(
    tmp_path: Path,
    session: EvaluationSession,
    monkeypatch: pytest.MonkeyPatch,
    where: str,
    name: str,
    error: str,
) -> None:
    # every task ran; what the record is checked with (the geometry's references read again,
    # the files its stages looked for) fails for the filesystem's reasons: the candidate has no
    # record and no verdict, and is evaluated again
    from k4opt.execution import _publish, _session
    from k4opt.geometry import IncludeIOError, MaterializationIOError

    raised = {
        "include": IncludeIOError("compact/x.xml: cannot read file: Input/output error"),
        "materialization": MaterializationIOError("materialization failed: Input/output error"),
        "oserror": OSError(errno.EIO, "Input/output error"),
    }[error]
    once(monkeypatch, {"_publish": _publish, "_session": _session}[where], name, raised)
    with pytest.raises(InfrastructureLossError, match="Input/output error") as lost:
        evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    assert isinstance(lost.value, LostError)
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()
    again = evaluated(session, {RADIUS: 450.0}, tmp_path / "b")
    assert isinstance(again, RunOutcome) and again.candidate.status == "valid"


def test_an_input_the_filesystem_cannot_read_when_it_is_checked_is_no_change_of_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.execution._baseline import _identity_now

    path = tmp_path / "steering.py"
    path.write_text("x = 1\n")
    assert _identity_now(path, "steering") is not None
    stat = os.stat

    def failing(file: Any, *args: Any, **more: Any) -> Any:
        if str(file) == str(path):
            raise OSError(errno.ESTALE, "Stale file handle", str(file))
        return stat(file, *args, **more)

    with monkeypatch.context() as patched:
        patched.setattr(os, "stat", failing)
        with pytest.raises(InfrastructureLossError, match="Stale file handle"):
            _identity_now(path, "steering")
    path.unlink()
    assert _identity_now(path, "steering") is None  # gone: that is a change, the file's own
