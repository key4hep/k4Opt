"""Internal: the work of one candidate as tasks, each run at most once and only after what it reads.

A task is the smallest step with a meaning of its own: the candidate's ``geometry`` (materialized
once, read by every simulation and every evaluator), one pipeline stage of one sample
(``gamma/simulation``), or one evaluation: an evaluator, named by its binding, on one sample
(``gamma/calo.photon``) or on the candidate (``readout``); a combined evaluator is an evaluation of
the candidate that reads, by role, stages of samples and other evaluations, of samples or of the
candidate. Each task names the
tasks it reads, its ``needs``, and nothing else orders it. Three seams keep what runs apart
from how it runs:

* :func:`plan_tasks` resolves the dependencies from the problem alone, once per session, so that
  a record can be checked against the same plan
  (:meth:`~k4opt.record.CheckedRecord.from_summary`);
* the scheduler (:mod:`k4opt.execution._schedule`) starts each task once what it reads ended; a
  task whose needs did not all succeed is ``blocked`` (:func:`blocked`) and is not run. Where
  and how a task does its work is a backend's (:mod:`k4opt.execution._backends`);
* the candidate's record is assembled from the task results alone
  (:mod:`k4opt.record.write`), and its status and message are derived from them
  (:func:`candidate_status`, :func:`candidate_message`).

A task is ``required`` if an objective, a constraint or an evaluator the criteria require needs
it: the evaluation that measures what one names, and every task it reads, transitively. Only the
required tasks decide the candidate's status; every other task is a diagnostic, run and recorded
like any other, and one that does not succeed is listed (:func:`diagnostics`) but fails nothing.

A stage given as a file, in the problem or by the caller, is a task too: it reads that file and
no task, so the stages before it are planned only if something else needs them. The samples
share nothing but the geometry: a task of one sample never reads a task of another, and only a
combined evaluator reads tasks of several.

A result names the files its task made in its directory (the events of a simulation, an
evaluator's artifacts) as the record does; the coordinator watches them, and the geometry, for
changes until the candidate ends (:class:`~k4opt.execution._files.Observed`).
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from graphlib import TopologicalSorter
from typing import Literal, NamedTuple

from k4opt.evaluation import EvaluationContractError
from k4opt.problem.models import (
    Criteria,
    EvaluatorSpec,
    FileDestination,
    GeometryDestination,
    MetricRef,
    Parameter,
    ProblemSpec,
    Reference,
    Sample,
    SettingDestination,
    StageDestination,
)
from k4opt.problem.stages import STAGE_TYPES, executors, graph, reads_geometry, writes_files


class Kind(StrEnum):
    """What a task does: makes the geometry, makes a stage or runs an evaluator."""

    GEOMETRY = "geometry"
    STAGE = "stage"
    EVALUATOR = "evaluator"


@dataclass(frozen=True, slots=True)
class TaskId:
    """A task of a candidate: its kind, its name (``geometry``, a stage type, the binding of an
    evaluator) and the sample it works on, ``None`` for the geometry and an evaluator that
    measures the candidate."""

    kind: Kind
    name: str
    sample: str | None = None

    @property
    def label(self) -> str:
        """How records name the task: ``sample/name``, or ``name`` without a sample. Unambiguous,
        since no binding may be named after the geometry or a stage type
        (:data:`RESERVED_NAMES`), and neither a sample nor a binding name holds ``/``."""
        return self.name if self.sample is None else f"{self.sample}/{self.name}"


GEOMETRY = TaskId(Kind.GEOMETRY, "geometry")

RESERVED_NAMES = (GEOMETRY.name, *STAGE_TYPES)

ATTEMPTS = "attempts"
"""The directory of a task's directory that holds its attempts: each time a task that writes
files is run, it writes them in ``<directory>/attempts/<attempt>`` (:func:`attempt_directory`),
never in its directory itself."""

ATTEMPT_ID = re.compile(r"[0-9a-f]{16}")
"""What an attempt id looks like: 16 hexadecimal digits, random."""


def attempt_directory(directory: str, attempt: str | None) -> str:
    """Where ``attempt`` of the task whose directory is ``directory`` writes, relative to the
    candidate's run directory as ``directory`` is; ``directory`` itself for no attempt (a record
    of a task that ran before tasks ran in attempts). Raises :class:`ValueError` for an attempt
    that is no :data:`ATTEMPT_ID`."""
    if attempt is None:
        return directory
    if not ATTEMPT_ID.fullmatch(attempt):
        raise ValueError(f"{attempt!r} is no attempt id")
    return f"{directory}/{ATTEMPTS}/{attempt}"


"""Names of tasks k4opt runs itself, which no binding of an evaluator may take."""


def stage_task(name: str, sample: str) -> TaskId:
    return TaskId(Kind.STAGE, name, sample)


def evaluator_task(name: str, sample: str | None = None) -> TaskId:
    return TaskId(Kind.EVALUATOR, name, sample)


def evaluations(
    samples: Collection[str], evaluators: Sequence[EvaluatorSpec]
) -> list[tuple[TaskId, EvaluatorSpec]]:
    """Each evaluation of a problem with ``samples`` and ``evaluators``, with the entry that binds
    it, in plan order: those of each sample in the order of ``samples``, each in problem order,
    then those of the candidate, each after those it reads. Raises :class:`graphlib.CycleError`
    if evaluations of the candidate read each other in a circle."""
    found = [
        (evaluator_task(entry.binding, sample), entry)
        for sample in samples
        for entry in evaluators
        if sample in entry.samples
    ]
    whole = {entry.binding: entry for entry in evaluators if entry.stage is None}
    order: TopologicalSorter[str] = TopologicalSorter()
    for binding, entry in whole.items():
        order.add(binding, *(i.evaluator for i in entry.reads if i.evaluator in whole))
    return found + [(evaluator_task(each), whole[each]) for each in order.static_order()]


def read_stages(sample: str, evaluators: Sequence[EvaluatorSpec]) -> tuple[str, ...]:
    """The stages of ``sample`` that tasks read directly: those its evaluators read, in problem
    order, then those roles read, each once."""
    measured = [entry.stage for entry in evaluators if entry.stage and sample in entry.samples]
    roles = [i.stage for e in evaluators for i in e.reads if i.stage and i.sample == sample]
    return tuple(dict.fromkeys([*measured, *roles]))


def reference_task(item: Reference) -> TaskId:
    """The task a role item reads: an evaluation, or a stage of a sample."""
    if item.evaluator is not None:
        return evaluator_task(item.evaluator, item.sample)
    assert item.stage is not None
    assert item.sample is not None
    return stage_task(item.stage, item.sample)


@dataclass(frozen=True, slots=True)
class Task:
    """One task of a plan: the tasks it reads, and where it writes.

    ``directory`` is relative to the candidate's run directory, ``None`` for a task that writes
    nothing. ``given`` says how a stage that does not run is given: as a ``file`` of the problem,
    or ``supplied`` by the caller. ``required`` says whether the candidate's status depends on
    it; a task that is not required is a diagnostic. ``varies`` names the parameters whose
    values reach what the task stands for, in problem order (:func:`varied`): none for a task
    every candidate does alike. ``after`` names tasks it waits for without reading them: a
    simulation or reconstruction waits for the required evaluations that read no events, and does
    not run if one of them finds the candidate invalid.
    """

    id: TaskId
    needs: tuple[TaskId, ...] = ()
    directory: str | None = None
    given: Literal["file", "supplied"] | None = None
    required: bool = False
    varies: tuple[str, ...] = ()
    after: tuple[TaskId, ...] = ()


@dataclass(frozen=True, slots=True)
class Plan:
    """The tasks of every candidate of a problem, each after the tasks it reads.

    The order of ``tasks`` is the order they run in with one job: the geometry, the evaluations
    that read no events, then for each sample its stages in pipeline order and its evaluations in
    problem order, then the other evaluations of the candidate, each after those it reads. It is
    one of the orders in which every task comes after its needs, and nothing may depend on which
    one: another executor may run any of them, or several tasks at once.
    """

    tasks: tuple[Task, ...]

    def __post_init__(self) -> None:
        seen: set[TaskId] = set()
        for task in self.tasks:
            if task.id in seen:
                raise EvaluationContractError(f"task {task.id.label!r} is planned twice")
            later = [need.label for need in (*task.needs, *task.after) if need not in seen]
            if later:  # also refuses a cycle
                raise EvaluationContractError(
                    f"task {task.id.label!r} reads {', '.join(later)}, which is not planned "
                    "before it"
                )
            seen.add(task.id)

    def __getitem__(self, task: TaskId) -> Task:
        for planned in self.tasks:
            if planned.id == task:
                return planned
        raise KeyError(task)

    def of(self, kind: Kind) -> tuple[Task, ...]:
        """The tasks of one kind, in plan order."""
        return tuple(task for task in self.tasks if task.id.kind is kind)

    @property
    def diagnostics(self) -> tuple[Task, ...]:
        """The tasks that are not required, in plan order."""
        return tuple(task for task in self.tasks if not task.required)


def varied(
    samples: Mapping[str, Sample],
    evaluators: Sequence[EvaluatorSpec],
    parameters: Sequence[Parameter],
) -> dict[TaskId, tuple[str, ...]]:
    """The parameters whose values reach each task of a problem with ``samples``, ``evaluators``
    and ``parameters``, by task, each in problem order.

    The geometry is reached by the parameters that set an attribute of it; a stage of a sample
    by those that set one of its options or a value in its files, those that reach the geometry
    if it reads it, and those
    that reach the stages of the sample it reads; an evaluation by those that set one of its
    settings and those that reach the geometry and what it reads. A stage given as a file, by the
    problem or the caller, is reached as the stage it stands for would be: a parameter that
    reaches it means the file was not made from the candidate (the problem refuses such a
    ``file``; a supplied one does not represent the candidate, :func:`represents_candidate`).
    """
    order = [parameter.name for parameter in parameters]
    geometry: set[str] = set()
    options: dict[tuple[str, str], set[str]] = {}  # by (sample, stage)
    settings: dict[str, set[str]] = {}  # by binding
    for parameter in parameters:
        for destination in parameter.targets:
            if isinstance(destination, GeometryDestination):
                geometry.add(parameter.name)
            elif isinstance(destination, (StageDestination, FileDestination)):
                for sample in destination.samples:
                    options.setdefault((sample, destination.stage), set()).add(parameter.name)
            elif isinstance(destination, SettingDestination):
                settings.setdefault(destination.evaluator, set()).add(parameter.name)
    reach: dict[TaskId, set[str]] = {GEOMETRY: geometry}
    for sample, spec in samples.items():
        for name, reads in graph(list(spec.stages), ()):
            if name not in spec.stages:
                continue
            found = set(options.get((sample, name), ()))
            if reads_geometry(name):
                found |= geometry
            for need in reads:
                found |= reach.get(stage_task(need, sample), set())
            reach[stage_task(name, sample)] = found
    for task, entry in evaluations(samples, evaluators):
        found = settings.get(entry.binding, set()) | geometry
        if task.sample is not None:
            assert entry.stage is not None  # an evaluation of a sample reads one of its stages
            found |= reach.get(stage_task(entry.stage, task.sample), set())
        for item in entry.reads:
            found |= reach.get(reference_task(item), set())
        reach[task] = found
    return {task: tuple(name for name in order if name in found) for task, found in reach.items()}


def rejecting(
    plan: Plan, samples: Mapping[str, Sample], parameters: Sequence[Parameter]
) -> tuple[TaskId, ...]:
    """The tasks of ``plan`` that may reject a candidate before anything of it is created, in
    plan order: each required evaluation (its evaluator's ``check``), and each required stage
    that runs by an executor that asks its program whether it takes a candidate's options
    (:attr:`~k4opt.problem.stages.Executor.asks`: k4run's dry run) and has an option that one of
    ``parameters`` sets. A diagnostic decides nothing of the candidate, so it rejects none."""
    set_options = {
        (sample, destination.stage)
        for parameter in parameters
        for destination in parameter.targets
        if isinstance(destination, StageDestination)
        for sample in destination.samples
    }
    found = []
    for task in plan.tasks:
        if not task.required:
            continue
        if task.id.kind is Kind.EVALUATOR:
            found.append(task.id)
        elif task.id.kind is Kind.STAGE and task.given is None and task.id.sample is not None:
            stage = samples[task.id.sample].stages[task.id.name]
            asks = stage.executor is not None and executors(task.id.name)[stage.executor].asks
            if asks and (task.id.sample, task.id.name) in set_options:
                found.append(task.id)
    return tuple(found)


def represents_candidate(plan: Plan) -> bool:
    """Whether a candidate evaluated by ``plan`` is evaluated from its own values alone: no
    required stage that a parameter reaches was supplied by the caller (a supplied file cannot
    be the stage of this candidate). It says nothing of whether a supplied stage that no
    parameter reaches is the stage the problem defines: k4opt identifies such a file, and
    cannot tell how it was made."""
    return not any(
        task.given == "supplied" and task.required and task.varies for task in plan.tasks
    )


def plan_tasks(
    samples: Mapping[str, Sample],
    evaluators: Sequence[EvaluatorSpec],
    supplied: Collection[TaskId] = (),
    *,
    references: Collection[MetricRef],
    required: Collection[str] = (),
    parameters: Sequence[Parameter] = (),
    diagnostics: bool = True,
) -> Plan:
    """The plan of a problem with ``samples`` and ``evaluators`` (in problem order), the stages
    in ``supplied`` given by the caller, the metrics its objectives and constraints name,
    ``references``, and its ``parameters``, whose values reach the tasks as :func:`varied` says.

    The stages planned of a sample are those its evaluators and the roles of combined evaluators
    read (:func:`read_stages`) and the stages these read, except that a stage given as a file
    or made from files alone reads nothing. A stage that runs reads the geometry if it is made
    from it; every evaluation reads the geometry, one of a sample the stage its evaluator reads,
    with every stage that one reads, and a combined evaluator each item of its roles. A stage of
    sample ``s`` writes in ``samples/s/<stage>``, an evaluation in
    ``samples/s/evaluators/<binding>``, or in ``evaluators/<binding>`` for one of the candidate.

    The required tasks are the evaluations that measure a metric of ``references``, those of the
    bindings ``required``, and every task these read, transitively. Without ``diagnostics``
    the plan holds the required tasks alone: what no reference and no required binding reads is not
    run (:func:`judged_plan`).
    """
    tasks = [Task(GEOMETRY, directory=GEOMETRY.name)]
    planned = evaluations(samples, evaluators)
    for sample, spec in samples.items():
        files = {name for name, stage in spec.stages.items() if stage.file is not None}
        handed = {task.name for task in supplied if task.sample == sample}
        sources = {name for name, stage in spec.stages.items() if stage.is_source} - handed
        given = {*handed, *files, *sources}
        own = [(task, entry) for task, entry in planned if task.sample == sample]
        for name, reads in graph(read_stages(sample, evaluators), given):
            task = stage_task(name, sample)
            if name in handed:
                tasks.append(Task(task, given="supplied"))
            elif name in files:
                tasks.append(Task(task, given="file"))
            else:
                needs = tuple(stage_task(need, sample) for need in reads)
                tasks.append(
                    Task(
                        task,
                        (GEOMETRY, *needs)
                        if reads_geometry(name) and name not in sources
                        else needs,
                        f"samples/{sample}/{name}" if writes_files(name) else None,
                    )
                )
        for task, entry in own:
            assert entry.stage is not None  # an evaluation of a sample reads one of its stages
            chain = [stage_task(node, sample) for node, _ in graph([entry.stage], given)]
            tasks.append(
                Task(task, (GEOMETRY, *chain), f"samples/{sample}/evaluators/{entry.binding}")
            )
    for task, entry in planned:
        if task.sample is None:
            needs = (GEOMETRY, *(reference_task(item) for item in entry.reads))
            tasks.append(Task(task, needs, f"evaluators/{entry.binding}"))
    needed = {evaluator_task(ref.evaluator, ref.sample) for ref in references}
    needed |= {task for task, entry in planned if entry.binding in required}
    for each in reversed(tasks):  # each after its needs, so a need is reached after its readers
        if each.id in needed:
            needed.update(each.needs)
    assert needed <= {each.id for each in tasks}  # the problem names only evaluations it has
    if not diagnostics:
        tasks = [each for each in tasks if each.id in needed]
    reach = varied(samples, evaluators, parameters)
    first: dict[TaskId, Task] = {}  # what reads no events: each after those of them it reads
    for each in tasks:
        if each.id.kind is Kind.EVALUATOR and all(n == GEOMETRY or n in first for n in each.needs):
            first[each.id] = each
    waits = tuple(each for each in first if each in needed)

    def simulates(task: Task) -> bool:
        return task.id.kind is Kind.STAGE and task.id.name != "generation" and task.given is None

    ordered = [tasks[0], *first.values(), *(t for t in tasks[1:] if t.id not in first)]
    return Plan(
        tuple(
            replace(
                each,
                required=each.id in needed,
                varies=reach.get(each.id, ()),
                after=waits if simulates(each) else (),
            )
            for each in ordered
        )
    )


class Judging(NamedTuple):
    """What an evaluation of a candidate is for: the ``criteria`` that judge it (a study's at
    one of its levels), and whether the problem's other evaluations run with it as
    ``diagnostics`` (a study of a level below its top runs many trials, and nothing reads their
    diagnostics). ``criteria`` is ``None`` for a standalone evaluation, judged by nothing but its
    workflow: every evaluation of the problem is then required. Plans are made, and records read,
    by it alone; ``None`` where one is asked for stands for a standalone evaluation."""

    criteria: Criteria | None = None
    diagnostics: bool = True


def judged_plan(
    spec: ProblemSpec, judging: Judging | None = None, supplied: Collection[TaskId] = ()
) -> Plan:
    """The tasks of a candidate of ``spec`` evaluated for ``judging`` (standalone by default),
    with the stages ``supplied`` by the caller. With criteria, what they name and read is
    required, and every other evaluation of the problem runs too as a diagnostic if the
    judging has diagnostics, and is not planned otherwise. Without, every evaluation is
    required."""
    criteria, diagnostics = judging or Judging()
    if criteria is None:
        return plan_tasks(
            spec.samples,
            spec.evaluators,
            supplied,
            references=(),
            required=spec.bindings,
            parameters=spec.parameters,
        )
    return plan_tasks(
        spec.samples,
        spec.evaluators,
        supplied,
        references=criteria.references,
        required=criteria.required,
        parameters=spec.parameters,
        diagnostics=diagnostics,
    )
