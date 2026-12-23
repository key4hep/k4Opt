"""Internal: the tasks of candidates, run through a scheduler and a backend.

:func:`_drive` runs the tasks of candidates prepared by :mod:`k4opt.execution._binding` (their
geometry, every stage of each sample that their evaluators read, each once, and each evaluation
once: an evaluator on one of its samples, or on the candidate, with the outputs of the tasks it
reads). Each task that is ready, when the scheduler (:mod:`k4opt.execution._schedule`) gives it a
slot, is described as plain data from the results of the tasks it reads
(:mod:`k4opt.execution._describe`) and handed to a backend
(:mod:`k4opt.execution._backends`); what it left behind becomes its result. A task whose needs did
not all succeed is ``blocked`` and not run. Each ``valid`` result must carry the metrics the
objectives and constraints name of it, and the artifacts its evaluator declares; every artifact
must be a file in the evaluation's own directory, and is hashed once, when the evaluation
returns. A task whose input files changed since they were made fails. Once all its tasks ended,
:func:`_finish_plan` makes the candidate's :class:`~k4opt.record.CandidateRecord`.

Each time a task is handed out it runs as a new attempt, and the coordinator follows the attempt
it handed out last, alone: a completion of any other is dropped before anything is taken from it.
An attempt the backend lost (:class:`~k4opt.execution.errors.LostError`) is given up, its outcome
file saying so unless it wrote one first (:func:`~k4opt.execution._attempts.abandon`), and the task
runs again as a new attempt, as many times as the backend's ``retries``; then the loss stops the
candidate, without a record, and whoever asked for it evaluates it again or not. A loss is never
a result: the record of a task names the attempts lost before it (``lost``).

Only the required tasks decide the candidate's status: the evaluations its objectives and
constraints name, those of bindings marked ``required: true``, and what they read. Every other
evaluation is a diagnostic: it runs, and its record is kept, but it neither fails the candidate
nor makes it invalid, and a supplied stage only diagnostics read does not keep the record from
representing the candidate.
"""

from __future__ import annotations

import contextlib
import time
from collections import deque
from collections.abc import Callable, Collection, Generator, Hashable, Mapping
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path

from k4opt.evaluation import (
    CandidateKey,
    Declaration,
    EvaluationRecord,
    EvaluationResult,
    Scalar,
    Status,
)
from k4opt.execution._attempts import (
    abandon,
    accept,
    check_resolved,
    decode,
    encode,
    here,
    new_attempt,
    publish_outcome,
    read_outcome,
    same_outcome,
)
from k4opt.execution._backends import Backend, Exceeded, Handle, Left
from k4opt.execution._binding import task_cpus
from k4opt.execution._describe import describe, seen
from k4opt.execution._files import Made, Observed, Tree, local, local_artifact
from k4opt.execution._preflight import Rejected, _Prepared
from k4opt.execution._reuse import REUSED, Reuse, Source, made, reused
from k4opt.execution._schedule import Scheduler
from k4opt.execution._tasks import (
    GeometryWork,
    Observations,
    TaskOutcome,
    TaskSpec,
    Workspace,
)
from k4opt.execution._work import asked
from k4opt.execution._worker import RefusedError, TaskError
from k4opt.execution.errors import (
    EnvironmentLossError,
    InfrastructureLossError,
    LostError,
    ResourceLossError,
    RunError,
    UnexplainedLossError,
    UnfencedLossError,
    as_loss,
)
from k4opt.frozen import FrozenMap, Json
from k4opt.hashing import Stat
from k4opt.problem.plan import ATTEMPTS, Judging, Kind, Task, TaskId, represents_candidate
from k4opt.problem.statistics import Statistics
from k4opt.record.results import CandidateRecord, TaskResult
from k4opt.record.signature import SIGNATURE


@dataclass(slots=True)
class _Run:
    """One candidate under way, as its coordinator follows it: its workspace, what its preflight
    prepared, its key, the files the caller supplied for its stages and how its geometry is made.
    ``started`` is when its evaluation began, its checks included; ``specs`` holds the
    description of each task handed out, ``results`` its results once all its tasks ended, and
    ``error`` what stopped it, if anything did. ``observed`` holds, by task, what is watched of
    the files each task that ran made, from when its result came until the candidate is
    published: what the tasks that read them check, and the candidate checks at its end; a task
    that never ran (blocked) has none. ``rejected`` says why an evaluator rejected it, in which
    case nothing of it was created and it has no ``prepared``. ``request``, ``values`` and
    ``reference`` (what its record says it was made for) are the caller's. ``signatures`` holds
    the signature of each stage handed out (:mod:`k4opt.record.signature`), which its result
    carries. ``relies`` holds the records of the other candidates of the session whose outputs
    it reused before they were published: it is published only if they were. ``outcomes`` holds
    the SHA-256 of the outcome file of each attempt that ended (:mod:`k4opt.execution._attempts`),
    until the coordinator accepts it. ``handles`` holds the handle of the attempt of each task
    handed out last, the only one the coordinator takes a completion of; ``lost`` the attempts of
    each task that were lost before it (their id, cause and message), and ``ran`` where the
    attempt it took of each ran (its host, and its job if a batch system ran it)."""

    workspace: Workspace
    prepared: _Prepared | None
    key: CandidateKey = ()
    supplied: Mapping[TaskId, Path] = field(default_factory=dict)
    geometry: GeometryWork | None = None
    started: float = 0.0
    specs: dict[TaskId, TaskSpec] = field(default_factory=dict)
    results: dict[TaskId, TaskResult] = field(default_factory=dict)
    observed: dict[TaskId, Observed] = field(default_factory=dict)
    error: Exception | None = None
    rejected: Rejected | None = None
    own_refs: bool = False
    request: object = None
    values: Mapping[str, Scalar] = field(default_factory=dict)
    reference: object = None
    signatures: dict[TaskId, Mapping[str, Json]] = field(default_factory=dict)
    # the request's: the events and seeds its stages were configured with
    statistics: Statistics = field(default_factory=Statistics)
    replicate: int = 0  # the request's: the replicate of its seeds
    judging: Judging | None = None  # what it is evaluated for, as its preflight settled it
    relies: set[str] = field(default_factory=set)
    # the SHA-256 of the outcome of the attempt of each task that ended, until it is accepted
    outcomes: dict[TaskId, str] = field(default_factory=dict)
    handles: dict[TaskId, Handle] = field(default_factory=dict)
    lost: dict[TaskId, list[dict[str, Json]]] = field(default_factory=dict)
    ran: dict[TaskId, dict[str, Json]] = field(default_factory=dict)


