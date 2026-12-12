"""Internal: what a study will do, as a picture in the terminal, before anything of it runs.

``k4opt explain`` prints it, and ``k4opt optimize`` when a new study starts. It follows from the
study alone (:class:`~k4opt.optimization._spec.StudySpec`) and draws what the dashboard draws
(:func:`~k4opt.optimization.graph.study_graph`), top to bottom::

    cld-pi0-nested · problem cld-pi0 ─────────────────────────────────────────────

    Parameters
    ECAL cell size               2.5 – 10 mm             → geometry ECal_cell_size, readout ...
    Pandora ECAL hit threshold   0.1 · 0.5 · 1 · 2 · 4   → reconstruction ECalMipThreshold

    Search
    for each ECAL cell size (8 trials of optuna, seed 42)
    ├── tune Pandora ECAL hit threshold (grid of 5 points)
    │   └── keep the best by ▲ π⁰ photons resolved, measured again on new events
    └── compare by ▲ π⁰ photons resolved and ▼ Readout channels

    Each candidate · evaluation seed 42
                                                       runs  changes with
    geometry            CLD_o2_v09.xml                       ECAL cell size
    50 GeV π⁰ · 200 events
    ├── generation      gun, run by ddsim
    ├── simulation      ddsim                           16×  ECAL cell size
    ├── reconstruction  k4run                           48×  ECAL cell size, Pandora ECAL ...
    └── pi0             pfo_pi0.py:PfoPi0               48×  ECAL cell size, Pandora ECAL ...
        └── ▲ π⁰ photons resolved
    readout             ecal_channels.py:EcalChannels    8×  ECAL cell size
    └── ▼ Readout channels

    At most · if every stage succeeds
    simulation 16× (3,200 events) · reconstruction 48× · pi0 48× · readout 8×

Where the terminal is too narrow for a column of what changes a task, it says so under the task.
How many times each task runs at most is :func:`level_costs`. The evaluation seed (the study's
``seed``, from which every stage's derives) and a strategy's seed are two: one says which events,
the other which candidates are proposed. Everything is called as the problem titles it
(:func:`~k4opt.problem.names`); what the problem says is printed as text, never as markup or
escape sequences (:func:`~k4opt.terminal.printable`).
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from math import prod
from typing import Any, TextIO

from rich.console import Console, Group, RenderableType
from rich.rule import Rule
from rich.table import Table
from rich.text import Text
from rich.tree import Tree

from k4opt.optimization._grid import level_values
from k4opt.optimization._spec import GRID, StrategySpec, StudySpec
from k4opt.optimization.graph import GraphNode, TaskGraph, _bounds, _number, study_graph
from k4opt.problem.models import Parameter, ProblemSpec
from k4opt.problem.names import Names, names
from k4opt.problem.plan import Kind, TaskId, judged_plan
from k4opt.problem.statistics import Statistics, counted, described_events
from k4opt.terminal import printable, width

# the colors of the dashboard's graph, as a terminal has them
PARAMETER, SAMPLE, EVALUATOR, MEASURED = "blue", "magenta", "cyan", "dark_orange"
UP, DOWN, HEADING, QUIET = "green", "red", "bold", "dim"
GUIDE = 4  # columns a level of a tree takes (``├── ``)
_GAP = 3  # columns between two columns of the parameters
_NARROWEST_VALUE = 16  # columns of what a parameter takes, at least, to be shown beside its name
LONGEST_DETAIL = 30  # columns of how a task is made, at most: the rest is cut short
_EVENTS = re.compile(r" · \d+ events$")


def _listed(items: Iterable[str]) -> str:
    """``a``, ``a and b``, ``a, b and c``."""
    *head, last = items
    return f"{', '.join(head)} and {last}" if head else last


def _trials(count: int) -> str:
    return f"{count} trial" if count == 1 else f"{count} trials"


# --- what runs, how often --------------------------------------------------------------------


def level_costs(study: StudySpec, trials: int) -> dict[TaskId, int]:
    """How many times each task of the study's problem that does work runs at most, if every
    stage succeeds, in a run of ``trials`` trials at the top: its stages that run and its
    evaluations, in plan order, each counted over all the levels of the tree of studies.

    A candidate of a level is evaluated once for each trial of that level, in all the studies of
    that level. An evaluation runs each time. A stage is reused otherwise (its signature), so it
    runs once for each trial down to the deepest level whose parameters reach it, the budgets of
    the levels above that one included, since each of their studies proposes values of its own;
    the levels below share it, and without any parameter that reaches it it runs once. The levels
    do not share a stage, each evaluating on events of its own. A stage that fails is tried again
    by the next candidate that needs it, which this does not count."""
    searched = [set(study.parameters_of(level)) for level in range(study.depth + 1)]
    budgets = [trials, *(_runs(study, level) for level in range(1, study.depth + 1))]
    costs: Counter[TaskId] = Counter()
    for level in range(study.depth + 1):
        for task in judged_plan(study.problem, study.judging(level)).tasks:
            if task.id.kind is Kind.GEOMETRY or task.directory is None:
                continue
            reach = [depth for depth, own in enumerate(searched) if own & set(task.varies)]
            deepest = level if task.id.kind is Kind.EVALUATOR else max(reach, default=-1)
            costs[task.id] += prod(budgets[: min(deepest, level) + 1])
    return dict(costs)


def _runs(study: StudySpec, level: int) -> int:
    """How many trials each study of ``level``, below the top, runs at most: its budget, of a
    grid no more than its points."""
    budget = study.budget(level) or 0
    points = study.points(level) if study.levels[level].strategy.kind == GRID else None
    return budget if points is None else min(budget, points)


def _strategy(strategy: StrategySpec) -> str:
    """A strategy that draws random numbers, for a person: ``optuna, seed 42``, ``Mine, seed
    drawn at start``."""
    if strategy.implementation is not None:
        named = strategy.implementation.rpartition(":")[2]
    else:
        named = strategy.kind
    seed = "seed drawn at start" if strategy.seed is None else f"seed {strategy.seed}"
    return f"{named}, {seed}"


def _budget(study: StudySpec, level: int, trials: int | None = None) -> str:
    """How the studies of ``level`` search, for a person: ``12 trials of optuna, seed 42``, a
    grid's ``grid of 5 points``, ``3 of a grid of 5 points``; ``trials`` at the top (a run's
    total), else the level's own budget."""
    strategy = study.levels[level].strategy
    budget = study.budget(level) if trials is None else trials
    assert budget is not None  # parse_study: below the top, trials or a grid; at the top, given
    if strategy.kind == GRID:
        points = study.points(level)
        assert points is not None  # parse_study: a grid searches finite domains
        whole = f"grid of {points} point{'s' * (points != 1)}"
        return whole if budget >= points else f"{budget} of a {whole}"
    return f"{_trials(budget)} of {_strategy(strategy)}"


