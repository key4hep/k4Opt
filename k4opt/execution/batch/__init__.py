"""What k4opt needs of a batch system, whichever it is (HTCondor, Slurm): a :class:`JobManager`,
and, to configure and check it from a profile, a :class:`Scheduler`.

A session given a :class:`Batch` (``EvaluationSession.open(workers=Batch(...))``) runs each task
that writes files as a job (:class:`~k4opt.execution.batch._backend.BatchBackend`): the same
portable job a worker process could run (:mod:`k4opt.execution.batch._job`), started by the batch
system in an environment its :class:`~k4opt.software.recipe.Recipe` makes, which every job checks
against the session's software before it runs anything. The coordinator alone decides which task
runs when, which attempt of a task is accepted, and what becomes of a candidate: a batch system
only runs jobs, and says what became of them.

A job manager does four things, each within its own bounded time, or raises
:class:`SchedulerError` (a call that cannot be answered in time is stopped, its client process
killed: none is left waiting):

* :meth:`JobManager.submit` a job, tagged with what it runs (:class:`JobTags`): its owner (the
  study), the workspace and task of the candidate, and its attempt, so that it can be found by
  them alone. A submission that raises may have created the job all the same (an answer that
  never came): nothing is known, and the backend finds out by the attempt's tag; unless it raises
  :class:`SubmissionRefusedError`, by which the batch system said that it took none, or
  :class:`NotSubmittedError`, for a submission that was never asked for;
* :meth:`JobManager.query` what became of jobs, by id: from the queue, then, for those no longer
  in it, from the history;
* :meth:`JobManager.find` the live jobs of an owner (queued, running or held: the queue alone;
  one being removed is live until the batch system no longer lists it, since what it runs may
  not have stopped yet), or every job of one attempt of it, in the queue and the history;
* :meth:`JobManager.remove` jobs, as often as asked.

A job neither the queue nor the history knows is unknown, never ended: the backend waits for it
as for a batch system that cannot be reached.

Its requests are the resources a job needs to run, never anything of what it computes: the
processors its task keeps busy (:attr:`~k4opt.execution._tasks.TaskSpec.cpus`, which the stage's
own definition, part of its signature, says), and the memory and scratch disk of a
:class:`Batch`. A batch system's own limits and its environment never reach a result: a job that
does not end as its task does is lost (:class:`~k4opt.execution.errors.LostError`), run again as
a new attempt or, where the same would happen again (a limit the job exceeded,
:attr:`JobInfo.exceeded`), stops what evaluates the candidate until a person changed the limit:
never a verdict on the candidate.

Which batch system a manager submits to is :attr:`JobManager.where`, which
:func:`manager_for` turns into a manager again: a study keeps where it submitted, so that a
session that resumes it elsewhere removes the jobs a coordinator that died left there first.
"""

from __future__ import annotations

import importlib
import time
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Literal, Protocol

from k4opt.execution.errors import RunError
from k4opt.software.recipe import Recipe


class SchedulerError(RunError):
    """The batch system could not be reached, or did not answer in time, or answered so that
    nothing is known of what was asked: whether a job was submitted, what became of one, or
    whether it was removed."""


class SubmissionRefusedError(SchedulerError):
    """The batch system answered a submission, and took no job: none is there. ``passes`` if it
    may take the same job later, once others ended (a limit on how many jobs a person may have);
    if not, it never will, as the execution profile asks for it; ``None`` if it does not say
    which of the two."""

    def __init__(self, message: str, *, passes: bool | None) -> None:
        super().__init__(message)
        self.passes = passes