ATTEMPT = "attempt"
"""The key of a task's provenance that names the attempt it ran as."""

RAN = "ran"
"""The key of a task's provenance that says where its attempt ran: its host, and the job of a
batch system that ran it."""

LOST = "lost"
"""The key of a task's provenance that lists the attempts of it that were lost before it."""


def _result(run: _Run, task: Task, outcome: TaskOutcome, observed: Observations) -> TaskResult:
    """The coordinator's result of ``task`` of ``run`` from what it left behind, with what is
    watched of the files it made kept in ``run.observed``; the record of an evaluation holds the
    request it was asked, its files where the workspace is here."""
    assert run.prepared is not None
    root = run.workspace.root
    spec = run.specs[task.id]
    result, run.observed[task.id] = to_result(task, outcome, observed, root, spec.own)
    provenance = dict(result.provenance)
    if spec.attempt is not None:  # which attempt the record names, of the task's directory
        provenance[ATTEMPT] = spec.attempt
    if task.id in run.ran:
        provenance[RAN] = FrozenMap(run.ran[task.id])
    if run.lost.get(task.id):
        provenance[LOST] = tuple(FrozenMap(each) for each in run.lost[task.id])
    result = replace(result, provenance=FrozenMap(provenance))
    if task.id.kind is not Kind.EVALUATOR:
        return result
    declaration = _declaration(run.prepared, task.id)
    returned, workdir = local_result(outcome, root)
    request = asked(run.specs[task.id], root)
    if workdir is not None:  # it was called, in its own directory
        request = replace(request, workdir=workdir)
    record = EvaluationRecord(
        request, returned, declaration.name, declaration.version, run.key, outcome.call_seconds
    )
    return replace(result, record=record)


def _declaration(prepared: _Prepared, task: TaskId) -> Declaration:
    """What the class of the binding of the evaluation ``task`` declares: its name and version
    are the evaluator's own, never the problem's."""
    for each, bound in prepared.binding.evaluations:
        if each == task:
            return bound.declaration
    raise AssertionError(f"{task.label} is no evaluation of the session")  # pragma: no cover


@dataclass(frozen=True, slots=True)
class Activity:
    """What runs at a moment of :meth:`~k4opt.execution.EvaluationSession.evaluate_each`: the
    ``candidates`` under way, and the ``busy`` of the ``capacity`` job slots their running tasks
    hold (a simulation on several threads holds as many). On a batch system, ``jobs`` says how
    many of its jobs are ``queued``, ``running`` and ``held``, as the batch system last said
    (``None`` where tasks run on this machine), and ``waits`` why jobs wait for something else
    than their turn, each reason once."""

    candidates: int
    busy: int
    capacity: int
    jobs: Mapping[str, int] | None = None
    stages: tuple[StageCount, ...] = ()
    waits: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class StageCount:
    """How far the tasks of one kind (the geometry, a stage such as ``simulation``, an
    evaluator's binding) of the candidates taken so far have got: ``done`` of ``total``, and of
    the others, how many ``running`` and, on a batch system, ``queued`` (waiting to start)."""

    name: str
    done: int
    total: int
    running: int = 0
    queued: int = 0


type Check = Callable[[_Run, TaskOutcome | None, TaskResult], None]
"""What the coordinator checks of each result as it comes, raising to stop its candidate; a
reused stage has no outcome of its own."""

type Sign = Callable[[_Run, Task, Mapping[TaskId, TaskResult]], Mapping[str, Json] | None]
"""The signature of a task of a candidate, from the results of what it reads, ``None`` for one
that has none (:mod:`k4opt.record.signature`): what the coordinator attaches to its result."""

type Keep = Callable[[_Run, TaskResult, Mapping[TaskId, TaskResult], str], None]
"""Told of each stage of a candidate that made its output, once the coordinator accepted its
attempt (from the results of the candidate so far, and the SHA-256 of the attempt's outcome): keeps
it for later evaluations, whatever becomes of the candidate."""

_WAIT = 0.2  # seconds the coordinator waits for a task to end before it looks around again


class Wait(Enum):
    """What a source of candidates gives when it has none now but may have one once a candidate
    under way ended (:data:`WAIT`)."""

    WAIT = "wait"


