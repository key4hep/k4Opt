"""Events that exist already: the EDM4hep files a sample's simulation or reconstruction is read from
(``simulation: {files: "/eos/.../zbb_*.root"}``) instead of being run.

The files are one sequence of events, in the order they are listed, those a pattern stands for in
the order of their names. A study evaluates its ``events`` of them, a replicate the ones after those
of the replicates before it (:func:`k4opt.problem.statistics.first_event`). :func:`find` looks into
the files before anything runs, in a process of its own (a file podio cannot read may crash the
process that opens it), and only into as many as the study needs. :func:`copy_events` then writes
the events one stage stands for into one file, exactly as they are, so that whatever reads the stage
reads those events and no others."""

from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from k4opt.errors import K4OptError
from k4opt.frozen import Json
from k4opt.program import ProgramError, Settable, ended

FILES = "files"
SUFFIXES = (".root", ".sio")
"""What the files podio reads are called."""

_PATTERN = re.compile(r"[*?\[]")
_COMPACT = re.compile(r"[^/\s'\"\[\],]+\.xml")


class EventFilesError(K4OptError):
    """The files that hold a sample's events are not there, or cannot be read."""


@dataclass(frozen=True, slots=True)
class EventFile:
    """A file of a sample's events: where it is, how many ``events`` it holds, and the name of the
    ``compact`` file of the detector it was simulated with, ``None`` if it does not say."""

    path: Path
    events: int
    compact: str | None = None


def texts(options: Mapping[str, Json]) -> tuple[str, ...]:
    """The paths and patterns a stage's ``files`` are, as the problem writes them."""
    written = options[FILES]
    listed = written if isinstance(written, (list, tuple)) else (written,)
    return tuple(str(text) for text in listed)


def checker(stage: str) -> Callable[[Mapping[str, Json], Collection[str]], None]:
    """What checks the options of a ``stage`` read from files: ``files``, and nothing else."""

    def check(options: Mapping[str, Json], pending: Collection[str]) -> None:
        others = [key for key in options if key != FILES]
        if others:
            raise ProgramError(
                f"{stage}: its events are read from files, so it takes no {', '.join(others)}"
            )
        written = options.get(FILES)
        listed = [written] if isinstance(written, str) else written
        if not isinstance(listed, (list, tuple)) or not listed:
            raise ProgramError(
                f"{stage}.{FILES}: must be a path, a pattern such as events/zbb_*.root, or a list "
                f"of them, got {written!r}"
            )
        for i, text in enumerate(listed):
            where = f"{stage}.{FILES}" + ("" if isinstance(written, str) else f"[{i}]")
            if (problem := _wrong(text)) is not None:
                raise ProgramError(f"{where}: {problem}")

    return check


def _wrong(text: object) -> str | None:
    """Why ``text`` names no EDM4hep files; ``None`` if it may."""
    if not isinstance(text, str) or not text:
        return f"must be a path, got {text!r}"
    if "://" in text:
        return f"{text!r} is a URL; give the path of a mounted file"
    parent, name = os.path.split(text)
    if _PATTERN.search(parent) or "**" in name:
        return (
            f"{text!r}: a pattern stands for files of one directory; list a pattern for each "
            "directory"
        )
    if not name.endswith(SUFFIXES):
        hint = (
            "; a generator file is the generation's: generation: {file: ...}"
            if ".hepmc" in name
            else f"; for the files of a directory, write {text.rstrip('/')}/*.root"
            if not PurePosixPath(name).suffix
            else ""
        )
        return f"{text!r} is no EDM4hep file ({' or '.join(SUFFIXES)}){hint}"
    return None


def settable(option: str) -> Settable:
    """No parameter chooses the events: every candidate is measured on the same."""
    raise ProgramError(
        f"{option}: a parameter cannot set anything of events read from files: they are the same "
        "for every candidate"
    )


def listed(written: Sequence[str], path: Callable[[str], Path]) -> list[Path]:
    """The files that ``written`` (:func:`texts`) stand for, in order; ``path`` makes a path
    absolute. Lists one directory for each pattern and opens nothing. Raises
    :class:`EventFilesError` for a file or a directory that is not there, and for a pattern no file
    matches."""
    found: list[Path] = []
    for text in written:
        at = path(text)
        try:
            if not _PATTERN.search(at.name):
                os.stat(at)
                found.append(at)
                continue
            names = sorted(
                name
                for name in os.listdir(at.parent)
                if fnmatch.fnmatchcase(name, at.name) and not name.startswith(".")
            )
        except OSError as exc:
            raise EventFilesError(f"{exc.filename or at}: {exc.strerror or exc}") from None
        if not names:
            raise EventFilesError(f"no file matches {at}")
        found += (at.parent / name for name in names)
    return list(dict.fromkeys(found))