def statistics_line(spec: ProblemSpec, statistics: Statistics, called: Names) -> str | None:
    """What every candidate is evaluated with, for a person: each sample, in problem order, by
    the events the study asks of it or, for one whose events are a file's, by that (``each
    candidate evaluated on 1000 events of 10 GeV γ and the events of the file of Z → bb,
    evaluation seed 42``); ``None`` for a problem of no samples, whose candidates are evaluated on
    no events."""
    if not spec.samples:
        return None
    events = _listed(described_events(spec, statistics, called))
    seed = "" if statistics.seed is None else f", evaluation seed {statistics.seed}"
    return f"each candidate evaluated on {events}{seed}"


def _resimulated(study: StudySpec, called: Names) -> list[str]:
    """A warning for each inner level with parameters that reach a simulation: its trials cannot
    share it, which is rarely what a level below the geometry is meant for."""
    warnings = []
    for level in range(1, study.depth + 1):
        own = study.levels[level].parameters
        reach = {
            name
            for task in judged_plan(study.problem, study.judging(level)).of(Kind.STAGE)
            if task.id.name == "simulation"
            for name in task.varies
            if name in own
        }
        if reach:
            found = _listed(called.parameter(name) for name in own if name in reach)
            warnings.append(
                f"{found} of an inner level reach the simulation: each of its trials simulates "
                "anew instead of sharing one"
            )
    return warnings


# --- the picture -----------------------------------------------------------------------------


