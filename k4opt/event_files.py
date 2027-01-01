"""Events that exist already: the EDM4hep files a sample's simulation or reconstruction is read from
(``simulation: {files: "/eos/.../zbb_*.root"}``) instead of being run.

The files are one sequence of events, in the order they are listed, those a pattern stands for in
the order of their names. A study evaluates its ``events`` of them, a replicate the ones after those
of the replicates before it (:func:`k4opt.problem.statistics.first_event`). :func:`find` looks into
the files before anything runs, and only into as many as the study needs. :func:`copy_events` then
writes the events one stage stands for into one file, exactly as they are, so that whatever reads
the stage reads those events and no others. Both run in a process of their own."""

from __future__ import annotations

import bz2
import fnmatch
import gzip
import json
import lzma
import os
import re
import resource
import subprocess
import sys
import zlib
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import IO, Any

from k4opt import xrootd
from k4opt.errors import K4OptError
from k4opt.frozen import Json
from k4opt.hashing import Stat, stat_of
from k4opt.program import ProgramError, Settable, crashed, ended, peak
from k4opt.xrootd import Place

FILES = "files"
INPUT = re.compile(r"samples\.(?P<sample>[^.]+)\.[^.]+\.files\[(?P<index>\d+)\]")
"""The input that a file a sample's events are read from is, in the identity of a study."""
SUFFIXES = (".root", ".sio")
"""What the files podio reads are called."""

_PACKED = {".gz": gzip, ".bz2": bz2, ".xz": lzma}
_TEXT = (".hepmc", ".hepmc3")
_PATTERN = re.compile(r"[*?\[]")
_COMPACT = re.compile(r"[^'\"\[\],]+\.xml")


class EventFilesError(K4OptError):
    """The files that hold a sample's events are not there, or cannot be read."""


@dataclass(frozen=True, slots=True)
class EventFile:
    """A file of a sample's events: where it is, how many ``events`` it holds, and the
    ``compacts``, the paths of the compact files its runs were simulated with, each once (``None``
    for a run that does not say). ``stat`` is its :data:`~k4opt.hashing.Stat` before it was opened,
    by which a session tells whether the file it identifies is the one that was looked into
    (``None``: not known). ``collections`` are those of its first event, each with the type of its
    elements (``edm4hep::Track``)."""

    path: Place
    events: int
    compacts: tuple[str | None, ...] = ()
    stat: Stat | None = field(default=None, compare=False)
    collections: Mapping[str, str] = field(default_factory=dict, compare=False)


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
    if "://" in text and not xrootd.is_url(text):  # not quoted: it may hold a password or a token
        return f"must be a path or a {xrootd.SCHEME} URL"
    if xrootd.is_url(text) and (problem := xrootd.wrong(text)) is not None:
        return problem
    if "$" in text:
        return f"{text!r}: variables are not replaced here; write the whole path"
    parent, name = os.path.split(text)
    if _PATTERN.search(parent) or "**" in name:
        return (
            f"{text!r}: a pattern stands for files of one directory; list a pattern for each "
            "directory"
        )
    if xrootd.is_url(text) and name.endswith(".sio"):
        return f"{text!r}: podio reads only .root files from a server; copy it here first"
    if not name.endswith(SUFFIXES):
        hint = (
            "; a generator file is the generation's: generation: {file: ...}"
            if ".hepmc" in name
            else ""
            if PurePosixPath(name).suffix
            else f"; write {text}.root"
            if _PATTERN.search(name)
            else f"; for the files of a directory, write {text.rstrip('/')}/*.root"
        )
        return f"{text!r} is no EDM4hep file ({' or '.join(SUFFIXES)}){hint}"
    return None


def settable(option: str) -> Settable:
    """No parameter chooses the events: every candidate is measured on the same."""
    raise ProgramError(
        f"{option}: a parameter cannot set anything of events read from files: they are the same "
        "for every candidate"
    )