def find(paths: Sequence[Path], enough: int) -> list[EventFile]:
    """The first of ``paths`` that together hold ``enough`` events (all of them if they hold fewer),
    each opened, its events counted and the first one read, in another process. Raises
    :class:`EventFilesError` naming the file that cannot be read, or whose events hold other
    collections than those of the first file: they could not be written into one file."""
    asked = json.dumps({"paths": [str(path) for path in paths], "enough": enough})
    try:
        done = subprocess.run(
            [sys.executable, "-m", __name__],
            input=asked,
            capture_output=True,
            text=True,
            check=False,
            env={
                **os.environ,
                "PYTHONPATH": os.pathsep.join(filter(None, sys.path)),
                "PYTHONSAFEPATH": "1",  # not what the current directory holds
            },
        )
    except OSError as exc:
        raise EventFilesError(f"the files could not be looked into: {exc}") from None
    said = [
        json.loads(line.removeprefix(_SAID))
        for line in done.stdout.splitlines()
        if line.startswith(_SAID)
    ]
    found: list[EventFile] = []
    for path, each in zip(paths, said, strict=False):
        if "error" in each:
            raise EventFilesError(f"{path} cannot be read: {each['error']}")
        if others := set(each["collections"]) ^ set(said[0]["collections"]):
            raise EventFilesError(
                f"{path} and {paths[0]} do not hold the same collections: only one of them has "
                f"{', '.join(sorted(others))}"
            )
        found.append(EventFile(path, each["events"], each["compact"]))
    if done.returncode != 0:
        lines = done.stderr.strip().splitlines()
        reading = f"{paths[len(said)]} cannot be read" if len(said) < len(paths) else "reading"
        raise EventFilesError(
            f"{reading}: podio {ended(done.returncode)}" + (f" ({lines[-1]})" if lines else "")
        )
    return found


_SAID = "k4opt-event-file "  # what a line of the process holds an answer after: ROOT prints too


def _look(paths: Sequence[str], enough: int) -> Iterator[dict[str, Any]]:
    held = 0
    for path in paths:
        try:
            answer = _opened(path)
        except Exception as exc:  # the C++ reader's exceptions share no narrower type
            yield {"error": f"{type(exc).__name__}: {exc}"}
            return
        yield answer
        held += answer["events"]
        if held >= enough:
            return


def _opened(path: str) -> dict[str, Any]:
    """How many events ``path`` holds, the first one read whole, the names of its collections, and
    the compact file of the detector."""
    from podio.reading import get_reader

    reader = get_reader(path)
    categories = [str(category) for category in reader.categories]
    if "events" not in categories:
        raise ValueError("it holds no events")
    events = reader.get("events")
    if not len(events):
        raise ValueError("it holds no events")
    collections = [str(name) for name in events[0].getAvailableCollections()]
    for name in collections:
        len(events[0].get(name))
    compact = None
    for run in reader.get("runs") if "runs" in categories else ():
        # ddsim writes the list of its compact files as text: "['/path/of/CLD_o2_v07.xml']"
        named = _COMPACT.search(str(run.get_parameter("compactFile") or ""))
        compact = None if named is None else named[0]
        break
    return {"events": len(events), "collections": collections, "compact": compact}


def parts(files: Sequence[EventFile], first: int, count: int) -> list[tuple[int, int, int]]:
    """Which events of ``files`` the ``count`` events from ``first`` on are, as ``(file, first,
    stop)`` for each file that holds some, all counted from 0."""
    found, start = [], 0
    for index, file in enumerate(files):
        low, high = max(first, start), min(first + count, start + file.events)
        if low < high:
            found.append((index, low - start, high - start))
        start += file.events
    return found


def copy_events(files: Sequence[tuple[Path, int, int]], output: Path) -> None:
    """Write the events ``first`` to ``stop`` of each ``(path, first, stop)`` into the new file
    ``output``, one after the other, every collection and parameter of them as it is, and what the
    files hold besides events (the run, the metadata a job reads)."""
    from podio import root_io
    from podio.reading import get_reader

    writer = root_io.Writer(str(output))
    for path, first, stop in files:
        reader = get_reader(str(path))
        for category in map(str, reader.categories):
            if category != "events":
                for frame in reader.get(category):
                    writer.write_frame(frame, category)
        events = reader.get("events")
        for index in range(first, stop):
            writer.write_frame(events[index], "events")
    writer.finish()


if __name__ == "__main__":
    for answer in _look(**json.load(sys.stdin)):
        print(_SAID + json.dumps(answer), flush=True)