def _console(out: TextIO, color: bool) -> Console:
    """A console that writes to ``out`` as wide as its terminal (100 columns when piped), in
    colors only if ``color``, and takes what it prints as text: no markup, no highlighting."""
    return Console(
        file=out,
        width=width(out) or 100,
        force_terminal=color,
        no_color=not color,
        color_system="auto" if color else None,
        markup=False,
        highlight=False,
        emoji=False,
    )


def _text(*parts: str | tuple[str, str]) -> Text:
    """Text of ``parts``, each a string or a (string, style), every string made printable."""
    text = Text()
    for part in parts:
        if isinstance(part, tuple):
            text.append(printable(part[0]), style=part[1])
        else:
            text.append(printable(part))
    return text


def _heading(title: str, *note: str) -> Text:
    return _text((title, HEADING), *((f" · {each}", QUIET) for each in note))


def _arrow(direction: str) -> tuple[str, str]:
    return ("▲", UP) if direction == "maximize" else ("▼", DOWN)


def _judged(study: StudySpec, called: Names) -> Text:
    """What the top level is judged by: ``▲ π⁰ photons resolved and ▼ Readout channels``, and
    the limits it must keep."""
    text = Text()
    for index, objective in enumerate(study.objectives):
        if index:
            text.append(" and " if index == len(study.objectives) - 1 else ", ")
        text.append_text(
            _text(_arrow(objective.direction), " ", (called.objective(objective.label), MEASURED))
        )
    if study.constraints:
        limits = [f"{called.constraint(c.label)} {_bounds(c)}" for c in study.constraints]
        text.append_text(_text(", within ", (_listed(limits), MEASURED)))
    return text


def _search(study: StudySpec, trials: int, called: Names) -> Tree:
    """How the study searches: one line of a study of one level; of a nested one, each level a
    loop inside the one above, what keeps its best and that the best is measured again."""

    def searched(level: int) -> str:
        return _listed(called.parameter(name) for name in study.parameters_of(level))

    budget = _budget(study, 0, trials)
    verb = "search" if study.depth == 0 else "for each"
    root = Tree(
        _text(f"{verb} ", (searched(0), PARAMETER), (f" ({budget})", QUIET)), guide_style=QUIET
    )
    loops = [root]  # the loop of each level
    for level in range(1, study.depth + 1):
        verb = "tune" if level == study.depth else "for each"
        loops.append(
            loops[-1].add(
                _text(
                    f"{verb} ", (searched(level), PARAMETER), (f" ({_budget(study, level)})", QUIET)
                )
            )
        )
    for level in range(study.depth, 0, -1):  # the deepest's first, under its own loop
        objective = study.levels[level].objective
        assert objective is not None  # parse_study: every level below the top has one
        title = objective.title or called.objective(objective.label)
        loops[level].add(
            _text(
                "keep the best by ",
                _arrow(objective.direction),
                " ",
                (title, MEASURED),
                ", measured again on new events",
            )
        )
    root.add(_text("compare by ").append_text(_judged(study, called)))
    return root


def _value(study: StudySpec, parameter: Parameter, *, optimizes: bool) -> Text:
    """What ``parameter`` takes in a run of ``study``: the values a grid tries, the range or the
    values another strategy searches, the value the study holds it at, or its default."""
    unit = f" {parameter.unit}" if parameter.unit else ""
    if parameter.name in study.pending:
        return _text("= the geometry's value")
    if parameter.name in study.fixed:
        return _text(f"= {_number(study.fixed[parameter.name])}{unit}", (" (fixed)", QUIET))
    for level in range(study.depth + 1) if optimizes else ():
        if parameter.name not in study.parameters_of(level):
            continue
        if study.levels[level].strategy.kind == GRID:
            values = level_values(study, level)[parameter.name]
            return _text(" · ".join(map(_number, values)) + unit)
        domain = study.domains(level)[parameter.name]
        if domain.values is not None:
            return _text(" · ".join(map(_number, domain.values)) + unit)
        if domain.range is not None:
            low, high = domain.range
            return _text(f"{_number(low)} – {_number(high)}{unit}")
        return _text(f"any {parameter.kind}{unit}")
    if parameter.geometry_default:
        return _text("= the geometry's value", (" (default)", QUIET))
    if parameter.default is not None:
        return _text(f"= {_number(parameter.default)}{unit}", (" (default)", QUIET))
    return _text(("no value: give it with --param", "yellow"))