WAIT = Wait.WAIT
"""Nothing now: ask again once a candidate ended (an optimizer whose next proposal waits for
the results of those under way, a study whose next step waits for its trials)."""


def _drive(
    scheduler: Scheduler,
    backend: Backend,
    runs: dict[str, _Run],
    pull: Callable[[], _Run | Wait | None],
    check: Check | None = None,
    activity: Callable[[Activity], None] | None = None,
    sign: Sign | None = None,
    reuse: Reuse | None = None,
    keep: Keep | None = None,
) -> Generator[_Run]:
    """Run the tasks of candidates until there are none left; yield each candidate once all its
    tasks ended (``results``), or once its work raised (``error``: its other tasks are stopped).

    ``pull`` gives the next candidate, or ``None`` once there is none; it is called only when the
    scheduler is idle and fewer candidates are under way, or held for another (below), than it
    has slots, after every candidate that ended was yielded, so with one slot the candidates run
    one after another, each in plan order. The second condition limits what an optimizer
    proposes, not what runs: of the candidates it was given, no more than the slots are ever
    without an answer, and a slot left free by a stage that waits for its twin (below) goes to
    the tasks of the candidates under way, never to a further candidate, whose stages would most
    likely wait too, proposed before anything was learnt from the others. ``pull`` may give
    :data:`WAIT` instead: none now, but maybe once a candidate under way ended; it is then not
    called again until one was yielded; the loop raises :class:`~k4opt.execution.RunError` if
    none is under way then (none would end). ``runs`` holds the candidates under way, by
    workspace. Leaving the loop early (``close()``, an exception) stops every task still running.
    ``activity`` is told what runs whenever that changed. ``sign`` gives the signature of a task
    before it is handed out, which its result then carries in its provenance.

    With ``reuse``, a stage whose signature already made an output reuses it and is not run, and
    one whose signature runs for another stage (of another candidate, or of another sample of its
    own) is parked by the scheduler, holding no slot, until that one ended: it then reuses its
    output, or, if there is none, is ready to run again (:mod:`k4opt.execution._reuse`). A
    candidate that reused the output of another that was not published yet is yielded only after
    that one, so that the caller publishes it first, or not. A candidate waits for, and reuses
    before it is published, only what a candidate added before it makes: a stage whose twin runs
    for a later one, or was made by a later one not yet published, runs itself. So no two
    candidates ever rely on each other, whatever order their tasks end in (the geometry of a
    later candidate made first, its stages started before those of an earlier one alike, which
    would otherwise wait for them while the later waits for another of the earlier's). Each task
    may run as long as its description says
    (:attr:`~k4opt.execution._tasks.TaskSpec.timeout`), which the backend enforces.

    ``keep`` is told of each stage that made its output, once accepted. The stages kept of a
    candidate whose evaluation is lost stand in for others again at once, as recorded ones
    (:meth:`~k4opt.execution._reuse.Reuse.recover`): it is evaluated again, without them.
    """
    pulling = True
    paused = False  # the source waits for a candidate to end before it gives another
    told: Activity | None = None
    # how far each kind of task got, over every candidate taken, in the order kinds were met
    done: dict[str, int] = {}
    total: dict[str, int] = {}
    finished: dict[str, set[TaskId]] = {}  # by candidate, the tasks counted done
    ended: list[_Run] = []
    held: list[_Run] = []  # ended, but relying on a candidate not yet yielded
    # the signatures whose stage ended or stopped, with stages perhaps parked on them
    settling: deque[str] = deque()
    order: dict[str, int] = {}  # the candidates added, by workspace, in the order they were

    def before(other: Hashable, key: str) -> bool:
        """Whether the candidate ``other`` is ``key`` or was added before it, or is none of this
        loop's (an earlier evaluation's, published)."""
        return other == key or order.get(str(other), -1) < order[key]

    def usable(key: str) -> Callable[[Source], bool]:
        """Which outputs the candidate ``key`` may reuse: one published, or made by itself or a
        candidate added before it, never one a later candidate made and has yet to publish."""
        assert reuse is not None
        return lambda source: not reuse.pending(source.record) or before(source.record, key)

    def release() -> None:
        """Yield, after them, the candidates held for others that are no longer under way."""
        waiting = {run.workspace.id for run in (*runs.values(), *held)}
        while True:
            free = [run for run in held if not (run.relies - {run.workspace.id}) & waiting]
            if not free:
                return
            for run in free:
                held.remove(run)
                ended.append(run)
                waiting.discard(run.workspace.id)

    def tell() -> None:
        nonlocal told
        counts = getattr(backend, "counts", None)  # a batch system's alone
        jobs = None if counts is None else FrozenMap(counts())
        states = getattr(backend, "states", None)  # by handle, where a batch system says
        state = {} if states is None else states()
        reasons = getattr(backend, "waits", None)
        running: dict[str, int] = {}
        queued: dict[str, int] = {}
        for run in runs.values():
            for task, handle in run.handles.items():
                waits = state.get(handle) in ("queued", "held")
                into = queued if waits else running
                into[_kind(task)] = into.get(_kind(task), 0) + 1
        stages = tuple(
            StageCount(name, done.get(name, 0), count, running.get(name, 0), queued.get(name, 0))
            for name, count in total.items()
        )
        why = () if reasons is None else reasons()
        now = Activity(len(runs), scheduler.busy, scheduler.capacity, jobs, stages, why)
        if activity is not None and now != told:
            told = now
            activity(now)

    def stop(run: _Run, error: Exception) -> None:
        run.error = error
        if run.prepared is not None:  # what it will not do is no longer to be done
            counted = finished.pop(run.workspace.id, set())
            for task in run.prepared.plan.tasks:
                if task.id not in counted and _kind(task.id) in total:
                    total[_kind(task.id)] -= 1
        key = run.workspace.id
        running = scheduler.drop(key)  # its parked stages too, which were never handed out
        _give_up([(run, running)], backend)
        backend.close_workspace(key)
        runs.pop(key, None)
        ended.append(run)
        release()
        if reuse is not None:  # what was parked on its stages runs itself
            settling.extend(reuse.forget(key))
            if isinstance(error, LostError):
                recover(run, reuse)

    def submit(run: _Run, task: Task) -> None:
        """Describe ``task`` of ``run`` and hand it to the backend."""
        try:
            assert run.prepared is not None
            # a task that writes runs as a new attempt, which whatever runs it claims
            writes = task.directory is not None and run.workspace.root is not None
            attempt = new_attempt() if writes else None
            spec = describe(
                task,
                run.prepared,
                run.workspace,
                scheduler.results(run.workspace.id),
                run.observed,
                supplied=run.supplied.get(task.id),
                geometry=run.geometry,
                attempt=attempt,
            )
            run.specs[task.id] = spec
            # the attempt is the task's from before it is handed out: whatever comes of an
            # earlier one is not taken, and one interrupted as it is handed out (Ctrl-C while
            # a batch system is asked to run it) is given up like any other, whether or not
            # the backend came to know it
            run.handles[task.id] = Handle(spec.workspace, task.id, spec.attempt)
            run.handles[task.id] = backend.submit(spec, seen(task, run.observed))
        except Exception as exc:
            stop(run, as_loss(exc, task.id.label))

    def share(run: _Run, task: Task) -> None:
        """Sign the started ``task`` of ``run``, then reuse what a stage of its signature made,
        park it while one runs, or hand it to the backend."""
        key = run.workspace.id
        try:
            signature = None if sign is None else sign(run, task, scheduler.results(key))
        except (
            Exception
        ) as exc:  # what it is made from, read: a filesystem that fails is no verdict
            stop(run, as_loss(exc, task.id.label))
            return
        if signature is None or reuse is None:
            if signature is not None:
                run.signatures[task.id] = signature
            submit(run, task)
            return
        run.signatures[task.id] = signature
        digest = str(signature["sha256"])
        if (found := reuse.find(digest, usable(key))) is not None:
            take(run, task, found)
        elif any(before(runner, key) for runner in reuse.runners(digest)):
            scheduler.park(key, task.id, digest)
        else:  # none runs it, or only later candidates, which may come to wait for this one
            reuse.start(digest, key)
            submit(run, task)

    def take(run: _Run, task: Task, found: tuple[Source, Stat]) -> None:
        """``task`` of ``run`` ends with the output ``found``, which it reuses."""
        assert reuse is not None
        source, stat = found
        try:
            root = run.workspace.root
            assert root is not None  # a candidate whose stage writes a file has a directory
            result, run.observed[task.id] = reused(task, source, stat, root)
        except Exception as exc:
            stop(run, as_loss(exc, task.id.label))
            return
        if source.record != run.workspace.id and reuse.pending(source.record):
            run.relies.add(source.record)
        complete(run, task, result)

    def settle(digest: str) -> None:
        """The stage with signature ``digest`` ran no more: each stage parked on it reuses what
        it made or, without an output, is ready to run itself (the first to start then runs it,
        and those after it park again), unless a stage with it still runs for its candidate or
        one added before it: it waits for that one, which settles it when it ends."""
        assert reuse is not None
        for key, task in scheduler.parked(digest):  # once, in their order
            if str(key) not in runs:  # stopped meanwhile, its parked stages with it
                continue
            found = reuse.find(digest, usable(str(key)))
            if found is not None:
                take(runs[str(key)], task, found)
            elif not any(before(runner, str(key)) for runner in reuse.runners(digest)):
                scheduler.unpark(key, task.id)

    def advance() -> None:
        """Hand out each task the scheduler starts, and settle each signature whose stage ended,
        one at a time, until neither is left: what one step makes ready or parks, the next takes
        up, so no handler calls back into another."""
        while True:
            if (item := scheduler.next()) is not None:
                key, task = item
                share(runs[str(key)], task)
            elif settling:
                settle(settling.popleft())
            else:
                return

    def complete(
        run: _Run, task: Task, result: TaskResult, outcome: TaskOutcome | None = None
    ) -> None:
        """``task`` of ``run`` ended with ``result`` (from ``outcome``, if it ran): check it and
        take it; the stages parked on it are settled next (:func:`advance`)."""
        key = run.workspace.id
        signature = run.signatures.get(task.id)
        if signature is not None:
            provenance = {**result.provenance, SIGNATURE: signature}
            if reuse is not None and REUSED not in result.provenance:
                # an output of an earlier session that it would have reused, and why it did not
                refused = reuse.refusal(str(signature["sha256"]))
                if refused is not None:
                    provenance["not_reused"] = refused
            result = replace(result, provenance=FrozenMap(provenance))
        try:
            if check is not None:
                check(run, outcome, result)
            scheduler.finished(key, result)
            spec = run.specs.get(task.id)
            if outcome is not None and spec is not None and spec.attempt is not None:
                root, directory = run.workspace.root, task.directory
                assert root is not None
                assert directory is not None
                sha256 = run.outcomes.pop(task.id)
                try:
                    accept(root, directory, task.id, spec.attempt, sha256, run.workspace.id)
                except OSError as exc:  # no record could name it: the filesystem's failure
                    raise UnfencedLossError(
                        f"{task.id.label}: attempt {spec.attempt} could not be accepted in "
                        f"{root / directory}: {exc.strerror or exc}"
                    ) from None
                if signature is not None and keep is not None and made(task, result, key, root):
                    keep(run, result, scheduler.results(key), sha256)
        except Exception as exc:  # the coordinator's checks of it, and its acceptance
            stop(run, as_loss(exc, task.id.label))  # which ends the stages it ran for others
            return
        done[_kind(task.id)] = done.get(_kind(task.id), 0) + 1
        finished.setdefault(key, set()).add(task.id)
        if signature is not None and reuse is not None and REUSED not in result.provenance:
            # taken from a candidate under way: its output stands in for others until it stops
            digest = str(signature["sha256"])
            reuse.ended(digest, key, made(task, result, key, run.workspace.root))
            settling.append(digest)
        if scheduler.done(key):
            finished.pop(key, None)
            run.results = scheduler.remove(key)
            backend.close_workspace(key)
            del runs[key]
            held.append(run)
            release()

    try:
        while True:
            advance()
            tell()
            for handle, left, observed in backend.wait(_WAIT) if scheduler.running else []:
                found = runs.get(handle.workspace)
                if found is None or found.handles.get(handle.task) != handle:
                    continue  # stopped meanwhile, or an attempt given up: nothing is taken of it
                run = found
                assert run.prepared is not None
                task = run.prepared.plan[handle.task]
                del run.handles[task.id]  # ended: what else comes of it is not taken
                try:
                    outcome, observed = _left(run, task, left, observed)
                    if isinstance(outcome, UnfencedLossError):
                        raise outcome  # no new attempt where nothing can be written
                    if isinstance(outcome, LostError):
                        # a worker of this machine that refused the session would refuse the
                        # next attempt too: the candidate stops at once, lost
                        stopping = _retried(
                            run, task.id, outcome, backend, again=not isinstance(left, RefusedError)
                        )
                        if stopping is None:
                            submit(run, task)  # a new attempt, in the slot the lost one held
                            continue
                        raise stopping
                    if isinstance(outcome, Exception):  # raised where the task ran
                        raise outcome
                    if handle.job is not None:
                        run.ran.setdefault(task.id, {})["job"] = handle.job
                    result = _result(run, task, outcome, observed)
                except Exception as exc:
                    stop(run, exc)
                    continue
                complete(run, task, result, outcome)
            advance()  # what is idle is known only once what waited for these was settled
            tell()
            if ended:
                paused = False  # what the source waited for may have ended
            yield from ended
            ended.clear()
            # one candidate per slot at most, under way or held for another's record: the
            # optimizer's proposals not yet answered, not the slots, are limited here (a parked
            # stage holds no slot)
            proposed = len(runs) + len(held)
            if pulling and not paused and scheduler.idle and proposed < scheduler.capacity:
                pulled = pull()
                if pulled is None:
                    pulling = False
                elif pulled is WAIT:
                    if not runs and not held:
                        raise RunError(
                            "the candidates' source waits for a candidate to end, but none is "
                            "under way"
                        )
                    paused = True
                elif pulled.prepared is None:  # rejected or failed before anything was created
                    yield pulled
                else:
                    runs[pulled.workspace.id] = pulled
                    order[pulled.workspace.id] = len(order)
                    backend.open(pulled.workspace)
                    plan, contexts = pulled.prepared.plan, pulled.prepared.contexts
                    for task in plan.tasks:
                        total[_kind(task.id)] = total.get(_kind(task.id), 0) + 1
                    costs = {t.id: backend.cost(task_cpus(contexts, t)) for t in plan.tasks}
                    scheduler.add(pulled.workspace.id, plan, costs)
                continue
            if not runs:  # and nothing more to pull now: a free slot would have pulled
                # those held for each other: none that relies on an unpublished one is published
                yield from held
                if pulling and held:  # what the paused source waited for
                    held.clear()
                    paused = False
                    continue
                return
            # each candidate under way has a task running, ready, or parked on one that runs
            assert scheduler.running or not scheduler.idle
    finally:
        # all at once: a batch system is asked once, however many candidates are under way
        _give_up([(run, scheduler.drop(key)) for key, run in runs.items()], backend)
        for key in runs:
            backend.close_workspace(key)
        if reuse is not None:  # none of these is published now: a later evaluation waits for
            # none of their stages, and reuses none of their outputs
            for run in (*runs.values(), *held, *ended):
                reuse.forget(run.workspace.id)
        runs.clear()


