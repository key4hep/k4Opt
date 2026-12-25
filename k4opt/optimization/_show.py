"""Human-readable output of a study read back: ``k4opt study show`` and ``k4opt study trial``.

``show`` says what the study optimizes, how its trials ended and which are on the Pareto front,
those with their values to 6 significant digits; ``trial`` shows one trial with every value as
recorded. On an interactive terminal the labels and outcomes are colored. Every text that comes
from the study (its name and times, parameter, stage and metric names, units, paths, ids and
messages) is printed with its control characters escaped, so that a study cannot move the cursor
or change colors: only the labels and colors are k4opt's own.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping, Sized
from pathlib import Path
from typing import Any, TextIO, cast

from k4opt.optimization._outline import statistics_line
from k4opt.optimization._render import UNMOVED, _counts, _paint, _value, gist
from k4opt.optimization._results import StudyResults, TrialResult
from k4opt.optimization._spec import recorded_strategies
from k4opt.optimization._strategy import describe
from k4opt.optimization._study import INNER_NAME, trial_directory
from k4opt.problem import Domain, MetricRef, Parameter, ProblemSpec
from k4opt.record import observed_stages, unused_local, unverified_edits
from k4opt.software.readiness import ALL_AVAILABLE, Requirement, requirements
from k4opt.terminal import Style, printable

LABEL = 12  # the width of a line's label
_KIND = 12  # the width of a requirement's kind


def _measured(value: object, unit: str | None, uncertainty: object = None, *, exact: bool) -> str:
    """A value with its uncertainty and unit; ``exact``: every digit, strings quoted."""
    shown = repr if exact else _value
    text = shown(value)
    if uncertainty is not None:
        text += f" ± {shown(uncertainty)}"
    return printable(f"{text} {unit}" if unit else text)


def _domain(parameter: Parameter, domain: Domain | None) -> str:
    """A parameter's kind and the domain the study searches it in."""
    if domain is None:
        text: str = parameter.kind
    elif domain.values is not None:
        text = f"{parameter.kind} {{{', '.join(map(repr, domain.values))}}}"
    else:
        assert domain.range is not None
        low, high = domain.range
        text = f"{parameter.kind} [{low!r}, {high!r}]"
    return printable(f"{text} {parameter.unit}" if parameter.unit else text)


def _units(results: StudyResults) -> dict[MetricRef, str]:
    """The unit each evaluation of the study measures each metric in, as its implementation
    declares it."""
    units: dict[MetricRef, str] = {}
    implementations = results.document.get("implementations")
    if not isinstance(implementations, Mapping):
        return units
    for entry in results.problem.evaluators:
        implementation = implementations.get(entry.binding)
        metrics = implementation.get("metrics") if isinstance(implementation, Mapping) else None
        for metric in metrics if isinstance(metrics, tuple) else ():
            if isinstance(metric, Mapping):
                stage, name, unit = metric.get("stage"), metric.get("metric"), metric.get("unit")
                if isinstance(stage, str) and isinstance(name, str) and isinstance(unit, str):
                    for sample in entry.samples or (None,):
                        units[MetricRef(entry.binding, stage, name, sample)] = unit
    return units


def _limits(results: StudyResults) -> list[str]:
    """Each limit of the study: its name and its bound, ``e/analysis/a:max  <= 450 mm``."""
    limits = []
    for c in results.study.constraints:
        for bound, sign in (("min", ">="), ("max", "<=")):
            limit = getattr(c, bound)
            if limit is not None:
                name = printable(f"{c.label}:{bound}")
                limits.append(f"{name}  {sign} {_measured(limit, c.unit, exact=True)}")
    return limits


def _print(out: TextIO, style: Style, label: str, lines: list[str]) -> None:
    """``lines`` under one label, the label on the first."""
    wide = max(LABEL, len(label) + 2)
    for index, line in enumerate(lines or ["none"]):
        head = f"{label}:" if index == 0 else ""
        print(f"{style.dim(head.ljust(wide))}{line}", file=out)


def _roles(spec: ProblemSpec, out: TextIO, style: Style) -> None:
    """Show each combined binding's input wiring, which is fixed for the study."""
    lines = [
        printable(f"{entry.binding}: ")
        + "; ".join(
            printable(f"{name} {', '.join(item.label for item in items)}")
            for name, items in entry.roles.items()
        )
        for entry in spec.evaluators
        if entry.roles
    ]
    if lines:
        _print(out, style, "roles", lines)


