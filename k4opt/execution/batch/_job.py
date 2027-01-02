"""Internal: one attempt of a task, run from a file, independently of the coordinator.

A *job file* (:func:`write_job`) holds all an attempt needs: where what every task of the session
needs is (the :class:`~k4opt.execution._worker.SessionSpec` a worker process gets, written once
for every job by :func:`write_session`) with its SHA-256, the task's description with the attempt
it runs as, the directory of its candidate's workspace and the stats of the files its reads made.
:func:`run_job` runs it as the coordinator's own workers run a task, through a
:class:`~k4opt.execution._process.ProcessBackend` of one worker: the worker refuses to start
unless k4opt's code, the measurements and the software are the session's, the task's time limit
holds, the programs it starts die with it, and its peak memory is measured. The attempt is claimed
first, and its outcome is written beside its directory last
(:mod:`k4opt.execution._attempts`), where the coordinator, or any process that reads the
workspace, takes it.

An attempt claimed already is another execution's (a batch system that started the job again after
an eviction): the job then writes nothing and ends with :data:`CLAIMED`. An attempt the coordinator
gave up has an outcome already, which says so: a job that starts after that runs nothing, and one
that ends after it does not write its own; either ends with :data:`FENCED`. A worker that refuses
the session where the job runs (another software environment) is no error of the task: the outcome
says ``refused``, and the coordinator runs the task again elsewhere. A job sent SIGTERM (a batch
system that evicts, cancels or times it out) stops its worker and every process group its task
started, writes no outcome and ends with :data:`TERMINATED`: the attempt stays without an outcome,
which the coordinator takes for infrastructure. A process the task started in a session of its own
(``setsid``, ``start_new_session=True``) is in none of those groups and is not stopped: measurements
must not start one, and a batch backend contains a job's whole process tree itself.

Run it as ``python -P -c ...`` the way :func:`job_command` writes it, so that the k4opt that
runs it is the one the session runs, with the coordinator's Python, at its path: the session's
software, which the job's worker checks, so where a job runs it must be at that path too (a
shared filesystem, as the run directory is). The job sees the run directory where the
coordinator sees it, on the same filesystem: the stats it observes of the files it makes, and
those it checks of the files its reads made, hold only there
(:class:`~k4opt.execution._tasks.Observations`). The
job file and the session's are pickles the coordinator wrote, readable by its owner alone: they
are never read from where another could have written them, and the session's is taken only with
the SHA-256 the job file names.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import pickle
import secrets
import signal
import socket
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import k4opt
from k4opt.errors import K4OptError
from k4opt.execution._attempts import (
    ClaimedError,
    claim,
    encode,
    has_outcome,
    publish_outcome,
)
from k4opt.execution._backends import Left
from k4opt.execution._process import ProcessBackend
from k4opt.execution._tasks import Observations, TaskOutcome, TaskSpec, Workspace
from k4opt.execution._worker import Session, SessionSpec
from k4opt.execution.errors import RunError, UnfencedLossError
from k4opt.jsonio import publish, replace
from k4opt.program import unobservable

CLAIMED = 3
"""The exit status of a job whose attempt was claimed already: it wrote nothing."""

FENCED = 4
"""The exit status of a job whose attempt the coordinator gave up: before it started (nothing of
it ran), or before it ended (its outcome was not written)."""

TERMINATED = 128 + signal.SIGTERM
"""The exit status of a job sent SIGTERM: what its task started was stopped, and it wrote no
outcome."""

UNSEEN = 5
"""The exit status of a job that could not see whether the coordinator gave its attempt up (the
filesystem failed the look): nothing of it ran, and it wrote no outcome, so that the coordinator
gives the attempt up and runs the task again."""

SESSION_UNREAD = 7
"""The exit status of a job that could not read the session's file, or read another than its job
file names: nothing of it ran, and it wrote no outcome."""

UNCLAIMED = 8
"""The exit status of a job that could not claim its attempt (the filesystem failed it): whether
another execution holds the claim cannot be said, so nothing of it ran and it wrote no outcome,
which is the claim holder's alone to write."""

UNOBSERVABLE = 6
"""The exit status of :func:`probe` where the session's software is set up, but its stages
cannot be observed as the session observes them (no ``strace``, or tracing forbidden)."""


class _Terminated(BaseException):
    """SIGTERM reached the job: what runs is stopped as the backend stops it, never left behind."""


def _terminate(signum: int, frame: object) -> None:
    raise _Terminated


_HOME = Path(k4opt.__file__).resolve().parents[1]  # the directory this very k4opt comes from

_MAIN = (
    "import sys; sys.path.insert(0, sys.argv[1]); "
    "from k4opt.execution.batch._job import main; sys.exit(main(sys.argv[2:]))"
)

_POLL = 1.0  # seconds between looks at the worker while the task runs


@dataclass(frozen=True, slots=True)
class Job:
    """One attempt of a task: the file of the ``session`` every task of it needs
    (:func:`write_session`) and its ``sha256``, the task's ``spec`` (with its attempt), the
    ``root`` of its candidate's workspace where the job runs, and what was ``seen`` of the files
    its reads made."""

    session: Path
    sha256: str
    spec: TaskSpec
    root: Path
    seen: Observations