def recover(run: _Run, reuse: Reuse) -> None:
    """Let the stages kept of ``run``, whose evaluation was lost, stand in for others."""
    root, made_for = run.workspace.root, run.reference
    if root is not None:
        reuse.recover(root, made_for if isinstance(made_for, Mapping) else None)


def _give_up(stopped: Collection[tuple[_Run, Collection[TaskId]]], backend: Backend) -> None:
    """Give up the attempts under way of each run and its tasks: cancelled in ``backend``, and each
    abandoned in its outcome file unless it ended first, so that an execution of it that starts
    late (a job a batch system creates after its submission seemed to fail) runs nothing, and one
    that still runs can write no outcome."""
    given = [
        (run, run.handles.pop(task))
        for run, tasks in stopped
        for task in tasks
        if task in run.handles
    ]
    backend.cancel([handle for _, handle in given])
    for run, handle in given:
        root, spec = run.workspace.root, run.specs[handle.task]
        if root is None or spec.attempt is None or spec.task.directory is None:
            continue
        with contextlib.suppress(FileExistsError, OSError):  # ended first, or cannot be said
            abandon(root, spec, LostError(f"{handle.task.label}: given up with its candidate"))


def _retried(
    run: _Run, task: TaskId, lost: LostError, backend: Backend, again: bool = True
) -> LostError | None:
    """``None`` if ``task`` of ``run``, whose attempt was ``lost``, runs again as a new attempt,
    as often as ``backend`` allows (the lost one kept in ``run.lost``, which its record names);
    otherwise the loss that stops its candidate, which says how many attempts were lost. Not
    ``again``, or of a loss that is final (:class:`~k4opt.execution.errors.LostError`): a new
    attempt would be lost the same way (a worker of this machine refused the session: so would
    the next), and the candidate stops now, however many retries remain."""
    spec = run.specs[task]
    tried = run.lost.setdefault(task, [])
    if again and not lost.final and len(tried) < backend.retries:
        tried.append({"attempt": spec.attempt, "cause": lost.cause, "message": str(lost)})
        return None
    if not tried:
        return lost
    return type(lost)(f"{lost} (attempt {len(tried) + 1}; the {len(tried)} before it lost too)")


