"""Exceptions shared by every k4opt component.

Every error raised on purpose by k4opt derives from :class:`K4OptError`, so
callers (and the CLI) can catch one type to report expected failures while
letting genuine bugs propagate. Components define their own subclasses next to
their code (see :mod:`k4opt.geometry.errors`).
"""

from __future__ import annotations

import errno
import shutil


def is_io_failure(error: OSError) -> bool:
    """Whether ``error`` is the filesystem (or the machine) failing, not a path naming what is
    no file: a path that is not there, leads through a file or a link loop, or names a directory
    says what is there, and so does what :mod:`shutil` refuses of its own accord (copying a file
    onto itself). Anything else (an I/O error, a full disk, a quota, a permission that went with a
    token, a stale handle) says nothing about what the file holds."""
    named = (FileNotFoundError, NotADirectoryError, IsADirectoryError, shutil.Error)
    return not isinstance(error, named) and error.errno != errno.ELOOP


class K4OptError(Exception):
    """Base class for all k4opt errors."""


class ConfigError(K4OptError):
    """A YAML configuration file is malformed or references missing paths.

    ``path`` is the place of the offending value in the document (``samples.pi0.simulation``),
    when one is known, so that a loader can name the file of a composed document it came from."""

    path: str | None = None


class CodeLoadError(K4OptError):
    """A class of the user's code named as ``FILE.py:Class`` or ``package.module:Class`` cannot be
    loaded, or is not known to run the source it is identified by (:mod:`k4opt.usercode`)."""


class XmlError(K4OptError):
    """An XML file cannot be read, or an edit of one cannot be made as it is asked
    (:mod:`k4opt.xmlio`)."""
