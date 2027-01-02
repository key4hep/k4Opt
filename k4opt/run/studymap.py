"""The map of a study, for k4Opt Studio: what runs at each level for a candidate, what reads what,
what each parameter sets and what decides, made from the plan when the study starts.

A study is measured at one level, or at two with a search inside each candidate. The map holds
one node for each task at each level, named as the records of the candidates name it
(``0/g_1/simulation`` is the task ``g_1/simulation`` of a candidate of the top level), the
parameters, the objectives and constraints of the top level, and of the level inside the choice
that keeps its best candidate. Its edges are of three kinds:

* ``sets``: a parameter, or the choice of the level inside, to each task it sets something of
  (``what``: the constant of the geometry, the option of a stage, the setting of a measurement);
* ``reads``: a task to a task that reads it; one that another path implies is ``implied``;
  ``role`` names the input of the measurement it is read as;
* ``measures``: a task to an objective, a constraint or a choice.

A task says the level whose candidates make it run anew (``fresh``): that of the deepest searched
parameter that reaches it, ``None`` if none does, so that one run serves all. ``alike`` groups
the samples whose tasks and edges are the same but for their names, which Studio shows as one.
The map also says how each sample is made, what each measurement declares, and the geometry.
"""

from __future__ import annotations

import inspect
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from k4opt.execution.spec import ProblemSpec
from k4opt.execution.stages import executors
from k4opt.execution.tasks import Kind, Plan, TaskId, judged_plan, reference_task
from k4opt.plan import Checked, Parameter
from k4opt.plan.search import SEARCH, Limit, Objective, Search, named
from k4opt.run.spec import Problem
from k4opt.study.reading import Map
from k4opt.study.values import Interval
from k4opt.usercode import source_of

type Node = dict[str, Any]
type Edge = dict[str, Any]


def study_map(checked: Checked, problem: Problem, candidates: int | None) -> dict[str, Any]:
    """The map of the study of ``checked`` (see the module), whose top level has ``candidates``
    if a scan says so."""
    plan = checked.plan
    spec = problem.spec
    searches = plan.searches
    domains = plan.parameters.levels
    searched = {name: level for level, each in enumerate(domains) for name in each}
    for name, parameter in plan.parameters.each.items():
        if parameter.formula is not None and name not in searched:
            used = [searched[each] for each in parameter.formula.names if each in searched]
            if used:
                searched[name] = max(used)
    measurement = {task.binding: task.name for task in problem.tasks}
    of = {name: point.sample for point, name in problem.samples.items()}
    nodes: list[Node] = [
        _node(f"parameter:{name}", "parameter", searched.get(name), name=name)
        for name, parameter in plan.parameters.each.items()
        if _changes(parameter)
    ]
    edges: list[Edge] = []
    for level in range(max(1, len(searches))):
        search = searches[level] if searches else None
        tasks = judged_plan(spec, None if search is None else problem.judging(search))
        use = SEARCH if search is None or level > 0 else search.uses[-1]
        statistics = problem.statistics(use)
        here = _tasks(spec, tasks, level, measurement, statistics.events, statistics.seeds)
        nodes += here.values()
        edges += _reads(spec, tasks, level)
        edges += _sets(checked, here, level, searched, of, domains)
        _fresh(tasks, here, edges, level, searched)
        if search is not None:
            found, measures = _decides(search, level, problem, domains)
            nodes += found
            edges += measures
    _sampled(nodes, edges)
    root = checked.plan.document.root
    return {
        "levels": [
            {"level": level, "searches": list(each), "trials": _trials(checked, level, candidates)}
            for level, each in enumerate(domains or ({},))
        ],
        "nodes": nodes,
        "edges": edges,
        "alike": _alike(nodes, edges),
        "geometry": (
            {"file": "no detector"}
            if checked.detector is None  # the samples are read from files
            else _relative(_geometry(spec), root)
        ),
        "samples": {
            name: {"of": point.sample, **_relative(_samples(problem)[name], root)}
            for point, name in problem.samples.items()
        },
        "measurements": _measurements(checked),
    }


def _node(id: str, kind: str, level: int | None, **more: Any) -> Node:
    return {"id": id, "kind": kind, "level": level, **more}


# --- the tasks ------------------------------------------------------------------------------------


