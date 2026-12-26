"""Internal: the attempts of a task, each in a directory of its own, and what each one left.

Every time a task that writes files is handed out to run, it runs as a new *attempt*, named by an
id no other attempt of the task has (:func:`new_attempt`). In the task's directory (the plan's
``samples/gamma/simulation``) an attempt has three entries in ``attempts/``, and one more if it
made an accepted stage:

* ``<attempt>.claim``: created exclusively by whatever runs the attempt, before anything of it is
  written (:func:`claim`). A second execution of the same attempt (a batch system that starts an
  evicted job again under its id) finds it and writes nothing;
* ``<attempt>/``: the attempt's own directory, where the task makes its files, created by the
  task as it always created its directory
  (:func:`~k4opt.problem.plan.attempt_directory`);
* ``<attempt>.outcome.json``: what the attempt left (:func:`encode`), written last and never over
  another (:func:`publish_outcome`). The first one written is the attempt's, whoever writes it:
  what ran the attempt, once it ended, or the coordinator, which gives up an attempt that left
  none by writing that it was ``abandoned`` (:func:`abandon`). Exclusive creation decides which
  came first; an execution of the attempt that ends after it was given up can write nothing;
* ``<attempt>.stage.json``: what the stage it made was made from, written by the coordinator once
  it accepted the attempt and never changed or removed (:mod:`k4opt.execution._kept`).

Only the coordinator decides which attempt is the task's: it writes ``accepted.json`` in the
task's directory (:func:`accept`), naming the attempt and the SHA-256 of its outcome. Records,
the tasks that read a task's files and the stages that reuse its output know of the accepted
attempt alone, and nothing is ever moved or renamed, so an attempt nobody accepted (an orphan,
an execution that went on after it was given up) can only fill a directory nobody reads. One
coordinator at a time works on a run directory: it owns it (:class:`Owner`, ``owner.json``) from
before its first task is handed out until its candidate ended, and an evaluation of the candidate
again in the same directory removes the ``accepted.json`` an earlier one left
(:func:`forget_accepted`), so that each names an attempt of the evaluation under way.

An outcome is plain JSON, never a pickle: it may lie on storage others can write to, and reading
it executes nothing. It names the attempt it is of (its workspace, task and attempt id), which
:func:`decode` checks against the attempt's description before it reads anything else, and
``ran``, where it ran (its host), which no comparison of outcomes reads. It holds one of:

* the :class:`~k4opt.execution._tasks.TaskOutcome`, its files named in the candidate's
  workspace, each in the attempt's own directory, and the
  :class:`~k4opt.execution._tasks.Observations` taken of what it made;
* ``error``: for a task whose work raised, the exception's type, message and traceback, which the
  coordinator raises again as the k4opt error it was, if it is one of k4opt's errors already
  loaded (an outcome names a type, it never imports one);
* ``refused``: the worker that was to run it refused the session where it was to run (another
  software environment), read as an :class:`~k4opt.execution.errors.EnvironmentLossError`;
* ``abandoned``: the coordinator gave the attempt up, and why, read as the
  :class:`~k4opt.execution.errors.LostError` it was.

An outcome that cannot be read (the filesystem fails, no JSON, another schema, or not all an
outcome holds, each part of the kind it is: cut short, or never complete, or lacking what names
its attempt) is an :class:`~k4opt.execution.errors.InfrastructureLossError`: nothing of it is
taken, its file keeps any other outcome of the attempt from being written, and the task runs
again as a new attempt. One that is complete and names another attempt, or files outside its
attempt's directory, is a :class:`~k4opt.execution.RunError`: that is no loss, but something
that must never happen. Only a complete outcome of the attempt itself is taken.

The stats of :class:`~k4opt.execution._tasks.Observations` (size, times, inode) hold only on the
filesystem that took them: the coordinator and whatever runs an attempt must see the run
directory on the same filesystem (one machine, or a shared filesystem), as they do today. Two
machines may see it with other stats all the same, so the SHA-256 kept with each file decides
where they differ (:meth:`k4opt.execution._files.Made.changed`).
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import secrets
import socket
import time
import traceback
from collections.abc import Collection, Mapping
from pathlib import Path
from typing import Any, Protocol

from k4opt.errors import K4OptError, exists, make_dirs, realpath
from k4opt.evaluation import Artifact, EvaluationResult, Measurement, Status
from k4opt.execution._tasks import Observations, TaskOutcome, TaskSpec
from k4opt.execution._worker import RefusedError, RemoteTraceback, TaskError
from k4opt.execution.errors import (
    EnvironmentLossError,
    InfrastructureLossError,
    LostError,
    OwnedError,
    RefusedLossError,
    ResourceLossError,
    RunError,
    UnexplainedLossError,
    UnfencedLossError,
)
from k4opt.frozen import FrozenMap, Json, same_json, thaw
from k4opt.jsonio import publish, replace
from k4opt.problem.plan import ATTEMPT_ID, ATTEMPTS, Kind, Plan, TaskId, attempt_directory
from k4opt.record.results import DONE, PeakMemory

ACCEPTED = "accepted.json"
"""The file of a task's directory that names its accepted attempt; the coordinator's alone."""

OUTCOME_SCHEMA = "k4opt.outcome/4"
"""What an outcome file holds (:func:`encode`): one of an earlier schema is never taken."""

OWNER = "owner.json"
"""The file of a run directory that names the coordinator working on it (:class:`Owner`)."""


def new_attempt() -> str:
    """A new attempt id: random, so that two coordinators, two runs of a study and two tasks
    never make the same one by chance."""
    return secrets.token_hex(8)


def _entry(root: Path, directory: str, attempt: str, suffix: str) -> Path:
    if not ATTEMPT_ID.fullmatch(attempt):
        raise RunError(f"{attempt!r} is no attempt id")
    return root / directory / ATTEMPTS / f"{attempt}{suffix}"


class ClaimedError(RunError):
    """The attempt was claimed already: another execution of it runs, or ran."""


def claim(root: Path, directory: str, attempt: str) -> None:
    """Claim ``attempt`` of the task whose directory is ``directory`` in the run directory
    ``root``, before anything of it is written: its claim is published exclusively
    (:func:`k4opt.jsonio.publish`, exclusive across machines), with who claimed it. Raises
    :class:`ClaimedError` if it exists: the attempt is another execution's, and this one must
    write nothing."""
    path = _entry(root, directory, attempt, ".claim")
    who = {"attempt": attempt, "host": socket.gethostname(), "pid": os.getpid(), "at": time.time()}
    try:
        make_dirs(path.parent)
        publish(path, json.dumps(who) + "\n")
    except FileExistsError:
        raise ClaimedError(
            f"attempt {attempt} of {directory} was claimed already ({path})"
        ) from None
    except OSError as exc:  # where the run directory cannot be: none of the attempt is made
        raise UnfencedLossError(
            f"attempt {attempt} of {directory} cannot be claimed in {path.parent}: "
            f"{exc.strerror or exc}"
        ) from None


def publish_outcome(root: Path, directory: str, attempt: str, outcome: Mapping[str, Any]) -> str:
    """Write the outcome of ``attempt`` (:func:`encode`) beside its directory, never over
    another; its SHA-256. Raises :class:`FileExistsError` if the attempt has one already."""
    text = _text(outcome)
    path = _entry(root, directory, attempt, ".outcome.json")
    try:
        make_dirs(path.parent)
    except FileExistsError as exc:
        # something in the way of its directory, as far as can be seen: no outcome of the
        # attempt, which only the file itself says
        raise NotADirectoryError(errno.ENOTDIR, "is no directory", str(path.parent)) from exc
    publish(path, text)
    return hashlib.sha256(text.encode()).hexdigest()


def has_outcome(root: Path, directory: str, attempt: str) -> bool:
    """Whether ``attempt`` has an outcome already: it ended, or the coordinator gave it up.
    Raises the :class:`OSError` of a filesystem that cannot say (:func:`k4opt.errors.exists`),
    which :meth:`pathlib.Path.exists` would take for none."""
    return exists(_entry(root, directory, attempt, ".outcome.json"))


def read_outcome(root: Path, directory: str, attempt: str) -> tuple[dict[str, Any], str]:
    """The outcome of ``attempt`` as its file holds it, and the file's SHA-256. Raises
    :class:`FileNotFoundError` if it has none, and
    :class:`~k4opt.execution.errors.InfrastructureLossError` if it cannot be read: the filesystem
    fails, or it is cut short, or of another schema."""
    path = _entry(root, directory, attempt, ".outcome.json")
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        raise
    except OSError as exc:  # there, but not read: a filesystem's failure, not the candidate's
        raise InfrastructureLossError(
            f"the outcome of attempt {attempt} of {directory} cannot be read ({path}: "
            f"{exc.strerror or exc})"
        ) from None
    try:
        outcome = json.loads(data)
    except ValueError as exc:
        raise InfrastructureLossError(
            f"the outcome of attempt {attempt} of {directory} cannot be read ({path}: no JSON, "
            f"{exc})"
        ) from None
    if not isinstance(outcome, dict) or outcome.get("schema") != OUTCOME_SCHEMA:
        raise InfrastructureLossError(
            f"the outcome of attempt {attempt} of {directory} cannot be read ({path}: no "
            f"{OUTCOME_SCHEMA})"
        )
    return outcome, hashlib.sha256(data).hexdigest()


def outcome_kind(root: Path, directory: str, attempt: str) -> str:
    """What the outcome of ``attempt`` says, in a word, for a batch backend that must know
    whether its job's end is to be heard from its batch system first: ``success`` (a task that
    ended as it should, also an evaluation that found its candidate invalid), ``failed`` (a stage
    or an evaluation that failed, or the task's own work raised), ``unexplained`` (something
    from outside killed what it ran: :class:`~k4opt.execution.errors.UnexplainedLossError`), or
    ``other`` (a loss of another kind, a refused session, an attempt given up, an outcome that
    cannot be read: the coordinator says what it is). Raises :class:`FileNotFoundError` if it has
    none."""
    try:
        data, _ = read_outcome(root, directory, attempt)
    except InfrastructureLossError:
        return "other"
    error = data.get("error")
    if isinstance(error, dict):
        kind = error.get("type")
        if kind == f"{UnexplainedLossError.__module__}.{UnexplainedLossError.__qualname__}":
            return "unexplained"
        # one of k4opt's own (a loss, a provenance or configuration error): the coordinator's
        # to read; anything else the task's work raised: what it ended with
        return "other" if isinstance(kind, str) and kind in _errors() else "failed"
    outcome = data.get("outcome")
    if isinstance(outcome, dict):
        return "failed" if outcome.get("status") == Status.FAILED.value else "success"
    return "other"


def abandon(root: Path, spec: TaskSpec, lost: LostError) -> None:
    """Give up the attempt ``spec`` runs as, in the workspace ``root``, for ``lost``: its outcome
    says it was ``abandoned``, and why, so that no execution of it that ends later can write
    another. Raises :class:`FileExistsError` if it has an outcome already: it ended (or was given
    up) first, and that outcome is the attempt's."""
    directory, attempt = spec.task.directory, spec.attempt
    assert directory is not None
    assert attempt is not None
    publish_outcome(
        root,
        directory,
        attempt,
        {"schema": OUTCOME_SCHEMA}
        | _identity(spec)
        | {"ran": None, "abandoned": {"cause": lost.cause, "message": str(lost)}},
    )


