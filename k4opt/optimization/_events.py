"""Internal: whether the files of a study hold the events it asks of them.

A study says how many events of each sample a candidate is evaluated on, and a replicate reads as
many after those of the replicates before it (:func:`~k4opt.problem.statistics.block`). A
nested study would find out that its file is too short only once its first inner study ended, so
the events of a text file (HepMC) are counted before anything runs. Those of any other file, or of
one that cannot be read here, are ddsim's to read: a simulation that runs out of them fails.
The files a simulation or reconstruction is read from are counted by podio
(:func:`k4opt.event_files.find`): the ones found then are those the study reads.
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

from k4opt.event_files import EventFile, EventFilesError, find, listed, parts, texts
from k4opt.optimization._spec import StudySpec
from k4opt.optimization.errors import OptimizationError
from k4opt.problem.plan import read_stages
from k4opt.problem.stages import plan_stages
from k4opt.problem.statistics import block, from_files
from k4opt.xrootd import Place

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


def find_events(
    study: StudySpec, replicate: int, supplied: Collection[str] = (), fixed: bool = False
) -> dict[str, list[EventFile]]:
    """The files that hold the events of each sample of ``study`` read from ``files``, as many as
    its replicates up to ``replicate`` need, by sample. Raises :class:`OptimizationError` if they,
    or a generation file, hold fewer events than that, but for a sample with a stage the caller
    ``supplied`` (its labels, ``gamma/generation``). ``fixed`` if neither the number of events
    nor the files can be others: a trial is checked with those of its study."""
    root = study.problem_root
    found: dict[str, list[EventFile]] = {}
    if root is None:
        return found
    directories: dict[str, list[str]] = {}
    looked: dict[tuple[tuple[Place, ...], int], list[EventFile]] = {}
    for name, sample in study.problem.samples.items():
        size = block(study.problem, name, study.statistics)
        given = {stage for each, _, stage in (s.partition("/") for s in supplied) if each == name}
        read = from_files(sample)
        if size is None or not _needed(study, name, read, given):
            continue
        asked = replicate * size + study.statistics.events[name]
        if read is None:
            file = sample.stages["generation"].file
            assert file is not None  # it has a block of it
            path = root / os.path.expanduser(file)
            holds = held(path, asked)
            if holds is not None:
                _check_enough(study, name, replicate, size, holds, path, fixed)
            continue
        written = texts(sample.stages[read].options)
        try:
            paths = listed(written, lambda text: root / os.path.expanduser(text), directories)
            # samples that read the same files set as many events aside: they are opened once
            key = tuple(paths), (replicate + 1) * size
            files = looked[key] = looked[key] if key in looked else find(*key)
        except EventFilesError as exc:
            raise OptimizationError(f"samples.{name}.{read}.files: {exc}") from None
        holds = sum(file.events for file in files)
        _check_enough(study, name, replicate, size, holds, None, fixed)
        found[name] = _first(files, asked)
    return found


def _needed(study: StudySpec, name: str, read: str | None, given: Collection[str]) -> bool:
    """Whether the events of the files of the sample ``name`` are read when the caller supplies its
    stages ``given``: those of its stage ``read`` from files, or of its generation file (none)."""
    if read is None:
        return not given
    targets = read_stages(name, study.problem.evaluators)
    return read in plan_stages(*targets, provided=given, sources=[read])


def _first(files: list[EventFile], events: int) -> list[EventFile]:
    """The first of ``files`` that hold ``events``."""
    return [files[index] for index, _, _ in parts(files, 0, events)]


def _check_enough(
    study: StudySpec,
    name: str,
    replicate: int,
    size: int,
    found: int,
    path: Path | None,
    fixed: bool,
) -> None:
    """Raise :class:`OptimizationError` if the replicates up to ``replicate`` of the sample
    ``name``, each after ``size`` events, need more events than the ``found`` ones of its
    generation file ``path``, or of its ``files`` (``None``)."""
    events = study.statistics.events[name]
    asked = replicate * size + events
    if found >= asked:
        return
    holds, larger = (f"{path}", "a larger file") if path else ("its files", "more files")
    hold = "which holds" if path else "which hold"
    if fixed:
        few = "the file has" if path else "they have"
        raise OptimizationError(
            f"events.{name}: a check on new events needs {asked} events of {holds}, {hold} "
            f"{found}: {few} too few that the study did not use"
        )
    if replicate == 0:
        why, most = "", f"at most {found}"
    elif size == events:
        why = f" ({replicate + 1} times {events}, each time others)"
        most = f"at most {found // (replicate + 1)}"
        if found <= replicate:  # not even one each time
            raise OptimizationError(
                f"events.{name}: the study needs {asked} events of {holds}{why}, {hold} "
                f"{found}: give {larger}"
            )
    else:
        why = f" ({events} after {replicate} times {size}, which another sample reads of it)"
        most = "fewer of each sample that reads it"
    raise OptimizationError(
        f"events.{name}: the study needs {asked} events of {holds}{why}, {hold} {found}: "
        f"ask for {most}, or give {larger}"
    )