def _refusal_lost[T](ended: T) -> T | EnvironmentLossError:
    """``ended`` as the coordinator takes it: a worker of this machine that refused the session
    (:class:`~k4opt.execution._worker.RefusedError`: other k4opt code, another software
    environment) never ran the task, an :class:`~k4opt.execution.errors.EnvironmentLossError`,
    as the outcome file it wrote says, and as a job's refusal is read (:func:`decode`)."""
    if isinstance(ended, RefusedError):
        return EnvironmentLossError(str(ended))
    return ended


def _taken_over(
    run: _Run,
    task: Task,
    lost: ResourceLossError,
    taken: tuple[TaskOutcome | Exception, Observations],
) -> tuple[TaskOutcome | Exception, Observations]:
    """What the attempt of ``task`` of ``run`` whose outcome file says ``taken`` ended with,
    its batch system saying its job went beyond a limit (``lost``), as :func:`_over` decides:
    the outcome it took is dropped where the limit replaces it."""
    over = _over(lost, taken[0])
    if over is taken[0]:
        return taken
    run.outcomes.pop(task.id, None)  # no outcome of the task's: the limit, as a loss is
    run.ran.pop(task.id, None)
    return over, Observations()


def _over(lost: ResourceLossError, taken: TaskOutcome | Exception) -> TaskOutcome | Exception:
    """What an attempt whose job its batch system says went beyond one of its limits (``lost``)
    ended with, its outcome file saying ``taken``:

    * a success (made, valid, or invalid: computed in full) stands: what it measured is whole;
    * killed from outside (:class:`~k4opt.execution.errors.UnexplainedLossError`: the kernel
      killing a program at the job's memory limit): the limit is why;
    * a stage or an evaluation that failed, or what the task's own work raised (no error of
      k4opt's): no verdict on a run that went beyond its limit, which may be why; the limit, with
      what it ended with said;
    * any other loss (another environment, the infrastructure), or an error of k4opt's (a
      provenance or configuration error): stands, as its diagnostic says."""
    if isinstance(taken, TaskOutcome):
        if taken.status != Status.FAILED.value:
            return taken
        said = taken.message or "failed"
    elif isinstance(taken, UnexplainedLossError):
        return lost
    elif isinstance(taken, TaskError):
        said = str(taken)
    else:
        return taken
    over = ResourceLossError(f"{lost} (the task ended with: {said})")
    over.__cause__ = taken if isinstance(taken, Exception) else None
    return over


