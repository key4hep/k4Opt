"""Files by content: the SHA-256 of a file, hashed once per version of it.

A version is told apart from a rewritten one, on the filesystem that took it, by its ``stat``: its
size, times and inode (:data:`Stat`). The stats are machine-specific and never recorded. The hashes
this process took (:func:`known`) can be handed to another process on the same machine
(:func:`learn`), so that a worker does not read again what its coordinator already read.

A file may also be one of an XRootD server, given by its URL (:mod:`k4opt.xrootd`): its version is
told by what the server says of the same, to the second and not all of it on every server. So a
rewritten one may look the same, and what relies on its content reads it again (``fresh``).

Shared by the components that identify files: the execution (what a candidate reads and makes)
and the software (what a local build installed).
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterable
from pathlib import Path

from k4opt import xrootd
from k4opt.errors import is_io_failure
from k4opt.frozen import Json

type Stat = tuple[int, int, int, int]
"""What tells a file apart from a rewritten one: its size, mtime, ctime and inode."""

type Known = tuple[tuple[str, Stat, str], ...]
"""Hashes taken: each file's path, its stat when it was hashed and its SHA-256."""

_HASHES: dict[tuple[str, Stat], str] = {}
"""The SHA-256 of each version of a file this process read, by its path and stat. Not bounded: a
session checks every file it identified before each candidate, so a bound smaller than their number
would hash each of them every time; an entry is a few hundred bytes per version of a file."""


def stat_of(path: str | os.PathLike[str], strict: bool = False) -> Stat | None:
    """The :data:`Stat` of the file at ``path`` (links followed); ``None`` if there is none. With
    ``strict``, raises the :class:`OSError` of a filesystem that cannot say
    (:func:`k4opt.errors.is_io_failure`), which is otherwise taken for no file."""
    try:
        return _stat(os.fspath(path))
    except OSError as exc:
        if strict and is_io_failure(exc):
            raise
        return None


def _stat(name: str) -> Stat:
    if xrootd.is_url(name):
        return xrootd.version(name)
    status = os.stat(name)
    return (status.st_size, status.st_mtime_ns, status.st_ctime_ns, status.st_ino)


def sha256_of(path: str | os.PathLike[str], stat: Stat | None = None) -> str:
    """SHA-256 of the file at ``path``, whose stat is ``stat`` (taken now if ``None``): read once
    per version of the file in this process. A changed file is hashed again: writing to a file or
    replacing it changes its ctime or inode even if the content keeps its size and its mtime is
    restored. The kernel stamps ctime with a coarse clock (milliseconds), so a file rewritten within
    the same tick as it was hashed is not told apart. Raises :class:`OSError`."""
    name = os.fspath(path)
    if stat is None:
        stat = _stat(name)
    found = _HASHES.get((name, stat))
    if found is None:
        found = _HASHES[(name, stat)] = _read(name)
    return found


def read_sha256(path: str | os.PathLike[str]) -> str:
    """SHA-256 of the file at ``path``, read now and kept nowhere: for a file whose stat cannot
    vouch for its content (one changed within the kernel clock's last tick). Raises
    :class:`OSError`."""
    return _read(os.fspath(path))


def _read(name: str) -> str:
    """SHA-256 of the file ``name``, read now."""
    if xrootd.is_url(name):
        return xrootd.sha256(name)
    digest = hashlib.sha256()
    with Path(name).open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def file_identity(path: xrootd.Place, fresh: bool = False) -> dict[str, Json]:
    """``bytes`` and ``sha256`` of the file at ``path``; raises :class:`OSError`: a
    :class:`FileNotFoundError` (or :class:`NotADirectoryError`, :class:`IsADirectoryError`) where
    there is no file, the filesystem's own where it cannot say (:func:`k4opt.errors.is_io_failure`).
    With ``fresh``, its content is read now, whatever its stat says (:func:`read_sha256`)."""
    stat = _stat(os.fspath(path))
    return {"bytes": stat[0], "sha256": read_sha256(path) if fresh else sha256_of(path, stat)}


def readable_identity(path: xrootd.Place, fresh: bool = False) -> dict[str, Json] | None:
    """:func:`file_identity`, or ``None`` where there is no file to read (none there, a directory,
    a link loop): whatever reads it reports that. Raises the :class:`OSError` of a filesystem that
    cannot say what is there (an I/O error, a stale handle, a permission that went with a token,
    :func:`k4opt.errors.is_io_failure`): that is no file that changed or went, and the caller's
    boundary takes it for the machine's failure."""
    try:
        return file_identity(path, fresh)
    except OSError as exc:
        if is_io_failure(exc):
            raise
        return None


def known() -> Known:
    """Every hash this process took, for :func:`learn` in another process on this machine."""
    return tuple((name, stat, sha256) for (name, stat), sha256 in _HASHES.items())


def learn(hashes: Iterable[tuple[str, Stat, str]]) -> None:
    """Take ``hashes`` (:func:`known` of another process on this machine) as this process's own:
    a file with the same path and stat is the same version of it."""
    for name, (size, mtime_ns, ctime_ns, inode), sha256 in hashes:
        _HASHES[(name, (size, mtime_ns, ctime_ns, inode))] = sha256
