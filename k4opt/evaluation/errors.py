"""Exceptions raised by the evaluation component."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from k4opt.errors import K4OptError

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
    created without arguments, or the object lacks ``name``, ``version`` or ``evaluate``.
    """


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
    ``failed`` result. An evaluator that reads with :mod:`k4opt.evaluation.edm4hep` gets it as
    the :class:`EvaluationFailed` it is."""


class FileUnread(EvaluationFailed):
    """k4opt's EDM4hep reader could not read the file ``path``: the Key4hep reader raised, or the
    file ended before the events it records. An evaluator that reads with
    :mod:`k4opt.evaluation.edm4hep` gets it as the :class:`EvaluationFailed` it is, and may let it
    end the evaluation as ``failed``. Before ``k4opt`` records that, it asks the filesystem: where
    the file's bytes cannot be read, or are other bytes than its task made, the filesystem failed
    the reader, and the attempt is lost and run again, never ``failed``. An evaluator that raises
    its own :class:`EvaluationFailed` (or :class:`EvaluationInvalid`) from it, or while handling
    it, is asked about alike: only an evaluator's own verdicts are its own."""

    def __init__(self, message: str, path: Path | None = None) -> None:
        super().__init__(message)
        self.path = path

    def __reduce__(self) -> tuple[type[FileUnread], tuple[str, Path | None]]:
        return type(self), (str(self), self.path)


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
