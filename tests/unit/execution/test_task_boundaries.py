"""Where the machine or its filesystem fails a task's own work, inside the task: a program that
could not be started, a record of it that could not be written, an output that cannot be read, a
directory that cannot be made. None of it says anything about the candidate: the attempt is lost,
never recorded as failed. What the program or an evaluator did itself stays its own."""

from __future__ import annotations

import errno
import json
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


@pytest.mark.parametrize("status", [1, 0])
def test_a_simulation_that_met_a_full_disk_is_lost_never_failed(
    tmp_path: Path, session: EvaluationSession, monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    said = {"say": "SysError in <TFile::WriteBuffer>: No space left on device", "exit": status}
    monkeypatch.setenv("PYTEST_FAKE_DDSIM", json.dumps({"gamma": said}))
    with pytest.raises(InfrastructureLossError, match=r"gamma/simulation: .*No space left"):
        evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()
    monkeypatch.setenv("PYTEST_FAKE_DDSIM", "{}")  # there is room again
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


@pytest.mark.parametrize(
    ("told", "says", "lost"),
    [
        ({"raise": "no hits in the barrel"}, "no hits", False),
        ({"errno": errno.ENOENT}, "No such file", False),
        ({"errno": errno.EACCES}, "Permission denied", False),
        ({"errno": errno.ESTALE}, r"the machine failed its evaluator: Stale .*cells\.csv", True),
        ({"errno": errno.ENOSPC}, "No space left", True),
    ],
)
def test_an_error_of_an_evaluators_own_stays_its_own_and_one_of_the_machine_is_lost(
    tmp_path: Path,
    doc: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    told: dict[str, Any],
    says: str,
    lost: bool,
) -> None:
    # what an evaluator raises is the evaluator's, a file it reads that is not there too
    stack.install(monkeypatch)
    probe(monkeypatch, p=told)
    problem = write_problem(tmp_path / "probe.yaml", doc, ("p",))
    with (
        EvaluationSession.open(
            problem, classes_of(problem), judgings=[GAMMA_CELLS], observe="none"
        ) as opened,
        pytest.raises(Exception, match=says) as raised,
    ):
        evaluated(opened, {RADIUS: 450.0}, tmp_path / "a")
    assert isinstance(raised.value, LostError) is lost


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
    real, failed = _work.reads, []

    def unsure(spec: Any, root: Any, seen: Any) -> tuple[list[str], list[str]]:
        if spec.task.id.kind.value == "evaluator" and not failed:
            failed.append(1)
            raise OSError(errno.EIO, "Input/output error", "events.edm4hep.root")
        return real(spec, root, seen)

    monkeypatch.setattr(_work, "reads", unsure)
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


def test_what_an_evaluator_printed_that_cannot_be_kept_in_its_log_is_the_machine_s(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the disk fills as what Python still buffers is written out: the log is not all there
    class Full:
        def flush(self) -> None:
            raise OSError(errno.ENOSPC, "No space left on device")

    with monkeypatch.context() as patched:
        patched.setattr(_worker.sys, "stdout", Full())
        with (
            pytest.raises(InfrastructureLossError, match="could not be written: No space left"),
            _worker._logged(tmp_path),
        ):
            pass
        own = pytest.raises(FileNotFoundError, match="the evaluator's own")  # passes through
        with own, _worker._logged(tmp_path):
            raise FileNotFoundError("the evaluator's own")


def test_a_file_of_a_workspace_reached_through_a_link_is_never_named_absolute_for_a_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # /eos/user/... through a link in one's home: a link the filesystem cannot read now made the
    # artifact's path absolute, which its attempt then refused as another's, for good
    real = tmp_path / "real"
    real.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(real)
    assert _files.portable(real / "made.root", alias) == Path("made.root")
    lstat = os.lstat

    def failing(path: Any, *args: Any, **more: Any) -> Any:
        if os.fspath(path) == str(alias):
            raise OSError(errno.EIO, "Input/output error", os.fspath(path))
        return lstat(path, *args, **more)

    monkeypatch.setattr(os, "lstat", failing)
    with pytest.raises(OSError, match="Input/output error"):
        _files.portable(real / "made.root", alias)


def test_an_evaluator_s_data_directory_the_filesystem_cannot_look_at_is_no_file_in_its_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # it was named as a file, so the files the stages read "changed": the candidate's trial
    # ended for good, where nothing is known to have changed
    from types import SimpleNamespace

    from k4opt.execution import _session

    data = tmp_path / "data"
    data.mkdir()
    (data / "table.txt").write_text("1\n")
    binding: Any = SimpleNamespace(contexts={}, targets={}, data={"cells": {"table": data}})
    assert set(_session._named(binding, {})) == {"evaluators.cells.settings.table/table.txt"}
    stat = os.stat

    def failing(path: Any, *args: Any, **more: Any) -> Any:
        if os.fspath(path) == str(data):
            raise OSError(errno.ESTALE, "Stale file handle", os.fspath(path))
        return stat(path, *args, **more)

    monkeypatch.setattr(os, "stat", failing)
    with pytest.raises(OSError, match="Stale file handle"):
        _session._named(binding, {})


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


class _Unreadable:
    """The events of an EDM4hep file whose reader raises ``error`` as soon as one is read: the
    file counts its events, as the stage's own look found them."""

    def __init__(self, error: BaseException) -> None:
        self.error = error

    def __len__(self) -> int:
        return 3

    def __iter__(self) -> Iterator[Any]:
        raise self.error


class _CppException(Exception):  # noqa: N818 - stands for cppyy's std::runtime_error
    """Like a C++ exception seen from Python: an Exception, but no OSError."""


@pytest.fixture
def reading(
    tmp_path: Path, doc: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[EvaluationSession, Any]]:
    """A session whose stages and k4opt's own looks into their files pass, and a function that
    has the EDM4hep reader fail the evaluator's own read, inside its ``evaluate()``, with what
    it is given."""
    stack.install(monkeypatch)
    probe(monkeypatch)
    problem = write_problem(tmp_path / "probe.yaml", doc, ("p",))
    from k4opt.evaluation import edm4hep

    with EvaluationSession.open(
        problem, classes_of(problem), judgings=[GAMMA_CELLS], observe="none"
    ) as opened:
        monkeypatch.setattr(_stages, "count_events", lambda path: 3)
        monkeypatch.setattr(_work, "available_collections", lambda path: ("ECalBarrelCollection",))
        monkeypatch.setattr(
            _work,
            "collection_types",
            lambda path, names: dict.fromkeys(names, "edm4hep::SimCalorimeterHit"),
        )

        def failing(error: BaseException) -> None:
            monkeypatch.setattr(edm4hep, "_frames", lambda path: _Unreadable(error))

        yield opened, failing


def test_an_evaluator_whose_read_the_filesystem_failed_is_lost_never_failed(
    tmp_path: Path, reading: tuple[EvaluationSession, Any]
) -> None:
    # the stage made its file, k4opt looked into it, and the evaluator's own read of its events
    # meets an I/O error: the filesystem's failure, never a verdict on the candidate
    opened, failing = reading
    failing(OSError(errno.EIO, "Input/output error"))
    with pytest.raises(InfrastructureLossError, match="Input/output error") as raised:
        evaluated(opened, {RADIUS: 450.0}, tmp_path / "a")
    assert isinstance(raised.value, LostError)
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()


def test_an_evaluator_whose_reader_failed_on_bytes_the_filesystem_cannot_give_is_lost(
    tmp_path: Path, reading: tuple[EvaluationSession, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    # a C++ exception says no more: the file is read whole, as bytes, and the filesystem cannot
    # give them, or gives others than its task made: the filesystem failed the reader
    opened, failing = reading
    failing(_CppException("cannot read basket"))
    with monkeypatch.context() as patched:
        patched.setattr(
            _files,
            "read_sha256",
            lambda path: (_ for _ in ()).throw(OSError(errno.ESTALE, "Stale file handle")),
        )
        with pytest.raises(InfrastructureLossError, match="Stale file handle"):
            evaluated(opened, {RADIUS: 450.0}, tmp_path / "a")
    with monkeypatch.context() as patched:
        patched.setattr(_files, "read_sha256", lambda path: "0" * 64)
        with pytest.raises(InfrastructureLossError, match="other bytes than its task made"):
            evaluated(opened, {RADIUS: 450.0}, tmp_path / "b")
    assert not any((tmp_path / run / SUMMARY_NAME).exists() for run in "ab")


def test_an_evaluator_whose_reader_failed_on_the_bytes_its_task_made_fails(
    tmp_path: Path, reading: tuple[EvaluationSession, Any]
) -> None:
    # the filesystem gives the file as its task made it, and the reader cannot read it: the
    # file is unusable, which its stage made, and the evaluation is recorded as failed
    opened, failing = reading
    failing(_CppException("cannot read basket"))
    outcome = evaluated(opened, {RADIUS: 450.0}, tmp_path / "a")
    assert isinstance(outcome, RunOutcome) and outcome.candidate.status == "failed"
    assert "cannot read basket" in json.dumps(verified(outcome))


def test_an_evaluator_that_made_its_own_verdict_of_a_reader_the_filesystem_failed_is_lost(
    tmp_path: Path,
) -> None:
    # caught and raised again as the evaluator's own failure (or invalid result), from or while
    # handling the reader's: the filesystem failed it all the same. Without the reader in its
    # chain, a verdict is the evaluator's own
    from k4opt.evaluation import EvaluationInvalid, FileUnread

    path = tmp_path / "events.edm4hep.root"
    path.write_bytes(b"made")
    made_as = {path: _files.read_sha256(path)}

    def reader(error: BaseException) -> FileUnread:
        unread = FileUnread(f"cannot read {path.name}: {error}", path)
        unread.__cause__ = error
        return unread

    eio = OSError(errno.EIO, "Input/output error")
    for verdict in (EvaluationFailed, EvaluationInvalid):
        own = verdict("no usable events")
        own.__cause__ = reader(eio)  # raise ... from exc
        with pytest.raises(InfrastructureLossError, match="Input/output error"):
            _files.unless_read_lost(own, "p", made_as)
        own = verdict("no usable events")
        own.__context__ = reader(eio)  # raised in its except clause
        with pytest.raises(InfrastructureLossError, match="Input/output error"):
            _files.unless_read_lost(own, "p", made_as)
    _files.unless_read_lost(EvaluationFailed("resolution out of range"), "p", made_as)
    _files.unless_read_lost(reader(_CppException("bad basket")), "p", made_as)  # the file's
    own = EvaluationFailed("no usable events")
    own.__context__ = ReaderUnavailable("podio is not available")
    with pytest.raises(EnvironmentLossError, match="podio is not available"):
        _files.unless_read_lost(own, "p", made_as)
    # the reader itself found none of a file it was given, which is there again now: gone
    # where it was read, never the file's (it used to stand as the evaluator's verdict)
    with pytest.raises(InfrastructureLossError, match="not there where it was read"):
        _files.unless_read_lost(reader(FileNotFoundError(errno.ENOENT, "none")), "p", made_as)
    with pytest.raises(InfrastructureLossError, match="not there where it was read"):
        _files.unless_read_lost(
            reader(FileNotFoundError(errno.ENOENT, "none")), "p", {path.parent: None}
        )
    _files.unless_read_lost(reader(FileNotFoundError(errno.ENOENT, "none")), "p", {})  # its own

    # k4opt's own look alike: a reader that finds none of a file that is there to be hashed
    def none_there(file: Path) -> int:
        raise reader(FileNotFoundError(errno.ENOENT, "none"))

    with pytest.raises(InfrastructureLossError, match="not there where it is read"):
        _files.inspected(path, none_there, given=True)
    with pytest.raises(InfrastructureLossError, match="not there where it is read"):
        _files.inspected(path, none_there, made_as[path])
    with pytest.raises(EvaluationFailed):  # its stage's own output, made here: the stage's
        _files.inspected(path, none_there)
    path.unlink()  # went while it was read: the filesystem's, where it ran, never a verdict
    with pytest.raises(InfrastructureLossError, match="not there where it was read"):
        _files.unless_read_lost(reader(_CppException("bad basket")), "p", made_as)


def test_a_file_unread_keeps_its_path_where_it_is_sent() -> None:
    import pickle

    from k4opt.evaluation import FileUnread

    sent = pickle.loads(pickle.dumps(FileUnread("cannot read x", Path("/data/x.root"))))
    assert isinstance(sent, EvaluationFailed) and sent.path == Path("/data/x.root")
    assert str(sent) == "cannot read x"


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
        ("_publish", "check_candidate_refs", "include"),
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


@pytest.mark.parametrize(
    "raised",
    [OSError(errno.ESTALE, "Stale file handle"), OSError(errno.EIO, "Input/output error")],
)
def test_inputs_that_cannot_be_listed_before_a_candidate_are_lost_never_changed(
    tmp_path: Path, session: EvaluationSession, raised: OSError
) -> None:
    from k4opt.errors import ConfigError
    from k4opt.execution.errors import ProvenanceError

    baseline = session._baseline

    def unlisted() -> dict[str, Any]:
        raise raised

    baseline._listed = unlisted
    with pytest.raises(InfrastructureLossError, match=str(raised.strerror)):
        evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    for gone in (FileNotFoundError(errno.ENOENT, "No such file"), ConfigError("no directory")):

        def went(error: Exception = gone) -> dict[str, Any]:
            raise error

        baseline._listed = went
        with pytest.raises(ProvenanceError, match="cannot be listed"):
            evaluated(session, {RADIUS: 450.0}, tmp_path / "b")


def test_a_footprint_the_filesystem_cannot_give_is_no_footprint_that_is_wrong(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.execution import _baseline
    from k4opt.execution.errors import ProvenanceError

    path = tmp_path / "footprint.json.gz"
    path.write_bytes(b"not gzip")
    sha256 = _files.read_sha256(path)
    with monkeypatch.context() as patched:
        patched.setattr(
            _baseline,
            "sha256_of",
            lambda path: (_ for _ in ()).throw(OSError(errno.ESTALE, "Stale file handle")),
        )
        with pytest.raises(OSError, match="Stale file handle"):
            _baseline.recorded_footprint(path, sha256, "s/simulation", "resume")
    with pytest.raises(ProvenanceError, match="no footprint"):  # there, and none
        _baseline.recorded_footprint(path, sha256, "s/simulation", "resume")
    with pytest.raises(ProvenanceError, match="not the file its record names"):
        _baseline.recorded_footprint(path, "0" * 64, "s/simulation", "resume")
    path.unlink()
    with pytest.raises(ProvenanceError, match="cannot be read"):  # gone
        _baseline.recorded_footprint(path, sha256, "s/simulation", "resume")


def test_a_footprint_read_through_a_failing_filesystem_raises_its_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.software import SoftwareError
    from k4opt.software.observe import load

    path = tmp_path / "footprint.json.gz"
    path.write_bytes(b"not gzip")
    with pytest.raises(SoftwareError, match="no footprint"):
        load(path)
    read_bytes = Path.read_bytes

    def failing(self: Path) -> bytes:
        if self == path:
            raise OSError(errno.EIO, "Input/output error")
        return read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", failing)
    with pytest.raises(OSError, match="Input/output error"):
        load(path)


def _failing_at(monkeypatch: Any, path: Path, error: OSError, *names: str) -> None:
    """Have the ``os`` functions ``names`` raise ``error`` for ``path``, alone."""
    for name in names:
        real = getattr(os, name)

        def failing(file: Any, *args: Any, real: Any = real, **more: Any) -> Any:
            if os.fspath(file) == os.fspath(path):
                raise error
            return real(file, *args, **more)

        monkeypatch.setattr(os, name, failing)


@pytest.mark.parametrize("errno_", [errno.EIO, errno.ESTALE, errno.EACCES])
def test_an_input_identified_through_a_failing_filesystem_is_no_input_that_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, errno_: int
) -> None:
    # an observed input k4opt cannot identify now is neither one that changed nor one that went:
    # what identifies it raises, and the task's boundary takes it for the machine's failure
    from k4opt.hashing import readable_identity
    from k4opt.software.observe import changed_inputs, identity

    path = tmp_path / "calibration.root"
    path.write_bytes(b"constants")
    then = identity(str(path))
    assert then is not None and changed_inputs({str(path): then}) == []
    assert readable_identity(path) is not None
    error = OSError(errno_, os.strerror(errno_), str(path))
    with monkeypatch.context() as patched:
        _failing_at(patched, path, error, "stat")
        with pytest.raises(OSError, match=os.strerror(errno_)):
            identity(str(path))
        with pytest.raises(OSError, match=os.strerror(errno_)):
            changed_inputs({str(path): then})
        with pytest.raises(OSError, match=os.strerror(errno_)):
            readable_identity(path)
    since = os.stat(path).st_mtime_ns  # changed as a run that began then ran: not known
    assert identity(str(path), since) is None
    path.unlink()  # gone: what the file did, which is a change
    assert identity(str(path)) is None and changed_inputs({str(path): then}) == [str(path)]
    assert readable_identity(path) is None
    assert readable_identity(tmp_path) is None  # a directory: no file to read


def test_where_a_stage_looked_is_checked_again_with_a_refusal_an_answer_and_an_error_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # a footprint records a refusal as the answer a call got (the directories of others that a
    # loader looks through); an I/O error or a stale handle answers nothing
    from k4opt.software.observe import ABSENT, MISSING, NAMED, THERE, differing

    there, absent = tmp_path / "found.so", tmp_path / "absent.so"
    there.write_bytes(b"")
    looked = [
        (str(there), THERE),
        (str(there), NAMED),
        (str(absent), MISSING),
        (str(absent), ABSENT),
    ]
    assert differing(looked) == []
    for path, how in looked:
        with monkeypatch.context() as patched:
            _failing_at(
                patched, Path(path), OSError(errno.ESTALE, "Stale file handle"), "stat", "lstat"
            )
            with pytest.raises(OSError, match="Stale file handle"):
                differing([(path, how)])
    with monkeypatch.context() as patched:
        _failing_at(patched, there, OSError(errno.EACCES, "Permission denied"), "stat", "lstat")
        assert differing([(str(there), THERE)]) == [str(there)]  # refused now: found otherwise
        assert differing([(str(absent), MISSING)]) == []


def test_external_references_read_through_a_failing_filesystem_are_not_known_never_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.geometry import IncludeIOError, includes
    from k4opt.geometry.includes import ExternalInclude, external_files

    root, outside = tmp_path / "compact", tmp_path / "shared"
    root.mkdir()
    outside.mkdir()
    data = outside / "fieldmap.dat"
    data.write_bytes(b"1 2 3")
    (root / "main.xml").write_text("<lccdd/>")
    external = ExternalInclude(file="main.xml", line=1, ref=str(data), reason="absolute")
    assert external_files(root, [external])[external.ref]["sha256"] is not None
    eio = OSError(errno.EIO, "Input/output error")
    with monkeypatch.context() as patched:  # whether it is there cannot be said
        _failing_at(patched, data, eio, "stat")
        with pytest.raises(IncludeIOError, match="Input/output error"):
            external_files(root, [external])
    with monkeypatch.context() as patched:  # there, and its bytes cannot be read
        patched.setattr(includes, "sha256_file", lambda path: (_ for _ in ()).throw(eio))
        with pytest.raises(IncludeIOError, match="Input/output error"):
            external_files(root, [external])
    data.unlink()  # gone: what the reference reads changed
    assert external_files(root, [external])[external.ref] == {"path": None, "sha256": None}


def test_whether_a_prepared_file_was_opened_unknown_where_it_ran_is_lost_never_failed(
    tmp_path: Path,
) -> None:
    # the session observes files: a worker without strace, or a trace that is incomplete, cannot
    # say whether the program read the values k4opt set. That is the machine's, never a verdict:
    # only a complete trace in which the program never opened the file fails the stage
    from k4opt.execution._conditions import StageOutcome

    prepared = tmp_path / "job" / "settings.py"
    edited = {"settings.py": {"source": "x"}}
    outcome = StageOutcome(
        provenance={"edited": edited, "observed": {"problem": "traces unreadable"}},
        prepared={"settings.py": prepared},
        observed="none",
    )
    with pytest.raises(EnvironmentLossError, match="could not be traced"):
        _work._opened(outcome, None, True, "gamma/reconstruction")
    traced = StageOutcome(
        provenance=outcome.provenance, prepared=outcome.prepared, observed="files"
    )
    with pytest.raises(InfrastructureLossError, match="trace is incomplete"):
        _work._opened(traced, None, True, "gamma/reconstruction")
    never = _work._opened(traced, frozenset({"/elsewhere"}), True, "gamma/reconstruction")
    assert never.error is not None and "never opened" in never.error  # the job's own doing
    read = _work._opened(traced, frozenset({str(prepared)}), True, "gamma/reconstruction")
    assert read.error is None
    unasked = _work._opened(outcome, None, False, "gamma/reconstruction")  # observing less
    assert unasked.error is None


def test_an_artifact_whose_path_the_filesystem_cannot_resolve_is_lost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the evaluator returned an artifact, a link that leads out of its directory; where it
    # leads cannot be looked at now. Resolved leniently, the failure said nothing: the link was
    # taken for the file, hashed and accepted. Resolved strictly, it is the filesystem's failure
    from k4opt.evaluation import EvaluationContractError, EvaluationResult
    from k4opt.problem.plan import evaluator_task

    task = evaluator_task("plot", "gamma")
    workdir, outside = tmp_path / "work", tmp_path / "outside.json"
    workdir.mkdir()
    outside.write_text("{}")
    link = workdir / "histogram.json"
    link.symlink_to(outside)
    result = EvaluationResult.valid([], artifacts={"histogram": link})
    with pytest.raises(EvaluationContractError, match="is not in its own directory"):
        _files.artifacts(task, result, workdir)  # where it leads is said: not its own
    with monkeypatch.context() as patched:
        _failing_at(patched, link, OSError(errno.EIO, "Input/output error"), "lstat")
        with pytest.raises(InfrastructureLossError, match="Input/output error"):
            _files.artifacts(task, result, workdir)
    link.unlink()
    link.symlink_to(tmp_path / "nothing")  # a link to nothing is no file it made
    with pytest.raises(EvaluationContractError, match="is no file it can read"):
        _files.artifacts(task, result, workdir)


@pytest.mark.parametrize("errno_", [errno.EIO, errno.ESTALE])
def test_a_run_directory_the_filesystem_cannot_look_at_is_lost_never_an_error(
    tmp_path: Path, errno_: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.execution import _session
    from k4opt.execution.errors import RunError

    run_dir = tmp_path / "trial-000000"
    _session._check_output(run_dir, [])  # nothing there: it may be made
    with monkeypatch.context() as patched:
        _failing_at(patched, run_dir, OSError(errno_, os.strerror(errno_)), "lstat")
        with pytest.raises(InfrastructureLossError, match=os.strerror(errno_)):
            _session._check_output(run_dir, [])
    run_dir.mkdir()
    with pytest.raises(RunError, match="already exists") as exists:  # there: the caller's
        _session._check_output(run_dir, [])
    assert not isinstance(exists.value, LostError)
    _session._check_output(run_dir, [], again=True)  # left by an interrupted evaluation
    (run_dir / SUMMARY_NAME).write_text("{}")
    with pytest.raises(RunError, match="holds a record"):
        _session._check_output(run_dir, [], again=True)
    inside = tmp_path / "other" / "trial-000000"
    with monkeypatch.context() as patched:  # a parent of someone else's refuses a look: none
        _failing_at(
            patched, tmp_path / "other" / SUMMARY_NAME, OSError(errno.EACCES, "denied"), "stat"
        )
        _session._check_output(inside, [])
