"""What k4opt needs of a batch system, whichever it is (HTCondor, Slurm): a :class:`JobManager`.

A session given a :class:`Batch` (``EvaluationSession.open(workers=Batch(...))``) runs each task
that writes files as a job (:class:`~k4opt.execution.batch._backend.BatchBackend`): the same
portable job a worker process could run (:mod:`k4opt.execution.batch._job`), started by the batch
system in an environment its :class:`~k4opt.software.recipe.Recipe` makes, which every job checks
against the session's software before it runs anything. The coordinator alone decides which task
runs when, which attempt of a task is accepted, and what becomes of a candidate: a batch system
only runs jobs, and says what became of them.

A job manager does four things, each within :attr:`Timing.call` seconds, or raises
:class:`SchedulerError` (a call that cannot be answered in time is stopped, its client process
killed: none is left waiting):

* :meth:`JobManager.submit` a job, tagged with what it runs (:class:`JobTags`): its owner (the
  study), the workspace and task of the candidate, and its attempt, so that it can be found by
  them alone. A submission that raises may have created the job all the same (an answer that
  never came): nothing is known, and the backend finds out by the attempt's tag;
* :meth:`JobManager.query` what became of jobs, by id, from the queue and the history;
* :meth:`JobManager.find` the jobs of an owner, or of one attempt of it, by their tags;
* :meth:`JobManager.remove` jobs, as often as asked.

Its requests are the resources a job needs to run, never anything of what it computes: the
processors its task keeps busy (:attr:`~k4opt.execution._tasks.TaskSpec.cpus`, which the stage's
own definition, part of its signature, says). A batch system's own limits and its environment
never reach a result: a job that does not end as its task does is lost
(:class:`~k4opt.execution.errors.LostError`), run again as a new attempt, and never a verdict on
its candidate.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Protocol

from k4opt.execution.errors import RunError
from k4opt.software.recipe import Recipe


class SchedulerError(RunError):
    """The batch system could not be reached, or did not answer in time, or answered so that
    nothing is known of what was asked: whether a job was submitted, what became of one, or
    whether it was removed."""


@dataclass(frozen=True, slots=True)
class JobTags:
    """What a job runs, by which it is found: its ``owner`` (a study's id, or a session's), the
    ``workspace`` (the candidate's evaluation) and ``task`` (its label) it runs an attempt of, and
    that ``attempt``, unique. Ids alone: no path, no value of anything."""

    owner: str
    workspace: str
    task: str
    attempt: str


@dataclass(frozen=True, slots=True)
class JobRequest:
    """A job to submit: its ``tags``, the ``command`` it runs (which names files and programs, never
    a value of an environment variable), where its output and errors go (``log``) and how many
    processors it keeps busy (``cpus``)."""

    tags: JobTags
    command: tuple[str, ...]
    log: Path
    cpus: int = 1


class JobState(Enum):
    """Where a job is: ``QUEUED`` to run, ``RUNNING``, ``HELD`` (it will not run until someone
    releases it), ``ENDED`` (its command ended, with ``exit_code``), or ``REMOVED`` (by someone, or
    the batch system)."""

    QUEUED = "queued"
    RUNNING = "running"
    HELD = "held"
    ENDED = "ended"
    REMOVED = "removed"


@dataclass(frozen=True, slots=True)
class JobInfo:
    """A job as the batch system says it is: its ``id``, ``tags`` and ``state``, the exit status of
    an ended one (``exit_code``, ``None`` if it was killed by a signal or is not known), how many
    times it started (``starts``: more than once after an eviction), when it last started
    (``started``, seconds since the epoch, ``None`` if never) and why it is held or was removed
    (``reason``)."""

    id: str
    tags: JobTags
    state: JobState
    exit_code: int | None = None
    starts: int = 0
    started: float | None = None
    reason: str | None = None


class JobManager(Protocol):
    """A batch system, as k4opt uses it. Each call returns within ``call_timeout`` seconds, or
    raises :class:`SchedulerError`."""

    @property
    def name(self) -> str: ...

    def submit(self, request: JobRequest) -> str: ...

    def query(self, ids: Collection[str]) -> Mapping[str, JobInfo]: ...

    def find(self, owner: str, attempt: str | None = None) -> list[JobInfo]: ...

    def remove(self, ids: Collection[str]) -> None: ...


@dataclass(frozen=True, slots=True)
class Timing:
    """The clocks of a batch backend, in seconds, kept apart from each other and from those of a
    task (the problem's ``timeout``, enforced in the job; the setup of its worker):

    * ``poll``: between two looks at the jobs;
    * ``patience``: how long the batch system may be unreachable before the jobs under way are
      given up (lost, and run again);
    * ``grace``: how long an ended job's outcome may take to be seen, and a submission whose answer
      never came to be found by its tag, before the attempt is given up; and how long the batch
      system may take to reflect the removal of the owner's jobs, as a session starts or ends;
    * ``overrun``: how long a job may run beyond its task's own time limit (which it enforces
      itself) before it is removed, as one that hangs outside its task (a stalled filesystem).

    How long a job waits in the queue is not limited: waiting is no failure."""

    poll: float = 30.0
    patience: float = 1800.0
    grace: float = 60.0
    overrun: float = 600.0


@dataclass(frozen=True, slots=True)
class Batch:
    """Where a session runs its tasks: as jobs of ``jobs``, at most ``capacity`` at once, each in
    the environment ``recipe`` makes. ``directory`` holds what the session keeps for its jobs
    (the recipe's file, the probe of the session), readable by its owner alone. A lost attempt
    runs again as a new attempt ``retries`` times."""

    jobs: JobManager
    recipe: Recipe
    capacity: int
    directory: Path
    retries: int = 2
    timing: Timing = field(default_factory=Timing)

    def __post_init__(self) -> None:
        if isinstance(self.capacity, bool) or not isinstance(self.capacity, int):
            raise RunError(f"a batch's capacity must be a positive integer, got {self.capacity!r}")
        if self.capacity < 1 or self.retries < 0:
            raise RunError(
                f"a batch's capacity must be positive and its retries at least 0, got "
                f"{self.capacity} and {self.retries}"
            )
