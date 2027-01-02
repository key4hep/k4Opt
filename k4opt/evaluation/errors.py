"""Exceptions raised by the evaluation component."""

from __future__ import annotations

from typing import TYPE_CHECKING

from k4opt.errors import EvaluationFailed as EvaluationFailed
from k4opt.errors import FileUnread as FileUnread
from k4opt.errors import K4OptError
from k4opt.errors import ReaderUnavailable as ReaderUnavailable
from k4opt.errors import Verdict as Verdict

if TYPE_CHECKING:
    from k4opt.evaluation.results import Returned


class EvaluationContractError(K4OptError):
    """A request, measurement or result violates the evaluation contract.

    Raised when such an object is constructed with an invalid value (a NaN measurement,
    a duplicate metric, a blank name, a wrong type). The message names the offending field.
    """


class EvaluatorLoadError(K4OptError):
    """An evaluator named as ``FILE.py:Class`` or ``module:Class`` cannot be loaded.

    The file or module is missing or fails to import, the class is not there, it cannot be
    created without arguments, or the object lacks ``evaluate``.
    """


class EvaluationInvalid(Verdict):
    """Raised by an evaluator when the evaluation ran but its result is not usable.

    ``k4opt`` turns it into an ``invalid`` result whose message is the text of the exception and
    which keeps what ``result`` holds: anything ``evaluate`` may return.
    """

    def __init__(self, message: str, result: Returned | None = None) -> None:
        super().__init__(message)
        self.result = result


class CandidateRejected(K4OptError):  # noqa: N818 - names the outcome ``rejected``
    """Raised by an evaluator's ``check()`` to reject the candidate of the request.

    The candidate breaks a requirement the evaluator states on its own request (a cell size its
    readout cannot have, say): it cannot be evaluated, so nothing of it is created or run, and
    whatever proposed it (an optimizer) is told it was rejected and goes on. Raised anywhere
    else (``evaluate()``, an evaluator's ``__init__``), it breaks the contract: a candidate is
    rejected before anything of it runs, or not at all.
    """