def _problem_value(parameter: Parameter) -> Text:
    """What the problem alone says of ``parameter``: its kind, unit and default."""
    unit = f" {parameter.unit}" if parameter.unit else ""
    if parameter.geometry_default:
        default = "default: the geometry's value"
    elif parameter.default is not None:
        default = f"default {_number(parameter.default)}"
    else:
        default = "no default"
    return _text(f"{parameter.kind}{unit}", (f", {default}", QUIET))


def _parameters(
    spec: ProblemSpec, graph: TaskGraph, called: Names, values: Mapping[str, Text], room: int
) -> RenderableType:
    """Each parameter, what it takes and what it sets, in problem order: what it sets beside it,
    or on a line of its own under it if the ``room`` (columns) has none for it beside; if a name
    leaves no room for what it takes either, both under the name."""
    titles = {node.id: node.title for node in graph.nodes}
    boxes = len(graph.samples)
    rows = []
    for parameter in spec.parameters:
        sets = []
        for edge in graph.edges:
            if edge.kind != "sets" or edge.source != f"parameter:{parameter.name}":
                continue
            target = graph.node(edge.target)
            where = titles[edge.target]
            if target.sample is not None and boxes > 1:
                where += f" ({graph.samples[target.sample].title})"
            sets.append(f"{where} {_option(edge.label)}" if edge.label else where)
        said = _text(("→ " + ", ".join(dict.fromkeys(sets)), QUIET)) if sets else Text()
        rows.append(
            (_text((called.parameter(parameter.name), PARAMETER)), values[parameter.name], said)
        )
    widest = [max((row[at].cell_len for row in rows), default=0) for at in range(3)]
    beside = sum(widest) + 2 * _GAP <= room
    if widest[0] + _GAP + min(widest[1], _NARROWEST_VALUE) > room:
        # a name leaves no room beside it: each parameter's name, then under it, indented, what
        # it takes and what it sets
        lines: list[RenderableType] = []
        for name, value, said in rows:
            under = Table.grid()
            under.add_column(width=2)
            under.add_column(overflow="fold")
            under.add_row(Text(), value)
            if said:
                under.add_row(Text(), said)
            lines += [name, under]
        return Group(*lines)
    table = Table.grid(padding=(0, _GAP))
    table.add_column(no_wrap=True)
    table.add_column(overflow="fold")
    if beside:
        table.add_column(overflow="fold")
    for name, value, said in rows:
        if beside:
            table.add_row(name, value, said)
            continue
        table.add_row(name, value)
        if said:
            table.add_row(Text(), said)
    return table


def _option(name: str) -> str:
    """What a parameter sets, as short as a person still knows it: of an option of a Gaudi
    algorithm's map (``MyDDMarlinPandora_10ns.Parameters[ECalMipThreshold]``), its key."""
    if name.endswith("]") and "[" in name:
        return name[name.rindex("[") + 1 : -1] or name
    return name


@dataclass(frozen=True, slots=True)
class _Row:
    """One line of the candidate's tree: a task, at its ``depth``, how it is made, how often it
    runs and what changes it."""

    depth: int
    name: Text
    detail: str
    count: str
    varies: str


def _made(node: GraphNode) -> str:
    """How a task is made, as its first detail says (``ddsim``, ``calo_photon.py:CaloPhoton``),
    without the events its sample's line already says."""
    for detail in node.details:
        if detail.startswith("varies ") or " ← " in detail or detail == "diagnostic":
            continue
        return _EVENTS.sub("", detail)
    return ""


def _short(text: str, most: int = LONGEST_DETAIL) -> str:
    return text if len(text) <= most else text[: most - 1] + "…"


