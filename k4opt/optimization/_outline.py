"""Internal: what a study will do, in words, before anything of it runs.

``k4opt explain`` prints it, and ``k4opt optimize`` when a new study starts. It follows from the
study alone (:class:`~k4opt.optimization._spec.StudySpec`): the levels as loops around one
another, each with its strategy and budget and what picks its best trial, what judges the top
level, and at most how many stages and evaluations run (:func:`level_costs`)::

    For each ECAL cell size (8 trials of optuna, seed 42):
      tune Pandora ECAL hit threshold: grid of 5 points maximizing π⁰ photons resolved
      evaluate the best again on new events (replicate 1)
    compare them by π⁰ photons resolved (maximize) and Readout channels (minimize)
    each candidate evaluated on 200 events of 50 GeV π⁰, evaluation seed 42
    at most, if every stage succeeds: simulation 16 · reconstruction 48 · pfo.pi0 48 · readout 8
      (3200 events simulated)

The evaluation seed (the study's ``seed``, from which every stage's derives) and a strategy's seed
are two: one says which events, the other which candidates are proposed.

Everything is called as the problem titles it (:func:`~k4opt.problem.names`).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from math import prod
from typing import TextIO

from k4opt.optimization._spec import GRID, StrategySpec, StudySpec
from k4opt.problem.models import ProblemSpec
from k4opt.problem.names import Names, names
from k4opt.problem.plan import Kind, TaskId, judged_plan
from k4opt.problem.statistics import Statistics, counted, described_events
from k4opt.terminal import Style, printable


def _listed(items: Iterable[str]) -> str:
    """``a``, ``a and b``, ``a, b and c``."""
    *head, last = items
    return f"{', '.join(head)} and {last}" if head else last


def _trials(count: int) -> str:
    return f"{count} trial" if count == 1 else f"{count} trials"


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


def _inner(study: StudySpec, called: Names, level: int) -> list[str]:
    """The lines of the studies of ``level``, below the top, and of the levels below it."""
    indent = "  " * level
    searched = _listed(called.parameter(name) for name in study.levels[level].parameters)
    objective = study.levels[level].objective
    assert objective is not None  # parse_study: every level below the top has one
    verb = "maximizing" if objective.direction == "maximize" else "minimizing"
    # its own title, which may differ from that of the problem's objective on the same metric
    title = objective.title or called.objective(objective.label)
    budget = f"{_budget(study, level)} {verb} {title}"
    if level == study.depth:
        lines = [f"{indent}tune {searched}: {budget}"]
    else:
        lines = [f"{indent}for each {searched} ({budget}):", *_inner(study, called, level + 1)]
    # the replicate of the level above, whose trial the best stands for
    replicate = study.depth - level + 1
    return [*lines, f"{indent}evaluate the best again on new events (replicate {replicate})"]


def _judged(study: StudySpec, called: Names) -> str:
    """What the top level is judged by."""
    goals = _listed(f"{called.objective(o.label)} ({o.direction})" for o in study.objectives)
    if not study.constraints:
        return goals
    limits = _listed(called.constraint(c.label) for c in study.constraints)
    return f"{goals}, within the limits on {limits}"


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


def outline(study: StudySpec, trials: int) -> tuple[list[str], list[str]]:
    """What a new run of ``study`` of ``trials`` trials does, line by line, and the warnings
    about it."""
    spec = study.problem
    called = names(spec, study.all_objectives, study.constraints)
    given: dict[str, object] = {**study.fixed, **dict.fromkeys(study.pending, "the geometry's")}
    searched = _listed(called.parameter(n) for n in study.parameters_of(0))
    held_at = [p.name for p in spec.parameters if p.name in given]
    values = [f"{called.parameter(name)} = {given[name]}" for name in held_at]
    held = f", with {_listed(values)}" if values else ""
    if study.depth:
        lines = [
            f"For each {searched} ({_budget(study, 0, trials)}){held}:",
            *_inner(study, called, 1),
            f"compare them by {_judged(study, called)}",
        ]
    else:
        lines = [
            f"Search {searched}{held} ({_budget(study, 0, trials)}) by {_judged(study, called)}"
        ]
    if (evaluated := statistics_line(spec, study.statistics, called)) is not None:
        lines.append(evaluated)
    costs: Counter[str] = Counter()
    simulated = 0
    for task, count in level_costs(study, trials).items():
        costs[task.name] += count
        if task.sample is not None and task.name == counted(spec.samples[task.sample]):
            simulated += count * study.statistics.events.get(task.sample, 0)
    listed = " · ".join(f"{name} {count}" for name, count in costs.items())
    lines.append(f"at most, if every stage succeeds: {listed}")
    if simulated:
        lines.append(f"  ({simulated} events simulated)")
    return lines, _resimulated(study, called)


def render_outline(study: StudySpec, trials: int, out: TextIO, *, color: bool = False) -> None:
    """Print the :func:`outline` of a run of ``study``."""
    style = Style(color)
    lines, warnings = outline(study, trials)
    for line in lines:
        print(printable(line), file=out)
    for warning in warnings:
        print(style.yellow(f"warning: {printable(warning)}"), file=out)


def evaluation_outline(study: StudySpec) -> list[str]:
    """What evaluating the one candidate of a study that searches nothing does, line by line:
    each parameter with its value (the study's, the problem's default, or one to be given), the
    statistics, then each task that does work."""
    spec = study.problem
    called = names(spec)
    lines = [f"Evaluate one candidate of {spec.name or 'the problem'}:"]
    for parameter in spec.parameters:
        unit = f" {parameter.unit}" if parameter.unit else ""
        if parameter.name in study.fixed:
            value = f"{study.fixed[parameter.name]!r}{unit} (fixed)"
        elif parameter.geometry_default:
            value = "the geometry's value (default)"
        elif parameter.default is not None:
            value = f"{parameter.default!r}{unit} (default)"
        else:
            value = "no value: give it with --param"
        lines.append(f"  {called.parameter(parameter.name)} = {value}")
    if (evaluated := statistics_line(spec, study.statistics, called)) is not None:
        lines.append("  " + evaluated.replace("each candidate ", ""))
    lines += _task_lines(spec, called)
    return lines


def _task_lines(spec: ProblemSpec, called: Names) -> list[str]:
    """Each task of a standalone evaluation that does work, with the parameters that reach it."""
    lines = []
    for task in judged_plan(spec).tasks:
        if task.id.kind is Kind.GEOMETRY or task.directory is None:
            continue
        varies = [called.parameter(name) for name in task.varies]
        reached = f" (varies with {_listed(varies)})" if varies else ""
        lines.append(f"  runs {task.id.label}{reached}")
    return lines


def problem_outline(spec: ProblemSpec) -> list[str]:
    """What evaluating one candidate of the problem ``spec`` does, line by line: each parameter
    with its reference value, then each task that does work, with the parameters that reach it.
    Standalone, so every evaluation is required (:func:`~k4opt.problem.plan.judged_plan`)."""
    called = names(spec)
    lines = [f"Evaluate a candidate of {spec.name or 'the problem'}:"]
    for parameter in spec.parameters:
        value = "no default" if parameter.default is None else f"default {parameter.default!r}"
        if parameter.geometry_default:
            value = "default: the geometry's value"
        unit = f" {parameter.unit}" if parameter.unit else ""
        lines.append(f"  {called.parameter(parameter.name)}: {parameter.kind}{unit}, {value}")
    lines.append("  (how many events, from which seed: a study's)")
    return lines + _task_lines(spec, called)


def render_problem(spec: ProblemSpec, out: TextIO) -> None:
    """Print the :func:`problem_outline` of ``spec``."""
    for line in problem_outline(spec):
        print(printable(line), file=out)
