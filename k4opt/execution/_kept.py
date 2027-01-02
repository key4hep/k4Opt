"""Internal: the stages a coordinator accepted, each kept in a file of its own, so that it can be
found again whatever becomes of its candidate.

What an attempt left is on disk once it ended (:mod:`k4opt.execution._attempts`), but not what its
stage was made from: that is the coordinator's to say (its signature,
:mod:`k4opt.record.signature`), and the candidate's record says it only once every task ended. So
the coordinator writes it beside the attempt as soon as it accepted it (:func:`keep_stage`):
``<attempt>.stage.json``, never changed or removed. An evaluation interrupted later, or lost, then
costs none of the stages it finished: :mod:`k4opt.execution._reuse` finds them
(:func:`stage_files`, :func:`read_stage`) and checks them as it checks a recorded stage.
"""

from __future__ import annotations

import contextlib
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from k4opt.errors import K4OptError, realpath
from k4opt.execution._attempts import (
    _check_files,
    _check_links,
    _dict,
    _entry,
    _from_outcome,
    _named_attempt,
    _str,
    _task,
    _text,
    read_outcome,
)
from k4opt.execution._tasks import TaskOutcome
from k4opt.execution.tasks import ATTEMPTS, Kind, TaskId, attempt_directory
from k4opt.frozen import Json, thaw
from k4opt.jsonio import publish
from k4opt.record.results import DONE
from k4opt.record.signature import digest

STAGE_SCHEMA = "k4opt.stage/1"
"""What the file of an accepted stage holds (:func:`keep_stage`)."""

KEPT = ".stage.json"
"""How the name of the file of an accepted stage ends, after its attempt's id."""


@dataclass(frozen=True, slots=True)
class KeptStage:
    """A stage a coordinator accepted, as its file says (:func:`read_stage`): the run directory
    ``root`` and the evaluation (``workspace``) it ran for, what that evaluation was made for
    (``run``, as a record's), its ``attempt`` and what that left (``outcome``, its files relative
    to ``root``), the ``signature`` of what it was made from and where it ``ran``."""

    root: Path
    workspace: str
    run: Any
    attempt: str
    outcome: TaskOutcome
    signature: Mapping[str, Any]
    ran: Any


def keep_stage(
    root: Path,
    directory: str,
    task: TaskId,
    attempt: str,
    outcome: str,
    workspace: str,
    run: object,
    signature: Mapping[str, Json],
    ran: object,
) -> None:
    """Keep the accepted ``attempt`` of the stage ``task`` for later evaluations: beside its
    outcome (whose SHA-256 is ``outcome``), what the stage was made from (``signature``), as
    :class:`KeptStage` says. From when the file is there the stage can be found again, whatever
    becomes of its candidate. Never over another, and never removed. The coordinator alone writes
    it, once it accepted the attempt; ``sha256`` is the digest of all the rest, so that no part of
    it can be taken for another stage's."""
    held = {
        "schema": STAGE_SCHEMA,
        "workspace": workspace,
        "run": run,
        "task": task.label,
        "directory": directory,
        "attempt": attempt,
        "outcome": outcome,
        "ran": thaw(ran),  # type: ignore[arg-type]
        "signature": thaw(signature),
    }
    publish(_entry(root, directory, attempt, KEPT), _text(held | {"sha256": digest(held)}))


def stage_files(root: Path) -> list[Path]:
    """The files of the accepted stages in the run directory ``root`` (:func:`keep_stage`), of
    every evaluation there, the newest first: a stage made again was made since an earlier output
    of it did not hold up. One that cannot be looked at is left out, and hides no other."""
    found = []
    for path in root.glob(f"samples/*/*/{ATTEMPTS}/*{KEPT}"):
        with contextlib.suppress(OSError):
            found.append((path.stat().st_mtime_ns, path))
    return [path for _, path in sorted(found, reverse=True)]


def read_stage(path: Path) -> KeptStage | None:
    """The accepted stage the file ``path`` holds, ``None`` unless all of it belongs together: the
    file is whole (its ``sha256``) and lies where the attempt, the task and the directory it
    names have it, in a directory of the run no link leads to; the attempt's outcome is the one
    accepted (by its SHA-256), of the same evaluation, task and attempt, and ``done``; every file
    it names is in the attempt's own directory, as written and where its links lead; and the
    signature is of that type of stage. Whether the files still hold what they held is not
    looked at: whoever reuses the stage checks that."""
    try:
        held = json.loads(path.read_bytes())
        if held["schema"] != STAGE_SCHEMA:
            return None
        if held["sha256"] != digest({k: v for k, v in held.items() if k != "sha256"}):
            return None
        attempt, directory = _str(held["attempt"]), _str(held["directory"])
        top, sample, name = directory.split("/")
        task = TaskId(Kind.STAGE, name, sample)
        root = path.parents[4]  # <root>/samples/<sample>/<stage>/attempts/<attempt>.stage.json
        if top != "samples" or held["task"] != task.label:
            return None
        if path != _entry(root, directory, attempt, KEPT):
            return None
        if realpath(path.parent) != os.path.join(realpath(root), directory, ATTEMPTS):
            return None
        data, sha256 = read_outcome(root, directory, attempt)
        workspace = _str(held["workspace"])
        named = {"workspace": workspace, "task": _task(task), "attempt": attempt}
        if sha256 != held["outcome"] or _named_attempt(data) != named:
            return None
        outcome = _from_outcome(data["outcome"])
        if outcome.status != DONE:
            return None
        _check_files(outcome, task, attempt_directory(directory, attempt))
        _check_links(outcome, root, directory, attempt)
        signature = _dict(held["signature"])
        document = _dict(signature["document"])
        if signature["sha256"] != digest(document) or document["stage"] != name:
            return None
    except (K4OptError, OSError, LookupError, TypeError, ValueError, AttributeError):
        return None
    return KeptStage(root, workspace, held.get("run"), attempt, outcome, signature, held.get("ran"))
