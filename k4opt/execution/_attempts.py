"""Internal: the attempts of a task, each in a directory of its own, and what each one left.

Every time a task that writes files is handed out to run, it runs as a new *attempt*, named by an
id no other attempt of the task has (:func:`new_attempt`). In the task's directory (the plan's
``samples/gamma/simulation``) an attempt has three entries in ``attempts/``:

* ``<attempt>.claim``: created exclusively by whatever runs the attempt, before anything of it is
  written (:func:`claim`). A second execution of the same attempt (a batch system that starts an
  evicted job again under its id) finds it and writes nothing;
* ``<attempt>/``: the attempt's own directory, where the task makes its files, created by the
  task as it always created its directory
  (:func:`~k4opt.problem.plan.attempt_directory`);
* ``<attempt>.outcome.json``: what the attempt left (:func:`encode`), written last and never over
  another (:func:`publish_outcome`).

Only the coordinator decides which attempt is the task's: it writes ``accepted.json`` in the
task's directory (:func:`accept`), naming the attempt and the SHA-256 of its outcome. Records,
the tasks that read a task's files and the stages that reuse its output know of the accepted
attempt alone, and nothing is ever moved or renamed, so an attempt nobody accepted (an orphan,
an execution that went on after it was given up) can only fill a directory nobody reads.

An outcome is plain JSON, never a pickle: it may lie on storage others can write to, and reading
it executes nothing. It holds the :class:`~k4opt.execution._tasks.TaskOutcome`, its files named in
the candidate's workspace, and the :class:`~k4opt.execution._tasks.Observations` taken of what
it made; or, for a task whose work raised, the exception's type, message and traceback, which
the coordinator raises again as the k4opt error it was (:func:`decode`).
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import secrets
import socket
import time
import traceback
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from k4opt.errors import K4OptError
from k4opt.evaluation import Artifact, EvaluationResult, Measurement, Status
from k4opt.execution._tasks import Observations, TaskOutcome
from k4opt.execution._worker import RemoteTraceback, TaskError
from k4opt.execution.errors import RunError
from k4opt.frozen import FrozenMap, Json, thaw
from k4opt.jsonio import publish, replace
from k4opt.problem.plan import ATTEMPT_ID, ATTEMPTS, Kind, TaskId
from k4opt.record.results import PeakMemory

ACCEPTED = "accepted.json"
"""The file of a task's directory that names its accepted attempt; the coordinator's alone."""

OUTCOME_SCHEMA = "k4opt.outcome/1"
"""What an outcome file holds (:func:`encode`)."""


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
    ``root``, before anything of it is written: its claim is created exclusively, with who
    claimed it. Raises :class:`ClaimedError` if it exists: the attempt is another execution's, and
    this one must write nothing."""
    path = _entry(root, directory, attempt, ".claim")
    who = {"attempt": attempt, "host": socket.gethostname(), "pid": os.getpid(), "at": time.time()}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError:
        raise ClaimedError(
            f"attempt {attempt} of {directory} was claimed already ({path})"
        ) from None
    except OSError as exc:  # where the run directory cannot be: none of the attempt is made
        raise RunError(f"cannot make {path.parent}: {exc.strerror or exc}") from None
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(who, handle)
        handle.write("\n")