def _candidate(
    study: StudySpec,
    graph: TaskGraph,
    called: Names,
    costs: Mapping[str, int] | None,
    room: int,
    *,
    changes: bool = True,
    keeps: Mapping[str, str] | None = None,
    alone: bool = False,
) -> Tree:
    """What each candidate runs: the geometry, each sample (or stack of samples alike) with its
    tasks in order, then the evaluations of the candidate; each task with how it is made, how
    many times it runs at most (``costs``, by task label; none of a problem alone) and, if
    ``changes``, the searched parameters that change it (of a problem alone, any), beside it or,
    if the ``room`` (columns) has none for them there, under it; each evaluation with what it
    measures under it, an objective only a level below judges by with what it ``keeps`` (by
    objective label). Of a problem ``alone``, no sample has events to say."""
    spec = study.problem
    varies = {task.id.label: task.varies for task in judged_plan(spec, study.judging(0)).tasks}
    # what differs between candidates: what the levels search, or, of a problem alone, everything
    searched = {
        name
        for level in range(study.depth + 1)
        for name in (study.parameters_of(level) if study.optimizes else ())
    } or {parameter.name for parameter in spec.parameters}
    measures: dict[str, list[GraphNode]] = {}
    for edge in graph.edges:
        if edge.kind == "measures":
            measures.setdefault(edge.source, []).append(graph.node(edge.target))

    def label(node: GraphNode) -> str:  # the task a node stands for, of a stack its first's
        if node.id.startswith("stack:") and node.group is not None:
            return f"{node.sample}/{node.group.partition(':')[2]}"
        return node.id

    def row(node: GraphNode, depth: int) -> _Row:
        style = EVALUATOR if node.kind == "evaluator" else SAMPLE if node.kind == "stage" else ""
        detail = _made(node) + ("" if node.required else " (diagnostic)")
        count = ""
        if costs is not None and label(node) in costs:
            count = f"{costs[label(node)]}×" + (" each" if node.samples else "")
        reached = [n for n in varies.get(label(node), ()) if n in searched] if changes else []
        changed = ", ".join(called.parameter(name) for name in reached)
        return _Row(depth, _text((node.title, style)), detail, count, changed)

    rows: list[tuple[Tree, _Row, GraphNode]] = []
    root = Tree(Text(), hide_root=True, guide_style=QUIET)

    def add(parent: Tree, node: GraphNode, depth: int) -> None:
        branch = parent.add(Text())
        rows.append((branch, row(node, depth), node))
        for measured in measures.get(node.id, []):
            branch.add(_measured(measured, keeps or {}))

    for node in graph.nodes:
        if node.kind == "geometry":
            add(root, node, 0)
    for key, box in graph.samples.items():
        sample = root.add(_sample(study, box.title, box.lines, box.members, alone=alone))
        for node in graph.nodes:
            if node.sample == key and node.kind in ("stage", "evaluator"):
                add(sample, node, 1)
    for node in graph.nodes:
        if node.sample is None and node.kind == "evaluator":
            add(root, node, 0)

    names_width = max((r.name.cell_len + GUIDE * r.depth for _, r, _ in rows), default=0)
    detail_width = max((_text(_short(r.detail)).cell_len for _, r, _ in rows), default=0)
    count_width = max((_text(r.count).cell_len for _, r, _ in rows), default=0)
    if count_width:
        count_width = max(count_width, len("runs"))
    used = names_width + 2 + detail_width + (count_width + 2 if count_width else 0)
    varies_width = max((_text(r.varies).cell_len for _, r, _ in rows), default=0)
    beside = used + 2 + varies_width <= room
    if used > room:  # how a task is made is cut short first
        detail_width = max(detail_width - (used - room), 0)
        detail_width = detail_width if detail_width >= 8 else 0
    # where a name leaves too little room beside it for how its task is made and how often it
    # runs: all of it under the name
    crowded = used > room and not detail_width

    def columns(depth: int, name: Text, detail: Text, count: Text, varies: Text | None) -> Table:
        # no padding, but columns of 2 between the others: Rich 13 and 14.0 add a column's
        # padding to its width, Rich 15 counts it in
        grid = Table.grid()
        grid.add_column(width=names_width - GUIDE * depth, no_wrap=True)
        cells: list[RenderableType] = [name]

        def add(cell: Text, **column: Any) -> None:
            grid.add_column(width=2)
            grid.add_column(**column)
            cells.extend((Text(), cell))

        if detail_width:
            add(detail, width=detail_width, no_wrap=True, overflow="ellipsis")
        if count_width:
            add(count, width=count_width, justify="right", no_wrap=True)
        if varies is not None:
            add(varies, overflow="fold")
        grid.add_row(*cells)
        return grid

    def indented(*lines: Text) -> Table:
        under = Table.grid()  # indented, its every line
        under.add_column(width=2)
        under.add_column(overflow="fold")
        for line in lines:
            under.add_row(Text(), line)
        return under

    for branch, each, _ in rows:
        detail = _text((_short(each.detail), QUIET))
        changed = _text((each.varies, PARAMETER))
        if crowded:
            if each.count:
                detail.append_text(_text((" · " if each.detail else "", QUIET), each.count))
            lines = [detail] if detail else []
            if each.varies:
                lines.append(_text(("changes with ", QUIET), (each.varies, PARAMETER)))
            branch.label = Group(each.name, indented(*lines)) if lines else each.name
            continue
        if beside:
            branch.label = columns(each.depth, each.name, detail, _text(each.count), changed)
            continue
        line = columns(each.depth, each.name, detail, _text(each.count), None)
        under = indented(_text(("changes with ", QUIET), (each.varies, PARAMETER)))
        branch.label = Group(line, under) if each.varies else line
    if not crowded and (count_width or (beside and varies_width)):  # over the columns
        said = _text(("changes with", QUIET)) if beside and varies_width else None
        header = columns(0, Text(), Text(), _text(("runs", QUIET)), said)
        root.children.insert(0, Tree(header))
    return root


