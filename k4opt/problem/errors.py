"""Exceptions raised by the problem component."""

from __future__ import annotations

from k4opt.errors import K4OptError
from k4opt.execution.errors import ProblemConfigError

__all__ = ["CandidateError", "ProblemConfigError"]


class CandidateError(K4OptError):
    """A candidate does not fit the problem it is evaluated for.

    The message names the offending parameter(s).
    """
