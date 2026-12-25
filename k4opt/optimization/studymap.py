"""The map of a study: what runs at each level of its optimization, what reads what, what sets
what and what decides, read from the plan of its problem before anything of it runs.

Each candidate of a study is evaluated by the tasks of its problem's plan
(:func:`~k4opt.problem.plan.judged_plan`). A nested study evaluates candidates at each of its
levels, each level on events of its own (its replicate) and judged by its own criteria: the map
holds one node for each task at each level (``1/pi0_50gev/reconstruction``), as the records of the
trials of that level name it. Its nodes are the parameters, the tasks of each level, the
objectives and constraints the top level is judged by, and for each level below the top the
choice that keeps the best of its trials for the level above. Its edges are of three kinds:

* ``sets``: a parameter, or the choice of the level below, to each task it sets something of
  (``what``: the attribute of the geometry, the option of a stage, the setting of an evaluator);
* ``reads``: a task to a task that reads it, every one of them: an edge another path implies is
  marked ``implied``, which a drawing may leave out; ``role`` names the role a combined
  evaluator reads an item as;
* ``measures``: an evaluation to an objective, a constraint or a choice it is judged by.

A node says what it is, not how it is drawn: no title, unit or layout. ``defined`` points to the
place of the study's definition it stands for (``("problem", "samples", "gamma", "simulation")``,
``("optimization", "inner", "objective")``), where a reader finds what it is called. ``element``
names that place without the level, the same for the node of a task at every level and in every
revision of the study that keeps its name. ``fresh`` says whose trials make a task run anew: the
level of the deepest searched parameter that reaches it, at most its own level; ``None`` where none
does, so that one run serves every trial of the level. Nothing reuses a geometry or an evaluation,
so theirs is their own level. ``alike`` lists the samples whose tasks, edges and measurements
are the same at every level, which a drawing may show as one.

Nothing recorded is part of the map: how often a task ran, reused or failed is in the records of
the trials (:class:`~k4opt.optimization.StudyResults`), which name the tasks as ``id`` does.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, fields
from math import prod
from typing import Literal

from k4opt.optimization._spec import GRID, StudySpec
from k4opt.optimization.errors import OptimizationError
from k4opt.problem.models import (
    Constraint,
    FileDestination,
    GeometryDestination,
    Objective,
    Parameter,
    ProblemSpec,
    SettingDestination,
    StageDestination,
)
from k4opt.problem.plan import GEOMETRY, Kind, Plan, Task, TaskId, judged_plan, reference_task
from k4opt.problem.stages import executors
from k4opt.problem.statistics import realize

__all__ = [
    "EdgeKind",
    "MapEdge",
    "MapLevel",
    "MapNode",
    "NodeKind",
    "StudyMap",
    "planned_runs",
    "study_map",
]

type NodeKind = Literal[
    "parameter", "geometry", "stage", "evaluator", "objective", "constraint", "choice"
]
type EdgeKind = Literal["sets", "reads", "measures"]
type Pointer = tuple[str | int, ...]


@dataclass(frozen=True, slots=True)
class MapLevel:
    """One level of the study: the parameters it ``searches``, how many ``trials`` each study of
    it runs at most (at the top, the run's, ``None`` where the study does not say), and the
    ``replicate`` its candidates are evaluated as, which makes its events its own."""

    level: int
    searches: tuple[str, ...]
    trials: int | None
    replicate: int

    def to_dict(self) -> dict[str, object]:
        return {
            "level": self.level,
            "searches": list(self.searches),
            "trials": self.trials,
            "replicate": self.replicate,
        }


@dataclass(frozen=True, slots=True)
class MapNode:
    """One node of the map (see the module): its ``id``, ``kind``, ``element`` and ``level``
    (``None`` for a parameter no level searches), the place of the definition it stands for
    (``defined``), and what applies of the rest.

    A task names its ``sample`` (``None`` for the geometry and an evaluation of the candidate)
    and ``name`` (its stage type or the binding of its evaluator); ``required`` is false for a
    diagnostic; ``given`` says how a stage that does not run is given (``file`` or
    ``supplied``); ``inside`` names the task whose run does the work of a task that does none of
    its own (the particle gun, fired by ddsim). A stage has the ``events`` and ``seed`` the
    study gives it at its level. An objective or a constraint names the sample it is measured on.
    A choice keeps the best trial ``by`` an objective (its label) in its ``direction``, among
    those ``within`` the limits of the constraints (their labels), and hands up the values of the
    parameters it ``chooses``.
    """

    id: str
    kind: NodeKind
    element: str
    level: int | None
    defined: Pointer
    sample: str | None = None
    name: str | None = None
    required: bool = True
    given: Literal["file", "supplied"] | None = None
    fresh: int | None = None
    inside: str | None = None
    events: int | None = None
    seed: int | None = None
    by: str | None = None
    direction: str | None = None
    within: tuple[str, ...] = ()
    chooses: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        """Its fields as JSON, without those that hold their default, but ``fresh`` of a task."""
        data: dict[str, object] = {}
        for each in fields(self):
            value = getattr(self, each.name)
            if each.name == "fresh" and self.kind in ("geometry", "stage", "evaluator"):
                data["fresh"] = value
            elif value != each.default and not (isinstance(value, tuple) and not value):
                data[each.name] = list(value) if isinstance(value, tuple) else value
        return data


@dataclass(frozen=True, slots=True)
class MapEdge:
    """An edge from ``source`` to ``target``, by node id, of one ``kind`` (see the module)."""

    kind: EdgeKind
    source: str
    target: str
    what: str | None = None
    parameter: str | None = None
    role: str | None = None
    implied: bool = False

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {"kind": self.kind, "source": self.source, "target": self.target}
        for name in ("what", "parameter", "role"):
            if getattr(self, name) is not None:
                data[name] = getattr(self, name)
        if self.implied:
            data["implied"] = True
        return data


@dataclass(frozen=True, slots=True)
class StudyMap:
    """The map of a study (see the module): its ``levels`` from the top down, its ``nodes``
    (the parameters in problem order, then each level's tasks in plan order and what judges it)
    and ``edges``, and the groups of samples ``alike``, each in problem order."""

    levels: tuple[MapLevel, ...]
    nodes: tuple[MapNode, ...]
    edges: tuple[MapEdge, ...]
    alike: tuple[tuple[str, ...], ...] = ()
    _by_id: Mapping[str, MapNode] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        by_id = {node.id: node for node in self.nodes}
        if len(by_id) != len(self.nodes):
            twice = sorted({n.id for n in self.nodes if sum(m.id == n.id for m in self.nodes) > 1})
            raise OptimizationError(f"the study's map has two nodes of the id {', '.join(twice)}")
        object.__setattr__(self, "_by_id", by_id)

    def node(self, id: str) -> MapNode:
        """The node ``id``; :class:`~k4opt.optimization.OptimizationError` if the map has none."""
        try:
            return self._by_id[id]
        except KeyError:
            raise OptimizationError(f"the study's map has no node {id!r}") from None

    def at(self, level: int) -> tuple[MapNode, ...]:
        """The nodes of ``level``: its tasks and what judges it, not the parameters."""
        return tuple(n for n in self.nodes if n.level == level and n.kind != "parameter")

    def to_dict(self) -> dict[str, object]:
        """Plain JSON-compatible data, a fresh copy on every call."""
        return {
            "levels": [level.to_dict() for level in self.levels],
            "nodes": [node.to_dict() for node in self.nodes],
            "edges": [edge.to_dict() for edge in self.edges],
            "alike": [list(group) for group in self.alike],
        }


def study_map(study: StudySpec, trials: int | None = None) -> StudyMap:
    """The map of ``study`` (see the module), whose top level runs ``trials`` trials if given,
    else as many as the study says (``None`` where it says none)."""
    spec = study.problem
    searched = {name: at for at in range(study.depth + 1) for name in study.parameters_of(at)}
    nodes = [
        MapNode(
            f"parameter:{p.name}",
            "parameter",
            f"parameter:{p.name}",
            searched.get(p.name),
            ("problem", "parameters", p.name),
            name=p.name,
        )
        for p in spec.parameters
    ]
    edges: list[MapEdge] = []
    roles = _roles(spec)
    measured: dict[str, tuple[object, ...]] = {}  # what a measurement node is, for :func:`_alike`
    # what each task measures for the choice of a level below the top, for :func:`_alike`
    choosing: dict[str, list[tuple[object, ...]]] = {}
    for level in range(study.depth + 1):
        plan = judged_plan(spec, study.judging(level))
        replicate = study.replicate_of(level)

        def id_of(task: TaskId, level: int = level) -> str:
            return f"{level}/{task.label}"

        reach = _reach(plan)
        for task in plan.tasks:
            nodes.append(_task(study, plan, task, level, replicate, searched))
            drawn = set(_reduced(task, reach))
            edges += [
                MapEdge(
                    "reads",
                    id_of(need),
                    id_of(task.id),
                    role=roles.get((need, task.id)),
                    implied=need not in drawn,
                )
                for need in task.needs
            ]
        for parameter in spec.parameters:
            at = searched.get(parameter.name)
            # one value at this level: its own, or one the level above gives (at is None or
            # above); a level below hands its best up by its choice
            source = (
                f"parameter:{parameter.name}"
                if at is None or at <= level
                else _choice(study, level + 1)
            )
            edges += [
                MapEdge("sets", source, id_of(target), what, parameter.name)
                for target, what in _sets(plan, parameter)
            ]
        criteria = study.criteria(level)
        if criteria is None:  # a problem shown alone: judged by its workflow only
            continue
        if level == 0:
            items: list[tuple[str, Objective | Constraint, int]] = [
                *(("objective", o, i) for i, o in enumerate(criteria.objectives)),
                *(("constraint", c, i) for i, c in enumerate(criteria.constraints)),
            ]
            for kind, item, index in items:
                node = MapNode(
                    f"0/{kind}:{item.label}",
                    kind,  # type: ignore[arg-type]
                    f"{kind}:{item.label}",
                    0,
                    ("optimization", f"{kind}s", index),
                    sample=item.sample,
                )
                nodes.append(node)
                measured[node.id] = _measurement(item)
                edges.append(MapEdge("measures", id_of(_measuring(item)), node.id))
            continue
        (objective,) = criteria.objectives  # parse_study: a level below has one
        choice = _choice(study, level)
        nodes.append(
            MapNode(
                choice,
                "choice",
                choice.partition("/")[2],
                level,
                ("optimization", *(["inner"] * level), "objective"),
                by=objective.label,
                direction=objective.direction,
                within=tuple(c.label for c in criteria.constraints),
                chooses=study.parameters_of(level),
            )
        )
        judged: list[Objective | Constraint] = [objective, *criteria.constraints]
        judges = [_measuring(item) for item in judged]
        for item, judge in zip(judged, judges, strict=True):
            choosing.setdefault(id_of(judge), []).append((level, "choice", *_measurement(item)))
        edges += [MapEdge("measures", id_of(task), choice) for task in dict.fromkeys(judges)]
    levels = tuple(
        MapLevel(
            at,
            study.parameters_of(at),
            (trials if trials is not None else study.budget(0)) if at == 0 else _runs(study, at),
            study.replicate_of(at),
        )
        for at in range(study.depth + 1)
    )
    alike = _alike(spec, nodes, edges, measured, choosing)
    return StudyMap(levels, tuple(nodes), tuple(edges), alike)


def planned_runs(study_map: StudyMap) -> dict[str, int]:
    """How many times each task that does work runs at most, if every stage succeeds, by node id:
    once for each trial of every level down to its ``fresh`` one (the trials of each level
    times those of the levels above), once where it has none. A stage that does not succeed is
    tried again by the next candidate that needs it, which this does not count. Raises
    :class:`~k4opt.optimization.OptimizationError` if a level's trials are not known."""
    budgets = [level.trials for level in study_map.levels]
    runs: dict[str, int] = {}
    for node in study_map.nodes:
        if node.kind not in ("geometry", "stage", "evaluator") or node.given or node.inside:
            continue
        count = budgets[: (-1 if node.fresh is None else node.fresh) + 1]
        if None in count:
            raise OptimizationError(
                "how many trials the study runs is not known: give the number of trials"
            )
        runs[node.id] = prod(count)  # type: ignore[arg-type]
    return runs


# --- the nodes -------------------------------------------------------------------------------


def _task(
    study: StudySpec,
    plan: Plan,
    task: Task,
    level: int,
    replicate: int,
    searched: Mapping[str, int],
) -> MapNode:
    """The node of ``task`` at ``level``, its stages realized as ``replicate``."""
    spec, id = study.problem, task.id

    def fresh_of(varies: Sequence[str]) -> int | None:
        reach = [searched[name] for name in varies if name in searched]
        return min(max(reach), level) if reach else None

    fresh = fresh_of(task.varies)
    if id.kind is Kind.GEOMETRY:
        return MapNode(
            f"{level}/geometry", "geometry", "geometry", level, ("problem", "geometry"), fresh=level
        )
    if id.kind is Kind.EVALUATOR:
        return MapNode(
            f"{level}/{id.label}",
            "evaluator",
            f"evaluator:{id.name}" + ("" if id.sample is None else f"@{id.sample}"),
            level,
            ("problem", "evaluators", id.name),
            sample=id.sample,
            name=id.name,
            required=task.required,
            fresh=level,
        )
    assert id.sample is not None  # a stage is of a sample
    written = spec.samples[id.sample].stages[id.name]
    stage = realize(written, spec, id.sample, study.statistics, replicate)
    inside = None
    if stage.executor is not None:  # a stage another runs does its work there (the gun, in ddsim)
        runner = executors(stage.type)[stage.executor].inside
        found = [t for t in plan.tasks if t.id == TaskId(Kind.STAGE, str(runner), id.sample)]
        if runner is not None and found:
            inside = f"{level}/{id.sample}/{runner}"
            fresh = fresh_of(found[0].varies)
    return MapNode(
        f"{level}/{id.label}",
        "stage",
        f"stage:{id.label}",
        level,
        ("problem", "samples", id.sample, id.name),
        sample=id.sample,
        name=id.name,
        required=task.required,
        given=task.given,
        fresh=None if task.given else fresh,
        inside=inside,
        events=stage.events,
        seed=stage.seed,
    )


def _measuring(item: Objective | Constraint) -> TaskId:
    """The evaluation that measures what ``item`` names."""
    return TaskId(Kind.EVALUATOR, item.evaluator, item.sample)


def _choice(study: StudySpec, level: int) -> str:
    """The id of the choice of ``level``, by the parameters it chooses: ``1/choice:threshold``. No
    task is called so: the name of a task holds no ``:``."""
    return f"{level}/choice:{','.join(study.parameters_of(level))}"


def _measurement(item: Objective | Constraint) -> tuple[object, ...]:
    """What a measurement is but for its sample: its metric, title and direction or limits."""
    if isinstance(item, Objective):
        return ("objective", item.evaluator, item.stage, item.metric, item.title, item.direction)
    return ("constraint", item.evaluator, item.stage, item.metric, item.title, item.min, item.max)


def _runs(study: StudySpec, level: int) -> int | None:
    """How many trials each study of ``level``, below the top, runs at most: its budget, of a
    grid no more than its points."""
    budget = study.budget(level)
    points = study.points(level) if study.levels[level].strategy.kind == GRID else None
    if budget is None or points is None:
        return budget
    return min(budget, points)


# --- the edges -------------------------------------------------------------------------------


def _reach(plan: Plan) -> dict[TaskId, set[TaskId]]:
    """Every task each task of ``plan`` needs, directly or not."""
    reach: dict[TaskId, set[TaskId]] = {}
    for each in plan.tasks:  # each after its needs
        reach[each.id] = set(each.needs).union(*(reach[need] for need in each.needs))
    return reach


def _reduced(task: Task, reach: Mapping[TaskId, set[TaskId]]) -> list[TaskId]:
    """The needs of ``task`` that no other need of it reaches: the edges no path implies."""
    implied = set().union(*(reach[need] for need in task.needs))
    return [need for need in task.needs if need not in implied]


def _roles(spec: ProblemSpec) -> dict[tuple[TaskId, TaskId], str]:
    """The role each item of a combined evaluator is read as, by (item, evaluation) edge."""
    found: dict[tuple[TaskId, TaskId], list[str]] = {}
    for entry in spec.evaluators:
        evaluation = TaskId(Kind.EVALUATOR, entry.binding)
        for role, items in entry.roles.items():
            for item in items:
                found.setdefault((reference_task(item), evaluation), []).append(role)
    return {edge: ", ".join(names) for edge, names in found.items()}


def _sets(plan: Plan, parameter: Parameter) -> list[tuple[TaskId, str]]:
    """The tasks of ``plan`` ``parameter`` sets something of, each with what it sets: an
    attribute of the geometry, an option of a stage, the last step of the expression of a value
    in a file of a stage, a setting of an evaluator."""
    planned = [task.id for task in plan.tasks]
    found: list[tuple[TaskId, str]] = []
    for destination in parameter.targets:
        if isinstance(destination, GeometryDestination):
            found.append((GEOMETRY, destination.reference))
        elif isinstance(destination, (StageDestination, FileDestination)):
            if isinstance(destination, StageDestination):
                what = destination.option
            else:
                what = destination.xpath.rstrip("/").rpartition("/")[2] or destination.xpath
            found += [
                (TaskId(Kind.STAGE, destination.stage, sample), what)
                for sample in destination.samples
                if TaskId(Kind.STAGE, destination.stage, sample) in planned
            ]
        elif isinstance(destination, SettingDestination):
            found += [
                (task, destination.setting)
                for task in planned
                if task.kind is Kind.EVALUATOR and task.name == destination.evaluator
            ]
    return found


# --- samples alike ---------------------------------------------------------------------------


def _alike(
    spec: ProblemSpec,
    nodes: Sequence[MapNode],
    edges: Sequence[MapEdge],
    measured: Mapping[str, tuple[object, ...]],
    choosing: Mapping[str, list[tuple[object, ...]]],
) -> tuple[tuple[str, ...], ...]:
    """The groups of two samples or more whose nodes and edges are the same at every level but
    for their sample: the same tasks, alike required, given and run anew, set alike by the same
    parameters, read in the same roles, and measured alike, also for the choice of a level below
    the top: the objective it keeps the best of is one sample's. Their events, the options of their
    stages and their seeds may differ (an energy scan)."""
    of = {node.id: node for node in nodes}
    groups: dict[object, list[str]] = {}
    for sample in spec.samples:
        own = {node.id for node in nodes if node.sample == sample}
        if not own:
            continue

        def named(id: str, own: set[str] = own) -> object:
            if id not in own:
                return id
            node = of[id]
            return measured.get(id) or (node.level, node.kind, node.name)

        kinds = sorted(
            [
                repr(
                    measured.get(id)
                    or (n.level, n.kind, n.name, n.required, n.given, n.fresh, n.inside is not None)
                )
                for id in own
                for n in (of[id],)
            ]
            + [repr(entry) for id in own for entry in choosing.get(id, ())]
        )
        joined = sorted(
            repr((named(e.source), named(e.target), e.kind, e.what, e.parameter, e.role, e.implied))
            for e in edges
            if e.source in own or e.target in own
        )
        groups.setdefault((tuple(kinds), tuple(joined)), []).append(sample)
    return tuple(tuple(members) for members in groups.values() if len(members) > 1)
