"""What Python code of the user's reads of its own accord: the files it opens while it runs here.

A problem names the files an evaluator reads besides its stage (``data:``), and k4opt identifies
them. One it opens without saying so (a calibration beside its code, a model by its absolute path)
would change its results unseen. :func:`reading` says which files the code run within it opened, as
Python itself announces them (its ``open`` audit event: :func:`open`, NumPy, JSON, uproot), and
:func:`inputs` which of them are inputs, identified as those of a stage are
(:func:`k4opt.software.observe.identity`). What a library opens by itself in C++ (ROOT, ONNX
Runtime), or a program the code starts, is not seen: ``data:`` names it.

What the code makes is no input: a file that was not there, or that it wrote anew before it read it,
and what is in a directory it made. That is settled as it first reads a file. One it read that is
another one in the end is not known, whoever changed it: nothing says who did, and what was read is
gone. So the output of a program the code starts is an input too, unless it is in the run's
directory or one the code made, and a table the code reads and updates cannot be used.
"""

from __future__ import annotations

import os
import site
import sys
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from importlib.util import source_from_cache
from pathlib import PurePath
from typing import cast

from k4opt.hashing import Stat, stat_of
from k4opt.software.observe import IGNORED, identity, undeclared

_NOT_READ = (".pyi", ".so", ".pth")
"""How the files end that Python code does not read as data, nor imports as source."""
_K4OPT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
"""k4opt's own code, identified by itself wherever it is installed."""


@dataclass(slots=True)
class Opened:
    """What code opened, by absolute path: the files it opened to ``read`` that are not its own,
    each with its ``stat`` just before the first time; those it ``wrote`` anew; those it ``placed``
    by renaming another, each with the inode of that one; and the directories it ``made``.

    Python announces what is about to happen, which may fail. So only what is sure to happen counts
    as done: what may have failed leaves a file an input."""

    read: dict[str, Stat] = field(default_factory=dict)
    wrote: set[str] = field(default_factory=set)
    placed: set[tuple[str, int]] = field(default_factory=set)
    made: set[str] = field(default_factory=set)

    def own(self, path: str, now: Stat) -> bool:
        """Whether the file ``path``, whose stat is ``now``, is one the code made."""
        return (
            path in self.wrote
            or (path, now[3]) in self.placed
            or any(str(at) in self.made for at in PurePath(path).parents)
        )


_watching: list[Opened] = []  # who asks now, the innermost last
_hooked = False


def _event(name: str, args: tuple[object, ...]) -> None:
    """Python's audit hook: it cannot be removed, and does nothing while nobody asks."""
    if not _watching:
        return
    if name == "os.rename" and all(isinstance(each, str | bytes) for each in args[:2]):
        source, at = (os.path.abspath(os.fsdecode(cast(str, each))) for each in args[:2])
        renamed = _stat(source)
        if renamed is not None:  # os.replace too
            for opened in _watching:
                opened.placed.add((at, renamed[3]))
    if name == "os.mkdir" and isinstance(args[0], str | bytes):
        at = os.path.abspath(os.fsdecode(args[0]))
        if not os.path.lexists(at) and _writable(os.path.dirname(at)):
            for opened in _watching:
                opened.made.add(at)
    if name != "open":
        return
    path, _, flags = args
    if not isinstance(path, str | bytes) or not isinstance(flags, int):  # an open descriptor
        return
    at = os.path.abspath(os.fsdecode(path))
    now = _stat(at)
    if now is None:
        anew, reads = flags & os.O_CREAT and _writable(os.path.dirname(at)), False
    else:  # to make it (O_EXCL) fails, as it is there
        anew = flags & os.O_TRUNC and not flags & os.O_EXCL and _writable(at)
        reads = not flags & (os.O_WRONLY | os.O_TRUNC | os.O_EXCL)
        if reads and (cached := _source(at)) is not None:
            at, now = cached
    for opened in _watching:
        if anew:
            opened.wrote.add(at)
        elif reads and now is not None and at not in opened.read and not opened.own(at, now):
            opened.read[at] = now


def _writable(path: str) -> bool:
    try:
        return os.access(path, os.W_OK)
    except ValueError:  # no path at all
        return False


def _stat(path: str) -> Stat | None:
    """The stat of the file ``path``; ``None`` for a directory, which is opened to remove it, say,
    and holds nothing to read."""
    try:
        return None if os.path.isdir(path) else stat_of(path)
    except ValueError:  # no path at all: whoever opens it is told
        return None


def _source(path: str) -> tuple[str, Stat] | None:
    """The source file, with its stat, that the bytecode ``path`` in a ``__pycache__`` was made
    from: what a module is that Python imports from its cache, without opening the source."""
    if not path.endswith(".pyc"):
        return None
    try:
        source = source_from_cache(path)
    except (ValueError, NotImplementedError):  # no cached one: the module itself
        return None
    now = _stat(source)
    return None if now is None else (source, now)


@contextmanager
def reading() -> Iterator[Opened]:
    """The files that are opened within it in this process, by any thread, as they are opened."""
    global _hooked
    if not _hooked:
        sys.addaudithook(_event)
        _hooked = True
    opened = Opened()
    _watching.append(opened)
    try:
        yield opened
    finally:
        _watching.remove(opened)


def inputs(opened: Opened) -> dict[str, str | None]:
    """The files of ``opened`` that nothing else identifies, by path, each with what it is now: no
    file of the system or the stack, nothing of Python's packages or of k4opt, no settings or
    caches (what is hidden in the home directory, and ``__pycache__``). A Python module is one as
    any file is: the caller leaves out those it identifies as the evaluator's code. ``None`` for
    one that is another version of it now than when it was first opened, or went: what was read is
    not known. The two are compared with each other, never with the time: the clock of a
    filesystem is coarse, and that of a server another one. Raises the :class:`OSError` of a
    filesystem that cannot say what one is."""
    found: dict[str, str | None] = {}
    for path, first in sorted(opened.read.items()):
        if path.endswith(_NOT_READ) or "/__pycache__/" in path or not unidentified(path):
            continue
        now = identity(path)  # before its stat: the same stat then vouches for it
        found[path] = now if stat_of(path, strict=True) == first else None
    return found


def united(each: Iterable[Mapping[str, str | None]]) -> dict[str, str | None]:
    """The files of all of ``each`` (:func:`inputs`): ``None`` for one that is not the same in
    all that name it."""
    found: dict[str, str | None] = {}
    for files in each:
        for path, then in files.items():
            found[path] = then if found.get(path, then) == then else None
    return found


def unidentified(path: str) -> bool:
    """Whether ``path`` is no file of the system, the stack, Python's packages or k4opt, nor hidden
    in the home directory; a module neither by where its links lead (a prefix that is a link)."""
    apart = (*IGNORED, sys.prefix, sys.base_prefix, *site.getsitepackages())
    apart = (*apart, site.getusersitepackages(), _K4OPT)
    apart = (*apart, *(os.path.realpath(root) for root in apart))
    home = os.path.expanduser("~")
    hidden = tuple(os.path.join(at, ".") for at in (home, os.path.realpath(home)))
    return not any(
        at.startswith(hidden) or below(at, apart) or not undeclared(at)
        for at in ({path, os.path.realpath(path)} if path.endswith((".py", ".so")) else {path})
    )


def below(path: str, roots: Iterable[str]) -> bool:
    """Whether ``path`` is one of ``roots`` or below one."""
    return any(path == root or path.startswith(f"{root.rstrip('/')}/") for root in roots)