def write_session(directory: Path, session: SessionSpec) -> tuple[Path, str]:
    """The file of ``session`` in ``directory``, readable by its owner alone, and its SHA-256:
    written once (``session-<the first 16 digits of its sha256>.pickle``), one already there with
    that name being that session."""
    data = pickle.dumps(session)
    sha256 = hashlib.sha256(data).hexdigest()
    path = directory / f"session-{sha256[:16]}.pickle"
    try:
        publish(path, data, private=True)
    except FileExistsError:
        if path.read_bytes() != data:
            raise RunError(f"{path} is not the session it is named after") from None
    return path, sha256


def read_session(path: Path, sha256: str) -> SessionSpec:
    """The session in the file ``path`` (:func:`write_session`); :class:`OSError` if it cannot
    be read, :class:`ValueError` if it is not the one with ``sha256``."""
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError(f"{path} is not the session the job names")
    session = pickle.loads(data)
    assert isinstance(session, SessionSpec)
    return session


def write_job(path: Path, job: Job) -> None:
    """Write ``job`` to ``path``, readable by its owner alone, never over another file."""
    if job.spec.attempt is None or job.spec.task.directory is None:
        raise ValueError(f"{job.spec.task.id.label}: a job runs an attempt of a task that writes")
    publish(path, pickle.dumps(job), private=True)


def job_command(path: Path, python: str | None = None) -> list[str]:
    """The command that runs the job in ``path`` with this k4opt, first on the path of
    ``python`` (this interpreter if ``None``)."""
    return [python or sys.executable, "-P", "-c", _MAIN, str(_HOME), str(path)]


def run_job(path: Path) -> int:
    """Run the job in ``path``: claim its attempt, run its task in a worker process and write its
    outcome. Returns 0 once the outcome is written, :data:`CLAIMED` if the attempt was another
    execution's, which wrote nothing here, :data:`FENCED` if the coordinator gave the attempt up
    first, and :data:`TERMINATED` if SIGTERM stopped it."""
    job = pickle.loads(path.read_bytes())
    assert isinstance(job, Job)
    spec = job.spec
    directory, attempt = spec.task.directory, spec.attempt
    assert directory is not None
    assert attempt is not None
    try:
        fenced = has_outcome(job.root, directory, attempt)
    except OSError as exc:
        # whether it was given up cannot be seen: a job that ran its task now might be one that
        # starts late, after the coordinator abandoned its attempt, and would run it for nothing
        print(
            f"attempt {attempt} of {directory}: cannot look for its outcome: {exc}", file=sys.stderr
        )
        return UNSEEN
    if fenced:
        # given up (or ended) before this execution began: a job that starts late, after the
        # coordinator abandoned its attempt, claims nothing and runs nothing
        return FENCED
    try:
        session = read_session(job.session, job.sha256)
    except (OSError, ValueError) as exc:  # nothing ran: the coordinator runs it again
        print(f"attempt {attempt} of {directory}: {exc}", file=sys.stderr)
        return SESSION_UNREAD
    # SIGTERM unwinds into the backend's cleanup, which stops the worker and the process groups
    # its task started; without it, Python would end here and leave them running
    previous = signal.signal(signal.SIGTERM, _terminate)
    try:
        # the claim, then the look for its outcome again, then a worker: an attempt given up
        # while this execution read its session is seen given up before anything of it starts
        try:
            claim(job.root, directory, attempt)
        except ClaimedError:
            return CLAIMED
        except UnfencedLossError as exc:
            # not claimed, and not known to be another's: this execution holds nothing of the
            # attempt, so it writes nothing of it either
            print(f"attempt {attempt} of {directory}: {exc}", file=sys.stderr)
            return UNCLAIMED
        try:
            if has_outcome(job.root, directory, attempt):
                return FENCED
        except OSError as exc:
            print(
                f"attempt {attempt} of {directory}: cannot look for its outcome: {exc}",
                file=sys.stderr,
            )
            return UNSEEN
        backend = ProcessBackend(session, 1, claims=False)  # claimed above
        ended: TaskOutcome | BaseException
        observed = Observations()
        try:
            backend.open(Workspace(spec.workspace, job.root))
            backend.submit(spec, job.seen)
            while not (completions := backend.wait(_POLL)):
                pass
            ((_, left, observed),) = completions
            assert not isinstance(left, Left)  # a worker of this process sends what it left
            ended = left
        except _Terminated:
            return TERMINATED
        except Exception as exc:  # a worker that refused the session, one that could not be reached
            ended = exc
        finally:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)  # the cleanup itself runs to its end
            backend.close()
        try:
            publish_outcome(job.root, directory, attempt, encode(spec, ended, observed))
        except FileExistsError:  # given up by the coordinator, which wrote so first
            return FENCED
        return 0
    except _Terminated:  # before its worker was started
        return TERMINATED
    finally:
        signal.signal(signal.SIGTERM, previous)