def _inner_line(trial: TrialResult, style: Style) -> str:
    """What the study of the level below a trial stands for found: where it is, its best trial
    with what it measured there and the values it gives, or why it has none."""
    where = style.dim(f"{INNER_NAME}/{trial_directory(trial.number)}")
    inner, selected = trial.inner, trial.selected
    if inner is None or selected is None:
        return f"trial {trial.number}:  {gist(trial.message or trial.status)}  {where}"
    best = inner.trial(int(str(selected["trial"])))
    assert best.assessment is not None
    assert best.assessment.objectives
    (tuned,) = best.assessment.objectives
    assert isinstance(selected["values"], Mapping)
    values = [
        style.dim(f"{printable(name)}=") + style.cyan(printable(repr(value)))
        for name, value in selected["values"].items()
    ]
    measured = _measured(tuned.value, tuned.unit, exact=False)
    head = f"trial {trial.number}:  best trial {best.number}, {printable(tuned.label)}={measured}"
    return f"{head}  " + "  ".join(values) + f"  {where}"


def _front_line(trial: TrialResult, results: StudyResults, style: Style) -> str:
    """A trial of the Pareto front: its candidate and objectives, to 6 significant digits."""
    assert trial.assessment is not None
    assert trial.assessment.objectives is not None
    candidate = [
        style.dim(f"{printable(p.name)}=")
        + style.cyan(_measured(trial.candidate[p.name], p.unit, exact=False))
        for p in results.problem.parameters
    ]
    objectives = [
        style.dim(f"{printable(o.label)}=") + style.bold(_measured(o.value, o.unit, exact=False))
        for o in trial.assessment.objectives
    ]
    return f"trial {trial.number}:  " + "  ".join(candidate + objectives)


def _level_strategy(record: object) -> str:
    """The strategy of a level below, for a person, and whether the study file left it to the
    level above."""
    inherited = isinstance(record, Mapping) and record.get("inherited") is True
    return describe(record) + (", as the level above" if inherited else "")


def render_results(
    results: StudyResults, out: TextIO, *, color: bool = False, needs: bool = False
) -> None:
    """Print what the study optimizes, how its trials ended and its Pareto front, then what a
    rerun needs: by kind, and those found gone or altered; every one with ``needs``."""
    style = Style(color)
    spec, units = results.problem, _units(results)
    name, created = printable(results.name), printable(results.created)
    _print(out, style, "study", [f"{style.bold(name)}, created {created}"])
    _print(out, style, "id", [printable(results.id)])
    _print(out, style, "directory", [printable(results.directory)])
    if (evaluated := statistics_line(spec, results.statistics, results.names)) is not None:
        _print(out, style, "statistics", [printable(evaluated)])
    strategy = printable(describe(results.document.get("strategy")))
    if results.exhausted:
        strategy += ", exhausted: it has nothing more to propose"
    _print(out, style, "strategy", [strategy])
    below = recorded_strategies(results.document.get("optimization"))[results.scope.level + 1 :]
    if below:  # each level below searched by its own, as the study records it
        _print(
            out,
            style,
            "below",
            [
                printable(f"level {results.scope.level + 1 + n}: {_level_strategy(record)}")
                for n, record in enumerate(below)
            ],
        )
    fixed, domains = results.scope.fixed, results.study.all_domains
    parameters = [
        f"{printable(p.name)}  "
        + (f"= {fixed[p.name]!r} (fixed)" if p.name in fixed else _domain(p, domains.get(p.name)))
        + f"  ({printable(', '.join(d.label for d in p.targets))})"
        for p in spec.parameters
    ]
    _print(out, style, "parameters", parameters)
    objectives = [
        f"{printable(o.label)}  {o.direction}"
        + (f"  ({printable(units[o.ref])})" if o.ref in units else "")
        for o in results.scope.criteria.objectives
    ]
    _print(out, style, "objectives", objectives)
    _print(out, style, "limits", _limits(results))
    _roles(spec, out, style)
    _print(out, style, "trials", [_counts(results, style)])
    if results.unmoved:
        _print(out, style, "note", [style.yellow(UNMOVED)])
    if results.pareto:
        front = [results.trial(number) for number in results.pareto]
        numbers = style.green(", ".join(map(str, results.pareto)))
        _print(out, style, "pareto", [numbers, *(_front_line(t, results, style) for t in front)])
    else:
        _print(out, style, "pareto", ["none yet" if not results.trials else "none feasible yet"])
    if results.scope.nested and results.trials:
        _print(out, style, "inner studies", [_inner_line(t, style) for t in results.trials])
        if results.pareto:  # the best of values each fair: optimistic again, one level up
            note = "the best values are optimistic: check a trial on new events with "
            how = style.cyan("k4opt study check DIR NUMBER --output FILE")
            _print(out, style, "check", [note + how])
    _rerun(results, out, style, needs)