def _left(
    run: _Run, task: Task, ended: TaskOutcome | Exception | Left, observed: Observations
) -> tuple[TaskOutcome | Exception, Observations]:
    """What the attempt of ``task`` of ``run`` left, as the coordinator takes it.

    The attempt's outcome file is what the coordinator takes, the first written of it
    (:mod:`k4opt.execution._attempts`):

    * :data:`~k4opt.execution._backends.LEFT`: what ran it wrote it there (a job), and that file is
      read; with the limit its batch system says the job went beyond
      (:class:`~k4opt.execution._backends.Exceeded`), as :func:`_over` says;
    * a :class:`~k4opt.execution.errors.LostError` attempt is given up (:func:`abandon`), unless it
      wrote its outcome first (late: that is taken instead);
    * any other outcome is written there by the coordinator and read back, so that every task's
      outcome is one any coordinator could take from the file alone; if what ran it wrote one
      first, it must agree with what came back (an outcome the same, or an exception for an
      exception, raised as the file says, with the traceback the job wrote).

    An outcome that cannot be read is an :class:`~k4opt.execution.errors.InfrastructureLossError`:
    it is never taken, and its file gives the attempt up as well as an ``abandoned`` one would. An
    outcome of another attempt, or whose files are not in the attempt's own directory, as named or
    where their links lead, is refused: :class:`~k4opt.execution.RunError`. A task that writes
    nothing (no attempt) is taken as it ended."""
    spec = run.specs[task.id]
    root, directory = run.workspace.root, task.directory
    if spec.attempt is None or root is None or directory is None:
        if isinstance(ended, Left):
            raise RunError(f"{task.id.label}: ran as no attempt, but its outcome is in a file")
        return _refusal_lost(ended), observed
    if isinstance(ended, Exceeded):
        return _taken_over(run, task, ended.lost, _taken(run, task, spec, root, directory))
    if isinstance(ended, Left):
        return _taken(run, task, spec, root, directory)
    if isinstance(ended, LostError):
        try:
            abandon(root, spec, ended)
        except FileExistsError:  # it ended first: what it wrote is its outcome
            written = _taken(run, task, spec, root, directory)
            if isinstance(ended, ResourceLossError):
                # its batch system said the job went beyond a limit before its outcome could
                # be seen (a shared filesystem shows it late): as with the outcome seen first
                return _taken_over(run, task, ended, written)
            return written
        except OSError as exc:  # lost, and not given up either: the loss stays a loss
            if isinstance(ended, UnfencedLossError):
                return ended, observed  # the directory that could not be written, still
            return _unfenced(task, spec, ended, exc), Observations()
        return ended, observed
    encoded = encode(spec, ended, observed, here())
    try:
        run.outcomes[task.id] = publish_outcome(root, directory, spec.attempt, encoded)
    except OSError as exc:
        if not isinstance(exc, FileExistsError):
            # it ended, but what it left cannot be kept: nothing is accepted that no file
            # holds, and a filesystem that fails is no verdict on the candidate
            unkept = UnfencedLossError(
                f"{task.id.label}: the outcome of attempt {spec.attempt} could not be written "
                f"in {root / directory}: {exc.strerror or exc}"
            )
            return unkept, Observations()
        # written where it ran: the file is the attempt's outcome
        try:
            held, sha256 = read_outcome(root, directory, spec.attempt)
            taken, seen = decode(held, spec)  # of this attempt, its files in its directory
        except InfrastructureLossError as spoiled:  # unreadable or incomplete: never taken
            return spoiled, Observations()
        except FileNotFoundError as exc:  # there as it was written, gone as it is read
            lost = InfrastructureLossError(
                f"{task.id.label}: the outcome of attempt {spec.attempt} was there, and cannot "
                f"be found now in {root / directory}: {exc.strerror or exc}"
            )
            return lost, Observations()
        failed = isinstance(taken, Exception)
        if failed != isinstance(ended, Exception) or (
            not failed and not same_outcome(held, encoded)
        ):
            raise RunError(
                f"{task.id.label}: the outcome its attempt wrote is not what came back"
            ) from None
        if isinstance(taken, TaskOutcome) and (unresolved := _unresolved(taken, spec, root)):
            return unresolved, Observations()
        run.ran[task.id] = _where(held)
        if isinstance(taken, TaskOutcome):
            run.outcomes[task.id] = sha256
        return taken, seen
    if isinstance(ended, Exception):
        run.ran[task.id] = _where(encoded)
        return _refusal_lost(ended), observed
    taken, seen = decode(encoded, spec)
    if isinstance(taken, Exception) or not same_outcome(encode(spec, taken, seen, here()), encoded):
        raise RunError(f"{task.id.label}: its outcome does not hold what the task returned")
    unresolved = _unresolved(taken, spec, root)
    if unresolved is not None:
        del run.outcomes[task.id]  # an outcome never taken, as one that cannot be read
        return unresolved, Observations()
    run.ran[task.id] = _where(encoded)
    return taken, seen