def listed(
    written: Sequence[str],
    path: Callable[[str], Path],
    directories: dict[str, list[str]] | None = None,
) -> list[Place]:
    """The files that ``written`` (:func:`texts`) stand for, in order; ``path`` makes a path
    absolute. Lists one directory for each pattern and opens nothing; what a directory holds is kept
    in ``directories`` and taken from there, so that a file that is added meanwhile does not give
    two samples of the same pattern other events. Raises
    :class:`EventFilesError` for a file or a directory that is not there, and for a pattern no file
    matches."""
    held = {} if directories is None else directories
    found: list[Place] = []
    for text in written:
        remote = xrootd.is_url(text)
        at = text if remote else str(path(text))
        pattern = os.path.basename(at)
        directory = at.removesuffix(pattern)
        try:
            if not _PATTERN.search(pattern):
                xrootd.version(at) if remote else os.stat(at)
                names = [pattern]
            else:
                key = directory if remote else os.path.realpath(directory)
                if key not in held:
                    held[key] = (xrootd.names if remote else os.listdir)(directory)
                names = sorted(
                    name
                    for name in held[key]
                    if fnmatch.fnmatchcase(name, pattern) and not name.startswith(".")
                )
        except OSError as exc:
            raise EventFilesError(f"{exc.filename or at}: {exc.strerror or exc}") from None
        if not names:
            raise EventFilesError(f"no file matches {at}")
        for name in names:
            file = directory + name
            if remote and (problem := xrootd.wrong(file)) is not None:
                raise EventFilesError(f"{file}: {problem}")
            found.append(file if remote else Path(file))
    return list(dict.fromkeys(found))


def find(paths: Sequence[Place], enough: int) -> list[EventFile]:
    """The first of ``paths`` that together hold ``enough`` events (all of them if they hold fewer),
    each opened, its events counted and the first one read, in another process. Raises
    :class:`EventFilesError` naming the file that cannot be read, or whose events hold other
    collections than those of the first file: they could not be written into one file."""
    said, failed = _apart(_look, paths=[str(path) for path in paths], enough=enough)
    found: list[EventFile] = []
    for path, each in zip(paths, said, strict=False):
        if "error" in each:
            raise EventFilesError(f"{path} {each['error']}")
        held = each["collections"]
        if others := set(held) ^ set(said[0]["collections"]):
            raise EventFilesError(
                f"{path} and {paths[0]} do not hold the same collections: only one of them has "
                f"{', '.join(sorted(others))}"
            )
        size, mtime, ctime, inode = each["stat"]
        stat = (size, mtime, ctime, inode)
        found.append(EventFile(path, each["events"], tuple(each["compacts"]), stat, held))
    if failed and len(found) < len(paths) and sum(file.events for file in found) < enough:
        raise EventFilesError(f"{paths[len(found)]} cannot be read: {failed}")
    if failed:
        raise EventFilesError(f"after {found[-1].path} was read, {failed}")
    return found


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


def copy_events(files: Sequence[tuple[Place, int, int]], output: Path) -> int | None:
    """Write the events ``first`` to ``stop`` of each ``(path, first, stop)`` into the new file
    ``output``, one after the other, every collection and parameter of them as it is, and what the
    files hold besides events (the run, the metadata a job reads). The peak memory in bytes of the
    process that did it. Raises :class:`EventFilesError` naming the file that cannot be read."""
    parts = [(str(path), first, stop) for path, first, stop in files]
    said, failed = _apart(_copy, parts=parts, output=str(output))
    if failed:
        if not said or "reading" not in said[-1]:  # before the first file, or after the last
            raise EventFilesError(f"writing {output} failed: {failed}")
        raise EventFilesError(
            f"copying from {said[-1]['reading']} to {output} failed: {failed}. If the first is "
            "damaged, replace it and start a new study, with --reuse to keep what this one has "
            "simulated"
        )
    memory: int | None = said[-1]["memory"]
    return memory


_CRASHED = "the file is damaged, or was written by another version of EDM4hep"
_SAID = "k4opt-event-file "  # what a line of the process holds an answer after: ROOT prints too