_PROBE = (
    "import sys; sys.path.insert(0, sys.argv[1]); "
    "from k4opt.execution.batch._job import probe; sys.exit(probe(*sys.argv[2:4]))"
)


def probe_command(path: Path, sha256: str, python: str | None = None) -> list[str]:
    """The command that checks, with this k4opt, whether the session in ``path``
    (:func:`write_session`, with ``sha256``) could run where it runs: as :func:`job_command`
    would run a job there."""
    return [python or sys.executable, "-P", "-c", _PROBE, str(_HOME), str(path), sha256]


def probe(path: str, sha256: str) -> int:
    """Set up the session in the file ``path`` as a job's worker would, and say why it cannot run
    here, if it cannot: 0 if it can, 1 (and why, on standard error) if not, and
    :data:`UNOBSERVABLE` if its stages could not be observed as the session observes them."""
    code, why = _probed(path, sha256)
    if why is not None:
        print(why, file=sys.stderr)
    return code


def _probed(path: str, sha256: str) -> tuple[int, str | None]:
    """The status :func:`probe` ends with, and why it is not 0."""
    try:
        opened = Session.of(read_session(Path(path), sha256))
    except Exception as exc:
        return 1, str(exc) if isinstance(exc, K4OptError) else f"{type(exc).__name__}: {exc}"
    level = opened.context.observe
    why = unobservable(level)
    if why is not None:
        return UNOBSERVABLE, f"stages cannot be observed at the {level} level: {why}"
    return 0, None


_PREFLIGHT = (
    "import sys; sys.path.insert(0, sys.argv[1]); "
    "from k4opt.execution.batch._job import preflight; sys.exit(preflight(sys.argv[2]))"
)


def preflight_command(request: Path) -> list[str]:
    """The command that checks, where it runs, what the file ``request``
    (:func:`write_preflight`) asks: as :func:`job_command` would run a job there."""
    return [sys.executable, "-P", "-c", _PREFLIGHT, str(_HOME), str(request)]


def write_preflight(
    path: Path,
    session: Path,
    sha256: str,
    read: Sequence[Path],
    write: Path | None,
    report: Path,
) -> None:
    """Write what a preflight job checks into the new file ``path``: that the session in
    ``session`` (with ``sha256``) can run where the job does, that each of ``read`` is seen
    there, and that files can be made in ``write`` as k4opt makes them (``None``: nowhere to
    try); its answer goes to ``report``."""
    asked = {
        "session": str(session),
        "sha256": sha256,
        "read": [str(each) for each in read],
        "write": None if write is None else str(write),
        "report": str(report),
    }
    publish(path, json.dumps(asked) + "\n", private=True)


def preflight(request: str) -> int:
    """Check, where this runs, what the file ``request`` asks (:func:`write_preflight`), and
    publish the answer where it says: the machine's name and each check that failed, in words.
    0 if none did, 1 otherwise; an answer that cannot be written ends it with 1 too, said on
    standard error (the job's log)."""
    asked = json.loads(Path(request).read_text(encoding="utf-8"))
    failed: list[str] = []
    _, why = _probed(asked["session"], asked["sha256"])
    if why is not None:
        failed.append(why)
    for root in asked["read"]:
        try:
            os.stat(root)
            if os.path.isdir(root):
                os.listdir(root)
        except OSError as exc:
            failed.append(f"{root} cannot be read here: {exc.strerror or exc}")
    if asked["write"] is not None:
        why = _unwritable(Path(asked["write"]))
        if why is not None:
            failed.append(why)
    report = {"host": socket.gethostname(), "failed": failed}
    for line in failed:
        print(line, file=sys.stderr)
    try:
        publish(Path(asked["report"]), json.dumps(report) + "\n", private=True)
    except OSError as exc:
        print(f"the answer cannot be written to {asked['report']}: {exc}", file=sys.stderr)
        return 1
    return 1 if failed else 0


def _unwritable(directory: Path) -> str | None:
    """Why files cannot be made in ``directory`` as k4opt makes them, where this runs: created
    exclusively (a second one refused), replaced, read back and removed. ``None`` if they can."""
    scratch = directory / f".k4opt-preflight-{secrets.token_hex(8)}"
    try:
        publish(scratch, "first\n")
        try:
            publish(scratch, "second\n")
        except FileExistsError:
            pass
        else:
            return f"a file in {directory} was made twice here: it is not made exclusively"
        replace(scratch, "replaced\n")
        if scratch.read_text(encoding="utf-8") != "replaced\n":
            return f"a file replaced in {directory} reads as another here"
    except OSError as exc:
        return f"{directory} cannot be written here: {exc.strerror or exc}"
    finally:
        with contextlib.suppress(OSError):
            scratch.unlink()
    return None


def main(argv: Sequence[str]) -> int:
    """Run the job whose file ``argv[0]`` names."""
    if len(argv) != 1:
        print("usage: run a k4opt job file: JOB", file=sys.stderr)
        return 2
    return run_job(Path(argv[0]))
