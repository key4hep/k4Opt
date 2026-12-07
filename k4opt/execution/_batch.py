"""Internal: the batch backend, which runs each attempt of a task as a job of a batch system.

:class:`BatchBackend` implements the :class:`~k4opt.execution._backends.Backend` contract over any
:class:`~k4opt.execution.batch.JobManager`. It knows attempts, jobs and their files, never what a
task computes: each attempt runs as the portable job of :mod:`k4opt.execution._job`, in the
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
* a job queued or running is waited for, as long as it waits in the queue; one that runs longer
  than its task's own limit and :attr:`~k4opt.execution.batch.Timing.overrun` (hung outside its
  task), or is held, is removed and its attempt lost;
* an ended or removed job (or one the batch system no longer knows) ended its attempt: with its
  outcome file, :data:`~k4opt.execution._backends.LEFT`, for the coordinator to read; without one
  after :attr:`~k4opt.execution.batch.Timing.grace`, lost, saying how the job ended. The
  coordinator gives a lost attempt up by writing that it was, unless the job's outcome came first
  (:func:`~k4opt.execution._attempts.abandon`);
* while the batch system cannot be reached, or cannot say what became of one job (gone from
  the queue, and the search by its tag fails), nothing changes for an attempt, for
  :attr:`~k4opt.execution.batch.Timing.patience` at most, counted for each attempt from the
  first look that could say nothing of it: then it is lost. An attempt handed out during an
  outage (the new attempt of a task whose last one was lost to it) has its own patience from
  then, so an outage costs a task one attempt per patience, never all of them at once.

A cancelled attempt is forgotten at once and its job removed, now or, if the batch system cannot be
reached, at a later look; an attempt given up can never be accepted, whether or not its job still
runs. The jobs of attempts given up that appear late are looked for with one search of the owner's
jobs per look, however many attempts were given up since the session began. A submission whose
answer never came may still create its job after the owner was disowned and its last jobs removed:
no journal outlives the session to remove it then (a later session of the
owner does, before it submits). Such a job costs a start and nothing more: its attempt was given up
in its outcome file, so the job runs nothing (:data:`~k4opt.execution._job.FENCED`). Jobs are only
submitted for an owner (:meth:`BatchBackend.own`, under the study's lock): every job of that owner
the backend did not submit is removed first, and every job of it when it is disowned.
"""

from __future__ import annotations

import os
import subprocess
import time
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path

