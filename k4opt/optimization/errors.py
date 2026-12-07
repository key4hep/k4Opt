"""Exceptions raised by the optimization component."""

from __future__ import annotations

from k4opt.errors import ConfigError, K4OptError


class OptimizationError(K4OptError):
    """A study cannot start, resume or go on.

    Its directory is in use or is not a study, a resumed study no longer matches what it was
    made with, a trial broke the evaluation contract, or its record failed validation. The
    message says what to do; the study directory is left as it was.
    """


class RecordUnavailable(OptimizationError):  # noqa: N818 - says what it is, as its siblings
    """A trial's record cannot be read where it is, for the filesystem's reasons (an I/O error, a
    stale handle, a permission that went with a token): nothing is known of it, neither that it
    holds nor that it does not. A trial whose record cannot be read as it is kept stays running:
    a resume keeps it with its record once it can be read, without evaluating it again."""


class StudyConfigError(ConfigError):
    """A study file or document is unreadable, malformed or violates the schema.

    The message starts with the location of the offending value inside the document
    (``optimization.inner.trials``), preceded by the file path when the document was loaded from
    a file, and followed by the file it came from when that is another (an ``!include``).
    """
