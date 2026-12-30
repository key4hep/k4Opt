"""The files of the workspace that a study names: they are part of what it was started with."""

from __future__ import annotations

import itertools
import os
from collections.abc import Iterator
from pathlib import Path

from k4opt.credentials import credentials_named
from k4opt.errors import ConfigError
from k4opt.hashing import sha256_of
from k4opt.k4run.run import NO_PART
from k4opt.plan.candidate import path_of
from k4opt.plan.plan import files_in
from k4opt.revision import ignored_in, unignored
from k4opt.study import Document
from k4opt.study.reading import Map, Raw

MOST = 10_000
"""So many files the directory of a reconstruction may have; one with more is no job."""


def named(document: Document) -> dict[str, Path]:
    """The files in the workspace that ``document`` names, by their paths there: files it includes,
    of its classes, of options and settings, and those of the directory of a reconstruction. Files
    with events are none of them: they are not copied with the study."""
    root = document.root
    found = [Path(os.path.normpath(root / each)) for each in document.files]
    for text in _texts(document.data):
        path = Path(os.path.normpath(path_of(text, root)))
        if not path.is_relative_to(root):
            continue
        if path.is_dir() and path != root:
            inside = list(itertools.islice(_inside(path), MOST + 1))
            if len(inside) > MOST:
                raise ConfigError(
                    f"{text} holds more than {MOST:,} files, all of which would be copied with the "
                    "study; give the directory of the reconstruction alone"
                )
            found += inside
        else:
            found.append(path)
    return {
        str(path.relative_to(root)): path
        for path in found
        if path.is_file() and path.is_relative_to(root)
    }


def _inside(directory: Path) -> Iterator[Path]:
    """The files in ``directory``, without those that git ignores there, unless it ignores all,
    and without those named like credentials."""
    listed = [directory / name for name in unignored(directory)] or [directory]
    for path in listed:
        for each in path.rglob("*") if path.is_dir() else [path]:
            name = each.relative_to(directory)
            if not NO_PART.intersection(name.parts) and not credentials_named(name.as_posix()):
                yield each


def ignored(document: Document) -> Iterator[str]:
    """A note for each directory of a reconstruction with files that git ignores and the study does
    not name: they are not copied, so the job does not find them."""
    root, there = document.root, named(document)
    for text in dict.fromkeys(_texts(document.data)):
        path = Path(os.path.normpath(path_of(text, root)))
        if not path.is_relative_to(root) or path == root or not path.is_dir():
            continue
        at = path.relative_to(root)
        left = [
            name
            for name in ignored_in(path)
            if _is_part(path / name, path)
            and not any(Path(each).is_relative_to(at / name) for each in there)
        ]
        if left:
            more = f" and {len(left) - 3} more" if len(left) > 3 else ""
            yield (
                f"git ignores {', '.join(left[:3])}{more} in {at}, so the job runs without. If it "
                f"needs one: git add -f {at / left[0]}, or, for an option of the job, "
                f"with: {{OPTION: {{file: {at / left[0]}}}}}"
            )


def _is_part(path: Path, job: Path) -> bool:
    """Whether ``path`` is a file that the ``job`` may need, or a directory with one."""
    files = path.rglob("*") if path.is_dir() else [path]
    return any(
        each.suffix != ".pyc"
        and not NO_PART.intersection(each.relative_to(job).parts)
        and not each.is_dir()
        for each in files
    )


def contents(document: Document) -> dict[str, str]:
    """What is in the files that ``document`` names, but for those that are a part of it."""
    return {
        name: sha256_of(path)
        for name, path in named(document).items()
        if name not in document.files
    }


def _texts(data: Map) -> Iterator[str]:
    """The paths that a study writes."""
    measurements, samples = _map(data, "measurements"), _map(data, "samples")
    for name in measurements:
        where, _, _ = str(_map(measurements, name).get("use", "")).rpartition(":")
        if where.endswith(".py"):
            yield where
        yield from files_in(_map(measurements, name).get("with"))
    strategy = _map(_map(data, "optimize"), "strategy")
    where, _, _ = str(strategy.get("use", "")).rpartition(":")
    if where.endswith(".py"):
        yield where
    yield from files_in(strategy.get("with"))
    for how in [data, *(_map(samples, name) for name in samples)]:
        yield from files_in(_map(_map(how, "simulation"), "with"))
        job = _map(how, "reconstruction")
        yield from files_in(_map(job, "with"))
        if "directory" in job:
            yield str(job["directory"])
        elif "use" in job:
            yield str(job["use"])


def _map(data: Map, key: str) -> Map:
    value: Raw = data.get(key)
    return value if isinstance(value, Map) else Map()
