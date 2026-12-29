"""Internal: what a study will do, as a picture in the terminal, before anything of it runs.

``k4opt explain`` prints it, and ``k4opt optimize`` when a new study starts. It follows from the
study alone (:class:`~k4opt.optimization._spec.StudySpec`) and draws what the figures draw
(:func:`~k4opt.optimization.studymap.study_map`), top to bottom::

    cld-pi0-nested · problem cld-pi0 ─────────────────────────────────────────────

    Parameters
    ECAL cell size               2.5 – 10 mm             → geometry ECal_cell_size, readout ...
    Pandora ECAL hit threshold   0.1 · 0.5 · 1 · 2 · 4   → reconstruction ECalMipThreshold

    Search
    for each ECAL cell size (8 trials of optuna, seed 42)
    ├── optimize Pandora ECAL hit threshold (grid of 5 points)
    │   └── keep the best by ▲ π⁰ photons resolved, then evaluate it on independent events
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
How many times each task runs at most is :func:`level_costs`, of the study's map. Samples
alike (:attr:`~k4opt.optimization.studymap.StudyMap.alike`) are one line. The evaluation seed
(the study's ``seed``, from which every stage's derives) and a strategy's seed are two: one says
which events, the other which candidates are proposed. Everything is called as the problem titles it
(:func:`~k4opt.problem.names`); what the problem says is printed as text, never as markup or
escape sequences (:func:`~k4opt.terminal.printable`).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, TextIO

from rich.console import Console, Group, RenderableType
from rich.padding import Padding
from rich.rule import Rule
from rich.table import Table
from rich.text import Text
from rich.tree import Tree

from k4opt.event_files import texts
from k4opt.frozen import Json
from k4opt.optimization._grid import level_values
from k4opt.optimization._spec import GRID, StrategySpec, StudySpec
from k4opt.optimization.studymap import MapNode, StudyMap, planned_runs, study_map
from k4opt.problem.models import Constraint, Objective, Parameter, ProblemSpec, Stage
from k4opt.problem.names import Names, names
from k4opt.problem.plan import Kind, TaskId, judged_plan
from k4opt.problem.stages import executors
from k4opt.problem.statistics import Statistics, counted
from k4opt.terminal import printable, width

# the colors of the graph's figure, as a terminal has them
PARAMETER, SAMPLE, EVALUATOR, MEASURED = "blue", "magenta", "cyan", "dark_orange"
UP, DOWN, HEADING, QUIET = "green", "red", "bold", "dim"
GUIDE = 4  # columns a level of a tree takes (``├── ``)
_GAP = 3  # columns between two columns of the parameters
_NARROWEST_VALUE = 16  # columns of what a parameter takes, at least, to be shown beside its name
LONGEST_DETAIL = 30  # columns of how a task is made, at most: the rest is cut short
_LONGEST = 32  # characters of an option's value told apart in a sample's line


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
    evaluations, the top level's first, in plan order, each counted over all the levels of the
    tree of studies (:func:`~k4opt.optimization.studymap.planned_runs`). The geometry, built for
    every candidate, is not counted. A stage that fails is tried again by the next candidate that
    needs it, which this does not count."""
    map_ = study_map(study, trials)
    costs: Counter[TaskId] = Counter()
    for id, count in planned_runs(map_).items():
        node = map_.node(id)
        if node.kind != "geometry":
            assert node.name is not None  # a task's
            costs[TaskId(Kind(node.kind), node.name, node.sample)] += count
    return dict(costs)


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
    events = _listed(_described(spec, statistics, called))
    seed = "" if statistics.seed is None else f", evaluation seed {statistics.seed}"
    return f"each candidate evaluated on {events}{seed}"


