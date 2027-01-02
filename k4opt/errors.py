"""Exceptions shared by every k4opt component.

Every error raised on purpose by k4opt derives from :class:`K4OptError`, so
callers (and the CLI) can catch one type to report expected failures while
letting genuine bugs propagate. Components define their own subclasses next to
their code (see :mod:`k4opt.geometry.errors`).
"""

from __future__ import annotations

import errno
import os
import shutil
import stat
from pathlib import Path


def is_io_failure(error: OSError) -> bool:
    """Whether ``error`` is the filesystem (or the machine) failing, not a path naming what is
    no file: a path that is not there, leads through a file or a link loop, or names a directory
    says what is there, and so does what :mod:`shutil` refuses of its own accord (copying a file
    onto itself). Anything else (an I/O error, a full disk, a quota, a permission that went with a
    token, a stale handle) says nothing about what the file holds."""
    named = (FileNotFoundError, NotADirectoryError, IsADirectoryError, shutil.Error)
    return not isinstance(error, named) and error.errno != errno.ELOOP


FULL = (errno.ENOSPC, errno.EDQUOT)
"""The errors of a disk that takes no more: it is full, or its user's quota is."""

MACHINE = (
    *FULL,
    errno.EIO,
    *((errno.EREMOTEIO,) if hasattr(errno, "EREMOTEIO") else ()),  # Linux alone has it
    errno.ESTALE,
    errno.ENOTCONN,
    errno.ETIMEDOUT,
    errno.ENOMEM,
)
"""The errors only a machine, its filesystems or its network make, whoever's code met them: also
those are full, an I/O error, a mount that went (AFS, EOS, CVMFS), no answer in time, and no
memory for a new process. A permission is none of them: code may lack one it should not need."""


def _status(path: str | os.PathLike[str], follow: bool) -> os.stat_result | None:
    try:
        return os.stat(path) if follow else os.lstat(path)
    except OSError as exc:
        if is_io_failure(exc):
            raise
        return None
    except ValueError:  # a NUL byte: no path anything could be at
        return None


def is_file(path: str | os.PathLike[str]) -> bool:
    """Whether ``path`` is a file (links followed), as :meth:`pathlib.Path.is_file` says for a
    path that is no file; raises the :class:`OSError` of a filesystem that cannot say
    (:func:`is_io_failure`), which :meth:`~pathlib.Path.is_file` takes for one that is none."""
    status = _status(path, follow=True)
    return status is not None and stat.S_ISREG(status.st_mode)


def is_dir(path: str | os.PathLike[str]) -> bool:
    """Whether ``path`` is a directory (links followed); raises as :func:`is_file` does."""
    status = _status(path, follow=True)
    return status is not None and stat.S_ISDIR(status.st_mode)


def exists(path: str | os.PathLike[str], *, follow: bool = True) -> bool:
    """Whether something is at ``path``: where its links lead (``follow``), or the link itself;
    raises as :func:`is_file` does."""
    return _status(path, follow=follow) is not None


def make_dirs(path: str | os.PathLike[str]) -> None:
    """Make the directory ``path`` and those above it, as ``Path.mkdir(parents=True,
    exist_ok=True)`` does; raises the :class:`OSError` of a filesystem that cannot say whether
    one is there, which that takes for a file in the way (:class:`FileExistsError`, which a
    caller may read as something else that was there first)."""
    try:
        os.makedirs(path)
    except FileExistsError:
        if not is_dir(path):  # a file in the way, or the filesystem's failure: which raises
            raise


def realpath(path: str | os.PathLike[str]) -> str:
    """Where ``path`` leads, its links followed as far as they lead (:func:`os.path.realpath`);
    raises the :class:`OSError` of a filesystem that cannot say, which
    :func:`os.path.realpath` takes for a path that leads nowhere (it tells them apart with
    ``ALLOW_MISSING``, which k4opt's least Python, 3.13.4, has)."""
    try:
        return os.path.realpath(path, strict=os.path.ALLOW_MISSING)
    except OSError as exc:
        if is_io_failure(exc):
            raise
        return os.path.realpath(path)  # a link loop: as far as it leads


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


class EvaluationContractError(K4OptError):
    """A request, measurement or result violates the evaluation contract: an object constructed
    with an invalid value (a NaN measurement, a duplicate metric, a blank name, a wrong type), or a
    class that does not measure as the problem says. The message names the offending field."""


class CandidateRejected(K4OptError):  # noqa: N818 - names the outcome ``rejected``
    """A measurement's ``check()`` rejected the candidate of the request: it cannot be measured, so
    nothing of it is created or run, and whatever proposed it (an optimizer) is told it was
    rejected and goes on."""


# --- what ends the measurement of a candidate: also what reads its files raises it --------------


class Verdict(BaseException):
    """What an evaluator raises to end its evaluation without a usable result.

    Not an :class:`Exception`, so that an ``except Exception`` around a fit, say, cannot take the
    evaluator's verdict (or a file that cannot be read) for a failed fit and go on.
    """


class EvaluationFailed(Verdict):
    """Raised by an evaluator (or a reading helper) when the execution failed.

    ``k4opt`` turns it into a ``failed`` result whose message is the text of the exception, so
    an evaluator can stop at the first problem instead of building the result by hand.
    """


class ReaderUnavailable(EvaluationFailed):
    """The software that reads EDM4hep files (the Key4hep ``podio``) cannot be loaded where the
    evaluation runs. It says nothing about a file, nor about the candidate whose file it is:
    ``k4opt`` takes it for the environment's failure, its attempt lost and run again, never for a
    result, also where a measurement caught it and raised its own error or said it is invalid or
    inconclusive."""


class FileUnread(EvaluationFailed):
    """k4opt could not read the file ``path``: the Key4hep reader raised, the file ended before
    the events it records, or a result of another measurement cannot be read or is no JSON. A
    measurement that lets it, or what it raises from it or while handling it (its own error, or
    invalid or inconclusive), end its ``measure()`` gets that result only after ``k4opt`` asked
    the filesystem: where the file's bytes cannot be read, or are other bytes than its task
    made, the filesystem failed the reader, and the attempt is lost and run again."""

    def __init__(self, message: str, path: Path | None = None) -> None:
        super().__init__(message)
        self.path = path

    def __reduce__(self) -> tuple[type[FileUnread], tuple[str, Path | None]]:
        return type(self), (str(self), self.path)