def _apart(
    work: Callable[..., Iterator[dict[str, Any]]], **asked: object
) -> tuple[list[dict[str, Any]], str | None]:
    """What ``work`` yields in a process of its own, and how that process failed, if it did: a file
    that podio cannot read may crash it, and what ROOT cannot read of a damaged one ends it
    (:func:`_strict`)."""
    try:
        done = subprocess.run(
            [sys.executable, "-m", __name__, work.__name__],
            input=json.dumps(asked),
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
            env={
                **xrootd.environment(),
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
    if done.returncode == 0:
        return said, None
    lines = [line for line in done.stderr.splitlines() if line.strip()]
    # what ROOT could not do is said first; what Python could not do, last
    last = lines[-1] if lines else "it said nothing"
    if done.returncode < 0 and crashed(done.returncode):
        last = _CRASHED
    why = next((line for line in lines if line.startswith("Error in")), last)
    return said, f"podio {ended(done.returncode)} ({why})"


def _strict() -> None:
    """Have ROOT, which podio has imported, end this process where it cannot read something: it
    would only print so, and podio would go on with wrong values."""
    root: Any = sys.modules.get("ROOT")
    if root is not None:
        root.gErrorAbortLevel = root.kError
        root.gEnv.SetValue("Root.Stacktrace", "no")  # which a debugger takes long to collect


def _look(paths: Sequence[str], enough: int) -> Iterator[dict[str, Any]]:
    held = 0
    for path in paths:
        try:
            stat = stat_of(path, strict=True)
            answer = {**_opened(path), "stat": stat}
        except Exception as exc:  # the C++ reader's exceptions share no narrower type
            answer = {"error": f"cannot be read: {type(exc).__name__}: {exc}"}
        yield answer
        held += answer.get("events", 0)
        if held >= enough or "error" in answer:
            return


_ELEMENT = r"[A-Za-z_]\w*(?:::[A-Za-z_]\w*)?"
# EDM4hep's associations: podio::Link<From, To> (ReconstructedParticle to MCParticle, say)
_LINK = re.compile(rf"(?:podio::)?Link<\s*(?P<a>{_ELEMENT})\s*,\s*(?P<b>{_ELEMENT})\s*>")
# what a collection of plain numbers holds
_NUMBERS = {"float", "double", "int", "bool"} | {
    f"{sign}int{bits}_t" for sign in ("", "u") for bits in (8, 16, 32, 64)
}


def is_type(name: str) -> bool:
    """Whether ``name`` can be the type of the elements of a collection."""
    return bool(re.fullmatch(_ELEMENT, name) or _LINK.fullmatch(name))


def podio_type(name: str) -> str:
    """The type ``name`` of a collection's elements as podio writes it: ``Track`` is
    ``edm4hep::Track``, and ``Link<Track,MCParticle>``
    ``podio::Link<edm4hep::Track,edm4hep::MCParticle>``."""
    if (link := _LINK.fullmatch(name)) is not None:
        return f"podio::Link<{podio_type(link['a'])},{podio_type(link['b'])}>"
    if name == "int":
        return "int32_t"
    return name if "::" in name or name in _NUMBERS else f"edm4hep::{name}"


def type_name(name: Any) -> str:
    """The text of a podio type name, which is a C++ ``string_view`` (not a ``str``) in PyROOT."""
    return name if isinstance(name, str) else str(name.data())[: int(name.size())]


def _opened(path: str) -> dict[str, Any]:
    """How many events ``path`` holds, the first one read whole, its collections with the types of
    their elements, and the compact files of the detectors."""
    from podio.reading import get_reader

    _strict()
    reader = get_reader(path)
    categories = [str(category) for category in reader.categories]
    events: Any = reader.get("events") if "events" in categories else ()
    if not len(events):
        return {"error": "holds no events; move it away, or list the others"}
    collections = {}
    for name in map(str, events[0].getAvailableCollections()):
        collection = events[0].get(name)
        len(collection)
        collections[name] = type_name(collection.getValueTypeName())
    compacts: dict[str | None, None] = {}  # a file merged from others has the runs of each
    for run in reader.get("runs") if "runs" in categories else ():
        # ddsim writes the list of its compact files as text: "['/path/of/CLD_o2_v07.xml']"
        try:
            said = str(run.get_parameter("compactFile"))
        except KeyError:  # not every program says it
            said = ""
        named = _COMPACT.search(said)
        compacts[None if named is None else named[0]] = None
    return {"events": len(events), "collections": collections, "compacts": list(compacts)}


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


def _copy(parts: Sequence[tuple[str, int, int]], output: str) -> Iterator[dict[str, Any]]:
    from podio import root_io
    from podio.reading import get_reader

    _strict()
    writer = root_io.Writer(output)
    for path, first, stop in parts:
        yield {"reading": path}
        reader = get_reader(path)
        for category in map(str, reader.categories):
            if category != "events":
                for frame in reader.get(category):
                    writer.write_frame(frame, category)
        events = reader.get("events")
        for index in range(first, stop):
            writer.write_frame(events[index], "events")
    yield {"finishing": output}  # what fails now is no fault of the file read last
    writer.finish()
    yield {"memory": peak(resource.getrusage(resource.RUSAGE_SELF))}


if __name__ == "__main__":
    work = _look if sys.argv[1] == _look.__name__ else _copy
    for answer in work(**json.load(sys.stdin)):
        print(f"\n{_SAID}{json.dumps(answer)}", flush=True)  # ROOT may leave a line open
