"""Internal: the batch backend, which runs each attempt of a task as a job of a batch system.

:class:`BatchBackend` implements the :class:`~k4opt.execution._backends.Backend` contract over any
:class:`~k4opt.execution.batch.JobManager`. It knows attempts, jobs and their files, never what a
task computes: each attempt runs as the portable job of :mod:`k4opt.execution.batch._job`, in the
environment the session's recipe makes (:mod:`k4opt.software.recipe`), and what it left is its
outcome file, which the coordinator reads (:data:`~k4opt.execution._backends.LEFT`). A task that
writes nothing (a generation, a stage given as a file) runs here, at once, as it does inline.

An attempt goes through these states, from what the batch system says (:meth:`BatchBackend.wait`):

* its job file is written before anything is asked of the batch system, readable by its owner
  alone (``attempts/<attempt>.job``): what the attempt runs, kept before it may run;
* *submitted*, once the batch system named its job; *uncertain* if the submission raised: the
  job may exist all the same, and is looked for by its attempt's tag (:meth:`JobManager.find`),
  never submitted again. Found, it is the attempt's job (any other with its tag is removed); not
  found twice, :attr:`~k4opt.execution.batch.Timing.grace` apart, the attempt is lost, and its tag
  is looked for again until the session ends, to remove a job that appears late;
* *deferred* if another submission had no answer less than
  :attr:`~k4opt.execution.batch.Timing.poll` before: not asked yet, it is submitted after the next
  look (unless the batch system cannot be reached then), and lost if it could not be for
  :attr:`~k4opt.execution.batch.Timing.patience`. An outage so costs one unanswered submission per
  look, never one per free slot (each as long as the batch system's calls may take) before
  anything is looked at. One that could not be asked for
  (:class:`~k4opt.execution.batch.NotSubmittedError`) is deferred in the same way. An attempt
  whose job the batch system answered that it takes no more of
  for now (:class:`~k4opt.execution.batch.SubmissionRefusedError`) stays deferred too, as long as
  it says so, as a job waits in the queue: jobs that end make room. If it does not say that this
  passes, and no job of the owner is under way that could make room, it stays so for
  :attr:`~k4opt.execution.batch.Timing.patience` at most. One it never takes ends its
  attempt (:class:`~k4opt.execution.errors.RefusedLossError`), and so does a job it queued and
  then says it will never start;
* a job queued or running is waited for, as long as it waits in the queue; one that runs longer
  than its task's own limit and :attr:`~k4opt.execution.batch.Timing.overrun` (hung outside its
  task), or is held, is removed and its attempt lost;
* an ended or removed job ended its attempt: with its outcome file,
  :data:`~k4opt.execution._backends.LEFT`, for the coordinator to read (with the limit the batch
  system says the job exceeded, if it says one: :class:`~k4opt.execution._backends.Exceeded`);
  without one after :attr:`~k4opt.execution.batch.Timing.grace`, lost, saying how the job ended,
  or at once if the batch system says which of its limits the job exceeded
  (:class:`~k4opt.execution.errors.ResourceLossError`). The coordinator gives a lost attempt up
  by writing that it was, unless the job's outcome came first
  (:func:`~k4opt.execution._attempts.abandon`);
* an outcome that is no success (a program killed from outside, a failure) of a job the batch
  system has not said ended yet waits for its word, for
  :attr:`~k4opt.execution.batch.Timing.grace` at most: a batch system that says how a job ended
  only after the job wrote its outcome (Slurm's accounting) may say it went beyond its memory,
  which is then why;
* a job started again after an eviction, or queued to be, is removed and its attempt lost: it
  runs as a new attempt, never twice;
* a job neither the queue nor the history of the batch system knows is unknown, never ended:
  what it left is its outcome if it left one; otherwise the attempt waits as below;
* while the batch system cannot be reached, or cannot say what became of one job (gone from
  the queue, and the search by its tag fails), nothing changes for an attempt, for
  :attr:`~k4opt.execution.batch.Timing.patience` at most, counted for each attempt from the
  first look that could say nothing of it: then it is lost. An attempt handed out during an
  outage (the new attempt of a task whose last one was lost to it) has its own patience from
  then, so an outage costs a task one attempt per patience, never all of them at once.

A cancelled attempt is forgotten at once and its job removed, now or, if the batch system cannot be
reached, at a later look; an attempt given up can never be accepted, whether or not its job still
runs. The jobs of attempts given up that appear late, and those of uncertain submissions and of
jobs gone from the queue, are looked for with one search of the owner's jobs per look, however
many there are. A submission whose
answer never came may still create its job after the owner was disowned and its last jobs removed:
no journal outlives the session to remove it then (a later session of the
owner does, before it submits). Such a job costs a start and nothing more: its attempt was given up
in its outcome file, so the job runs nothing (:data:`~k4opt.execution.batch._job.FENCED`). Jobs
are only submitted for an owner (:meth:`BatchBackend.own`, under the study's lock): every job of
that owner the backend did not submit is removed first, and every job of it when it is disowned.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import subprocess
import sys
import time
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from pathlib import Path

from k4opt.errors import exists, make_dirs
from k4opt.execution._attempts import abandon, outcome_kind
from k4opt.execution._backends import LEFT, Completion, Exceeded, Handle, InlineBackend, Left
from k4opt.execution._instances import _Bound
from k4opt.execution._tasks import Observations, SessionContext, TaskSpec, Workspace
from k4opt.execution._worker import RefusedError, SessionSpec
from k4opt.execution.batch import (
    Batch,
    JobInfo,
    JobRequest,
    JobState,
    JobTags,
    NotSubmittedError,
    SchedulerError,
    SubmissionRefusedError,
    Timing,
    _schedulers,
    remove_owned,
)
from k4opt.execution.batch._job import (
    CLAIMED,
    FENCED,
    SESSION_UNREAD,
    TERMINATED,
    UNCLAIMED,
    UNOBSERVABLE,
    UNSEEN,
    Job,
    job_command,
    preflight_command,
    probe_command,
    write_job,
    write_preflight,
    write_session,
)
from k4opt.execution.errors import (
    EnvironmentLossError,
    InfrastructureLossError,
    LostError,
    RefusedLossError,
    ResourceLossError,
    RunError,
    UnfencedLossError,
)
from k4opt.problem.plan import ATTEMPTS, TaskId
from k4opt.software.recipe import LOG_UNWRITABLE, RECIPE_FAILED, launcher

_PROBE_TIMEOUT = 600.0  # seconds the recipe and the session's setup may take, checked once


@dataclass(slots=True)
class _Attempt:
    """An attempt handed to the batch system: its ``handle``, ``spec``, the ``job`` it runs as
    (``None`` while that is not known: its submission ``uncertain``), and since when what it waits
    for is awaited (``since``: its outcome once its job ended, or its job once its submission was
    uncertain; ``None`` while nothing is awaited)."""

    handle: Handle
    spec: TaskSpec
    root: Path
    job: str | None
    submitted: float
    since: float | None = None
    looked: int = 0  # how many times an uncertain submission was looked for, and not found
    # since when the batch system could not say what became of it: unreachable, or without an
    # answer for this one. Its own clock: no other attempt's outage counts against it
    unknown: float | None = None
    # what is to be asked of the batch system for it, while its submission is deferred
    request: JobRequest | None = None
    # why its submission had no answer, as the batch system said it
    unanswered: str | None = None
    # what it waits for besides its turn, as the batch system said it
    waits: str | None = None
    # since when an outcome that is no success waits for the batch system to say how its job
    # ended (a limit it went beyond is why, if it says one)
    told: float | None = None


class BatchBackend:
    """Runs each attempt of a task as a job of ``batch.jobs``, at most ``batch.capacity`` at once
    (a job holds one slot, whatever processors it asks for: the batch system places it), each
    in the environment ``batch.recipe`` makes, checked against the session ``spec`` by the job
    itself. ``context`` and ``bound`` run what writes nothing, here."""

    def __init__(
        self,
        spec: SessionSpec,
        batch: Batch,
        context: SessionContext,
        bound: Mapping[TaskId, _Bound],
    ) -> None:
        self._batch = batch
        self._here = InlineBackend(context, bound)
        self._roots: dict[str, Path | None] = {}
        self._attempts: dict[Handle, _Attempt] = {}
        self._ended: list[Completion] = []
        self._owner: str | None = None
        # jobs to remove, which could not be yet: each id with the attempt whose job it is. An
        # id the batch system gave another attempt's job since is never removed for this one's
        self._remove: dict[str, str] = {}
        self._sweep: set[str] = set()  # attempts whose job may appear late: removed if found
        self._swept = 0.0  # when the owner's jobs were last searched for those
        # when a submission last had no answer, or was refused for now
        self._unanswered: float | None = None
        # why the last submission could not be asked for (no credential), if it could not
        self._unasked: str | None = None
        # since when it refuses every job, not saying that this passes, with none of them under way
        self._refused: float | None = None
        self._polled = 0.0
        self._down: SchedulerError | None = None  # why a search failed in the look under way
        # attempts whose submission had no answer and which could not be given up in their
        # run directory: a job of one that appears late would run
        self._unfenced: dict[str, tuple[_Attempt, LostError, str]] = {}
        self._states: dict[Handle, JobState] = {}  # what the last look said of each job
        # absolute: a job starts wherever its batch system starts it, never where this ran
        self._directory = Path(os.path.abspath(batch.directory))
        self._recipe = batch.recipe.write(self._directory)
        # what every job runs, written once: each job file names it, with its SHA-256
        self._session, self._sha256 = write_session(self._directory, spec)
        self._cwd = Path.cwd()

    @property
    def capacity(self) -> int:
        return self._batch.capacity

    @property
    def timing(self) -> Timing:
        return self._batch.timing

    @property
    def where(self) -> Mapping[str, str]:
        """Which batch system the jobs are submitted to (:attr:`JobManager.where
        <k4opt.execution.batch.JobManager.where>`): complete once it was asked something
        (:meth:`own`), since a manager may learn its scheduler's name only then."""
        return self._batch.jobs.where

    def unreachable(self, paths: Collection[Path]) -> list[str]:
        """Why the machines that run the jobs would not see each of ``paths``, if they would not
        (:meth:`JobManager.unreachable <k4opt.execution.batch.JobManager.unreachable>`)."""
        return self._batch.jobs.unreachable(list(paths))

    @property
    def retries(self) -> int:
        return self._batch.retries

    @property
    def name(self) -> str:
        return self._batch.jobs.name

    def cost(self, cpus: int) -> int:
        return 1

    def probe(self) -> None:
        """Check, here, that the recipe makes the session's software, as each job will check it
        where it runs: :class:`~k4opt.execution._worker.RefusedError` naming what differs (the
        names of variables, never their values), :class:`~k4opt.execution.RunError` if the recipe
        fails, or if the programs of stages cannot be observed in what it makes as the session
        observes them (``strace`` not on its ``PATH``, or tracing forbidden). Submits nothing;
        what only the machines that run the jobs forbid is not seen here."""
        try:
            done = subprocess.run(
                launcher(self._recipe, self._cwd, probe_command(self._session, self._sha256)),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=_PROBE_TIMEOUT,
                env={**os.environ},
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise RunError(
                f"the recipe and the session's setup took more than {_PROBE_TIMEOUT:g} s here"
            ) from None
        said = done.stderr.strip().splitlines()
        if done.returncode == RECIPE_FAILED:
            raise RunError(f"the batch recipe fails here: {said[-1] if said else 'no message'}")
        if done.returncode == UNOBSERVABLE:
            raise RunError(
                f"in the environment the batch recipe makes, {said[-1] if said else 'no message'}"
                "; have the recipe provide strace, or observe at the libraries level (--observe "
                "libraries)"
            )
        if done.returncode != 0:
            why = said[-1] if said else f"exit status {done.returncode}"
            hint = ""
            if "environment differs in" in why:
                hint = (
                    "; the variables named are set by the environment's lines to other values "
                    "than in this session, from something that differs between them (a script "
                    "that reads HOME before a later line sets it: set HOME first)"
                )
            raise RefusedError(
                "the batch recipe does not make the session's software, so every job would be "
                f"refused: {why}{hint}"
            )

    def own(self, owner: str) -> None:
        """Submit jobs for ``owner`` (a study's id) from now on, once every job of it that this
        backend did not submit was removed: what a coordinator that no longer runs left. Raises
        :class:`~k4opt.execution.RunError` if that cannot be confirmed."""
        if self._owner is not None:
            raise RunError(f"the batch backend works for {self._owner} already")
        mine = {attempt.job for attempt in self._attempts.values()}
        try:
            self._removed(owner, keep=mine)
        except SchedulerError as exc:
            raise RunError(
                f"the jobs {owner} may have left cannot be removed, so none is submitted: {exc}"
            ) from exc
        self._owner = owner

    def preflight(
        self,
        read: Collection[Path] = (),
        write: Path | None = None,
        status: Callable[[str], None] | None = None,
    ) -> None:
        """Check, with one short job of the owner, where the jobs run: that the recipe makes the
        session's software there and its stages can be observed, that each of ``read`` is seen
        there, and that files can be made in ``write`` as k4opt makes them. Nothing for a batch
        without :attr:`~k4opt.execution.batch.Batch.preflight`. It waits as long as its job is
        queued (``status`` is told where it is), and for
        :attr:`~k4opt.execution.batch.Timing.patience` at most while the batch system cannot
        say. Raises :class:`~k4opt.execution.RunError` naming what failed, the machine and the
        job's log: no task is submitted where its jobs could not run."""
        if not self._batch.preflight:
            return
        if self._owner is None:
            raise RunError("a batch backend submits only for an owner (EvaluationSession.owned)")
        jobs, timing = self._batch.jobs, self._batch.timing
        name = f"preflight-{secrets.token_hex(8)}"
        asked, report = self._directory / f"{name}.request.json", self._directory / f"{name}.json"
        log = self._directory / f"{name}.log"
        try:
            write_preflight(asked, self._session, self._sha256, list(read), write, report)
        except OSError as exc:
            raise RunError(
                f"cannot write in {self._directory}, which holds what the session gives its "
                f"jobs: {exc.strerror or exc}"
            ) from None
        request = JobRequest(
            JobTags(self._owner, "preflight", "preflight", name.removeprefix("preflight-")),
            (
                *self._batch.container,
                *launcher(self._recipe, self._cwd, preflight_command(asked), log),
            ),
            log,
            # it opens the session as a job does (the evaluators imported): what a job is given
            memory=self._batch.memory,
            disk=self._batch.disk,
            runtime=PREFLIGHT_RUNTIME,
        )
        try:
            job = jobs.submit(request)
        except SchedulerError as exc:
            # submitted or not: it is the owner's, removed with its other jobs when it is disowned
            raise RunError(
                f"the job that checks where the jobs run could not be submitted: {exc}"
            ) from None
        began = time.monotonic()
        unknown: float | None = None
        ended: float | None = None
        told: tuple[JobState, float] | None = None  # the state last said, and when
        unread: float | None = None  # since when its answer cannot be looked at
        while True:
            try:
                answered = exists(report)
                said = json.loads(report.read_text(encoding="utf-8")) if answered else None
                unread = None
            except (OSError, ValueError) as exc:  # a shared filesystem failing for a moment
                unread = time.monotonic() if unread is None else unread
                if time.monotonic() - unread >= timing.patience:
                    raise RunError(
                        f"the answer of job {job}, which checks where the jobs run, cannot be "
                        f"read ({report}): {exc}"
                    ) from None
                said = None
            if said is not None:
                failed, host = said.get("failed") or [], said.get("host", "an unnamed machine")
                if failed:
                    found = "\n".join(f"  - {each}" for each in failed)
                    raise RunError(
                        f"jobs cannot run on {host}, where job {job} checked\n"
                        f"It found:\n{found}\nIts log: {log}"
                    )
                return
            now = time.monotonic()
            try:
                info = jobs.query([job]).get(job)
                problem: str | None = None
            except SchedulerError as exc:
                info, problem = None, str(exc)
            if info is not None and info.state in (JobState.QUEUED, JobState.RUNNING):
                unknown = ended = None
                # said as it changes, and now and then while it waits: no line for every look
                if status is not None and (
                    told is None or told[0] is not info.state or now - told[1] >= _TOLD_EVERY
                ):
                    told = (info.state, now)
                    status(
                        f"checking where jobs run: job {job}, {info.state.value} "
                        f"{_elapsed(now - began)}"
                    )
            elif info is not None and info.state is JobState.HELD:
                with contextlib.suppress(SchedulerError):
                    jobs.remove([job])
                raise RunError(
                    f"the job that checks where the jobs run, {job}, was held: "
                    f"{info.reason or 'no reason given'}"
                )
            elif info is not None:  # ended or removed: its answer may take a moment to be seen
                ended = now if ended is None else ended
                if now - ended >= timing.grace:
                    raise RunError(_unchecked(job, info, log))
            else:  # the batch system cannot say, or knows no such job, for now
                unknown = now if unknown is None else unknown
                if now - unknown >= timing.patience:
                    raise RunError(
                        f"the batch system could not say what became of job {job}, which checks "
                        f"where the jobs run, for {timing.patience:g} s"
                        + (f": {problem}" if problem else "")
                    )
            time.sleep(timing.poll)

    def disown(self) -> None:
        """Submit no more jobs, and remove every job of the owner, under way or left by a
        cancelled or lost attempt. Raises :class:`~k4opt.execution.RunError` if that cannot be
        confirmed (the jobs then run on, but nothing of them is ever accepted)."""
        owner, self._owner = self._owner, None
        self._forget(list(self._attempts))
        self._sweep.clear()
        if owner is None:
            return
        # the fences that could not be written, once more (the coordinator may have written
        # them since, or the filesystem be back), whether or not the batch system answers
        pending, self._unfenced = self._unfenced, {}
        for attempt, lost, _ in pending.values():
            self._fence(attempt, lost)
        try:
            self._removed(owner, keep=set())
        except SchedulerError as exc:
            raise RunError(
                f"the jobs of {owner} could not all be removed ({exc}): they may run on"
                + _schedulers.by_hand(self.where, owner)
            ) from exc
        unfenced = {name: why for name, (_, _, why) in self._unfenced.items()}
        self._unfenced = {}
        if unfenced:
            named = "; ".join(f"attempt {attempt} ({why})" for attempt, why in unfenced.items())
            raise RunError(
                f"a job of {owner} may still appear and run: its submission had no answer, and "
                f"it could not be given up in its run directory: {named}"
                + _schedulers.by_hand(self.where, owner)
            )

    def _removed(self, owner: str, keep: Collection[str | None]) -> None:
        """Remove every job of ``owner`` but those of ``keep`` still queued, running or held, and
        confirm that none is any more: looked for again, at least three times, and for
        :attr:`~k4opt.execution.batch.Timing.grace` at least, since a batch system reflects a
        removal (and answers at all) only after a while. Raises :class:`SchedulerError` if one is
        still there after that, or the batch system could not be asked."""
        remove_owned(self._batch.jobs, owner, self._batch.timing, keep, time)
        self._remove = {}

    def open(self, workspace: Workspace) -> None:
        self._roots[workspace.id] = workspace.root
        self._here.open(workspace)

    def submit(self, spec: TaskSpec, seen: Observations) -> Handle:
        root, directory = self._roots[spec.workspace], spec.task.directory
        if spec.attempt is None or root is None or directory is None:
            return self._here.submit(spec, seen)  # writes nothing: done at once, here
        if self._owner is None:
            raise RunError("a batch backend submits only for an owner (EvaluationSession.owned)")
        attempts = root / directory / ATTEMPTS
        path = attempts / f"{spec.attempt}.job"
        try:
            make_dirs(attempts)
            # kept before it may run
            write_job(path, Job(self._session, self._sha256, spec, root, seen))
        except OSError as exc:
            # the run directory cannot be written: nothing was asked of the batch system, and
            # nothing says anything about the candidate. Lost, it ends at the next wait
            handle = Handle(spec.workspace, spec.task.id, spec.attempt)
            lost = UnfencedLossError(
                f"{spec.task.id.label}: the job of attempt {spec.attempt} could not be written "
                f"in {attempts}: {exc.strerror or exc}"
            )
            self._ended.append((handle, lost, Observations()))
            return handle
        log = attempts / f"{spec.attempt}.log"  # the job writes it itself
        memory = self._batch.memory
        request = JobRequest(
            JobTags(self._owner, spec.workspace, spec.task.id.label, spec.attempt),
            (*self._batch.container, *launcher(self._recipe, self._cwd, job_command(path), log)),
            log,
            spec.cpus,
            memory,
            self._batch.disk,
        )
        now = time.monotonic()
        handle = Handle(spec.workspace, spec.task.id, spec.attempt)
        attempt = self._attempts[handle] = _Attempt(handle, spec, root, None, now, request=request)
        if not self._deferring(now) and (refused := self._submit(attempt)) is not None:
            self._ended.append(refused)
        return attempt.handle

    def _deferring(self, now: float) -> bool:
        """Whether a submission had no answer, or was refused for now, less than a poll ago: the
        next waits for a look."""
        return self._unanswered is not None and now - self._unanswered < self._batch.timing.poll

    def _submit(self, attempt: _Attempt) -> Completion | None:
        """Ask the batch system for the deferred ``attempt``'s job: submitted, uncertain, or
        deferred still if it takes no more for now; the attempt's end if it never takes it."""
        request, attempt.request = attempt.request, None  # asked for, whatever comes of it
        assert request is not None
        try:
            attempt.job = self._batch.jobs.submit(request)
        except SubmissionRefusedError as exc:  # it answered: no job of it is there
            attempt.request = request
            now = time.monotonic()
            said = f"{attempt.spec.task.id.label}: {exc}"
            if exc.passes is False:
                return self._lost(attempt, RefusedLossError(said))
            if exc.passes or any(each.job is not None for each in self._attempts.values()):
                self._refused = None
            elif self._refused is None:
                self._refused = now
            elif now - self._refused >= self._batch.timing.patience:
                said += (
                    f", and has taken none for {self._batch.timing.patience:g} s with no other job "
                    "of this study under way: it may never take a job like this one. Check the "
                    "account, partition and QOS of the profile, and --runtime and --memory"
                )
                return self._lost(attempt, RefusedLossError(said))
            self._unanswered, self._unasked = now, None
            attempt.waits, attempt.unknown = str(exc), None
            return None
        except NotSubmittedError as exc:  # no job of it is there: asked for again, for patience
            attempt.request = request
            self._unanswered = time.monotonic()
            self._unasked = attempt.waits = str(exc)
            if attempt.unknown is None:
                attempt.unknown = self._unanswered
            return None
        except SchedulerError as exc:
            attempt.waits = self._unasked = None
            # submitted or not: looked for by its tag, never submitted again. From when it had
            # no answer: a call may take longer than the time between looks
            self._unanswered = attempt.since = time.monotonic()
            attempt.looked = 0
            attempt.unanswered = str(exc)
            return None
        self._unanswered = self._refused = self._unasked = attempt.waits = attempt.unknown = None
        self._states[attempt.handle] = JobState.QUEUED  # until the batch system says otherwise
        self._rehandle(attempt)
        return None

    def wait(self, timeout: float) -> list[Completion]:
        ended = self._here.wait(0) + self._ended
        self._ended = []
        if ended or not self._attempts:
            return ended
        due = self._polled + self._batch.timing.poll - time.monotonic()
        if due > 0:
            time.sleep(min(timeout, due))
            if time.monotonic() < self._polled + self._batch.timing.poll:
                return []
        self._polled = time.monotonic()
        return self._poll()

    def _poll(self) -> list[Completion]:
        """Look at every job under way once; the attempts that ended."""
        jobs, timing, now = self._batch.jobs, self._batch.timing, time.monotonic()
        looked: list[JobInfo] | SchedulerError | None = None

        def owned() -> list[JobInfo]:
            """The owner's jobs, searched for once in this look, whoever asks."""
            nonlocal looked
            if looked is None:
                assert self._owner is not None
                if self._down is not None:  # a search failed in this look already
                    looked = self._down
                else:
                    try:
                        looked = jobs.find(self._owner)
                    except SchedulerError as exc:
                        looked = self._down = exc
            if isinstance(looked, SchedulerError):
                raise looked
            return looked

        self._down = None
        self._tidy(owned)
        ids = [attempt.job for attempt in self._attempts.values() if attempt.job is not None]
        try:
            if ids and self._down is not None:  # its jobs could not be searched: not asked again
                raise self._down
            known = jobs.query(ids) if ids else {}
        except SchedulerError as exc:
            # nothing is known of any of them: each waits, for its own patience
            return [
                self._lost(attempt, _unreached(attempt, timing.patience, exc))
                for attempt in list(self._attempts.values())
                if self._out_of_patience(attempt, now)
            ]
        ended: list[Completion] = []
        reachable = True
        for attempt in list(self._attempts.values()):
            if attempt.request is not None:
                continue  # deferred: submitted below
            try:
                completion = self._look(attempt, known, now, owned)
                attempt.unknown = None
            except (SchedulerError, OSError) as exc:
                if isinstance(exc, SchedulerError) and not isinstance(exc, _AbsentError):
                    # a search failed: nothing more is asked in this look, of any attempt
                    reachable, self._down = False, exc
                # what became of it is not known: looked at again next time, for patience at
                # most, whether its job is known (gone from the queue, and not found by its tag)
                # or not (its submission had no answer), or whether the filesystem cannot say
                # if its job left an outcome
                completion = None
                if self._out_of_patience(attempt, now):
                    completion = self._lost(attempt, _unresolved(attempt, timing.patience, exc))
            if completion is not None:
                ended.append(completion)
        # unreachable (the search of the owner's jobs failed): nothing more is asked of it now,
        # but the deferred attempts still wait for their patience at most
        reachable = reachable and self._down is None
        return ended + self._submit_deferred(now, asking=reachable)

    def _submit_deferred(self, now: float, *, asking: bool) -> list[Completion]:
        """Submit the deferred attempts (none if not ``asking``), until one has no answer or is
        refused for now: the rest wait for the next look, each for its patience at most while
        the batch system does not answer (then lost, never submitted)."""
        ended: list[Completion] = []
        full = False  # it answered that it takes no more for now
        for attempt in [each for each in self._attempts.values() if each.request is not None]:
            if asking:
                refused = self._submit(attempt)
                if refused is not None:
                    ended.append(refused)
                    continue
                asking = attempt.job is not None  # uncertain: looked for from now on
                full = attempt.request is not None and attempt.unknown is None
                if full or attempt.request is None:
                    continue
            if full:
                attempt.unknown = None
                continue
            if self._out_of_patience(attempt, now):  # never asked: nothing of it can be there
                del self._attempts[attempt.handle]
                ended.append(
                    (
                        attempt.handle,
                        InfrastructureLossError(
                            f"{attempt.spec.task.id.label}: attempt {attempt.spec.attempt} could "
                            f"not be submitted for {self._batch.timing.patience:g} s: "
                            f"{self._unasked or 'the batch system did not answer'}"
                        ),
                        Observations(),
                    )
                )
        return ended

    def _out_of_patience(self, attempt: _Attempt, now: float) -> bool:
        """Whether the batch system could say nothing of ``attempt`` for
        :attr:`~k4opt.execution.batch.Timing.patience`, counted from the first look (this one,
        if it is the first) that could not: the attempt's own clock, which a look that says
        what became of it stops."""
        if attempt.unknown is None:
            attempt.unknown = now
        return now - attempt.unknown >= self._batch.timing.patience

    def _look(
        self,
        attempt: _Attempt,
        known: Mapping[str, JobInfo],
        now: float,
        owned: Callable[[], list[JobInfo]],
    ) -> Completion | None:
        """What became of ``attempt``, if anything did: its completion. ``owned`` gives the
        owner's jobs, which a job is looked for in by its tag."""
        timing, spec = self._batch.timing, attempt.spec
        info: JobInfo | None
        if attempt.job is None:  # submitted or not: looked for by its tag, in queue and history
            assert self._owner is not None
            assert spec.attempt is not None
            if self._down is not None:  # unreachable in this look already: not asked again
                raise self._down
            found = [
                job
                for job in self._batch.jobs.find(self._owner, spec.attempt)
                if job.tags.attempt == spec.attempt
            ]
            if found:
                first, *others = sorted(found, key=lambda job: job.id)
                self._remove.update((job.id, job.tags.attempt) for job in others)
                attempt.job, attempt.since = first.id, None
                self._rehandle(attempt)
                info = first
            else:
                attempt.looked += 1
                assert attempt.since is not None
                if attempt.looked < 2 or now - attempt.since < timing.grace:
                    return None
                return self._lost(
                    attempt, InfrastructureLossError(_uncertain(attempt, "was never found"))
                )
        else:
            # what the batch system says of the job under that id, if it is this attempt's: an id
            # a batch system gave another attempt's job since (reused) answers nothing of this one
            info = known.get(attempt.job)
            if info is None or info.tags.attempt != spec.attempt:
                info = next(
                    (
                        job
                        for job in owned()
                        if job.id == attempt.job and job.tags.attempt == spec.attempt
                    ),
                    None,
                )
        if info is None:
            # neither the queue nor the history knows it: unknown, never ended. What it left
            # decides if it left anything; otherwise nothing is known, for patience at most
            if self._has_outcome(attempt):
                return self._taken(attempt, None, now)
            self._states.pop(attempt.handle, None)
            raise _AbsentError(f"the batch system knows no job {attempt.job}")
        self._states[attempt.handle] = info.state
        attempt.waits = (
            f"jobs wait in the queue ({info.reason})"
            if info.state is JobState.QUEUED and info.reason
            else None
        )
        if info.starts > 1 or (info.state is JobState.QUEUED and info.starts > 0):
            # started again after an eviction, or waiting to: its attempt runs as a new one,
            # never twice (the claim of the attempt forbids a second execution anyway). What one
            # execution of it left, if it left anything, is its outcome all the same
            if info.state in _LIVE:
                self._remove[info.id] = info.tags.attempt
            if self._has_outcome(attempt):  # with a limit it says, as any outcome is
                return self._taken(attempt, info, now)
            if info.exceeded is not None:  # a limit the batch system says a run went beyond
                return self._lost(attempt, self._exceeded(attempt, info))
            return self._lost(
                attempt,
                InfrastructureLossError(
                    f"{_job(attempt, info)} was evicted and started again, or would; the task "
                    "runs as a new attempt instead"
                ),
            )
        if info.state in (JobState.QUEUED, JobState.RUNNING):
            attempt.since = None  # a job the batch system lost sight of for a moment, back
            limit = spec.timeout
            if (
                info.state is JobState.RUNNING
                and limit is not None
                and info.started is not None
                and time.time() - info.started > limit + timing.overrun
            ):
                self._remove[info.id] = info.tags.attempt
                return self._lost(
                    attempt,
                    InfrastructureLossError(
                        f"{_job(attempt, info)} ran {timing.overrun:g} s longer than its task's "
                        f"limit ({limit:g} s), and was removed (its log: {_log(attempt)})"
                    ),
                )
            return None
        if info.state is JobState.HELD:
            self._remove[info.id] = info.tags.attempt
            if self._has_outcome(attempt):  # held once it had ended: what it left decides
                return self._taken(attempt, info, now)
            if info.exceeded is not None:
                return self._lost(attempt, self._exceeded(attempt, info))
            why = info.reason or "no reason given"
            kind = RefusedLossError if info.refused else InfrastructureLossError
            return self._lost(attempt, kind(f"{_job(attempt, info)} was held ({why}) and removed"))
        # ended or removed: what it left is its outcome file
        if self._has_outcome(attempt):
            return self._taken(attempt, info, now)
        if info.exceeded is not None:  # the batch system says why it left nothing
            return self._lost(attempt, self._exceeded(attempt, info))
        if attempt.since is None:
            attempt.since = now
        if now - attempt.since < timing.grace:
            return None
        return self._lost(attempt, _ended(attempt, info))

    def _taken(self, attempt: _Attempt, info: JobInfo | None, now: float) -> Completion | None:
        """The completion of ``attempt``, whose outcome file is there, its job ended (``info``)
        or unknown (``None``): with the limit the batch system says the job went beyond
        (:class:`~k4opt.execution._backends.Exceeded`), the coordinator deciding which says what
        became of it; :data:`~k4opt.execution._backends.LEFT` otherwise. ``None`` while an
        outcome that is no success waits for the batch system to say how its job ended, for
        :attr:`~k4opt.execution.batch.Timing.grace` at most from when it was first seen. Raises
        the :class:`OSError` of an outcome the filesystem cannot read now (looked at again)."""
        if info is not None:
            if info.exceeded is not None:
                return self._done(attempt, Exceeded(self._exceeded(attempt, info)))
            return self._done(attempt, LEFT)
        spec = attempt.spec
        assert spec.task.directory is not None
        assert spec.attempt is not None
        if outcome_kind(attempt.root, spec.task.directory, spec.attempt) in (
            "unexplained",
            "failed",
        ):
            if attempt.told is None:
                attempt.told = now
            if now - attempt.told < self._batch.timing.grace:
                return None
        return self._done(attempt, LEFT)

    def _exceeded(self, attempt: _Attempt, info: JobInfo) -> ResourceLossError:
        """Why ``attempt``, whose job ``info`` the batch system ended for going beyond one of its
        limits, is lost: never run again, since every attempt would meet the same limit (the
        memory, the scratch disk, the run time are the person's to say). The loss stops the
        candidate, and the message says what to change: an option of the resume for the memory
        and the run time, which a resume otherwise keeps as the study was started with, whatever
        the profile says now."""
        batch, said = self._batch, _job(attempt, info)
        if info.exceeded == "memory":
            # how much a job may use is the person's to say, for the whole study: nothing is
            # raised behind their back. What it used says how much to say
            given = info.memory or batch.memory
            used = f"used {_size(info.peak)} of {_size(given)}" if info.peak else "ran out"
            what = "" if batch.memory is not None else ", the batch system's default"
            enough = max(int((info.peak or 0) * MEMORY_MARGIN), 2 * (given or 0), MEMORY_STEP)
            enough = -(-enough // MEMORY_STEP)  # whole gigabytes
            return ResourceLossError(
                f"{said} went beyond its memory ({used}{what}); give every job more: "
                f"k4opt optimize --resume --memory {enough}GB (or k4opt evaluate --memory "
                f"{enough}GB)"
            )
        if info.exceeded == "disk":
            disk = _size(batch.disk) if batch.disk else "the batch system's default"
            return ResourceLossError(
                f"{said} went beyond its scratch disk ({disk}); give the execution profile more "
                "(resources: disk) and resume"
            )
        limit = batch.jobs.runtime
        allowed = f" of {limit:g} s" if limit is not None else ""
        # how long a job may run is the person's to say, as its memory is: twice as long, say
        longer = f"{-(-2 * int(limit) // 3600)}h" if limit is not None else "1d"
        return ResourceLossError(
            f"{said} ran longer than the batch system allows{allowed}; give every job longer: "
            f"k4opt optimize --resume --runtime {longer} (or k4opt evaluate --runtime {longer})"
        )

    def states(self) -> dict[Handle, str]:
        """What the last look found of the job of each attempt under way: ``queued``,
        ``running`` or ``held``; ``queued`` for one submitted and not looked at yet."""
        return {
            # one deferred (not submitted yet, to space submissions) waits all the same
            handle: (self._states.get(handle) or JobState.QUEUED).value
            for handle in self._attempts
        }

    def counts(self) -> dict[str, int]:
        """How many of the jobs under way the last look found queued, running or held."""
        found = {JobState.QUEUED: 0, JobState.RUNNING: 0, JobState.HELD: 0}
        for handle in self._attempts:
            state = self._states.get(handle)
            if state in found:
                found[state] += 1
        return {state.value: count for state, count in found.items()}

    def waits(self) -> tuple[str, ...]:
        """What jobs wait for besides their turn, as the batch system last said it, each once."""
        said = {attempt.waits for attempt in self._attempts.values() if attempt.waits is not None}
        return tuple(sorted(said))

    def _has_outcome(self, attempt: _Attempt) -> bool:
        """Whether the outcome file of ``attempt`` is there; raises the :class:`OSError` of a
        filesystem that cannot say (:func:`k4opt.errors.exists`): the attempt is then looked at
        again, for patience at most (:meth:`_poll`), and the grace an outcome has to be seen
        does not run meanwhile."""
        return exists(self._outcome(attempt))

    def _outcome(self, attempt: _Attempt) -> Path:
        spec = attempt.spec
        assert spec.task.directory is not None
        return attempt.root / spec.task.directory / ATTEMPTS / f"{spec.attempt}.outcome.json"

    def _rehandle(self, attempt: _Attempt) -> None:
        """Name the job found for ``attempt`` in its handle (provenance: handles compare without
        it)."""
        old = attempt.handle
        attempt.handle = Handle(old.workspace, old.task, old.attempt, attempt.job)
        del self._attempts[old]
        self._attempts[attempt.handle] = attempt
        if old in self._states:
            self._states[attempt.handle] = self._states.pop(old)

    def _done(self, attempt: _Attempt, ended: LostError | Left) -> Completion:
        del self._attempts[attempt.handle]
        self._states.pop(attempt.handle, None)
        return attempt.handle, ended, Observations()

    def _lost(self, attempt: _Attempt, lost: LostError) -> Completion:
        """``attempt`` is lost: its job, if any, is removed, and its tag looked for until the
        session ends (a submission whose answer never came may still create one)."""
        assert attempt.spec.attempt is not None
        if attempt.job is not None:
            self._remove[attempt.job] = attempt.spec.attempt
        if attempt.request is None:  # asked for: a job of it may appear late
            self._sweep.add(attempt.spec.attempt)
            if attempt.job is None:  # and nobody can name it: given up here, as the loss it is
                self._fence(attempt, lost)
        return self._done(attempt, lost)

    def _tidy(self, owned: Callable[[], list[JobInfo]] | None = None) -> None:
        """Remove the jobs given up, and those of attempts given up that appeared since, as one
        search of the owner's jobs finds them (``owned``, that of the look under way, if given):
        a job is removed only if that search finds it live and still the job of the attempt it
        was given up for (a batch system may give its id to another job meanwhile). The search
        is made when a job is to be removed, and at most once per
        :attr:`~k4opt.execution.batch.Timing.poll` otherwise, whatever the number of attempts
        given up."""
        jobs, now = self._batch.jobs, time.monotonic()
        sweep = bool(self._sweep) and now - self._swept >= self._batch.timing.poll
        if self._owner is None or self._down is not None or not (self._remove or sweep):
            return  # nothing to do, or not asked of one that just failed a search
        self._swept = now
        try:
            found = owned() if owned is not None else jobs.find(self._owner)
        except SchedulerError as exc:
            self._down = exc  # nothing more is asked now: removed at a later look
            return
        given = self._remove
        # what the search does not find live is gone, or another attempt's now: nothing to remove
        remove = {
            job.id: job.tags.attempt
            for job in found
            if job.state in _LIVE
            and (given.get(job.id) == job.tags.attempt or job.tags.attempt in self._sweep)
        }
        self._remove = {}
        if not remove:
            return
        try:
            jobs.remove(sorted(remove))
        except SchedulerError as exc:
            self._down = exc  # nothing more is asked in this look
            self._remove = remove  # removed at a later look, or when the owner is disowned

    def cancel(self, handles: Collection[Handle]) -> None:
        self._here.cancel(handles)
        given = [handle for handle in handles if handle in self._attempts]
        self._forget(given)
        self._ended = [ended for ended in self._ended if ended[0] not in set(handles)]
        self._down = None  # no look is under way: what it could not reach may answer now
        self._tidy()

    def _forget(self, handles: Collection[Handle]) -> None:
        """Give the attempts of ``handles`` up: never reported, their jobs removed, now or later."""
        for handle in handles:
            attempt = self._attempts.pop(handle)
            self._states.pop(handle, None)
            assert attempt.spec.attempt is not None
            if attempt.job is not None:
                self._remove[attempt.job] = attempt.spec.attempt
            if attempt.request is None:  # asked for: a job of it may appear late
                self._sweep.add(attempt.spec.attempt)
                if attempt.job is None:
                    self._fence(attempt, LostError(f"{attempt.spec.task.id.label}: given up"))

    def _fence(self, attempt: _Attempt, lost: LostError) -> None:
        """Give up, in its run directory, an attempt whose submission had no answer, for
        ``lost``: its job, if one appears after the owner's jobs were removed, then runs
        nothing. The coordinator gives up every attempt it stops or is told was lost (it then
        finds this, which says the same); this one is given up here too, whether cancelled or
        lost, since nothing else stops a job nobody can name, and the coordinator may never be
        told of it (its candidate stopped meanwhile). A fence that cannot be written is
        remembered, for :meth:`disown` to say."""
        spec = attempt.spec
        assert spec.attempt is not None
        try:
            abandon(attempt.root, spec, lost)
        except FileExistsError:  # it has an outcome: given up already, or ended
            pass
        except OSError as exc:
            self._unfenced[spec.attempt] = (attempt, lost, exc.strerror or str(exc))

    def close_workspace(self, workspace: str) -> None:
        self._roots.pop(workspace, None)
        self._here.close_workspace(workspace)

    def close(self) -> None:
        """Give every attempt up and remove what can be removed now; the owner's other jobs go when
        it is disowned."""
        self._forget(list(self._attempts))
        self._down = None  # no look is under way: what it could not reach may answer now
        self._tidy()
        self._roots.clear()
        self._ended.clear()
        self._here.close()
        self._batch.jobs.close()  # a later call opens it again (the owner's jobs, as disowned)


_LIVE = (JobState.QUEUED, JobState.RUNNING, JobState.HELD)


class _AbsentError(SchedulerError):
    """Neither the queue nor the history of the batch system knows a job it was given: what
    became of it cannot be said, as when the batch system cannot be reached."""


def _size(size: int | None) -> str:
    """``size`` bytes, as a person reads it: ``3.0 GB``."""
    if size is None:
        return "an unknown amount"
    return f"{size / 1e9:.1f} GB" if size >= 1e8 else f"{size / 1e6:.0f} MB"


_NOT_RUN = (126, 127)
"""The exit statuses of the launcher's shell for a command it found but could not run, and for
one it did not find: the job's Python, after the recipe."""


def _uncertain(attempt: _Attempt, what: str) -> str:
    spec = attempt.spec
    why = f" ({attempt.unanswered})" if attempt.unanswered else ""
    return (
        f"{spec.task.id.label}: the submission of attempt {spec.attempt} had no answer{why}, "
        f"and its job {what}"
    )


def _unreached(attempt: _Attempt, patience: float, error: Exception) -> LostError:
    """Why ``attempt`` is lost, of which the batch system, unreachable for ``patience`` seconds,
    could say nothing: a submission without an answer says why it had none too."""
    if attempt.job is None and attempt.request is None:
        return InfrastructureLossError(_uncertain(attempt, f"could not be looked for ({error})"))
    return InfrastructureLossError(
        f"{attempt.spec.task.id.label}: the batch system could not be reached for {patience:g} s: "
        f"{error}"
    )


def _unresolved(attempt: _Attempt, patience: float, error: Exception) -> LostError:
    """Why ``attempt`` is lost, of which the batch system could say nothing for ``patience``
    seconds (``error``: a :class:`SchedulerError`), or whose outcome the filesystem could not look
    for that long (an :class:`OSError`)."""
    label = attempt.spec.task.id.label
    if isinstance(error, OSError):
        return InfrastructureLossError(
            f"{label}: whether its job {attempt.job} left an outcome could not be seen for "
            f"{patience:g} s: {error.strerror or error}"
        )
    if attempt.job is None:
        return InfrastructureLossError(_uncertain(attempt, f"could not be looked for ({error})"))
    if isinstance(error, _AbsentError):
        return InfrastructureLossError(
            f"{label}: neither the queue nor the history of the batch system knew its job "
            f"{attempt.job} for {patience:g} s, and it left no outcome"
        )
    return InfrastructureLossError(
        f"{label}: the batch system could not say what became of its job {attempt.job} for "
        f"{patience:g} s: {error}"
    )


PREFLIGHT_RUNTIME = 600.0
"""The most the job that checks where the jobs run needs, in seconds: a recipe and one look."""


_TOLD_EVERY = 300.0  # seconds between two lines about a job that still waits


MEMORY_MARGIN = 1.5
"""How much more than a job was seen to use the memory a message suggests is."""

MEMORY_STEP = 10**9
"""What a suggested memory is said in: whole gigabytes."""


def _elapsed(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


def _unchecked(job: str, info: JobInfo, log: Path) -> str:
    """Why the job that checks where the jobs run, ended as ``info`` says, gave no answer."""
    if info.state is JobState.REMOVED:
        how = f"it was removed ({info.reason or 'no reason given'})"
    elif info.exit_code == RECIPE_FAILED:
        how = "the environment of the profile cannot be set up where it ran"
    elif info.exit_code == LOG_UNWRITABLE:
        how = f"it could not open its log where it ran ({log.parent} is not seen there)"
    elif info.exit_code in _NOT_RUN:
        how = (
            f"it could not run k4opt where it ran (exit status {info.exit_code}): a job runs "
            f"the coordinator's Python, {sys.executable}, which must be there at that path"
        )
    else:
        how = "killed" if info.exit_code is None else f"exit status {info.exit_code}"
    where = f" on {info.host}" if info.host else ""
    return (
        f"the job that checks where the jobs run, {job}, ended{where} without an answer: {how} "
        f"(its log: {log})"
    )


def _job(attempt: _Attempt, info: JobInfo) -> str:
    """The job of ``attempt`` as a message about it begins: its task, its id, and the machine it
    ran on, where the batch system says it."""
    where = f" on {info.host}" if info.host else ""
    return f"{attempt.spec.task.id.label}: its job {info.id}{where}"


def _log(attempt: _Attempt) -> Path:
    """What the job of ``attempt`` wrote, if it started."""
    spec = attempt.spec
    return attempt.root / (spec.task.directory or "") / ATTEMPTS / f"{spec.attempt}.log"


def _ended(attempt: _Attempt, info: JobInfo) -> LostError:
    """Why ``attempt``, whose job ended as ``info`` says, left no outcome."""
    job, log = _job(attempt, info), _log(attempt)
    if info.state is JobState.REMOVED:
        why = info.reason or "no reason given"
        see = f" (its log: {log})" if info.starts else ""
        return InfrastructureLossError(f"{job} was removed ({why}){see}")
    code = info.exit_code
    if code in _NOT_RUN:
        return EnvironmentLossError(
            f"{job} could not run k4opt (exit status {code}): a job runs the coordinator's "
            f"Python, {sys.executable}, which must be there at that path (its log: {log})"
        )
    if code == LOG_UNWRITABLE:
        return InfrastructureLossError(
            f"{job} could not open its log in {log.parent}: the run directory was not there, or "
            "could not be written"
        )
    if code == RECIPE_FAILED:
        return EnvironmentLossError(
            f"{job} could not set up the environment of the profile (its log: {log})"
        )
    how = {
        CLAIMED: "started again after an eviction, its attempt claimed already",
        TERMINATED: "stopped by SIGTERM (evicted, or removed)",
        FENCED: "ended after its attempt was given up",
        UNSEEN: "could not see whether its attempt was given up, and ran nothing",
        UNCLAIMED: "could not claim its attempt, and ran nothing",
        SESSION_UNREAD: "could not read the session's file, and ran nothing",
    }.get(code if code is not None else -1, f"exit status {code}" if code is not None else "killed")
    return InfrastructureLossError(f"{job} ended without an outcome: {how} (its log: {log})")