def _tasks(
    spec: ProblemSpec,
    tasks: Plan,
    level: int,
    measurement: Mapping[str, str],
    events: Mapping[str, int],
    seeds: Mapping[str, int],
) -> dict[TaskId, Node]:
    """The node of each task of ``tasks`` at ``level``."""
    found: dict[TaskId, Node] = {}
    planned = {task.id for task in tasks.tasks}
    for task in tasks.tasks:
        id = f"{level}/{task.id.label}"
        if task.id.kind is Kind.GEOMETRY:
            found[task.id] = _node(id, "geometry", level, fresh=level)
            continue
        if task.id.kind is Kind.MEASUREMENT:
            found[task.id] = _node(
                id,
                "measurement",
                level,
                name=measurement.get(task.id.name, task.id.name),
                **({} if task.required else {"required": False}),
                fresh=level,
            )
            continue
        sample = str(task.id.sample)
        stage = spec.samples[sample].stages[task.id.name]
        node = _node(id, "stage", level, sample=sample, name=task.id.name, fresh=None)
        if not task.required:
            node["required"] = False
        if task.given is not None:
            node["given"] = task.given
        runner = None if stage.executor is None else executors(stage.type)[stage.executor].inside
        if runner is not None and TaskId(Kind.STAGE, runner, sample) in planned:
            node["inside"] = f"{level}/{sample}/{runner}"
        elif task.given is None:
            if sample in events:
                node["events"] = events[sample]
            if (seed := seeds.get(task.id.label)) is not None:
                node["seed"] = seed
        found[task.id] = node
    return found


def _reads(spec: ProblemSpec, tasks: Plan, level: int) -> list[Edge]:
    """An edge from each task to each that reads it; one that another path implies is marked."""
    reach: dict[TaskId, set[TaskId]] = {}
    roles = _roles(spec)
    edges: list[Edge] = []
    for task in tasks.tasks:  # each after those it reads
        reach[task.id] = set(task.needs).union(*(reach[need] for need in task.needs))
        implied = set().union(*(reach[need] for need in task.needs))
        for need in task.needs:
            edge: Edge = {
                "kind": "reads",
                "source": f"{level}/{need.label}",
                "target": f"{level}/{task.id.label}",
            }
            if role := roles.get((need, task.id)):
                edge["role"] = role
            if need in implied:
                edge["implied"] = True
            edges.append(edge)
    return edges


def _roles(spec: ProblemSpec) -> dict[tuple[TaskId, TaskId], str]:
    """The input of the measurement each task is read as, by (task, measurement)."""
    found: dict[tuple[TaskId, TaskId], list[str]] = {}
    for entry in spec.measurements:
        measurement = TaskId(Kind.MEASUREMENT, entry.binding)
        for role, items in entry.roles.items():
            for item in items:
                found.setdefault((reference_task(item), measurement), []).append(role)
    return {edge: ", ".join(names) for edge, names in found.items()}


def _sets(
    checked: Checked,
    here: Mapping[TaskId, Node],
    level: int,
    searched: Mapping[str, int],
    of: Mapping[str, str],
    domains: Sequence[Mapping[str, object]],
) -> list[Edge]:
    """An edge from each parameter, or from the choice of the level inside, to each task of
    ``level`` it sets something of."""
    edges: list[Edge] = []
    for name, parameter in checked.plan.parameters.each.items():
        if not _changes(parameter):
            continue
        at = searched.get(name)
        source = f"parameter:{name}" if at is None or at <= level else _choice(level + 1, domains)
        for target in parameter.targets:
            for node in _targets(here, target.kind, target.of, of):
                edge = {"kind": "sets", "source": source, "target": node["id"]}
                what = f"{target.file} {target.option}" if target.file else target.option
                edges.append(edge | {"what": what, "parameter": name})
    return edges


def _changes(parameter: Parameter) -> bool:
    """Whether ``parameter`` changes anything: one without values leaves its places as they are,
    and ``results.json`` leaves it out."""
    return parameter.varied or parameter.formula is not None or parameter.value is not None


def _targets(
    here: Mapping[TaskId, Node], kind: str, of: str | None, samples: Mapping[str, str]
) -> list[Node]:
    """The tasks a parameter sets an option of ``kind`` of: of the geometry, of the stages of the
    sample ``of`` (of all without), of the measurement ``of``. ``samples`` holds the sample of the
    study each sample of the problem is a point of."""
    found = []
    for id, node in here.items():
        if kind == "geometry":
            hit = id.kind is Kind.GEOMETRY
        elif kind == "measurements":
            hit = id.kind is Kind.MEASUREMENT and node.get("name") == of
        else:
            hit = id.kind is Kind.STAGE and id.name == kind and "given" not in node
            hit = hit and (of is None or samples.get(str(id.sample)) == of)
        if hit:
            found.append(node)
    return found


