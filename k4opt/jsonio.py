"""Publish complete files (JSON records, exports) atomically: without replacing an existing
destination (:func:`publish`), or replacing it whole (:func:`replace`); and make a new entry of a
directory durable (:func:`sync_directory`)."""

from __future__ import annotations

import contextlib
import errno
import json
import os
import secrets
from pathlib import Path


def write_json(path: Path, value: object) -> None:
    """Serialize ``value`` as indented JSON and :func:`publish` it at ``path``.

    Serialization finishes before anything is written, so a value that cannot be serialized
    leaves no file. Filesystem and serialization errors propagate to the component that owns the
    file.
    """
    publish(path, json.dumps(value, indent=2, allow_nan=False) + "\n")


def compact(value: object) -> str:
    """``value`` as JSON on one line, each number with all its digits."""
    return json.dumps(value, separators=(",", ":"), allow_nan=False)


PRIVATE = 0o600
"""The permissions of a file only its owner may read (``private``)."""


def _staged(path: Path, text: str | bytes, private: bool = False) -> Path:
    """``text`` (UTF-8, or the bytes as they are) in a new hidden sibling of ``path``, flushed to
    disk and closed; readable by its owner alone if ``private``, from the moment it exists."""
    staged = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    # exclusive, so never another writer's file
    descriptor = os.open(
        staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL, PRIVATE if private else 0o666
    )
    handle = os.fdopen(descriptor, "wb")
    try:
        with handle:
            handle.write(text.encode() if isinstance(text, str) else text)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        with contextlib.suppress(OSError):  # what failed the write is what is said
            staged.unlink(missing_ok=True)
        raise
    return staged


def publish(path: Path, text: str | bytes, private: bool = False) -> None:
    """Write ``text`` (UTF-8, or the bytes as they are) into a hidden temporary sibling, then
    publish it with an exclusive hard link.

    Writing, flushing to disk (fsync) and closing finish before the destination becomes visible.
    Without the fsync, EOS shows the destination of a hard link to unsynced bytes as empty for a
    moment, so a reader that reads it at once gets nothing (measured: 5 of 1500). Both a failed
    write and a destination created concurrently leave that destination intact, and an existing
    destination is never replaced (:class:`FileExistsError`). The sibling shares the
    destination's directory, since AFS and EOS refuse hard links between directories, and gets
    the permissions of an ordinary new file, or only its owner's if ``private``. Filesystem errors
    propagate to the caller.

    It is the one way k4opt creates a file that only one process may create, from whichever
    machine (a claim, a lock, an outcome): the link is exclusive across machines on AFS and EOS
    alike, where ``O_EXCL`` is not on AFS (measured on CERN's batch nodes: every one of seven
    machines created the same file). EOS may answer the link that loses with ``EIO`` instead of
    ``EEXIST``: an ``EIO`` is then decided by what is there (:func:`_linked`).
    """
    staged = _staged(path, text, private)
    try:
        try:
            os.link(staged, path)
        except OSError as exc:
            if exc.errno != errno.EIO or not _linked(staged, path, exc):
                raise
    finally:
        _discard(staged)


def _discard(staged: Path) -> None:
    """Remove the staged file, if it can be: one left behind is a hidden file nobody reads, and
    never a reason to say that what was published, or replaced, was not."""
    with contextlib.suppress(OSError):
        staged.unlink(missing_ok=True)


def _linked(staged: Path, path: Path, error: OSError) -> bool:
    """Whether a link of ``staged`` to ``path`` that answered ``error`` (``EIO``) made it after
    all: ``path`` is the very file ``staged`` is (EOS and AFS give both names of a hard link one
    inode). :class:`FileExistsError` if ``path`` is any other file, whatever it holds: the link
    lost, and equal bytes are another writer's all the same. ``error`` again if nothing can be
    said (``path`` is not there, or cannot be looked at)."""
    try:
        made, ours = os.lstat(path), os.lstat(staged)  # a link to it is another's
    except OSError:
        raise error from None
    if (made.st_dev, made.st_ino) == (ours.st_dev, ours.st_ino):
        return True
    raise FileExistsError(errno.EEXIST, "published by another", str(path)) from error


def replace(path: Path, text: str | bytes, private: bool = False) -> None:
    """Write ``text`` (UTF-8, or the bytes as they are) as :func:`publish` does, then move it over
    ``path``, which may exist.

    A reader of ``path`` sees the file before or after, whole, never a part of either: the rename
    is atomic within the directory (also on EOS and AFS), and the bytes are on disk before it. A
    failed write leaves ``path`` as it was. Concurrent writers are the caller's to keep apart: the
    last rename wins. ``private`` as for :func:`publish`. Filesystem errors propagate to the
    caller.
    """
    staged = _staged(path, text, private)
    try:
        os.replace(staged, path)
    finally:
        _discard(staged)


UNSUPPORTED = frozenset({errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS})
"""What ``fsync`` of a directory gives where the filesystem cannot sync one at all (POSIX:
``EINVAL`` for a file that does not support synchronization): nothing is lost by it."""


def sync_directory(directory: Path) -> None:
    """Make the entries just created, renamed or removed in ``directory`` durable: fsync of the
    directory, which local filesystems, AFS and EOS all accept (measured on lxplus). A
    filesystem that cannot sync a directory at all (:data:`UNSUPPORTED`) is no error; any other
    failure, to open the directory or to sync it (``EIO``, ``ENOSPC``, ``EDQUOT``), means the
    entries may not be durable, and raises :class:`OSError`, so that nothing is built on them."""
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    except OSError as exc:
        if exc.errno not in UNSUPPORTED:
            raise
    finally:
        os.close(descriptor)