class NotSubmittedError(SchedulerError):
    """The batch system was not asked for the job, since what a submission needs first (a
    credential, a directory) could not be had: no job of it is there, and it may be asked for
    later."""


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
    a value of an environment variable), where its output and errors go (``log``: the command
    writes it itself, in the attempt's directory), how many processors it keeps busy (``cpus``),
    and the ``memory`` and scratch ``disk`` it asks for, in bytes (``None``: what the batch system
    gives by default). ``runtime`` is the most it needs to run, in seconds, where that is known to
    be short (a check, not a task): a batch system may start such a job sooner; ``None`` for the
    run time the batch system's settings give every job."""

    tags: JobTags
    command: tuple[str, ...]
    log: Path
    cpus: int = 1
    memory: int | None = None
    disk: int | None = None
    runtime: float | None = None


class JobState(Enum):
    """Where a job is: ``QUEUED`` to run, ``RUNNING``, ``HELD`` (it will not run until someone
    releases it), ``ENDED`` (its command ended, with ``exit_code``), or ``REMOVED`` (by someone, or
    the batch system)."""

    QUEUED = "queued"
    RUNNING = "running"
    HELD = "held"
    ENDED = "ended"
    REMOVED = "removed"


type Exceeded = Literal["memory", "disk", "runtime"]
"""A limit of the batch system a job went beyond: its memory, its scratch disk, its run time."""


@dataclass(frozen=True, slots=True)
class JobInfo:
    """A job as the batch system says it is: its ``id``, ``tags`` and ``state``, the exit status of
    an ended one (``exit_code``, ``None`` if it was killed by a signal or is not known), how many
    times it started (``starts``: more than once after an eviction), when it last started
    (``started``, seconds since the epoch, ``None`` if never), why it is held or was removed, or
    waits for something else than its turn (``reason``), the machine it runs or last ran on
    (``host``), the memory it was given and the most it used (``memory``, ``peak``, bytes), which
    of its limits the batch system says it exceeded, if it held or removed it for that
    (``exceeded``: from the batch system's own codes, never guessed from how the job ended), and
    whether the batch system says that it will never start it as it was asked for
    (``refused``)."""

    id: str
    tags: JobTags
    state: JobState
    exit_code: int | None = None
    starts: int = 0
    started: float | None = None
    reason: str | None = None
    host: str | None = None
    memory: int | None = None
    peak: int | None = None
    exceeded: Exceeded | None = None
    refused: bool = False


class JobManager(Protocol):
    """A batch system, as k4opt uses it. Each call returns in a bounded time, or raises
    :class:`SchedulerError`.

    ``where`` says which batch system it is (its ``kind`` and what reaches it again: its scheduler,
    the user): :func:`manager_for` makes a manager of it. ``runtime`` is the most a job may run
    there, in seconds (``None``: no limit k4opt knows of). :meth:`unreachable` says why the
    machines that run its jobs would not see paths this machine sees (a filesystem of this
    machine's own), if they would not. :meth:`close` ends what it keeps open; a later call opens it
    again."""

    @property
    def name(self) -> str: ...

    @property
    def where(self) -> Mapping[str, str]: ...

    @property
    def runtime(self) -> float | None: ...

    def submit(self, request: JobRequest) -> str: ...

    def query(self, ids: Collection[str]) -> Mapping[str, JobInfo]: ...

    def find(self, owner: str, attempt: str | None = None) -> list[JobInfo]: ...

    def remove(self, ids: Collection[str]) -> None: ...

    def unreachable(self, paths: Collection[Path]) -> list[str]: ...

    def longer(self, seconds: float) -> str | None:
        """How its settings give a job ``seconds`` to run, in words for a message (which run
        time to choose), ``None`` if it cannot say."""
        ...

    def close(self) -> None: ...


LAUNCH_NAME = "launch.json"
"""The file of a study's directory that holds what the command that started it settled to run
on a batch system (its environment, where its code was copied): operational, no part of the
study, read by a resume so that it runs on what the study was started with."""

SCHEDULERS_NAME = "schedulers.json"
"""The file of a study's directory that says which batch systems it submitted jobs to
(:mod:`k4opt.execution.batch._schedulers`): operational, no part of the study."""

_LIVE = (JobState.QUEUED, JobState.RUNNING, JobState.HELD)


def remove_owned(
    jobs: JobManager,
    owner: str,
    timing: Timing,
    keep: Collection[str | None] = (),
    clock: Any = time,
) -> None:
    """Remove every job of ``owner`` on ``jobs`` but those of ``keep`` still queued, running or
    held, and confirm that none is any more: looked for again, at least three times, and for
    :attr:`Timing.grace` at least, since a batch system reflects a removal (and answers at all)
    only after a while. Raises :class:`SchedulerError` if one is still there after that, or the
    batch system could not be asked. ``clock`` is what it reads the time from and waits with
    (``monotonic``, ``sleep``): the caller's, where the caller keeps one of its own."""
    deadline, looked = clock.monotonic() + timing.grace, 0
    while True:
        try:
            live = [job.id for job in jobs.find(owner) if job.id not in keep and job.state in _LIVE]
            if not live:
                return
            jobs.remove(live)
            asked: SchedulerError | None = None
        except SchedulerError as exc:
            asked = exc
        looked += 1
        if looked >= 3 and clock.monotonic() >= deadline:
            if asked is not None:
                raise asked
            raise SchedulerError(
                f"jobs of {owner} are still there {timing.grace:g} s after they were removed"
            )
        clock.sleep(min(timing.poll, 1.0))


type Factory = Callable[[Mapping[str, str]], JobManager]
"""What makes a job manager of the batch system a :attr:`JobManager.where` names."""

_FACTORIES: dict[str, Factory] = {}

_KNOWN = {
    "htcondor": "k4opt.execution.batch.htcondor",
    "slurm": "k4opt.execution.batch.slurm",
}
"""The modules of the kinds of batch system k4opt knows, by kind, imported when first needed:
none of them is imported with k4opt. Each registers its manager (:func:`register_manager`) and
holds its :class:`Scheduler` as ``SCHEDULER``."""


def kinds() -> tuple[str, ...]:
    """The kinds of batch system k4opt knows: what a batch profile's ``backend`` may say."""
    return tuple(_KNOWN)


@dataclass(frozen=True, slots=True)
class Scheduler:
    """What k4opt knows of one kind of batch system beyond its :class:`JobManager`: how an
    execution profile configures it, and what a command checks and says before it submits
    anything there. One per kind, in its module (``SCHEDULER``), found by
    :func:`scheduler_for`; nothing else of k4opt names a kind.

    * ``kind`` is what a profile's ``backend`` says, and the key of its own section (``slurm:``);
      ``title`` how a person names it; ``profile`` the name of the built-in profile of it;
    * ``settings(fields, given, where)``: the section a profiles file gives, checked as far as a
      file can be (``fields`` raises the profile's errors), as the keywords of its settings;
      ``check_settings(settings)`` the rest of what can be checked without asking anything
      (:class:`~k4opt.execution.RunError`);
    * ``defaults(home)``: what a profile leaves unsaid, from the home directory the jobs have
      (where the batch system and k4opt keep what they write of the jobs: ``directory``);
    * ``runtime(settings)``: how long the settings let a job run, in seconds (``None``: they do
      not say); ``limits``, the keys that say it (kept from when a study was started, on a
      resume on the same kind); ``limit(settings)``, that in words; ``named``, the run times it
      names, by seconds (offered with their name);
    * ``manager(settings, runtime, name)``: the job manager of the settings, whose jobs may run
      ``runtime`` seconds if given (else as the settings say), shown under ``name``;
    * ``check(settings, runtime, memory)``: raises :class:`~k4opt.execution.RunError` unless jobs
      can be submitted from here: called before anything is asked (``runtime`` ``None``), and
      once how long and with how much memory a job runs is known;
    * ``client()``: the variables a k4opt started again under a profile's recipe needs to reach
      the batch system as the shell it was started in did (never credentials, never given to a
      job, never compared as the software's);
    * ``described(settings)``: lines a person reads before anything is submitted, each a label,
      what it says and a note;
    * ``by_hand(where, owner)``: what removes the jobs of ``owner`` by hand, for a message."""

    kind: str
    title: str
    profile: str
    settings: Callable[[Any, object, str], dict[str, Any]]
    check_settings: Callable[[Mapping[str, Any]], None]
    defaults: Callable[[Path], dict[str, Any]]
    runtime: Callable[[Mapping[str, Any]], int | None]
    limits: tuple[str, ...]
    limit: Callable[[Mapping[str, Any]], str | None]
    named: Mapping[int, str]
    manager: Callable[[Mapping[str, Any], int | None, str | None], JobManager]
    check: Callable[[Mapping[str, Any], int | None, int | None], None]
    client: Callable[[], dict[str, str]]
    described: Callable[[Mapping[str, Any]], list[tuple[str, str, str]]]
    by_hand: Callable[[Mapping[str, str], str], str]


def scheduler_for(kind: str) -> Scheduler:
    """The :class:`Scheduler` of ``kind``; :class:`SchedulerError` for a kind k4opt does not
    know."""
    if kind not in _KNOWN:
        raise SchedulerError(f"no batch system of kind {kind!r} is known to this k4opt")
    scheduler = importlib.import_module(_KNOWN[kind]).SCHEDULER
    assert isinstance(scheduler, Scheduler)
    return scheduler


def register_manager(kind: str, factory: Factory) -> None:
    """Make :func:`manager_for` turn a ``where`` of ``kind`` into a manager with ``factory``."""
    _FACTORIES[kind] = factory


def manager_for(where: Mapping[str, str]) -> JobManager:
    """A job manager of the batch system ``where`` names (:attr:`JobManager.where`);
    :class:`SchedulerError` for a kind k4opt does not know."""
    kind = where.get("kind", "")
    if kind not in _FACTORIES and kind in _KNOWN:
        importlib.import_module(_KNOWN[kind])
    factory = _FACTORIES.get(kind)
    if factory is None:
        raise SchedulerError(f"no batch system of kind {kind!r} is known to this k4opt")
    return factory(where)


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
    runs again as a new attempt ``retries`` times. Each job asks for ``memory`` and scratch
    ``disk`` (bytes; ``None``: the batch system's default); a task whose job exceeded one of them
    stops its candidate, saying what to give (the person decides, never k4opt). ``profile`` names
    the execution profile it was made from, if any, for a record to say. With ``preflight``, one
    short job checks where the jobs run before any task is submitted (the recipe, the software,
    the paths the session reads and writes): what the machine that submits cannot see of the
    machines that run. ``staging`` says how what a job runs and makes reaches it and comes back
    (``shared``: on a filesystem this machine and the batch system's share). ``container`` is the
    command each job runs its launcher in, if any (its program by its absolute path): in front of
    every command a job runs, whatever the batch system. None of it is part of what is evaluated."""

    jobs: JobManager
    recipe: Recipe
    capacity: int
    directory: Path
    retries: int = 2
    timing: Timing = field(default_factory=Timing)
    memory: int | None = None
    disk: int | None = None
    profile: str | None = None
    preflight: bool = True
    staging: str = "shared"
    container: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if isinstance(self.capacity, bool) or not isinstance(self.capacity, int):
            raise RunError(f"a batch's capacity must be a positive integer, got {self.capacity!r}")
        if self.capacity < 1 or self.retries < 0:
            raise RunError(
                f"a batch's capacity must be positive and its retries at least 0, got "
                f"{self.capacity} and {self.retries}"
            )
        for name, size in (("memory", self.memory), ("disk", self.disk)):
            if size is not None and (
                isinstance(size, bool) or not isinstance(size, int) or size < 1
            ):
                raise RunError(f"a batch's {name} must be a positive number of bytes, got {size!r}")