OUTCOME_LOOKS = (0.0, 0.1, 0.5, 2.0)
"""How long before each look for an outcome that is there (it cannot be written again) and not
found (it cannot be read), in seconds: a shared filesystem may show a file to one call before
another."""


def _kind(task: TaskId) -> str:
    """The kind of task ``task`` is, as progress counts it: the geometry, a stage, an evaluator's
    binding."""
    return task.name


def _taken(
    run: _Run, task: Task, spec: TaskSpec, root: Path, directory: str
) -> tuple[TaskOutcome | Exception, Observations]:
    """The outcome the attempt of ``task`` of ``run`` wrote, read from its file: an
    :class:`~k4opt.execution.errors.InfrastructureLossError` if it cannot be read, or if there is
    none (the attempt is then given up, unless it wrote one meanwhile: looked for again, as
    often as :data:`OUTCOME_LOOKS` says, then lost too)."""
    assert spec.attempt is not None
    for pause in OUTCOME_LOOKS:
        time.sleep(pause)
        try:
            held, sha256 = read_outcome(root, directory, spec.attempt)
            taken, seen = decode(held, spec)  # of this attempt, its files in its directory
        except InfrastructureLossError as exc:
            # unreadable or incomplete: never taken, and its file keeps any other from being
            # written
            return exc, Observations()
        except FileNotFoundError:
            lost = InfrastructureLossError(
                f"{task.id.label}: its attempt {spec.attempt} left no outcome"
            )
            try:
                abandon(root, spec, lost)
            except FileExistsError:  # written just now, or there and not seen here yet
                continue
            except OSError as exc:
                return _unfenced(task, spec, lost, exc), Observations()
            return lost, Observations()
        break
    else:
        # there for whoever writes it, never for this reader: the file keeps any other outcome
        # from being written, and the attempt is run as a new one
        unseen = InfrastructureLossError(
            f"{task.id.label}: the outcome of attempt {spec.attempt} is there, and cannot be "
            f"found in {root / directory}"
        )
        return unseen, Observations()
    if isinstance(taken, TaskOutcome) and (unresolved := _unresolved(taken, spec, root)):
        return unresolved, Observations()
    where = run.ran[task.id] = _where(held)
    if isinstance(taken, TaskOutcome):
        run.outcomes[task.id] = sha256
    elif isinstance(taken, LostError):
        # an UnfencedLossError is what its job could not write where it ran, said in the outcome
        # it wrote there: the run directory can be written, and another attempt may run where it
        # can be
        kind = InfrastructureLossError if isinstance(taken, UnfencedLossError) else type(taken)
        log = root / directory / ATTEMPTS / f"{spec.attempt}.log"
        located = kind(f"{taken} (on {where['host']}, its log: {log})" if where else str(taken))
        located.__cause__ = taken.__cause__
        return located, seen
    return taken, seen


