"""Exceptions raised by the geometry component.

All derive from :class:`GeometryError`, itself a :class:`~k4opt.errors.K4OptError`.
"""

from __future__ import annotations

import errno
import shutil
from collections.abc import Sequence
from typing import TYPE_CHECKING

from k4opt.errors import K4OptError

if TYPE_CHECKING:  # pragma: no cover - typing only
    from k4opt.geometry.discovery import Parameter


class GeometryError(K4OptError):
    """Base class for all errors raised by the geometry component."""


class SourceError(GeometryError):
    """The geometry root or compact entry point is invalid."""


class GeometryIOError(GeometryError):
    """The filesystem failed the geometry component: a file that is there could not be read, or
    the snapshot could not be written (an I/O error, a full disk, a permission that went with a
    token, a stale handle). It says nothing about what the geometry holds, nor about the values
    it was given: whoever evaluates a candidate takes it for the machine's failure, never the
    candidate's. Raised as one of its two kinds, which are also what the same step raises for a
    geometry that is wrong: :class:`IncludeIOError` and :class:`MaterializationIOError`."""


def is_io_failure(error: OSError) -> bool:
    """Whether ``error`` is the filesystem failing, not the geometry naming what is no file: a
    path that is not there, leads through a file or a link loop, or names a directory is what
    the geometry (or whoever placed its output) wrote, and so is what :mod:`shutil` refuses of
    its own accord (copying a file onto itself)."""
    named = (FileNotFoundError, NotADirectoryError, IsADirectoryError, shutil.Error)
    return not isinstance(error, named) and error.errno != errno.ELOOP


class IncludeError(GeometryError):
    """A local XML include cannot be resolved safely (missing, escaping, unreadable)."""


class IncludeIOError(IncludeError, GeometryIOError):
    """A file of the geometry is there and cannot be read now: the filesystem's failure."""


class TargetError(GeometryError):
    """Base class for problems with override targets.

    When several overrides fail at once, a plain :class:`TargetError` is raised
    whose ``errors`` attribute lists the individual failures.
    """

    def __init__(self, message: str, errors: Sequence[TargetError] = ()) -> None:
        super().__init__(message)
        self.errors: tuple[TargetError, ...] = tuple(errors)


class InvalidTargetError(TargetError):
    """A target reference does not follow the reference grammar."""


class UnknownTargetError(TargetError):
    """A syntactically valid target does not exist in the discovered catalog."""


class AmbiguousTargetError(TargetError):
    """A target matches more than one attribute and needs a ``file`` discriminator."""

    def __init__(self, message: str, candidates: Sequence[Parameter] = ()) -> None:
        super().__init__(message)
        self.candidates: tuple[Parameter, ...] = tuple(candidates)


class DuplicateTargetError(TargetError):
    """Two overrides select the same underlying XML attribute."""


class MaterializationError(GeometryError):
    """Creating the modified geometry snapshot failed; nothing was written."""


class MaterializationIOError(MaterializationError, GeometryIOError):
    """The snapshot could not be made because the filesystem failed: a file could not be copied,
    read back or written, or the snapshot put in place; nothing was written."""