def _checked(requirement: Requirement, style: Style) -> str:
    """How the checks of ``requirement`` found it: ``available``, or the first that did not."""
    for check in requirement.checks:
        if check.state != "available":
            word = "not checked" if check.state == "not-checked" else check.state
            painted = style.dim(word) if check.state == "not-checked" else style.red(word)
            return f"{painted}: {check.how}"
    return style.green("available") if requirement.checks else style.dim("not checked")


def _need(requirement: Requirement, style: Style) -> list[str]:
    """A requirement for a person, with its notes on lines of their own."""
    parts = [f"{style.bold(printable(requirement.label))}: {printable(requirement.identified)}"]
    if requirement.kind == "package":
        source = requirement.source or {}
        if source.get("rebuildable"):
            parts.append("rebuildable from source")
        elif source.get("stale"):
            parts.append(style.yellow("source not known to be what was built"))
        else:
            parts.append(style.red("source unavailable"))
        parts.append("original binary: fingerprint only")
    parts.append(_checked(requirement, style))
    if requirement.used_by:
        parts.append(style.dim(printable(f"used by {', '.join(requirement.used_by)}")))
    line = f"{style.dim(requirement.kind.ljust(_KIND))}" + "; ".join(parts)
    return [line, *(f"{' ' * _KIND}{style.yellow(printable(n))}" for n in requirement.notes)]


def _summary(requirements: tuple[Requirement, ...], style: Style) -> list[str]:
    """How many requirements of each kind a rerun has, then each found gone or altered in full:
    the shared libraries a stage opened alone are hundreds."""
    kinds = Counter(requirement.kind for requirement in requirements)
    counted = ", ".join(f"{count} {kind}" for kind, count in kinds.items())
    lost = [
        line
        for requirement in requirements
        if any(check.state in ("gone", "altered") for check in requirement.checks)
        for line in _need(requirement, style)
    ]
    return [f"{len(requirements)}: {counted} (each listed with --needs)", *lost]


def _rerun(results: StudyResults, out: TextIO, style: Style, every: bool) -> None:
    """What a rerun of the study needs, and what of it was available just now: by kind, or
    ``every`` requirement; nothing for a study read from its JSON form, which has no
    directory."""
    if results.directory is None:
        return
    # every record of the study, at every level of a nested optimization, read by the software
    readiness = requirements(results.directory, results.document)
    status = readiness.status
    painted = style.green(status) if status.startswith(ALL_AVAILABLE) else style.yellow(status)
    _print(out, style, "rerun", [f"{painted} (checked {printable(readiness.at)})"])
    if every and readiness.requirements:
        needs = [line for need in readiness.requirements for line in _need(need, style)]
        _print(out, style, "needs", needs)
    elif readiness.requirements:
        _print(out, style, "needs", _summary(readiness.requirements, style))
    if readiness.altered:
        _print(out, style, "altered", [printable(name) for name in readiness.altered])
    if readiness.gaps:
        _print(out, style, "unknown", [printable(gap) for gap in readiness.gaps])
    if readiness.problems:
        _print(out, style, "not kept", [printable(problem) for problem in readiness.problems])


_NO_RECORD = {
    "running": "none yet: the trial is under way, or is evaluated again by a resume",
    "malformed": "none: the strategy's proposal is no candidate of the study",
    "unscored": "none: the study of the level below it stands for has no feasible trial",
    "error": "none: the trial stopped the study before its record was written",
}