def accept(
    root: Path, directory: str, task: TaskId, attempt: str, sha256: str, workspace: str
) -> None:
    """Name ``attempt`` the accepted one of ``task``, whose directory is ``directory``, with the
    SHA-256 of its outcome and the ``workspace`` (the evaluation) it ran for. The coordinator
    alone writes it, while it owns the run directory (:class:`Owner`)."""
    accepted = {"task": task.label, "attempt": attempt, "outcome": sha256, "workspace": workspace}
    make_dirs(root / directory)
    replace(root / directory / ACCEPTED, _text(accepted))


def accepted(root: Path, directory: str) -> str | None:
    """The attempt ``accepted.json`` of the task whose directory is ``directory`` names, ``None``
    if there is none."""
    try:
        data = json.loads((root / directory / ACCEPTED).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    attempt = data.get("attempt") if isinstance(data, dict) else None
    if not isinstance(attempt, str) or not ATTEMPT_ID.fullmatch(attempt):
        raise RunError(f"{root / directory / ACCEPTED} names no attempt")
    return attempt


def forget_accepted(root: Path, plan: Plan) -> None:
    """Remove the ``accepted.json`` of every task of ``plan`` in the run directory ``root``: what
    an earlier, interrupted evaluation of the candidate there accepted. The attempts stay; a
    task of the evaluation under way that ends names its own, and one that does not (blocked,
    reused) names none. Raises :class:`OSError` if one cannot be removed."""
    for task in plan.tasks:
        if task.directory is not None:
            (root / task.directory / ACCEPTED).unlink(missing_ok=True)


class Authority(Protocol):
    """What a coordinator holds that makes it the one coordinator of every run directory below
    ``directory``, while it is ``held``: a study's lock, over its trial directories. Under it, a
    coordinator may take over a run directory that a coordinator which no longer runs left owned
    (:meth:`Owner.acquire`): no other can be working there."""

    @property
    def directory(self) -> Path: ...

    @property
    def held(self) -> bool: ...


class Owner:
    """The coordinator of the run directory ``root`` for the evaluation ``workspace``, from before
    its first task is handed out until its candidate ended: ``owner.json`` there, created
    exclusively, with who owns it, and removed when it ends (:meth:`release`).

    A new run directory is created exclusively too, so that of two coordinators given the same
    new one, one alone evaluates. One that an interrupted evaluation left (``again``) is taken
    only if it holds no ``owner.json``, or, by a coordinator that holds an :class:`Authority`
    over it (``authority``: a study's lock, over its trials), unless it names a process of this
    host that still runs: no other coordinator can work there, the authority being this one's.
    Otherwise it is never taken over, as a study's lock is not: an ``owner.json`` a killed
    coordinator left stays until a person removes it, and the error says whose it is and which
    file to remove once nothing works on the directory."""

    def __init__(self, root: Path, workspace: str) -> None:
        self.root, self.workspace = root, workspace
        self._held: str | None = None  # the text of the owner.json this owner wrote
        self._created = False

    @property
    def path(self) -> Path:
        return self.root / OWNER

    def acquire(self, again: bool, authority: Authority | None = None) -> None:
        """Own the run directory, a new one unless ``again``; under ``authority``, also one whose
        ``owner.json`` a coordinator that no longer runs left. Raises :class:`OwnedError`."""
        if not again:
            try:
                self.root.mkdir(parents=True)
            except FileExistsError:
                raise OwnedError(
                    f"output {self.root} already exists; choose a new directory"
                ) from None
            except OSError as exc:  # the filesystem's failure: no verdict on the candidate
                raise UnfencedLossError(f"cannot make {self.root}: {exc.strerror or exc}") from None
            self._created = True
        who = _text(
            {
                "workspace": self.workspace,
                "host": socket.gethostname(),
                "pid": os.getpid(),
                "at": time.time(),
            }
        )
        try:
            if again and self._may_take_over(authority):
                self.path.unlink(missing_ok=True)
            # written whole before it appears: a coordinator killed while writing it leaves no
            # owner.json nobody can read, which no authority could take over
            publish(self.path, who)
        except FileExistsError:
            raise OwnedError(
                f"output {self.root} is in use: {self.path} names {_owner(self.path)}. Once "
                f"nothing works on it any more, remove {self.path} and evaluate again"
            ) from None
        except OSError as exc:
            raise UnfencedLossError(f"cannot create {self.path}: {exc.strerror or exc}") from None
        self._held = who

    def _may_take_over(self, authority: Authority | None) -> bool:
        """Whether the ``owner.json`` there, if any, may be removed: ``authority`` is held over
        the run directory, and the file names no process of this host that still runs. Of another
        host nobody can ask that: a killed coordinator there left the authority's own lock too,
        which a person removed for this one, saying that it is gone. A file that names this very
        process is a killed one's: in a container of its own process ids, a resumed study often
        gets the id that the one before it had."""
        if authority is None or not authority.held:
            return False
        inside = Path(os.path.realpath(authority.directory))
        if inside not in Path(os.path.realpath(self.root)).parents:
            return False
        try:
            held = json.loads(self.path.read_text(encoding="utf-8"))
            host, pid = held["host"], held["pid"]
        except (OSError, ValueError, KeyError, TypeError):
            return False  # none, or one nobody can say is gone
        if not isinstance(pid, int) or isinstance(pid, bool):
            return False
        if not isinstance(host, str) or not host:
            return False
        return host != socket.gethostname() or pid == os.getpid() or not _running(pid)

    def release(self) -> None:
        """Give the run directory up: remove ``owner.json`` if it is still the one this owner
        wrote (a person may have removed it, and another coordinator made its own since). One
        this owner created and nothing was written in is removed again. Where the filesystem
        fails, the file stays: nothing is raised for it, since what it would stop (a candidate
        that ended, or one that never began) is not the filesystem's to decide; whoever
        evaluates there next is told whose it is (:meth:`acquire`)."""
        held, self._held = self._held, None
        if held is None:
            return
        try:
            mine = self.path.read_text(encoding="utf-8") == held
        except OSError:
            mine = False
        if mine:
            with contextlib.suppress(OSError):
                self.path.unlink(missing_ok=True)
        if self._created:  # removed only if empty: nothing of the candidate was made
            with contextlib.suppress(OSError):
                self.root.rmdir()


def _owner(path: Path) -> str:
    """Who ``owner.json`` at ``path`` names, and, for a process of this host, whether it still
    runs."""
    try:
        held = json.loads(path.read_text(encoding="utf-8"))
        host, pid = held["host"], held["pid"]
    except (OSError, ValueError, KeyError, TypeError):
        return "an unknown coordinator (the file cannot be read)"
    who = f"process {pid} on {host}"
    if host != socket.gethostname() or not isinstance(pid, int) or isinstance(pid, bool):
        return who
    if pid == os.getpid():  # evaluated twice here, or by one that is gone (a container's ids)
        return f"{who}, which is also the id of this process"
    return f"{who}, which {'is still running' if _running(pid) else 'no longer runs'}"


def _running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # it runs, as another user
        return True
    return True


def _text(value: Mapping[str, Any]) -> str:
    return json.dumps(value, indent=1, sort_keys=True, allow_nan=False) + "\n"


# encoding


def here() -> dict[str, Any]:
    """Where an attempt that runs in this process ran: the ``ran`` of its outcome."""
    return {"host": socket.gethostname()}


def encode(
    spec: TaskSpec,
    ended: TaskOutcome | BaseException,
    observed: Observations,
    ran: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """What the attempt ``spec`` describes left, as plain JSON: the attempt it is of (its
    workspace, task and attempt id), where it ``ran`` (this host if ``None``), and its outcome and
    what was observed of the files it made, or the exception its work raised; ``refused`` for a
    worker that refused the session (:class:`~k4opt.execution._worker.RefusedError`)."""
    head: dict[str, Any] = (
        {"schema": OUTCOME_SCHEMA} | _identity(spec) | {"ran": dict(ran or here())}
    )
    if isinstance(ended, RefusedError):
        return head | {"refused": {"message": str(ended)}}
    if isinstance(ended, BaseException):
        kind = type(ended)
        return head | {
            "error": {
                "type": f"{kind.__module__}.{kind.__qualname__}",
                "message": str(ended),
                "traceback": "".join(traceback.format_exception(ended)),
            }
        }
    return head | {"outcome": _outcome(ended), "observed": _observed(observed)}


def decode(data: Mapping[str, Any], spec: TaskSpec) -> tuple[TaskOutcome | Exception, Observations]:
    """What :func:`encode` (or :func:`abandon`) wrote of the attempt ``spec`` describes: the
    outcome and observations, or the exception the work raised, rebuilt as the k4opt error it was
    (any other as a :class:`~k4opt.execution._worker.TaskError`), with its traceback as its cause;
    an :class:`~k4opt.execution.errors.EnvironmentLossError` for a worker that refused the
    session, and the :class:`~k4opt.execution.errors.LostError` it was for an abandoned
    attempt.

    An outcome that does not hold all an outcome holds, each part of the kind it is (cut short
    where it was written, though it reads as JSON; what names its attempt left out; a file it
    made without what was observed of it), is an
    :class:`~k4opt.execution.errors.InfrastructureLossError`: it says nothing of the candidate.
    Raises :class:`~k4opt.execution.RunError` for a complete one of another attempt (another
    task, attempt or workspace: another candidate's, an earlier evaluation's), before anything
    else of it is read, and for one whose files are not all in the attempt's own directory: what
    must never happen."""
    label = spec.task.id.label

    def incomplete(error: Exception) -> InfrastructureLossError:
        return InfrastructureLossError(
            f"{label}: the outcome of attempt {spec.attempt} is incomplete: {error!r}"
        )

    try:
        if data["schema"] != OUTCOME_SCHEMA:
            raise ValueError(f"no {OUTCOME_SCHEMA}")
        named = _named_attempt(data)
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise incomplete(exc) from None
    expected = _identity(spec)
    if named != expected:
        raise RunError(f"{label}: an outcome of another attempt ({named}), not of {expected}")
    try:
        if "abandoned" in data:
            given = data["abandoned"]
            return _lost(_str(given["cause"]), _str(given["message"])), Observations()
        if "refused" in data:
            return EnvironmentLossError(_str(data["refused"]["message"])), Observations()
        if "error" in data:
            error = data["error"]
            return _exception(
                _str(error["type"]), _str(error["message"]), _str(error["traceback"])
            ), Observations()
        outcome = _from_outcome(data["outcome"])
        observed = _from_observed(data["observed"])
        _consistent(outcome, spec)
        unobserved = sorted(
            made.ref for made in outcome.made.values() if made.ref not in observed.made
        )
        if unobserved:
            raise ValueError(f"nothing observed of {', '.join(unobserved)}, which it made")
        if observed.tree is not None and (
            observed.hashes is None or set(observed.hashes) != set(observed.tree)
        ):
            raise ValueError("the files of its geometry are not all hashed")
    except Exception as exc:
        # whatever keeps it from being rebuilt as an outcome (a part missing or of another kind,
        # a measurement the evaluation contract refuses, a result where none can be or none
        # where one must): what ran checked it before it wrote it, so the file is not what it
        # wrote, which says nothing of the candidate
        raise incomplete(exc) from None
    _check_own(outcome, spec)
    return outcome, observed


_ENDED = frozenset({DONE, Status.FAILED.value})
"""How a geometry or a stage ends: made, or failed."""

_EVALUATED = frozenset({Status.VALID.value, Status.INVALID.value, Status.FAILED.value})
"""How an evaluation that ran ends; ``blocked`` is the coordinator's, for one never run."""


def _consistent(outcome: TaskOutcome, spec: TaskSpec) -> None:
    """Raise :class:`ValueError` unless ``outcome`` holds what an outcome of the task ``spec``
    describes holds, as its kind of task makes them: an evaluation its result, with the status of
    that result, and a geometry or a stage none, made or failed; a failure with a message, a
    success without an error's."""
    kind = spec.task.id.kind
    result = outcome.result
    if kind is Kind.EVALUATOR:
        if result is None:
            raise ValueError("an evaluation's outcome without its result")
        if outcome.status not in _EVALUATED or outcome.status != result.status.value:
            raise ValueError(
                f"an evaluation that ended {outcome.status!r} with a {result.status.value!r} result"
            )
    else:
        if result is not None:
            raise ValueError(f"a result in the outcome of a {kind.value}")
        if outcome.status not in _ENDED:
            raise ValueError(f"a {kind.value} that ended {outcome.status!r}")
    if outcome.status == Status.FAILED.value and not outcome.message:
        raise ValueError("a failure without its message")


def _named_attempt(data: Mapping[str, Any]) -> dict[str, Any]:
    """The attempt the outcome ``data`` names, as :func:`_identity` writes it; raises
    :class:`KeyError` or :class:`TypeError` for one that does not name one whole."""
    task = data["task"]
    sample = task["sample"]
    return {
        "workspace": _str(data["workspace"]),
        "task": {
            "kind": _str(task["kind"]),
            "name": _str(task["name"]),
            "sample": None if sample is None else _str(sample),
        },
        "attempt": _str(data["attempt"]),
    }


def _str(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{value!r} is no text")
    return value


def _opt_str(value: object) -> str | None:
    return None if value is None else _str(value)


def _num(value: object) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{value!r} is no number")
    return value


def _opt_num(value: object) -> int | float | None:
    return None if value is None else _num(value)


def _int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{value!r} is no whole number")
    return value


def _opt_int(value: object) -> int | None:
    return None if value is None else _int(value)


def _dict(value: object) -> dict[str, Any]:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise TypeError(f"{value!r} is no mapping by name")
    return value


def same_outcome(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    """Whether two outcomes of an attempt say the same, wherever each was written (``ran``)."""
    return same_json(
        {key: value for key, value in a.items() if key != "ran"},
        {key: value for key, value in b.items() if key != "ran"},
    )


def _lost(cause: str, message: str) -> LostError:
    """The :class:`~k4opt.execution.errors.LostError` of ``cause`` with ``message``."""
    for kind in (
        RefusedLossError,
        ResourceLossError,
        InfrastructureLossError,
        UnexplainedLossError,
        EnvironmentLossError,
    ):
        if kind.cause == cause:
            return kind(message)
    return LostError(message)


def _identity(spec: TaskSpec) -> dict[str, Any]:
    """What names the attempt ``spec`` describes: its workspace, task and attempt id."""
    return {"workspace": spec.workspace, "task": _task(spec.task.id), "attempt": spec.attempt}


def _given(spec: TaskSpec) -> set[Path | None]:
    """The input the caller gave the task ``spec`` describes: a file supplied for a stage, a
    geometry given ready."""
    return {spec.supplied, None if spec.geometry is None else spec.geometry.given}


def _named(outcome: TaskOutcome, given: Collection[Path | None]) -> list[tuple[str, Path]]:
    """Every file the framework names of ``outcome``, by where it names it: its output, logs,
    what it made, what an evaluation returned, and the compact file and manifest of a geometry it
    made; never the input the caller gave the task (``given``, :func:`_given`), which is outside
    the workspace by its absolute path."""
    named: list[tuple[str, Path | None]] = []
    output = outcome.output
    if not (output is not None and output.is_absolute() and output in given):
        named.append(("output", output))
    named += [(f"artifacts.{role}", path) for role, path in outcome.artifacts.items()]
    named += [(f"made.{name}", made.path) for name, made in outcome.made.items()]
    if outcome.result is not None:
        named += [(f"result.{name}", path) for name, path in outcome.result.artifacts.items()]
    if outcome.task.kind is Kind.GEOMETRY:
        for key in ("compact", "manifest"):
            value = outcome.provenance.get(key)
            if value is not None:
                named.append((f"provenance.{key}", Path(str(value))))
    return [(what, path) for what, path in named if path is not None]


def _check_own(outcome: TaskOutcome, spec: TaskSpec) -> None:
    """Raise :class:`~k4opt.execution.RunError` unless ``outcome`` is of the task ``spec``
    describes and every file it names (:func:`_named`) lies in the attempt's own directory, as
    written: none is another attempt's, nor outside the workspace. Where their links lead is
    checked against the workspace itself (:func:`check_resolved`)."""
    own = spec.own
    assert own is not None  # an attempt is of a task that writes
    _check_files(outcome, spec.task.id, own, _given(spec))


def _check_files(
    outcome: TaskOutcome, task: TaskId, own: str, given: Collection[Path | None] = ()
) -> None:
    """:func:`_check_own`, of an attempt of ``task`` whose own directory is ``own``."""
    label = task.label
    if outcome.task != task:
        raise RunError(f"{label}: an outcome of {outcome.task.label}")
    for what, path in _named(outcome, given):
        if not _inside(path, own):
            raise RunError(f"{label}: its {what} {path} is not in its attempt's directory {own}")
    if outcome.workdir is not None and outcome.workdir.as_posix() != own:
        raise RunError(f"{label}: its directory {outcome.workdir} is not its attempt's, {own}")


def check_resolved(outcome: TaskOutcome, spec: TaskSpec, root: Path) -> None:
    """Raise :class:`~k4opt.execution.RunError` unless the attempt's own directory in the
    workspace ``root`` is the attempt's, not a link to another, and every file ``outcome`` names
    lies in it where its links lead: a link in the attempt's directory to a file of another
    attempt is refused as a file named there would be. A workspace below a symlinked directory
    is followed alike on both sides. A link the filesystem cannot read now says nothing of where
    it leads: :class:`~k4opt.execution.errors.InfrastructureLossError`."""
    directory, attempt = spec.task.directory, spec.attempt
    assert directory is not None
    assert attempt is not None
    _check_links(outcome, root, directory, attempt, _given(spec))


def _check_links(
    outcome: TaskOutcome,
    root: Path,
    directory: str,
    attempt: str,
    given: Collection[Path | None] = (),
) -> None:
    """:func:`check_resolved`, of the ``attempt`` of the task whose directory is
    ``directory``."""
    label = outcome.task.label
    own = attempt_directory(directory, attempt)

    def leads(path: Path) -> Path:
        try:
            return Path(realpath(path))
        except OSError as exc:
            raise InfrastructureLossError(
                f"{label}: where {path} leads cannot be said now ({exc.strerror or exc})"
            ) from None

    real = leads(root / own)
    if real != leads(root / directory / ATTEMPTS) / attempt:
        raise RunError(f"{label}: its attempt's directory {root / own} leads to {real}")
    for what, path in _named(outcome, given):
        resolved = leads(root / path)
        if resolved == real or not resolved.is_relative_to(real):
            raise RunError(
                f"{label}: its {what} {path} leads to {resolved}, outside its attempt's "
                f"directory {real}"
            )


def _inside(path: Path, own: str) -> bool:
    """Whether ``path``, relative to the workspace, names a file below ``own``."""
    parts = path.parts
    return not path.is_absolute() and ".." not in parts and Path(own) in path.parents


def _task(task: TaskId) -> dict[str, Any]:
    return {"kind": task.kind.value, "name": task.name, "sample": task.sample}


def _from_task(data: Mapping[str, Any]) -> TaskId:
    return TaskId(Kind(_str(data["kind"])), _str(data["name"]), _opt_str(data["sample"]))


def _path(path: Path | None) -> str | None:
    return None if path is None else path.as_posix()


def _from_path(text: object) -> Path | None:
    return None if text is None else Path(_str(text))


def _from_paths(data: object) -> dict[str, Path]:
    return {name: Path(_str(path)) for name, path in _dict(data).items()}


def _artifact(artifact: Artifact) -> dict[str, Any]:
    return {
        "ref": artifact.ref,
        "path": artifact.path.as_posix(),
        "bytes": artifact.bytes,
        "sha256": artifact.sha256,
    }


def _from_artifact(data: Mapping[str, Any]) -> Artifact:
    return Artifact(
        _str(data["ref"]), Path(_str(data["path"])), _int(data["bytes"]), _opt_str(data["sha256"])
    )


def _result(result: EvaluationResult) -> dict[str, Any]:
    return {
        "status": result.status.value,
        "message": result.message,
        "measurements": [
            {
                "stage": m.stage,
                "metric": m.metric,
                "value": m.value,
                "unit": m.unit,
                "uncertainty": m.uncertainty,
            }
            for m in result.measurements
        ],
        "artifacts": {name: path.as_posix() for name, path in result.artifacts.items()},
        "provenance": thaw(FrozenMap(result.provenance)),
    }


def _from_result(data: Mapping[str, Any]) -> EvaluationResult:
    return EvaluationResult(
        Status(_str(data["status"])),
        tuple(
            Measurement(
                _str(m["stage"]),
                _str(m["metric"]),
                _num(m["value"]),
                _opt_str(m["unit"]),
                _opt_num(m["uncertainty"]),
            )
            for m in data["measurements"]
        ),
        _from_paths(data["artifacts"]),
        _opt_str(data["message"]),
        _dict(data["provenance"]),
    )


def _outcome(outcome: TaskOutcome) -> dict[str, Any]:
    memory = outcome.memory
    return {
        "task": _task(outcome.task),
        "status": str(outcome.status),
        "message": outcome.message,
        "output": _path(outcome.output),
        "artifacts": {role: path.as_posix() for role, path in outcome.artifacts.items()},
        "provenance": thaw(FrozenMap(outcome.provenance)),
        "elapsed_seconds": outcome.elapsed_seconds,
        "made": {name: _artifact(made) for name, made in outcome.made.items()},
        "result": None if outcome.result is None else _result(outcome.result),
        "workdir": _path(outcome.workdir),
        "call_seconds": outcome.call_seconds,
        "own_refs": outcome.own_refs,
        "memory": None if memory is None else memory.to_dict(),
    }


def _from_outcome(data: Mapping[str, Any]) -> TaskOutcome:
    memory, own_refs = data["memory"], data["own_refs"]
    if not isinstance(own_refs, bool):
        raise TypeError(f"{own_refs!r} is neither true nor false")
    return TaskOutcome(
        _from_task(data["task"]),
        _str(data["status"]),
        _opt_str(data["message"]),
        _from_path(data["output"]),
        FrozenMap(_from_paths(data["artifacts"])),
        _frozen(_dict(data["provenance"])),
        _opt_num(data["elapsed_seconds"]),
        FrozenMap({name: _from_artifact(made) for name, made in _dict(data["made"]).items()}),
        None if data["result"] is None else _from_result(data["result"]),
        _from_path(data["workdir"]),
        _opt_num(data["call_seconds"]),
        own_refs,
        None
        if memory is None
        else PeakMemory(_opt_int(memory["process"]), _opt_int(memory["program"])),
    )


def _observed(observed: Observations) -> dict[str, Any]:
    return {
        "made": {ref: list(stat) for ref, stat in observed.made.items()},
        "tree": None
        if observed.tree is None
        else {name: list(stat) for name, stat in observed.tree.items()},
        "hashes": None if observed.hashes is None else dict(observed.hashes),
    }


def _from_observed(data: Mapping[str, Any]) -> Observations:
    tree, hashes = data["tree"], data["hashes"]
    return Observations(
        FrozenMap({ref: _stat(stat) for ref, stat in _dict(data["made"]).items()}),
        None if tree is None else FrozenMap({n: _stat(stat) for n, stat in _dict(tree).items()}),
        None if hashes is None else FrozenMap({n: _str(sha) for n, sha in _dict(hashes).items()}),
    )


def _stat(value: list[int]) -> tuple[int, int, int, int]:
    size, mtime, ctime, inode = value
    return (_int(size), _int(mtime), _int(ctime), _int(inode))


def _frozen(value: Mapping[str, Json]) -> FrozenMap[str, Json]:
    """Provenance as JSON gives it back, its lists as the tuples :func:`thaw` made of them."""

    def tuples(item: object) -> Json:
        if isinstance(item, list):
            return tuple(tuples(each) for each in item)
        if isinstance(item, dict):
            return FrozenMap({key: tuples(each) for key, each in item.items()})
        return item  # type: ignore[return-value]

    return FrozenMap({key: tuples(item) for key, item in value.items()})


def _exception(kind: str, message: str, text: str) -> Exception:
    """The exception of type ``kind`` (``module.Name``) with ``message``, if it is one of k4opt's
    errors (:func:`_errors`) that can be made from its message alone, else a :class:`TaskError`;
    its traceback as its cause. Nothing is imported: an outcome names a type, it does not choose
    code to run."""
    error: Exception | None = None
    cls = _errors().get(kind)
    if cls is not None:
        try:
            error = cls(message)
        except Exception:  # one that cannot be made so is a TaskError
            error = None
    if error is None:
        error = TaskError(f"{kind}: {message}")
    error.__cause__ = RemoteTraceback(text)
    return error


def _errors() -> dict[str, type[K4OptError]]:
    """k4opt's own errors, by ``module.Name``: every subclass of
    :class:`~k4opt.errors.K4OptError` that a module of k4opt defines and that is loaded already.
    The coordinator loads every component a task runs, so the errors a task raises are here; any
    other is a :class:`TaskError`."""
    found: dict[str, type[K4OptError]] = {}
    pending: list[type[K4OptError]] = [K4OptError]
    while pending:
        cls = pending.pop()
        module = cls.__module__
        if module == "k4opt" or module.startswith("k4opt."):
            found[f"{module}.{cls.__qualname__}"] = cls
        pending.extend(cls.__subclasses__())
    return found
