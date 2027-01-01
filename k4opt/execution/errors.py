"""Exceptions raised by the execution component."""

from __future__ import annotations

from typing import ClassVar

from k4opt.errors import ConfigError, K4OptError
from k4opt.geometry.errors import GeometryIOError


class ProblemConfigError(ConfigError):
    """A problem file or document is unreadable, malformed or violates the schema.

    The message starts with the location of the offending value inside the document
    (``parameters[0].range``), preceded by the file path when the document was loaded
    from a file.
    """


class CandidateError(K4OptError):
    """A candidate does not fit the problem it is evaluated for.

    The message names the offending parameter(s).
    """


class RunError(K4OptError):
    """A candidate cannot be evaluated: its run directory exists, a worker process cannot be set
    up, or its geometry cannot be made."""


class ProvenanceError(RunError):
    """What a session evaluates with changed, so a record could not say what was evaluated: a
    file the stages read, what the geometry's external references read, the environment, k4opt's
    code or an evaluator's, or a file a task made, changed since it was identified; or a
    candidate's geometry is not the one the session resolved. Nothing is recorded for the
    candidate, and an optimizer stops: no later record could be trusted either."""


class ChangedError(ProvenanceError):
    """What every candidate of the session is evaluated with changed since the session opened: the
    software, k4opt's or an evaluator's code, a program, a file the problem names or one that
    earlier candidates read. It says nothing about the candidate under way. A session that opens
    later finds the change before it evaluates anything."""


class OwnedError(RunError):
    """Another coordinator works on the run directory, or one that ended without releasing it:
    nothing is evaluated there, which says nothing about the candidate."""


class LostError(RunError):
    """An attempt of a task ended without telling anything about the candidate: the machinery
    that ran it, not the candidate, stopped it. It is never a result: the coordinator runs the
    task again as a new attempt, as often as its backend allows, and an optimizer evaluates the
    candidate again; nothing is recorded for the attempt that was lost. ``cause`` says which
    kind of loss it is, its type rebuilding it from its message alone wherever it is read. One
    that is ``final`` would happen to every new attempt: the task is not run again, and whoever
    evaluates candidates stops until a person changed something (an optimizer stops its study,
    the trial still to be evaluated)."""

    cause = "unexplained"
    final: ClassVar[bool] = False


class InfrastructureLossError(LostError):
    """The infrastructure ended the attempt, or lost what it left: a batch system evicted,
    held or removed its job, lost track of it, or never ran it; its outcome is missing or cannot
    be read."""

    cause = "infrastructure"


class ResourceLossError(InfrastructureLossError):
    """The batch system ended the attempt's job because it went beyond a limit of the batch
    system's own (its memory, its scratch disk, its run time), as the batch system said, never as
    guessed from how the job ended. It says nothing about the candidate: a limit the execution
    profile sets is no part of what is evaluated. It is final: the job of every new attempt
    would ask for no more."""

    cause = "resources"
    final = True


class RefusedLossError(InfrastructureLossError):
    """The batch system does not take the attempt's job as it is asked for, or says it will never
    start it: an account, a partition or a limit of the site, which the execution profile decides.
    It is final: the job of every new attempt would be refused too."""

    cause = "refused"
    final = True


class UnexplainedLossError(LostError):
    """Something k4opt did not cause and cannot attribute ended the attempt: its worker process
    or the program it ran was killed from outside (SIGKILL, often the kernel short of memory,
    SIGTERM, SIGHUP), or stopped answering. No evidence against the candidate."""

    cause = "unexplained"


class EnvironmentLossError(LostError):
    """The attempt never ran: where it was to run does not run the session's software (another
    environment, a recipe that failed there), so its worker refused it."""

    cause = "environment"


class UnfencedLossError(InfrastructureLossError):
    """The run directory cannot be written (its filesystem fails), so what the coordinator keeps
    of an attempt there could not be kept: an attempt that was lost could not be given up in its
    outcome file, or one could not be claimed or its job written, or the outcome of one that
    ended, the attempt accepted or the candidate's record could not be written. None of it says
    anything about the candidate. The task is not tried again as a new attempt, which would
    write where nothing can be written: its candidate stops, without a record, and whoever
    evaluates candidates stops asking for more until a person looked (an optimizer stops its
    study, the trial still to be evaluated)."""

    final = True


def as_loss(error: Exception, where: str) -> Exception:
    """What ``error``, raised by k4opt's own work around a candidate (never by the problem's
    code: a measurement's ``measure()``, its ``check()``), is: the loss it stands for, or itself.

    The one rule every boundary of the execution applies, so that no failure of the machine is
    ever taken for a verdict on the candidate: a loss stays one; the filesystem or the machine
    failing k4opt's work (an :class:`OSError`, a :class:`~k4opt.geometry.GeometryIOError`) is an
    :class:`InfrastructureLossError` (what fails its EDM4hep reader is told apart where it reads,
    ``inspected``). Anything else is what it is. ``where`` says whose work it was (a task's label,
    the record of a candidate)."""
    if isinstance(error, LostError):
        return error
    if isinstance(error, GeometryIOError):
        return InfrastructureLossError(f"{where}: {error}")
    if isinstance(error, OSError):
        said = error.strerror or str(error)
        return InfrastructureLossError(
            f"{where}: {said}" + (f" ({error.filename})" if error.filename else "")
        )
    return error