def _used(record: Path | None) -> list[str]:
    """What the stages of the trial whose ``summary.json`` is ``record`` used, for a person: one
    line by stage, and the local builds none of them read; nothing without a record."""
    try:
        summary = json.loads(record.read_bytes()) if record is not None else None
    except (OSError, ValueError):
        return []
    if not isinstance(summary, Mapping):
        return []
    lines = []
    for label, seen in observed_stages(summary).items():
        level = seen.get("level")
        if level == "none":
            lines.append(printable(f"{label}: not observed"))
            continue
        parts = [f"{len(cast(Sized, seen.get('packages') or ()))} packages of the stack"]
        if seen.get("local"):
            parts.append(f"local builds {', '.join(cast(list[str], seen['local']))}")
        if seen.get("undeclared"):
            parts.append(f"undeclared inputs {', '.join(cast(dict[str, Any], seen['undeclared']))}")
        if seen.get("network"):
            parts.append(f"network {', '.join(cast(list[str], seen['network']))}")
        if seen.get("complete") is not True:
            parts.append(f"{level} level: what else it read is not known")
        lines.append(printable(f"{label}: {'; '.join(parts)}"))
    lines += [printable(f"not used by any stage: {path}") for path in unused_local(summary)]
    lines += [
        printable(
            f"{label}: whether it read {file}, in which parameters set values, is not known (not "
            "observed at the files level): the values may have had no effect"
        )
        for label, file in unverified_edits(summary)
    ]
    return lines


def render_trial(
    results: StudyResults, trial: TrialResult, out: TextIO, *, color: bool = False
) -> None:
    """Print one trial with every value as recorded: its candidate, objectives, limits, times,
    record and message."""
    style = Style(color)
    spec = results.problem
    _roles(spec, out, style)
    state = [_paint(style, trial.status, trial.status)]
    if trial.status == "valid":
        state.append(_paint(style, trial.outcome, trial.outcome))
    if trial.number in results.pareto:
        state.append(style.green("on the Pareto front"))
    if trial.recovered:
        state.append(style.dim("recovered by a resume"))
    _print(out, style, "trial", [f"{style.bold(str(trial.number))}: {', '.join(state)}"])
    _print(out, style, "study", [printable(f"{results.name}, {results.study_path}")])
    candidate = [
        f"{printable(p.name)} = "
        + (
            _measured(trial.candidate[p.name], p.unit, exact=True)
            if p.name in trial.candidate
            else "not proposed yet"
        )
        for p in spec.parameters
    ]
    _print(out, style, "candidate", candidate)
    assessment = trial.assessment
    if assessment is None or assessment.objectives is None:
        _print(out, style, "objectives", ["none: the trial has no result"])
    else:
        objectives = [
            f"{printable(o.label)} = "
            + style.bold(_measured(o.value, o.unit, o.uncertainty, exact=True))
            + f", {o.direction}"
            for o in assessment.objectives
        ]
        _print(out, style, "objectives", objectives)
    if assessment is not None and assessment.feasible is not None:
        limits = []
        for limit in assessment.limits:
            value = _measured(limit.value, limit.unit, limit.uncertainty, exact=True)
            bound = _measured(limit.limit, limit.unit, exact=True)
            sign = "<=" if limit.bound == "max" else ">="
            verdict = "satisfied" if limit.satisfied else "violated"
            painted = _paint(style, "feasible" if limit.satisfied else "infeasible", verdict)
            limits.append(
                f"{printable(limit.name)}  {value} {sign} {bound}: {painted}, "
                f"margin {limit.margin!r} ({limit.normalized!r} of scale {limit.scale!r})"
            )
        _print(out, style, "limits", limits)
    elif results.scope.criteria.constraints:
        _print(out, style, "limits", ["not assessed"])
    if trial.elapsed_seconds is None:
        times = "not recorded"
    else:
        stages = ", ".join(
            f"{printable(stage)} {seconds:.1f} s" for stage, seconds in trial.stage_seconds.items()
        )
        times = f"{trial.elapsed_seconds:.1f} s in all" + (f"; {stages}" if stages else "")
    _print(out, style, "time", [times])
    if trial.record is None:
        _print(out, style, "record", [_NO_RECORD.get(trial.status, "none")])
    else:
        record = [
            printable(results.record_path(trial)),
            printable(f"id {trial.record}, sha256 {trial.sha256}"),
        ]
        _print(out, style, "record", record)
    used = _used(results.record_path(trial))
    if used:
        _print(out, style, "software", used)
    if trial.message is not None:
        _print(out, style, "message", [printable(line) for line in trial.message.splitlines()])
    if trial.diagnostics:  # what the status leaves out
        diagnostics = [
            printable(f"{entry.label} {entry.status}: {entry.message}")
            for entry in trial.diagnostics
        ]
        _print(out, style, "diagnostics", diagnostics)