def _described(spec: ProblemSpec, statistics: Statistics, called: Names) -> list[str]:
    """The events of every sample, those of as many events together: ``200 events of 50 GeV π⁰``,
    ``2000 events each of 8 samples (photons_1gev, photons_2gev, … photons_150gev)``, ``the events
    of the file of Z → bb``."""
    by_count: dict[int | None, list[str]] = {}
    for name in spec.samples:
        by_count.setdefault(statistics.events.get(name), []).append(called.sample(name))
    said = []
    for count, members in by_count.items():
        if count is None:
            said += [f"the events of the file of {name}" for name in members]
        elif len(members) <= 3:
            said.append(f"{count} events{' each' * (len(members) > 1)} of {_listed(members)}")
        else:
            said.append(f"{count} events each of {len(members)} samples ({_names(members)})")
    return said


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
            verb = "reaches" if len(reach) == 1 else "reach"
            warnings.append(
                f"{found} of an inner level {verb} the simulation: each of its trials simulates "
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
    loop inside the one above, what keeps its best and that the best is evaluated on
    independent events."""

    def searched(level: int) -> str:
        return _listed(called.parameter(name) for name in study.parameters_of(level))

    budget = _budget(study, 0, trials)
    verb = "search" if study.depth == 0 else "for each"
    root = Tree(
        _text(f"{verb} ", (searched(0), PARAMETER), (f" ({budget})", QUIET)), guide_style=QUIET
    )
    loops = [root]  # the loop of each level
    for level in range(1, study.depth + 1):
        verb = "optimize" if level == study.depth else "for each"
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
                ", then evaluate it on independent events",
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
    spec: ProblemSpec, picture: _Picture, called: Names, values: Mapping[str, Text], room: int
) -> RenderableType:
    """Each parameter, what it takes and what it sets, in problem order: what it sets beside it,
    or on a line of its own under it if the ``room`` (columns) has none for it beside; if a name
    leaves no room for what it takes either, both under the name."""
    rows = []
    for parameter in spec.parameters:
        sets = []
        for edge in picture.map.edges:
            if edge.kind != "sets" or edge.parameter != parameter.name:
                continue
            target = picture.map.node(edge.target)
            if target.level != 0:
                continue
            where = _called(target)
            if target.sample is not None and len(picture.boxes) > 1:
                where += f" ({picture.boxes[picture.box_of[target.sample]].title})"
            sets.append(f"{where} {_option(edge.what)}" if edge.what else where)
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
class _Box:
    """A sample, or samples alike drawn as one (a stack), under its ``title`` and ``lines``: a
    sample's properties; of a stack, its samples by name and what tells them apart."""

    title: str
    lines: tuple[str, ...]
    members: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Measure:
    """An objective or a limit, under the evaluation that measures it."""

    label: str
    kind: str
    title: str
    said: str  # its direction, or its bounds
    stack: int  # of how many samples it is one, 0 for no stack


@dataclass(frozen=True, slots=True)
class _Step:
    """A task of each candidate, at the top level: of a stack, the task of its first sample,
    standing for that of each; what it ``measures`` below it."""

    label: str
    kind: str
    title: str
    made: str
    required: bool
    box: str | None
    stack: int
    measures: tuple[_Measure, ...]


@dataclass(frozen=True, slots=True)
class _Picture:
    """What the picture of each candidate shows: the boxes of the samples by key (a sample's name,
    a stack's that of its first), the box of each sample, the steps in order, and the map."""

    boxes: Mapping[str, _Box]
    box_of: Mapping[str, str]
    steps: tuple[_Step, ...]
    map: StudyMap


def _picture(study: StudySpec, called: Names, *, every_level: bool = False) -> _Picture:
    """What each candidate of ``study`` runs at its top level, samples alike stacked; with
    ``every_level``, a task any level requires is required, and the objective of each level
    below is drawn under the evaluation that measures it."""
    spec = study.problem
    map_ = study_map(study)
    top = [node for node in map_.at(0) if node.kind in ("geometry", "stage", "evaluator")]
    required = (
        {node.id.partition("/")[2] for node in map_.nodes if node.required} if every_level else None
    )
    with_tasks = [name for name in spec.samples if any(node.sample == name for node in top)]
    box_of = {name: name for name in with_tasks}
    for group in map_.alike:
        for member in group:
            box_of[member] = group[0]
    boxes: dict[str, _Box] = {}
    for name in with_tasks:
        key = box_of[name]
        if key in boxes:
            continue
        members = tuple(m for m in with_tasks if box_of[m] == key)
        if len(members) == 1:
            lines = tuple(f"{k}: {_shown(v)}" for k, v in spec.samples[name].properties.items())
            boxes[key] = _Box(called.sample(name), lines, members)
        else:
            names = _names(_written(spec, called, members))
            boxes[key] = _Box(
                f"{len(members)} samples", (names, *_differences(spec, top, members)), members
            )
    measured: list[Objective | Constraint] = []
    criteria = study.criteria(0)
    if criteria is not None:
        measured += [*criteria.objectives, *criteria.constraints]
    for at in range(1, study.depth + 1) if every_level else ():
        objective = study.levels[at].objective
        # unless drawn already: a constraint on its metric, of the same label, is another
        if objective is not None and all(
            not isinstance(item, Objective) or objective.label != item.label for item in measured
        ):
            measured.append(objective)
    # in its sample's box a measurement is called by its title or metric alone, the box saying
    # the sample, unless another of its kind in that box is called alike
    alike = Counter((type(item), item.sample, item.title or item.metric) for item in measured)
    under: dict[str, list[_Measure]] = {}
    for item in measured:
        if item.sample is not None and box_of.get(item.sample, item.sample) != item.sample:
            continue  # one of a stack but its first: drawn as that one
        metric = f"{item.evaluator}/{item.metric}"
        shown = (
            metric
            if alike[type(item), item.sample, item.title or item.metric] > 1
            else item.title or item.metric
        )
        stack = (
            len(boxes[item.sample].members)
            if item.sample in boxes and len(boxes[item.sample].members) > 1
            else 0
        )
        said = (
            ("▲ " if item.direction == "maximize" else "▼ ") + item.direction
            if isinstance(item, Objective)
            else _bounds(item)
        )
        kind = "objective" if isinstance(item, Objective) else "constraint"
        under.setdefault(TaskId(Kind.EVALUATOR, item.evaluator, item.sample).label, []).append(
            _Measure(item.label, kind, shown, said, stack)
        )
    steps = []
    for node in top:
        label = node.id.partition("/")[2]
        if node.sample is not None and box_of[node.sample] != node.sample:
            continue  # one of a stack but its first
        box = None if node.sample is None else box_of[node.sample]
        many = 0 if box is None else len(boxes[box].members)
        steps.append(
            _Step(
                label,
                node.kind,
                _called(node),
                _made(spec, node),
                node.required if required is None else label in required,
                box,
                many if many > 1 else 0,
                tuple(under.get(label, ())),
            )
        )
    return _Picture(boxes, box_of, tuple(steps), map_)


def _called(node: MapNode) -> str:
    """What a task is called in the picture: ``geometry``, its stage type, its binding."""
    return "geometry" if node.kind == "geometry" else str(node.name)


def _made(spec: ProblemSpec, node: MapNode) -> str:
    """How a task is made: the geometry's file, a stage's executor (``gun, run by ddsim``) or file,
    an evaluator's implementation, if the study knows it."""
    if node.kind == "geometry":
        return PurePosixPath(spec.geometry).name
    if node.kind == "evaluator":
        entry = next(e for e in spec.evaluators if e.binding == node.name)
        return "" if entry.implementation is None else entry.implementation.rpartition("/")[2]
    assert node.sample is not None  # a stage
    assert node.name is not None
    stage = spec.samples[node.sample].stages[node.name]
    if stage.file is not None:
        return f"file {PurePosixPath(stage.file).name}"
    if stage.is_source:
        first, *others = texts(stage.options)
        return f"files {PurePosixPath(first).name}{', …' if others else ''}"
    assert stage.executor is not None
    inside = executors(stage.type)[stage.executor].inside
    if inside is not None:
        runner = spec.samples[node.sample].stages.get(inside)
        by = inside if runner is None or runner.executor is None else runner.executor
        return f"{stage.executor}, run by {by}"
    return stage.executor


def _differing(spec: ProblemSpec, stage: Stage) -> list[tuple[str, Json]]:
    """The options of ``stage`` that the same stage of another sample sets otherwise: what tells
    the samples apart (``particle``, ``energy``)."""
    others = [
        sample.stages[stage.type]
        for sample in spec.samples.values()
        if stage.type in sample.stages and sample.stages[stage.type] is not stage
    ]
    if not others:
        return []
    found: list[tuple[str, Json]] = []
    for key, value in stage.options.items():
        held = [other.options.get(key) for other in others]
        if all(other == value for other in held):
            continue
        if isinstance(value, Mapping) and "value" not in value:  # by what differs in it
            unit = value.get("unit")
            found += [
                (part, {"value": item, "unit": unit} if isinstance(item, tuple) and unit else item)
                for part, item in value.items()
                if any(not isinstance(h, Mapping) or h.get(part) != item for h in held)
            ]
        else:
            found.append((key, value))
    return found


def _written(spec: ProblemSpec, called: Names, members: Sequence[str]) -> list[str]:
    """What ``members`` are called, those of a scan together: ``photons (8 samples)``, or
    ``photons (7 of 8 samples)``."""
    scan_of = {point: scan for scan, points in spec.scans.items() for point in points}
    count = Counter(scan_of.get(member) for member in members)
    said = [
        f"{scan} ({_part(count[scan], len(spec.scans[scan]))} samples)"
        if scan and count[scan] > 1
        else called.sample(member)
        for member in members
        for scan in [scan_of.get(member)]
    ]
    return list(dict.fromkeys(said))


def _part(some: int, whole: int) -> str:
    return str(some) if some == whole else f"{some} of {whole}"


def _differences(spec: ProblemSpec, top: Sequence[MapNode], members: Sequence[str]) -> list[str]:
    """What tells the samples of a stack apart: each option of their stages and each property
    whose value differs between them or that some do not have, with its values, each once."""
    lines: dict[str, list[tuple[str, str]]] = {}
    for member in members:
        stages = [n for n in top if n.sample == member and n.kind == "stage"]
        said = [
            (key, _measure(value))
            for node in stages
            for key, value in _differing(spec, spec.samples[member].stages[str(node.name)])
        ]
        said += [(key, _measure(value)) for key, value in spec.samples[member].properties.items()]
        for key, value in said:
            lines.setdefault(key, []).append(value)
    found = []
    for key, values in lines.items():
        if len(values) == len(members) and len(set(values)) == 1:
            continue
        values = list(dict.fromkeys(values))
        (_, last) = values[-1]
        one = all(unit == last for _, unit in values)  # one unit, said once
        texts = [text if one else f"{text} {unit}".rstrip() for text, unit in values]
        shown = ", ".join(texts) + (f" {last}" if one and last else "")
        found.append(f"{key}: {_clipped(shown, 72)}")
    return found


def _names(members: Sequence[str], shown: int = 4) -> str:
    if len(members) <= shown:
        return ", ".join(members)
    return f"{', '.join(members[: shown - 1])}, … {members[-1]}"


def _number(value: object) -> str:
    """A number as short as it is written (``10``, ``2.5``, ``1e-05``), but never shorter than
    it takes to tell it from another: ``5.123456``, not ``5.12346``."""
    if not isinstance(value, float):
        return str(value)
    short = f"{value:g}"
    return short if float(short) == value else repr(value)


def _bounds(constraint: Constraint) -> str:
    unit = f" {constraint.unit}" if constraint.unit and constraint.unit != "1" else ""
    low, high = _number(constraint.min), _number(constraint.max)
    if constraint.min is not None and constraint.max is not None:
        return f"{low} ≤ value ≤ {high}{unit}"
    if constraint.min is not None:
        return f"≥ {low}{unit}"
    assert constraint.max is not None
    return f"≤ {high}{unit}"


def _shown(value: Json) -> str:
    """A JSON value as a person reads it: a quantity as ``20 GeV``, a list in brackets."""
    if isinstance(value, Mapping):
        if set(value) == {"value", "unit"}:
            return f"{_shown(value['value'])} {value['unit']}"
        return "{" + ", ".join(f"{key}: {_shown(item)}" for key, item in value.items()) + "}"
    if isinstance(value, Sequence) and not isinstance(value, str):
        return "[" + ", ".join(_shown(item) for item in value) + "]"
    return _number(value)


def _measure(value: Json) -> tuple[str, str]:
    """What :func:`_clipped` says of ``value``, and apart from it the unit of a quantity."""
    if isinstance(value, Mapping) and set(value) == {"value", "unit"}:
        return _clipped(value["value"]), str(value["unit"])
    return _clipped(value), ""


def _clipped(value: Json, longest: int = _LONGEST) -> str:
    text = value if isinstance(value, str) else _shown(value)
    return text if len(text) <= longest else text[: longest - 1] + "…"


@dataclass(frozen=True, slots=True)
class _Row:
    """One line of the candidate's tree: a task, at its ``depth``, how it is made, how often it
    runs and what changes it."""

    depth: int
    name: Text
    detail: str
    count: str
    varies: str


def _short(text: str, most: int = LONGEST_DETAIL) -> str:
    return text if len(text) <= most else text[: most - 1] + "…"


def _candidate(
    study: StudySpec,
    picture: _Picture,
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

    def row(step: _Step, depth: int) -> _Row:
        style = EVALUATOR if step.kind == "evaluator" else SAMPLE if step.kind == "stage" else ""
        detail = step.made + ("" if step.required else " (decides nothing)")
        count = ""
        if costs is not None and step.label in costs:
            count = f"{costs[step.label]}×" + (" each" if step.stack else "")
        reached = [n for n in varies.get(step.label, ()) if n in searched] if changes else []
        changed = ", ".join(called.parameter(name) for name in reached)
        return _Row(depth, _text((step.title, style)), detail, count, changed)

    rows: list[tuple[Tree, _Row, _Step]] = []
    root = Tree(Text(), hide_root=True, guide_style=QUIET)

    def add(parent: Tree, step: _Step, depth: int) -> None:
        branch = parent.add(Text())
        rows.append((branch, row(step, depth), step))
        for measure in step.measures:
            branch.add(_measured(measure, keeps or {}))

    for step in picture.steps:
        if step.kind == "geometry":
            add(root, step, 0)
    for key, box in picture.boxes.items():
        sample = root.add(_sample(study, box.title, box.lines, box.members, alone=alone))
        for step in picture.steps:
            if step.box == key:
                add(sample, step, 1)
    for step in picture.steps:
        if step.box is None and step.kind == "evaluator":
            add(root, step, 0)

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
        number = Counter(events.get(member) for member in members)
        said = ", ".join(
            _events(count) if len(number) == len(members) else f"{n} with {_events(count)}"
            for count, n in number.items()
        )
    shown = lines[0] if len(members) > 1 and lines else title
    text = _text((shown, f"bold {SAMPLE}"))
    if said:
        text.append_text(_text((f" · {said}", QUIET)))
    for line in lines[1:] if len(members) > 1 else lines:
        text.append_text(_text((f" · {line}", QUIET)))
    return text


def _events(count: int | None) -> str:
    return "events of a file" if count is None else f"{count:,} events"


def _measured(measure: _Measure, keeps: Mapping[str, str]) -> Text:
    """An objective (``▲ π⁰ photons resolved``) or a limit (``Channels ≤ 1e+08``) under the
    evaluation that measures it; of an objective only a level below judges by, what it
    ``keeps`` (by objective label)."""
    notes = [f"one for each of {measure.stack} samples"] if measure.stack else []
    kept = keeps.get(measure.label) if measure.kind == "objective" else None
    notes += [] if kept is None else [kept]
    note = (f" ({'; '.join(notes)})", QUIET) if notes else ""
    if measure.kind == "objective":
        direction = "maximize" if "maximize" in measure.said else "minimize"
        return _text(_arrow(direction), " ", (measure.title, MEASURED), note)
    return _text("limit ", (f"{measure.title} {measure.said}", MEASURED), note)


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


def _geometry(spec: ProblemSpec) -> tuple[RenderableType, ...]:
    """What the problem changes in its geometry besides the parameters, in its author's words, or
    how many values it writes where they give none; nothing for a problem that changes nothing."""
    if not (spec.geometry_values or spec.geometry_description):
        return ()
    said = [_text("• ", change.title) for change in spec.geometry_changes]
    if spec.geometry_values and not said:
        n = len(spec.geometry_values)
        said = [_text(f"geometry.set writes {n} value{'' if n == 1 else 's'}")]
    if spec.geometry_description:
        said.insert(0, _text((" ".join(spec.geometry_description.split()), QUIET)))
    lines = [Padding(each, (0, 0, 0, 2), expand=False) for each in said]
    return (Group(_heading("Geometry", "for every candidate"), *lines),)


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
    picture = _picture(study, called, every_level=True)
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
        Group(_heading("Parameters"), _parameters(spec, picture, called, values, console.width)),
        *_geometry(spec),
        Group(_heading("Search"), _search(study, trials, called)),
        Group(each, _candidate(study, picture, called, costs, console.width, keeps=keeps)),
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
    picture = _picture(study, called)
    seed = study.statistics.seed
    values = {p.name: _value(study, p, optimizes=False) for p in spec.parameters}
    _print(
        console,
        _title(study.name or title, _problem(spec)),
        Group(_heading("Parameters"), _parameters(spec, picture, called, values, console.width)),
        *_geometry(spec),
        Group(
            _heading("The one candidate", *(() if seed is None else (f"evaluation seed {seed}",))),
            _candidate(study, picture, called, None, console.width, changes=False),
        ),
    )


def render_problem(spec: ProblemSpec, out: TextIO, *, color: bool = False) -> None:
    """Print what evaluating one candidate of the problem ``spec`` does: each parameter with its
    kind and default, then each task, by sample, with the parameters that change it. Standalone,
    so every evaluation is required (:func:`~k4opt.problem.plan.judged_plan`)."""
    console = _console(out, color)
    study = StudySpec.flat(spec)
    called = names(spec)
    picture = _picture(study, called)
    values = {p.name: _problem_value(p) for p in spec.parameters}
    _print(
        console,
        _title(_problem(spec)),
        Group(_heading("Parameters"), _parameters(spec, picture, called, values, console.width)),
        *_geometry(spec),
        Group(
            _heading("Each candidate", "how many events, from which seed: a study's"),
            _candidate(study, picture, called, None, console.width, alone=True),
        ),
    )