def _fresh(
    tasks: Plan,
    here: Mapping[TaskId, Node],
    edges: Sequence[Edge],
    level: int,
    searched: Mapping[str, int],
) -> None:
    """Set ``fresh`` of each stage at ``level``: the deepest level of a searched parameter that
    reaches it, at most ``level``."""
    reach: dict[TaskId, set[int]] = {}
    for task in tasks.tasks:
        node = here[task.id]
        levels = {
            min(searched[edge["parameter"]], level)
            for edge in edges
            if edge["kind"] == "sets"
            and edge["target"] == node["id"]
            and edge["parameter"] in searched
        }
        reach[task.id] = levels.union(*(reach[need] for need in task.needs))
    for task in tasks.tasks:
        node = here[task.id]
        if node["kind"] == "stage" and "given" not in node:
            node["fresh"] = max(reach[task.id], default=None)
    for node in here.values():
        if host := node.get("inside"):
            node["fresh"] = next(n["fresh"] for n in here.values() if n["id"] == host)


# --- what decides ---------------------------------------------------------------------------------


def _choice(level: int, domains: Sequence[Mapping[str, object]]) -> str:
    """The id of the choice of ``level``, by the parameters it chooses: ``1/choice:t``. No task is
    called so: no name of a task holds ``:``."""
    return f"{level}/choice:{','.join(domains[level])}"


def _decides(
    search: Search, level: int, problem: Problem, domains: Sequence[Mapping[str, object]]
) -> tuple[list[Node], list[Edge]]:
    """The objectives and constraints of the top level, or the choice of a level inside, and
    the edges of the tasks that measure them."""
    nodes: list[Node] = []
    edges: list[Edge] = []

    def measuring(item: Objective | Limit) -> str:
        return f"{level}/{problem.values[item.point][0]}"

    if level == 0:
        taken: set[str] = set()
        items: list[tuple[str, Objective | Limit]] = [
            *(("objective", each) for each in search.objectives),
            *(("constraint", each) for each in search.limits),
        ]
        for kind, item in items:
            id = f"0/{kind}:{named(item.point)}"
            while id in taken:
                id += "'"
            taken.add(id)
            nodes.append(_node(id, kind, 0, **_item(item)))
            edges.append({"kind": "measures", "source": measuring(item), "target": id})
        return nodes, edges
    objective = search.objectives[0]  # a search inside has one
    choice = _choice(level, domains)
    nodes.append(
        _node(
            choice,
            "choice",
            level,
            **_item(objective),
            within=[named(each.point) for each in search.limits],
            chooses=list(domains[level]),
        )
    )
    judges = [measuring(objective), *map(measuring, search.limits)]
    edges += [{"kind": "measures", "source": id, "target": choice} for id in dict.fromkeys(judges)]
    return nodes, edges


def _item(item: Objective | Limit) -> dict[str, Any]:
    """An objective or a constraint: its name as the results give it, its measurement and metric,
    its unit and goal."""
    measurement, _, metric = item.point.sample.partition(".")
    found: dict[str, Any] = {
        "name": named(item.point),
        "measurement": measurement,
        "metric": metric,
        "unit": item.unit,
    }
    if isinstance(item, Objective):
        found["direction"] = item.goal
    else:
        found["min"] = None if item.min is None else float(item.min)
        found["max"] = None if item.max is None else float(item.max)
    return found


def _trials(checked: Checked, level: int, candidates: int | None) -> int | None:
    """How many candidates each search of ``level`` tries at most; ``None`` if not known."""
    searches = checked.plan.searches
    if not searches:
        return candidates if level == 0 else None
    search = searches[level]
    if search.trials is not None or search.strategy != "grid":
        return search.trials
    count = 1
    for domain in checked.plan.parameters.levels[level].values():
        if isinstance(domain, Interval):
            if domain.step is None:
                return None
            count *= len(domain.values())
        else:
            count *= len(domain)
    return count


# --- samples -------------------------------------------------------------------------------------