from k4opt.errors import exists, make_dirs
from k4opt.execution._backends import LEFT, Completion, Handle, InlineBackend, Left
from k4opt.execution._instances import _Bound
from k4opt.execution._job import (
    CLAIMED,
    FENCED,
    TERMINATED,
    UNSEEN,
    Job,
    job_command,
    probe_command,
    write_job,
    write_probe,
)
from k4opt.execution._tasks import Observations, SessionContext, TaskSpec, Workspace
from k4opt.execution._worker import RefusedError, SessionSpec
from k4opt.execution.batch import (
    Batch,
    JobInfo,
    JobRequest,
    JobState,
    JobTags,
    SchedulerError,
)
from k4opt.execution.errors import (
    EnvironmentLossError,
    InfrastructureLossError,
    LostError,
    RunError,
    UnfencedLossError,
)
from k4opt.problem.plan import ATTEMPTS, TaskId
from k4opt.software.recipe import RECIPE_FAILED, launcher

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
        self._spec = spec
        self._batch = batch
        self._here = InlineBackend(context, bound)
        self._roots: dict[str, Path | None] = {}
        self._attempts: dict[Handle, _Attempt] = {}
        self._ended: list[Completion] = []
        self._owner: str | None = None
        self._remove: set[str] = set()  # jobs to remove, which could not be yet
        self._sweep: set[str] = set()  # attempts whose job may appear late: removed if found
        self._swept = 0.0  # when the owner's jobs were last searched for those
        self._polled = 0.0
        # absolute: a job starts wherever its batch system starts it, never where this ran
        self._directory = Path(os.path.abspath(batch.directory))
        self._recipe = batch.recipe.write(self._directory)
        self._cwd = Path.cwd()

    @property
    def capacity(self) -> int:
        return self._batch.capacity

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
        fails. Submits nothing."""
        path = self._directory / f"probe-{os.getpid()}-{time.time_ns()}.pickle"
        write_probe(path, self._spec)
        try:
            done = subprocess.run(
                launcher(self._recipe, self._cwd, probe_command(path)),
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
        finally:
            path.unlink(missing_ok=True)
        said = done.stderr.strip().splitlines()
        if done.returncode == RECIPE_FAILED:
            raise RunError(f"the batch recipe fails here: {said[-1] if said else 'no message'}")
        if done.returncode != 0:
            raise RefusedError(
                "the batch recipe does not make the session's software, so every job would be "
                f"refused: {said[-1] if said else f'exit status {done.returncode}'}"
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

    def disown(self) -> None:
        """Submit no more jobs, and remove every job of the owner, under way or left by a
        cancelled or lost attempt. Raises :class:`~k4opt.execution.RunError` if that cannot be
        confirmed (the jobs then run on, but nothing of them is ever accepted)."""
        owner, self._owner = self._owner, None
        self._forget(list(self._attempts))
        self._sweep.clear()
        if owner is None:
            return
        try:
            self._removed(owner, keep=set())
        except SchedulerError as exc:
            raise RunError(
                f"the jobs of {owner} could not all be removed ({exc}); a later session of it "
                "removes them before it submits any"
            ) from exc

    def _removed(self, owner: str, keep: Collection[str | None]) -> None:
        """Remove every job of ``owner`` but those of ``keep`` still queued, running or held, and
        confirm that none is any more: looked for again, at least three times, and for
        :attr:`~k4opt.execution.batch.Timing.grace` at least, since a batch system reflects a
        removal (and answers at all) only after a while. Raises :class:`SchedulerError` if one is
        still there after that, or the batch system could not be asked."""
        jobs, timing = self._batch.jobs, self._batch.timing
        deadline, looked = time.monotonic() + timing.grace, 0
        while True:
            try:
                live = [
                    job.id for job in jobs.find(owner) if job.id not in keep and job.state in _LIVE
                ]
                if not live:
                    self._remove.clear()
                    return
                jobs.remove(live)
                asked: SchedulerError | None = None
            except SchedulerError as exc:
                asked = exc
            looked += 1
            if looked >= 3 and time.monotonic() >= deadline:
                if asked is not None:
                    raise asked
                raise SchedulerError(
                    f"jobs of {owner} are still there {timing.grace:g} s after they were removed"
                )
            time.sleep(min(timing.poll, 1.0))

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
            write_job(path, Job(self._spec, spec, root, seen))  # kept before it may run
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
        request = JobRequest(
            JobTags(self._owner, spec.workspace, spec.task.id.label, spec.attempt),
            tuple(launcher(self._recipe, self._cwd, job_command(path))),
            attempts / f"{spec.attempt}.log",
            spec.cpus,
        )
        now = time.monotonic()
        try:
            job: str | None = self._batch.jobs.submit(request)
        except SchedulerError:  # submitted or not: looked for by its tag, never submitted again
            job = None
        handle = Handle(spec.workspace, spec.task.id, spec.attempt, job)
        self._attempts[handle] = _Attempt(handle, spec, root, job, now, None if job else now)
        return handle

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
        self._tidy()
        ids = [attempt.job for attempt in self._attempts.values() if attempt.job is not None]
        try:
            known = jobs.query(ids) if ids else {}
        except SchedulerError as exc:
            # nothing is known of any of them: each waits, for its own patience
            lost = f"the batch system could not be reached for {timing.patience:g} s: {exc}"
            return [
                self._lost(attempt, InfrastructureLossError(lost))
                for attempt in list(self._attempts.values())
                if self._out_of_patience(attempt, now)
            ]
        ended: list[Completion] = []
        for attempt in list(self._attempts.values()):
            try:
                completion = self._look(attempt, known, now)
                attempt.unknown = None
            except (SchedulerError, OSError) as exc:
                # what became of it is not known: looked at again next time, for patience at
                # most, whether its job is known (gone from the queue, and not found by its tag)
                # or not (its submission had no answer), or whether the filesystem cannot say
                # if its job left an outcome
                completion = None
                if self._out_of_patience(attempt, now):
                    completion = self._lost(attempt, _unresolved(attempt, timing.patience, exc))
            if completion is not None:
                ended.append(completion)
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
        self, attempt: _Attempt, known: Mapping[str, JobInfo], now: float
    ) -> Completion | None:
        """What became of ``attempt``, if anything did: its completion."""
        timing, spec = self._batch.timing, attempt.spec
        info: JobInfo | None
        if attempt.job is None:  # submitted or not: looked for by its tag
            assert self._owner is not None
            found = self._batch.jobs.find(self._owner, spec.attempt)
            if found:
                first, *others = sorted(found, key=lambda job: job.id)
                if others:
                    self._remove.update(job.id for job in others)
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
            info = known.get(attempt.job) or self._found(attempt)
        if info is not None and info.state in (JobState.QUEUED, JobState.RUNNING):
            attempt.since = None  # a job the batch system lost sight of for a moment, back
            limit = spec.timeout
            if (
                info.state is JobState.RUNNING
                and limit is not None
                and info.started is not None
                and time.time() - info.started > limit + timing.overrun
            ):
                self._remove.add(info.id)
                return self._lost(
                    attempt,
                    InfrastructureLossError(
                        f"{spec.task.id.label}: its job {info.id} ran {timing.overrun:g} s longer "
                        f"than its task's limit ({limit:g} s), and was removed"
                    ),
                )
            return None
        if info is not None and info.state is JobState.HELD:
            self._remove.add(info.id)
            why = info.reason or "no reason given"
            return self._lost(
                attempt,
                InfrastructureLossError(
                    f"{spec.task.id.label}: its job {info.id} was held ({why}) and removed"
                ),
            )
        # ended, removed, or unknown to the batch system: what it left is its outcome file
        if self._has_outcome(attempt):
            return self._done(attempt, LEFT)
        if attempt.since is None:
            attempt.since = now
        if now - attempt.since < timing.grace:
            return None
        return self._lost(attempt, _ended(attempt, info))

    def _found(self, attempt: _Attempt) -> JobInfo | None:
        """The job of ``attempt`` as found by its tag, when the batch system no longer knows it by
        its id."""
        assert self._owner is not None
        found = self._batch.jobs.find(self._owner, attempt.spec.attempt)
        return next((job for job in found if job.id == attempt.job), None)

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

    def _done(self, attempt: _Attempt, ended: LostError | Left) -> Completion:
        del self._attempts[attempt.handle]
        return attempt.handle, ended, Observations()

    def _lost(self, attempt: _Attempt, lost: LostError) -> Completion:
        """``attempt`` is lost: its job, if any, is removed, and its tag looked for until the
        session ends (a submission whose answer never came may still create one)."""
        if attempt.job is not None:
            self._remove.add(attempt.job)
        assert attempt.spec.attempt is not None
        self._sweep.add(attempt.spec.attempt)
        return self._done(attempt, lost)

    def _tidy(self) -> None:
        """Remove the jobs given up, and those of attempts given up that appeared since: found
        by one search of the owner's jobs, at most once per
        :attr:`~k4opt.execution.batch.Timing.poll`, whatever the number of attempts given up."""
        jobs, now = self._batch.jobs, time.monotonic()
        due = now - self._swept >= self._batch.timing.poll
        if self._sweep and self._owner is not None and due:
            self._swept = now
            try:
                found = jobs.find(self._owner)
            except SchedulerError:
                found = []  # looked for again at a later look
            self._remove.update(
                job.id for job in found if job.tags.attempt in self._sweep and job.state in _LIVE
            )
        if self._remove:
            try:
                jobs.remove(sorted(self._remove))
            except SchedulerError:
                return  # removed at a later look, or when the owner is disowned
            self._remove.clear()

    def cancel(self, handles: Collection[Handle]) -> None:
        self._here.cancel(handles)
        given = [handle for handle in handles if handle in self._attempts]
        self._forget(given)
        self._ended = [ended for ended in self._ended if ended[0] not in set(handles)]
        self._tidy()

    def _forget(self, handles: Collection[Handle]) -> None:
        """Give the attempts of ``handles`` up: never reported, their jobs removed, now or later."""
        for handle in handles:
            attempt = self._attempts.pop(handle)
            if attempt.job is not None:
                self._remove.add(attempt.job)
            assert attempt.spec.attempt is not None
            self._sweep.add(attempt.spec.attempt)

    def close_workspace(self, workspace: str) -> None:
        self._roots.pop(workspace, None)
        self._here.close_workspace(workspace)

    def close(self) -> None:
        """Give every attempt up and remove what can be removed now; the owner's other jobs go when
        it is disowned."""
        self._forget(list(self._attempts))
        self._tidy()
        self._roots.clear()
        self._ended.clear()
        self._here.close()


_LIVE = (JobState.QUEUED, JobState.RUNNING, JobState.HELD)


def _uncertain(attempt: _Attempt, what: str) -> str:
    spec = attempt.spec
    return (
        f"{spec.task.id.label}: the submission of attempt {spec.attempt} had no answer, and its "
        f"job {what}"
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
    return InfrastructureLossError(
        f"{label}: the batch system could not say what became of its job {attempt.job} for "
        f"{patience:g} s: {error}"
    )


def _ended(attempt: _Attempt, info: JobInfo | None) -> LostError:
    """Why ``attempt``, whose job ended as ``info`` says (``None``: unknown to the batch system),
    left no outcome."""
    label, job = attempt.spec.task.id.label, attempt.job
    if info is None:
        return InfrastructureLossError(f"{label}: the batch system lost its job {job}")
    if info.state is JobState.REMOVED:
        why = info.reason or "no reason given"
        return InfrastructureLossError(f"{label}: its job {job} was removed ({why})")
    code = info.exit_code
    if code == RECIPE_FAILED:
        return EnvironmentLossError(
            f"{label}: the batch recipe failed where its job {job} ran (see "
            f"{attempt.root / (attempt.spec.task.directory or '')}/{ATTEMPTS}/"
            f"{attempt.spec.attempt}.log)"
        )
    how = {
        CLAIMED: "started again after an eviction, its attempt claimed already",
        TERMINATED: "stopped by SIGTERM (evicted, or removed)",
        FENCED: "ended after its attempt was given up",
        UNSEEN: "could not see whether its attempt was given up, and ran nothing",
    }.get(code if code is not None else -1, f"exit status {code}" if code is not None else "killed")
    return InfrastructureLossError(f"{label}: its job {job} ended without an outcome ({how})")
