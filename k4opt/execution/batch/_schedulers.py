"""Internal: the batch systems a study submitted jobs to, kept in its directory.

A study whose coordinator died (``kill -9``, a machine that went) leaves its jobs where it
submitted them. A session that resumes it on the same batch system removes them before it submits
any (:meth:`~k4opt.execution.batch._backend.BatchBackend.own`); one that resumes it elsewhere (on
another scheduler, another profile, this machine alone) must know where to look. So the study
keeps ``schedulers.json``: each batch system it submitted to, as its manager says where it is
(:attr:`~k4opt.execution.batch.JobManager.where`), with the owner its jobs were tagged with,
``active`` from before the first job was submitted there until a session confirmed that none of
them is left there (``cleared``). The owner is kept, as a start that was killed before it wrote
its study's id (while its first job checked where the jobs run) leaves that job under an id a
start in the same directory does not know.

It is operational: no record, no identity and no reader of results looks at it, and it is
written under the study's lock alone.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from k4opt.execution.batch import (
    SCHEDULERS_NAME,
    SchedulerError,
    Timing,
    manager_for,
    remove_owned,
)
from k4opt.execution.errors import RunError
from k4opt.jsonio import replace

NAME = SCHEDULERS_NAME
SCHEMA = "k4opt.schedulers/1"


def _entries(directory: Path) -> list[dict[str, Any]]:
    """What the file of ``directory`` holds: none without a file; :class:`RunError` for one that
    cannot be read (a study whose jobs cannot be found is not started over them)."""
    path = directory / NAME
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        raise RunError(
            f"{path} cannot be read ({exc}): it says where the study's jobs are"
        ) from None
    entries = document.get("schedulers") if isinstance(document, dict) else None
    if not isinstance(entries, list) or not all(
        isinstance(entry, dict)
        and isinstance(entry.get("where"), dict)
        and isinstance(entry.get("owner"), str)
        and entry.get("state") in ("active", "cleared")
        for entry in entries
    ):
        raise RunError(f"{path} is no list of the batch systems a study submitted to")
    return entries


def active(directory: Path) -> list[dict[str, str]]:
    """Where jobs of the study in ``directory`` may still be: each batch system it submitted to
    that no session confirmed empty of them since."""
    return [where for where, _ in _active(directory)]


def _active(directory: Path) -> list[tuple[dict[str, str], str]]:
    """:func:`active`, each with the owner whose jobs may be left there."""
    return [
        (dict(entry["where"]), entry["owner"])
        for entry in _entries(directory)
        if entry["state"] == "active"
    ]


def mark(directory: Path, where: Mapping[str, str], state: str, owner: str) -> None:
    """Record the batch system ``where`` as ``state`` (``active`` or ``cleared``) for the jobs of
    ``owner``, of the study in ``directory``. Raises the :class:`OSError` of a directory that
    cannot be written."""
    entries = [
        entry
        for entry in _entries(directory)
        if (entry["where"], entry["owner"]) != (dict(where), owner)
    ]
    entries.append({"where": dict(where), "owner": owner, "state": state})
    text = json.dumps({"schema": SCHEMA, "schedulers": entries}, indent=1, sort_keys=True)
    replace(directory / NAME, text + "\n")


def named(where: Mapping[str, str]) -> str:
    """``where`` as a message names it."""
    kind = where.get("kind", "a batch system")
    return f"{kind} {where['schedd']}" if where.get("schedd") else kind


def by_hand(where: Mapping[str, str], owner: str) -> str:
    """What removes the jobs of ``owner`` on ``where`` by hand, as far as k4opt knows."""
    if where.get("kind") == "htcondor":
        schedd = f" -name {where['schedd']}" if where.get("schedd") else ""
        pool = f" -pool {where['pool']}" if where.get("pool") else ""
        constraint = f"'K4OptOwner == \"{owner}\"'"
        return f"; to remove them by hand: condor_rm{pool}{schedd} -constraint {constraint}"
    return ""


def clean(
    directory: Path,
    owner: str,
    current: Mapping[str, str] | None,
    timing: Timing,
    status: Callable[[str], None] | None = None,
) -> None:
    """Remove the jobs the study in ``directory`` may still have on a batch system, as ``owner``
    or under an owner a killed start left, but those of ``owner`` on ``current`` (the one the
    session submits to, which it cleaned itself), and record each as cleared. Raises
    :class:`RunError` if one cannot be reached or its jobs not confirmed gone: nothing of the
    study is evaluated while a job of it may run that no one watches."""
    for where, left in _active(directory):
        if current is not None and (where, left) == (dict(current), owner):
            continue
        if status is not None:
            status(f"removing the jobs the study left on {named(where)}")
        try:
            jobs = manager_for(where)
        except RunError as exc:
            raise RunError(
                f"the study submitted jobs to {named(where)}, which cannot be reached from here "
                f"({exc}), so nothing is started{by_hand(where, left)}"
            ) from None
        try:
            remove_owned(jobs, left, timing)
        except SchedulerError as exc:
            raise RunError(
                f"the jobs the study may have left on {named(where)} could not be removed "
                f"({exc}), so nothing is started{by_hand(where, left)}"
            ) from None
        finally:
            jobs.close()
        mark(directory, where, "cleared", left)