def publish_outcome(root: Path, directory: str, attempt: str, outcome: Mapping[str, Any]) -> str:
    """Write the outcome of ``attempt`` (:func:`encode`) beside its directory, never over
    another; its SHA-256. Raises :class:`FileExistsError` if the attempt has one already."""
    text = _text(outcome)
    path = _entry(root, directory, attempt, ".outcome.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    publish(path, text)
    return hashlib.sha256(text.encode()).hexdigest()


def read_outcome(root: Path, directory: str, attempt: str) -> tuple[dict[str, Any], str]:
    """The outcome of ``attempt`` as its file holds it, and the file's SHA-256."""
    data = _entry(root, directory, attempt, ".outcome.json").read_bytes()
    try:
        outcome = json.loads(data)
    except ValueError as exc:
        raise RunError(
            f"the outcome of attempt {attempt} of {directory} is no JSON: {exc}"
        ) from None
    if not isinstance(outcome, dict) or outcome.get("schema") != OUTCOME_SCHEMA:
        raise RunError(f"the outcome of attempt {attempt} of {directory} is no {OUTCOME_SCHEMA}")
    return outcome, hashlib.sha256(data).hexdigest()


def accept(root: Path, directory: str, task: TaskId, attempt: str, sha256: str) -> None:
    """Name ``attempt`` the accepted one of ``task``, whose directory is ``directory``, with the
    SHA-256 of its outcome. The coordinator alone writes it, and only one coordinator works on a
    run directory at a time: a later evaluation of the same candidate in the same directory (one
    an interruption left without a record) accepts its own attempts in its place."""
    accepted = {"task": task.label, "attempt": attempt, "outcome": sha256}
    (root / directory).mkdir(parents=True, exist_ok=True)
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


def _text(value: Mapping[str, Any]) -> str:
    return json.dumps(value, indent=1, sort_keys=True, allow_nan=False) + "\n"


# encoding


def encode(
    task: TaskId, ended: TaskOutcome | BaseException, observed: Observations
) -> dict[str, Any]:
    """What an attempt of ``task`` left, as plain JSON: its outcome and what was observed of the
    files it made, or the exception its work raised."""
    head: dict[str, Any] = {"schema": OUTCOME_SCHEMA, "task": _task(task)}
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


def decode(data: Mapping[str, Any]) -> tuple[TaskOutcome | Exception, Observations]:
    """What :func:`encode` wrote: the outcome and observations, or the exception the work raised,
    rebuilt as the k4opt error it was (any other as a
    :class:`~k4opt.execution._worker.TaskError`), with its traceback as its cause."""
    if "error" in data:
        error = data["error"]
        return _exception(str(error["type"]), str(error["message"]), str(error["traceback"])), (
            Observations()
        )
    return _from_outcome(data["outcome"]), _from_observed(data["observed"])


def _task(task: TaskId) -> dict[str, Any]:
    return {"kind": task.kind.value, "name": task.name, "sample": task.sample}


def _from_task(data: Mapping[str, Any]) -> TaskId:
    return TaskId(Kind(data["kind"]), data["name"], data["sample"])


def _path(path: Path | None) -> str | None:
    return None if path is None else path.as_posix()


def _from_path(text: str | None) -> Path | None:
    return None if text is None else Path(text)


def _artifact(artifact: Artifact) -> dict[str, Any]:
    return {
        "ref": artifact.ref,
        "path": artifact.path.as_posix(),
        "bytes": artifact.bytes,
        "sha256": artifact.sha256,
    }


def _from_artifact(data: Mapping[str, Any]) -> Artifact:
    return Artifact(data["ref"], Path(data["path"]), data["bytes"], data["sha256"])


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
        Status(data["status"]),
        tuple(
            Measurement(m["stage"], m["metric"], m["value"], m["unit"], m["uncertainty"])
            for m in data["measurements"]
        ),
        {name: Path(path) for name, path in data["artifacts"].items()},
        data["message"],
        data["provenance"],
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
    memory = data["memory"]
    return TaskOutcome(
        _from_task(data["task"]),
        data["status"],
        data["message"],
        _from_path(data["output"]),
        FrozenMap({role: Path(path) for role, path in data["artifacts"].items()}),
        _frozen(data["provenance"]),
        data["elapsed_seconds"],
        FrozenMap({name: _from_artifact(made) for name, made in data["made"].items()}),
        None if data["result"] is None else _from_result(data["result"]),
        _from_path(data["workdir"]),
        data["call_seconds"],
        data["own_refs"],
        None if memory is None else PeakMemory(memory["process"], memory["program"]),
    )


def _observed(observed: Observations) -> dict[str, Any]:
    return {
        "made": {ref: list(stat) for ref, stat in observed.made.items()},
        "tree": None
        if observed.tree is None
        else {name: list(stat) for name, stat in observed.tree.items()},
    }


def _from_observed(data: Mapping[str, Any]) -> Observations:
    tree = data["tree"]
    return Observations(
        FrozenMap({ref: _stat(stat) for ref, stat in data["made"].items()}),
        None if tree is None else FrozenMap({name: _stat(stat) for name, stat in tree.items()}),
    )


def _stat(value: list[int]) -> tuple[int, int, int, int]:
    size, mtime, ctime, inode = value
    return (size, mtime, ctime, inode)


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
    """The exception of type ``kind`` (``module.Name``) with ``message``, if it is a k4opt error
    that can be made from its message alone, else a :class:`TaskError`; its traceback as its
    cause. Only k4opt's own classes are imported: an outcome names a type, it does not choose
    code to run."""
    module, _, name = kind.rpartition(".")
    error: Exception | None = None
    if module == "k4opt" or module.startswith("k4opt."):
        try:
            cls = getattr(importlib.import_module(module), name)
            if isinstance(cls, type) and issubclass(cls, K4OptError):
                error = cls(message)
        except Exception:  # any class that cannot be made so is a TaskError
            error = None
    if error is None:
        error = TaskError(f"{kind}: {message}")
    error.__cause__ = RemoteTraceback(text)
    return error