def _unevenly_run(graph: TaskGraph, costs: Mapping[str, int]) -> list[str]:
    """The stacks of ``graph`` (by key) whose samples run a task of theirs a different number of
    times, which one count cannot say for all: in a nested study, levels that judge by different
    samples evaluate them a different number of times."""
    uneven = []
    for key, box in graph.samples.items():
        tasks = [
            node.group.partition(":")[2]
            for node in graph.nodes
            if node.sample == key and node.samples and node.group is not None
            if node.kind in ("stage", "evaluator")
        ]
        if any(
            len({costs.get(f"{member}/{task}") for member in box.members}) > 1 for task in tasks
        ):
            uneven.append(key)
    return uneven


def _sample(
    study: StudySpec, title: str, lines: Sequence[str], members: Sequence[str], *, alone: bool
) -> Text:
    """The line of a sample, or of a stack of samples alike: what it is and its events (none of
    a problem ``alone``)."""
    events = study.statistics.events
    counts = {events.get(member) for member in members}
    if counts == {None}:
        said = "" if alone else "events of a file"
    elif len(counts) == 1:
        (count,) = counts
        said = f"{count:,} events" + (" each" if len(members) > 1 else "")
    else:
        said = ", ".join(_events(events.get(m)) for m in members)
    shown = lines[0] if len(members) > 1 and lines else title
    text = _text((shown, f"bold {SAMPLE}"))
    if said:
        text.append_text(_text((f" · {said}", QUIET)))
    for line in lines[1:] if len(members) > 1 else lines:
        text.append_text(_text((f" · {line}", QUIET)))
    return text


def _events(count: int | None) -> str:
    return "events of a file" if count is None else f"{count:,} events"


def _measured(node: GraphNode, keeps: Mapping[str, str]) -> Text:
    """An objective (``▲ π⁰ photons resolved``) or a limit (``Channels ≤ 1e+08``) under the
    evaluation that measures it; of an objective only a level below judges by, what it
    ``keeps`` (by objective label)."""
    notes = [d for d in node.details if d.startswith("one for each of")]
    kept = keeps.get(dict(node.facts).get("objective", ""))
    notes += [] if kept is None else [kept]
    note = (f" ({'; '.join(notes)})", QUIET) if notes else ""
    if node.kind == "objective":
        direction = "maximize" if node.details and "maximize" in node.details[0] else "minimize"
        return _text(_arrow(direction), " ", (node.title, MEASURED), note)
    bounds = node.details[0] if node.details else ""
    return _text("limit ", (f"{node.title} {bounds}", MEASURED), note)


def _total(study: StudySpec, trials: int) -> Group:
    """At most how many times each kind of task runs, and how many events are simulated."""
    spec = study.problem
    costs: Counter[str] = Counter()
    made: Counter[str] = Counter()  # events, by the stage that makes them
    for task, count in level_costs(study, trials).items():
        costs[task.name] += count
        if task.sample is not None and task.name == counted(spec.samples[task.sample]):
            made[task.name] += count * study.statistics.events.get(task.sample, 0)
    parts = []
    for name, count in costs.items():
        events = f" ({made[name]:,} events)" if made[name] else ""
        parts.append(f"{name} {count}×{events}")
    return Group(_heading("At most", "if every stage succeeds"), _text(" · ".join(parts)))


