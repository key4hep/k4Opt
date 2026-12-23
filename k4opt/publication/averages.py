"""The averages of a study's parameters (:mod:`k4opt.optimization.effects`) beside its snapshot.

They are made from a snapshot and can be made again, better, without the study changing. So they
are a file of their own, named by its content like the snapshot, which says of which snapshot it
is, what made it and with which settings. A file once published stays, and a link to it goes on
showing it; the catalog names the latest.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, TextIO

from k4opt.jsonio import compact
from k4opt.optimization import StudyResults
from k4opt.optimization.effects import made_alike, made_with, settings, watched
from k4opt.publication.catalog import (
    CATALOG_NAME,
    MAX_EFFECTS_BYTES,
    Catalog,
    Snapshot,
    effects_path,
)
from k4opt.publication.errors import PublicationError
from k4opt.terminal import Steps

EFFECTS_FORMAT = "k4opt.effects/1"


def effects_file(
    study: str, snapshot: str, effects: Mapping[str, object]
) -> tuple[Snapshot, bytes]:
    """The file of the averages ``effects`` of the snapshot of ``study`` with the SHA-256
    ``snapshot``: where it goes, and its bytes."""
    data = (compact({**effects, "format": EFFECTS_FORMAT, "snapshot": snapshot}) + "\n").encode()
    if len(data) > MAX_EFFECTS_BYTES:
        raise PublicationError(
            f"the averages would be {len(data)} bytes, more than the {MAX_EFFECTS_BYTES} a "
            "publication holds"
        )
    digest = hashlib.sha256(data).hexdigest()
    return Snapshot(effects_path(study, digest), digest, len(data)), data


def averaged(
    results: StudyResults, root: Path, snapshot: str, err: TextIO
) -> dict[str, object] | None:
    """The averages to publish in ``root`` with the snapshot ``snapshot`` of ``results``, made as
    a person watches it on ``err``. ``None`` where there is nothing new to publish, and those
    published stay: they were made of this snapshot in the same way; or no two parameters are
    searched. What failed before (no memory left, say) or found no scikit-learn that works may
    succeed now, and is made again. Whatever goes wrong is said, and the study is published without
    new ones."""
    try:
        return _averaged(results, root, snapshot, err)
    except Exception as exc:
        Steps(err).warn(f"no new averages: {type(exc).__name__}: {exc}")
        return None


def _averaged(
    results: StudyResults, root: Path, snapshot: str, err: TextIO
) -> dict[str, object] | None:
    held = _published(root, results.id, snapshot)
    now = {"made_with": made_with(), "settings": settings()}
    if held is not None and not _lacking(held) and made_alike(held, now):
        return None
    found = watched(results, err, room=MAX_EFFECTS_BYTES - 2**10)
    return found if found is not None and found["studies"] else None


def fewer_than_published(effects: Mapping[str, Any], root: Path, study: str, snapshot: str) -> bool:
    """Whether the averages ``effects`` lack what those published in ``root`` of the same snapshot
    have, for a reason that is not the study's. To be asked while the catalog is locked: others may
    have been published since ``effects`` were begun. Raises what comes of reading ``effects`` of
    another form, whatever is published."""
    lacking = _lacking(effects)
    held = _published(root, study, snapshot)
    return held is not None and lacking > _lacking(held)


def _lacking(effects: Mapping[str, Any]) -> int:
    """How many objectives have no averages for a reason that is not the study's."""
    reasons = [o["reason"] for study in effects["studies"] for o in study["objectives"]]
    return sum(reason in ("failed", "unavailable") for reason in reasons)


def _published(root: Path, study: str, snapshot: str) -> dict[str, Any] | None:
    """The averages of ``snapshot`` that the catalog in ``root`` names; ``None`` if there are none,
    or anything about them is in doubt."""
    try:
        entry = Catalog.from_json((root / CATALOG_NAME).read_bytes()).study(study)
        if entry is None or entry.effects is None or entry.snapshot.sha256 != snapshot:
            return None
        data = (root / entry.effects.path).read_bytes()
        held: dict[str, Any] = json.loads(data)
        _lacking(held)
        intact = hashlib.sha256(data).hexdigest() == entry.effects.sha256
        return held if intact and held["snapshot"] == snapshot else None
    except (OSError, ValueError, KeyError, TypeError, PublicationError):
        return None
