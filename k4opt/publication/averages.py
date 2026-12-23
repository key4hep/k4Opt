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
from typing import TextIO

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
    a person watches it on ``err``. ``None`` where there is nothing new to publish: those published
    were made of this snapshot in the same way, or no two parameters are searched."""
    if _published(root, results.id, snapshot):
        return None
    found = watched(results, err, room=MAX_EFFECTS_BYTES - 2**10)
    return found if found is not None and found["studies"] else None


def _published(root: Path, study: str, snapshot: str) -> bool:
    """Whether the averages the catalog in ``root`` names are those that would be made now; not if
    anything about them is in doubt, and then they are made. What failed (no memory left, say)
    or found no scikit-learn that works may succeed now, and is made again too."""
    try:
        entry = Catalog.from_json((root / CATALOG_NAME).read_bytes()).study(study)
        if entry is None or entry.effects is None or entry.snapshot.sha256 != snapshot:
            return False
        data = (root / entry.effects.path).read_bytes()
        held = json.loads(data)
        reasons = {o["reason"] for s in held["studies"] for o in s["objectives"]}
    except (OSError, ValueError, KeyError, TypeError, PublicationError):
        return False
    return (
        reasons.isdisjoint(("failed", "unavailable"))
        and hashlib.sha256(data).hexdigest() == entry.effects.sha256
        and held.get("snapshot") == snapshot
        and made_alike(held, {"made_with": made_with(), "settings": settings()})
    )