def _problem(spec: ProblemSpec) -> str:
    return f"problem {spec.name}" if spec.name else "problem"


def _print(console: Console, *blocks: RenderableType) -> None:
    """The ``blocks``, one after another, a blank line between two."""
    for index, block in enumerate(blocks):
        if index:
            console.print()
        console.print(block)


def _title(*names: str | None) -> Rule:
    """The rule the picture starts with, of what it shows: ``cld-pi0-nested · problem cld-pi0``."""
    shown = " · ".join(name for name in names if name)
    return Rule(_text((shown, HEADING)), align="left", style=QUIET)


def render_outline(
    study: StudySpec, trials: int, out: TextIO, *, color: bool = False, title: str = "study"
) -> None:
    """Print what a new run of ``study`` of ``trials`` trials does, then the warnings about it."""
    console = _console(out, color)
    spec = study.problem
    called = names(spec, study.all_objectives, study.constraints)
    costs = {task.label: count for task, count in level_costs(study, trials).items()}
    graph = study_graph(study, every_level=True)
    apart = _unevenly_run(graph, costs)
    if apart:
        graph = study_graph(study, expanded=apart, every_level=True)
    top = {objective.label for objective in study.objectives}
    kept: dict[str, list[str]] = {}  # what each objective only levels below judge by picks
    for at in range(1, study.depth + 1):
        objective = study.levels[at].objective
        if objective is not None and objective.label not in top:
            kept.setdefault(objective.label, []).extend(study.parameters_of(at))
    keeps = {
        label: f"keeps the best {_listed(map(called.parameter, picked))}"
        for label, picked in kept.items()
    }
    seed = study.statistics.seed
    each = _heading("Each candidate", *(() if seed is None else (f"evaluation seed {seed}",)))
    values = {p.name: _value(study, p, optimizes=True) for p in spec.parameters}
    _print(
        console,
        _title(study.name or title, _problem(spec)),
        Group(_heading("Parameters"), _parameters(spec, graph, called, values, console.width)),
        Group(_heading("Search"), _search(study, trials, called)),
        Group(each, _candidate(study, graph, called, costs, console.width, keeps=keeps)),
        _total(study, trials),
    )
    for warning in _resimulated(study, called):
        console.print(_text((f"warning: {warning}", "yellow")), soft_wrap=True)


def render_evaluation(
    study: StudySpec, out: TextIO, *, color: bool = False, title: str = "study"
) -> None:
    """Print what evaluating the one candidate of a study that searches nothing does: each
    parameter with its value (the study's, the problem's default, or one to be given), then
    each task, by sample."""
    console = _console(out, color)
    spec = study.problem
    called = names(spec, study.all_objectives, study.constraints)
    graph = study_graph(study)
    seed = study.statistics.seed
    values = {p.name: _value(study, p, optimizes=False) for p in spec.parameters}
    _print(
        console,
        _title(study.name or title, _problem(spec)),
        Group(_heading("Parameters"), _parameters(spec, graph, called, values, console.width)),
        Group(
            _heading("The one candidate", *(() if seed is None else (f"evaluation seed {seed}",))),
            _candidate(study, graph, called, None, console.width, changes=False),
        ),
    )


def render_problem(spec: ProblemSpec, out: TextIO, *, color: bool = False) -> None:
    """Print what evaluating one candidate of the problem ``spec`` does: each parameter with its
    kind and default, then each task, by sample, with the parameters that change it. Standalone,
    so every evaluation is required (:func:`~k4opt.problem.plan.judged_plan`)."""
    console = _console(out, color)
    study = StudySpec.flat(spec)
    called = names(spec)
    graph = study_graph(study)
    values = {p.name: _problem_value(p) for p in spec.parameters}
    _print(
        console,
        _title(_problem(spec)),
        Group(_heading("Parameters"), _parameters(spec, graph, called, values, console.width)),
        Group(
            _heading("Each candidate", "how many events, from which seed: a study's"),
            _candidate(study, graph, called, None, console.width, alone=True),
        ),
    )
