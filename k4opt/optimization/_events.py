"""Internal: whether the generation files of a study hold the events it asks of them.

A study says how many events of each sample a candidate is evaluated on, and a replicate reads as
many after those of the replicates before it (:func:`~k4opt.problem.statistics.block`). A
nested study would find out that its file is too short only once its first inner study ended, so
the events of a text file (HepMC) are counted before anything runs. Those of any other file, or of
one that cannot be read here, are ddsim's to read: a simulation that runs out of them fails.
"""

from __future__ import annotations

import bz2
import gzip
import lzma
import os
import zlib
from collections.abc import Callable, Collection
from pathlib import Path
from typing import IO

from k4opt.optimization._spec import StudySpec
from k4opt.optimization.errors import OptimizationError
from k4opt.problem.statistics import block

_PACKED = {".gz": gzip, ".bz2": bz2, ".xz": lzma}
_TEXT = (".hepmc", ".hepmc3")


def held(path: Path, enough: int) -> int | None:
    """How many events the HepMC text file ``path`` holds, counted up to ``enough``; ``None`` for
    a file of another format, one without any event as HepMC writes them, or one that cannot be
    read."""
    packed = path.suffix if path.suffix in _PACKED else ""
    if not path.name.removesuffix(packed).endswith(_TEXT):
        return None
    opened: Callable[..., IO[bytes]] = _PACKED[packed].open if packed else open
    count = 0
    try:
        with opened(path, "rb") as lines:
            for line in lines:
                if line.startswith(b"E "):
                    count += 1
                    if count == enough:
                        break
    except (OSError, EOFError, lzma.LZMAError, zlib.error):
        return None
    return count or None


def check_generated(
    study: StudySpec, replicate: int, supplied: Collection[str] = (), fixed: bool = False
) -> None:
    """Raise :class:`OptimizationError` if a generation file of ``study`` holds fewer events than
    its replicates up to ``replicate`` read, but for a sample with a stage the caller
    ``supplied`` (its labels, ``gamma/generation``). ``fixed`` if neither the number of events
    nor the file can be another: a trial is checked with those of its study."""
    root = study.problem_root
    if root is None:
        return
    for name, sample in study.problem.samples.items():
        size = block(study.problem, name, study.statistics)
        if size is None or any(label.startswith(f"{name}/") for label in supplied):
            continue
        file = sample.stages["generation"].file
        assert file is not None  # it has a block of it
        path = root / os.path.expanduser(file)
        events = study.statistics.events[name]
        asked = replicate * size + events
        found = held(path, asked)
        if found is None or found >= asked:
            continue
        if fixed:
            raise OptimizationError(
                f"events.{name}: a check on new events needs {asked} events of {path}, which holds "
                f"{found}: the file has too few that the study did not use"
            )
        if replicate == 0:
            why, most = "", f"at most {found}"
        elif size == events:
            why = f" ({replicate + 1} times {events}, each time others)"
            most = f"at most {found // (replicate + 1)}"
            if found <= replicate:  # not even one each time
                raise OptimizationError(
                    f"events.{name}: the study needs {asked} events of {path}{why}, which holds "
                    f"{found}: give a larger file"
                )
        else:
            why = f" ({events} after {replicate} times {size}, which another sample reads of it)"
            most = "fewer of each sample that reads it"
        raise OptimizationError(
            f"events.{name}: the study needs {asked} events of {path}{why}, which holds {found}: "
            f"ask for {most}, or give a larger file"
        )
