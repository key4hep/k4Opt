"""Exceptions raised by the execution component."""

from __future__ import annotations

from k4opt.errors import K4OptError


class RunError(K4OptError):
    """A candidate cannot be evaluated: its run directory exists, a stage file supplied for it
    is unusable, a worker process cannot be set up, or its geometry cannot be made."""


class ProvenanceError(RunError):
    """What a session evaluates with changed, so a record could not say what was evaluated: a
    file the stages read, what the geometry's external references read, the environment, k4opt's
    code or an evaluator's, or a file a task made, changed since it was identified; or a
    candidate's geometry is not the one the session resolved. Nothing is recorded for the
    candidate, and an optimizer stops: no later record could be trusted either."""


class OwnedError(RunError):
    """Another coordinator works on the run directory, or one that ended without releasing it:
    nothing is evaluated there, which says nothing about the candidate."""


class LostError(RunError):
    """An attempt of a task ended without telling anything about the candidate: the machinery
    that ran it, not the candidate, stopped it. It is never a result: the coordinator runs the
    task again as a new attempt, as often as its backend allows, and an optimizer evaluates the
    candidate again; nothing is recorded for the attempt that was lost. ``cause`` says which
    kind of loss it is, its type rebuilding it from its message alone wherever it is read."""

    cause = "unexplained"


class InfrastructureLossError(LostError):
    """The infrastructure ended the attempt, or lost what it left: a batch system evicted,
    held or removed its job, lost track of it, or never ran it; its outcome is missing or cannot
    be read."""

    cause = "infrastructure"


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