def _unresolved(outcome: TaskOutcome, spec: TaskSpec, root: Path) -> InfrastructureLossError | None:
    """The loss of the attempt ``spec`` whose ``outcome`` names files the filesystem cannot say
    where they lead now (:func:`~k4opt.execution._attempts.check_resolved`): never taken, and
    run again as a lost attempt is, not the end of its candidate. ``None`` once each leads into
    the attempt's own directory; one that leads out of it raises
    :class:`~k4opt.execution.RunError`."""
    try:
        check_resolved(outcome, spec, root)
    except InfrastructureLossError as exc:
        return exc
    return None


def _unfenced(task: Task, spec: TaskSpec, lost: LostError, error: OSError) -> UnfencedLossError:
    """The loss of the attempt ``spec`` of ``task``, ``lost``, which could not be given up in its
    outcome file (``error``): still a loss, never the error of a failing filesystem in its
    place, which would end its candidate's trial for good."""
    return UnfencedLossError(
        f"{lost}; and attempt {spec.attempt} of {task.id.label} could not be given up in its "
        f"outcome file ({error.strerror or error}): the run directory cannot be written"
    )


def _where(outcome: Mapping[str, object]) -> dict[str, Json]:
    """Where the attempt whose ``outcome`` this is ran, as it says (its host)."""
    ran = outcome.get("ran")
    if not isinstance(ran, Mapping):
        return {}
    host = ran.get("host")
    return {} if not isinstance(host, str) else {"host": host}


def _finish_plan(run: _Run) -> CandidateRecord:
    """The record of a candidate whose tasks all ended. A blocked evaluator's record holds what it
    would have been asked."""
    prepared = run.prepared
    assert prepared is not None
    plan, results = prepared.plan, dict(run.results)
    for task in plan.of(Kind.EVALUATOR):
        held = results[task.id]
        if held.status == Status.BLOCKED:
            declaration = _declaration(prepared, task.id)
            assert held.message is not None
            outcome = EvaluationResult(Status.BLOCKED, message=held.message)
            request = prepared.requests[task.id]
            record = EvaluationRecord(
                request, outcome, declaration.name, declaration.version, run.key, None
            )
            results[task.id] = replace(held, record=record)
    return CandidateRecord(
        run.key,
        plan,
        results,
        _since(run.started),
        represents_candidate(plan),
        prepared.binding.warnings,
    )


def _since(started: float) -> float:
    return time.perf_counter() - started


def to_result(
    task: Task,
    outcome: TaskOutcome,
    observed: Observations,
    root: Path | None,
    own: str | None = None,
) -> tuple[TaskResult, Observed]:
    """The coordinator's :class:`~k4opt.record.TaskResult` of ``outcome``, its files
    where the workspace ``root`` is here, and what it watches of the files the task made: each
    with the stat ``observed`` where it was made, and the geometry it made in its own directory
    ``own`` (its attempt's, relative to ``root``; the task's directory without one). An
    evaluation's record is the coordinator's to add: it made the request."""
    made = {name: local_artifact(artifact, root) for name, artifact in outcome.made.items()}
    tree = None
    if observed.tree is not None:
        assert root is not None
        own = own or task.directory
        assert own is not None
        hashes = None if observed.hashes is None else FrozenMap(dict(observed.hashes))
        tree = Tree(root / own, FrozenMap(dict(observed.tree)), hashes)
    watched = Observed(
        FrozenMap({name: Made(made[name], observed.made[made[name].ref]) for name in made}), tree
    )
    result = TaskResult(
        outcome.task,
        outcome.status,
        outcome.message,
        None if outcome.output is None else local(outcome.output, root),
        {role: local(path, root) for role, path in outcome.artifacts.items()},
        outcome.provenance,
        outcome.elapsed_seconds,
        made=made,
        memory=outcome.memory,
    )
    return result, watched


def local_result(outcome: TaskOutcome, root: Path | None) -> tuple[EvaluationResult, Path | None]:
    """What an evaluation returned and its own directory (``None`` if it was not called), its
    files where the workspace ``root`` is here."""
    assert outcome.result is not None
    returned = {name: local(path, root) for name, path in outcome.result.artifacts.items()}
    workdir = None if outcome.workdir is None else local(outcome.workdir, root)
    return replace(outcome.result, artifacts=returned), workdir