def _sampled(nodes: list[Node], edges: Sequence[Edge]) -> None:
    """Give each node of a measurement that reads the events of one sample alone that sample, and
    the objectives and constraints it measures too; a choice keeps none."""
    by_id = {node["id"]: node for node in nodes}
    for node in nodes:
        if node["kind"] != "measurement":
            continue
        read = {
            by_id[edge["source"]].get("sample")
            for edge in edges
            if edge["kind"] == "reads" and edge["target"] == node["id"]
        } - {None}
        if len(read) == 1:
            node["sample"] = next(iter(read))
    for edge in edges:
        target = by_id[edge["target"]]
        sample = by_id[edge["source"]].get("sample")
        if edge["kind"] == "measures" and target["kind"] != "choice" and sample:
            target["sample"] = sample


def _alike(nodes: Sequence[Node], edges: Sequence[Edge]) -> list[list[str]]:
    """The groups of two samples or more whose nodes and edges are the same but for their names:
    the same tasks, alike required, given and run anew, set alike by the same parameters, read in
    the same roles, measured alike. Their events and what is fired may differ (an energy scan)."""
    of = {node["id"]: node for node in nodes}
    samples = list(dict.fromkeys(n["sample"] for n in nodes if n.get("sample") is not None))
    groups: dict[object, list[str]] = {}
    for sample in samples:

        def shape(node: Node, sample: str = sample) -> object:
            if node.get("sample") != sample:
                return node["id"]
            kept = ("kind", "level", "name", "required", "given", "fresh", "measurement", "metric")
            more = ("direction", "min", "max", "unit")
            return repr([node.get(key) for key in (*kept, *more)] + ["inside" in node])

        own = [node for node in nodes if node.get("sample") == sample]
        ids = {node["id"] for node in own}
        joined = sorted(
            repr([shape(of[e["source"]]), shape(of[e["target"]]), e["kind"]])
            + repr([e.get(key) for key in ("what", "parameter", "role", "implied")])
            for e in edges
            if e["source"] in ids or e["target"] in ids
        )
        key = (tuple(sorted(str(shape(node)) for node in own)), tuple(joined))
        groups.setdefault(key, []).append(sample)
    return [members for members in groups.values() if len(members) > 1]


def _relative(value: Any, root: Path) -> Any:
    """``value`` with every path in the study's workspace written relative to it: a map is
    published, and says nothing of where the study ran."""
    if isinstance(value, Mapping):
        return {key: _relative(each, root) for key, each in value.items()}
    if isinstance(value, list):
        return [_relative(each, root) for each in value]
    if isinstance(value, str) and os.path.isabs(value) and Path(value).is_relative_to(root):
        return os.path.relpath(value, root)
    return value


def _geometry(spec: ProblemSpec) -> dict[str, Any]:
    """The compact file of ``spec``, and what it writes there for every candidate."""
    return {
        "file": spec.geometry,
        **({"set": dict(spec.geometry_set)} if spec.geometry_set else {}),
    }


def _samples(problem: Problem) -> dict[str, dict[str, Any]]:
    return {name: each.to_dict() for name, each in problem.spec.samples.items()}


# --- measurements ---------------------------------------------------------------------------------


def _measurements(checked: Checked) -> dict[str, dict[str, Any]]:
    """What each measurement is: its class, what it says of itself and of its metrics, what the
    study gives it, and the SHA-256 of its file and of those it imports."""
    given = checked.plan.document.data.get("measurements")
    found = {}
    for name, measured in checked.plan.measurements.items():
        entry = given.get(name) if isinstance(given, Map) else None
        settings = entry.get("with") if isinstance(entry, Map) else None
        own = measured.cls.__dict__.get("__doc__")  # not that of the class it builds on
        about = inspect.cleandoc(own or "").split("\n\n")[0] or None
        source = source_of(measured.cls)
        helpers = source.get("helpers")
        found[name] = {
            "class": measured.cls.__name__,
            "about": about and " ".join(about.split()),
            "metrics": [
                {"metric": metric, "unit": each.unit or None, "about": each.text or None}
                for metric, each in measured.cls.k4opt.metrics.items()
            ],
            "settings": _plain(settings) if isinstance(settings, Map) else {},
            "sha256": source.get("sha256"),
            "helpers": sorted(map(str, helpers.values())) if isinstance(helpers, Mapping) else [],
        }
    return found


def _plain(data: Any) -> Any:
    if isinstance(data, Mapping):
        return {str(key): _plain(value) for key, value in data.items()}
    if isinstance(data, list | tuple):
        return [_plain(each) for each in data]
    return data if data is None or isinstance(data, str | int | float | bool) else str(data)


__all__: Sequence[str] = ("study_map",)
