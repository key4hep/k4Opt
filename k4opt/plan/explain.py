"""What a study does, for people and for other programs, from its plan."""

from __future__ import annotations

import itertools
from collections.abc import Iterable, Iterator, Mapping, Sequence
from typing import cast

from k4opt.frozen import Json, freeze, thaw
from k4opt.measurement.declarations import Input
from k4opt.plan.cost import Cost, changed_by
from k4opt.plan.inputs import Run
from k4opt.plan.parameters import Domain, Parameter
from k4opt.plan.plan import Plan
from k4opt.plan.search import Limit, Objective, Search, named
from k4opt.plan.settings import written
from k4opt.study.document import Replaced
from k4opt.study.reading import List, Map, Raw
from k4opt.study.samples import DEFAULTS, Coordinate, Point, Sample
from k4opt.study.schema import seconds, shown
from k4opt.study.values import Interval
from k4opt.terminal import duration


def explain(plan: Plan, cost: Cost) -> str:
    """What ``plan`` measures, on which events, and what it costs, as text."""
    document = plan.document
    title = document.data.get("title")
    several = _several(plan)
    many = "one evaluation"
    if several:
        many = f"scan of {_count(cost.candidates, 'candidate')}"
    if plan.search is not None:
        many = f"search, at most {_count(cost.candidates, 'candidate')}"
        if cost.inner:
            many += f", each the best of at most {cost.inner:,}"
    parts = [f"{document.name}: {many}" + (f"\n{title}" if title else "")]
    each = "Measured for each candidate" if several else "Measured"
    parts += [
        _part("Detector", _detector(plan)),
        _part("Events", _table(_events(plan))),
        _part(each, _measured(plan)),
        *(
            _part(title, _table(rows))
            for search, level in itertools.zip_longest(plan.searches, plan.parameters.levels)
            for title, rows in _searched(plan, search, level, inside=search is not plan.search)
        ),
        _part("Fixed", _table(_fixed(plan))),
        _part("Replaced", (_replaced(replaced) for replaced in document.replaced)),
        _part("Not known here", (f"{name}: {why}" for name, why in plan.unknown.items())),
        _part("Note", [*plan.notes, *cost.notes]),
        _part("Cost" + ", at most" * (plan.search is not None), [_cost(plan, cost)]),
    ]
    return "\n\n".join(filter(None, parts)) + "\n"


def _part(title: str, lines: Iterable[str]) -> str:
    text = "\n".join(f"  {line}" for line in lines)
    return f"{title}\n{text}" if text else ""


def _table(rows: Iterable[Sequence[str]]) -> list[str]:
    rows = list(rows)
    widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
    return [
        "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip()
        for row in rows
    ]


def _count(number: int, what: str) -> str:
    return f"{number:,} {what}{'' if number == 1 else 's'}"


def _detector(plan: Plan) -> Iterator[str]:
    given = plan.document.data.get("geometry")
    if isinstance(given, Mapping):
        yield str(given["use"])
        options = given.get("with")
        for key, value in options.items() if isinstance(options, Mapping) else ():
            yield f"  {key}: {_set_by(plan, f'geometry.{key}') or shown(value)}"


def _set_by(plan: Plan, place: str) -> str | None:
    """Which parameter gives ``place`` its value, instead of what is written there."""
    for name, parameter in plan.parameters.each.items():
        if parameter.known and place in map(str, parameter.targets):
            return f"from {name}"
    return None


def _several(plan: Plan) -> bool:
    """Whether ``plan`` evaluates several candidates: a scan or a search."""
    return plan.search is not None or "scan" in plan.document.data


def _events(plan: Plan) -> Iterator[tuple[str, str]]:
    several = _several(plan)
    for name, points in _used(plan).items():
        sample = plan.samples[name]
        events = f"{_count(sample.events, 'event')} each" if sample.events else "all events"
        if sample.source != "particle":
            events = events.removesuffix(" each") + f" of {_some(sample.files)}"
            if sample.skip:
                events += f", after the first {sample.skip:,}"
            yield name, events
        else:
            there = f"{len(points)} of " * (len(points) < len(sample.points))
            yield name, f"{there}{_count(len(sample.points), 'point')}, {events}"
        axes = dict.fromkeys(axis for point in points for axis, _ in point.coordinates)
        for axis in axes:
            values = dict.fromkeys(point.get(axis) for point in points)
            if list(values) != [DEFAULTS.get(axis)]:
                yield f"  {axis}", _some([_text(value) for value in values if value is not None])
        stages = {stage for point in points for stage in plan.jobs[point]}
        for stage in ("simulation", "reconstruction"):
            said = []
            if several and stage in stages:
                names = changed_by(plan, name, stage)
                said.append(f"changes with {', '.join(names)}" if names else "the same in all")
            if stage in stages and stage in sample.timeouts:
                said.append(f"at most {duration(sample.timeouts[stage])} each")
            if said:
                yield f"  {stage}", ", ".join(said)


def _some(texts: Sequence[str]) -> str:
    """``texts`` as far as a person reads them."""
    more = f"; and {len(texts) - 8} more" if len(texts) > 9 else ""
    return "; ".join(texts[:8] if more else texts) + more


def _used(plan: Plan) -> dict[str, list[Point]]:
    used: dict[str, list[Point]] = {}
    for point in plan.jobs:
        used.setdefault(point.sample, []).append(point)
    return used


def _measured(plan: Plan) -> Iterator[str]:
    rows: list[tuple[str, str]] = []
    for name, measured in plan.measurements.items():
        entry = _map(_map(plan.document.data, "measurements"), name)
        axes = _and(measured.runs[0].at.varied)
        times = "once" if len(measured.runs) == 1 else f"{len(measured.runs)}x"
        text = f"{entry['use']}, {times}" + (f", for each {axes}" if axes else "")
        if (limit := seconds(entry.get("timeout"))) is not None:
            text += f", at most {duration(limit)} each"
        rows.append((name, text))
        for key, raw in _map(entry, "with").items():
            part = measured.cls.k4opt.inputs.get(key)
            text = shown(raw) if part is None else _input(raw, part)
            rows.append((f"  {key}", _set_by(plan, f"measurements.{name}.{key}") or text))
        for key in measured.cls.k4opt.metrics:
            metric = f"{name}.{key}"
            marks = "; ".join(_goals(plan, metric))
            rows.append(
                (f"  → {key}", f"[{plan.outputs[metric].unit}]" + f"  {marks}" * bool(marks))
            )
    yield from _table(rows)


def _goals(plan: Plan, metric: str) -> Iterator[str]:
    """What the searches of ``plan`` do with ``metric``: ``▼ minimize``, ``max 5 mrad``."""
    for search in plan.searches:
        inside = " inside each candidate" * (search is not plan.search)
        for objective in search.objectives:
            if objective.metric == metric:
                arrow = "▼" if objective.minimize else "▲"
                yield f"{arrow} {objective.goal}{_where(objective.point, metric)}{inside}"
    limits = dict.fromkeys(each for search in plan.searches[:1] for each in search.limits)
    for limit in limits:
        if limit.metric == metric:
            yield f"{limit.goal}{_where(limit.point, metric)}"


def _where(point: Point, metric: str) -> str:
    """`` at energy: 5 GeV``, where a goal is of one value of a curve or of several runs."""
    return named(point).removeprefix(metric)


def _map(data: Map, key: str) -> Map:
    value = data.get(key)
    return value if isinstance(value, Map) else Map()


def _input(raw: Raw, part: Input[object]) -> str:
    """What an input is given: ``muons at theta: 90 deg, all values of momentum together``."""
    texts = []
    for item in raw if isinstance(raw, List) else [raw]:
        if isinstance(item, Map):
            at = ", ".join(f"{axis}: {shown(value)}" for axis, value in _map(item, "at").items())
            texts.append(
                str(item.get("sample") or item.get("metric")) + (f" at {at}" if at else "")
            )
        else:
            texts.append(str(item))
    text = "; ".join(texts)
    if part.along is not None:
        text += " together" if part.along == "sample" else f", all values of {part.along} together"
    return text


def _and(names: Sequence[str]) -> str:
    return " and ".join(filter(None, (", ".join(names[:-1]), *names[-1:])))


def _searched(
    plan: Plan, search: Search | None, level: Mapping[str, Domain], *, inside: bool
) -> Iterator[tuple[str, Iterable[Sequence[str]]]]:
    of = " inside each candidate" * inside
    yield f"Varied{of}", _varied(plan, level)
    yield f"Decides{of}", _decides(search, inside)


def _varied(plan: Plan, level: Mapping[str, Domain]) -> Iterator[tuple[str, str, str]]:
    for name, domain in level.items():
        values = str(domain) if isinstance(domain, Interval) else "; ".join(map(_text, domain))
        yield name, values, ", ".join(map(str, plan.parameters.reached(name)))


def _decides(search: Search | None, inside: bool) -> Iterator[tuple[str, str]]:
    if search is not None:
        settings = search.own.settings if search.own is not None else {}
        given = ", ".join(f"{name}: {shown(value)}" for name, value in settings.items())
        seed = f", seed {search.seed}" if search.seed is not None else ""
        yield "strategy", f"{search.strategy} ({given}){seed}" if given else search.strategy + seed
        yield from ((each.goal, _titled(each)) for each in search.objectives)
        yield from ((each.goal, named(each.point)) for each in search.limits)
        yield "confirm", _confirmed(search) if not inside else _BEST_INSIDE


def _titled(objective: Objective) -> str:
    name = named(objective.point)
    return f"{name}: {objective.title}" if objective.title else name


_BEST_INSIDE = "the best again, on new events, with every measurement"


def _confirmed(search: Search) -> str:
    if (confirm := search.confirm) is None:
        return "none: the best are known on the events that selected them only"
    best = "the best" if confirm.candidates == 1 else f"the best {confirm.candidates}"
    events = "" if confirm.factor == 1 else f", {confirm.factor} times as many"
    return f"{best} again, on new events{events}"


def _fixed(plan: Plan) -> Iterator[tuple[str, str, str]]:
    """The parameters with the same value in all candidates."""
    for name, value in plan.parameters.values({})[0].items():
        if not plan.parameters.each[name].moves:
            targets = plan.parameters.each[name].targets
            yield name, _text(value), ", ".join(map(str, targets))


def _text(value: Coordinate) -> str:
    if isinstance(value, tuple):
        return f"[{', '.join(map(str, value))}]"
    return str(value).lower() if isinstance(value, bool) else str(value)


def _replaced(each: Replaced) -> str:
    new = "removed" if each.new is None else shown(each.new)
    return f"{each.path}: {shown(each.old)} ({each.old_place}), now {new} ({each.new_place})"


def _cost(plan: Plan, cost: Cost) -> str:
    parts = []
    if cost.simulations:
        events = f"{cost.events:,} events"
        if cost.uncounted:
            events = f"{events} and " * bool(cost.events) + f"all events of {_and(cost.uncounted)}"
        parts.append(f"{_count(cost.simulations, 'simulation')} ({events})")
    if cost.reconstructions:
        parts.append(_count(cost.reconstructions, "reconstruction"))
    for name in dict.fromkeys(point.sample for point in plan.jobs):
        sample = plan.samples[name]
        if sample.source in ("simulated", "reconstructed"):
            many = "all" if sample.events is None else f"{sample.events:,}"
            parts.append(f"a copy of {many} events of {name}")
    text = ", ".join(parts) or "no simulation, no reconstruction"
    if cost.impossible:
        text += f"; {cost.impossible:,} of {_count(cost.candidates, 'candidate')} cannot be built"
    return text + ("; more for what is not known here" if plan.unknown else "")


# --- for other programs ---------------------------------------------------------------------------


def explained(plan: Plan, cost: Cost) -> dict[str, Json]:
    """The same as plain data. Points are given by their coordinates, without the defaults of a
    gun."""
    document = plan.document
    return {
        "study": document.name,
        "kind": "search" if plan.search else "scan" if "scan" in document.data else "evaluation",
        "samples": {
            name: _sample(plan, plan.samples[name], points) for name, points in _used(plan).items()
        },
        "measurements": {
            name: {
                "class": measured.cls.__name__,
                "timeout": seconds(_map(_map(document.data, "measurements"), name).get("timeout")),
                "runs": tuple(_run(run) for run in measured.runs),
                "metrics": {
                    key: {
                        "unit": plan.outputs[f"{name}.{key}"].unit,
                        "points": tuple(map(_at, plan.outputs[f"{name}.{key}"].points)),
                    }
                    for key in measured.cls.k4opt.metrics
                },
            }
            for name, measured in plan.measurements.items()
        },
        "parameters": {
            name: _parameter(parameter, plan)
            for name, parameter in plan.parameters.each.items()
            if parameter.known
        },
        "search": explained_search(plan.search),
        "replaced": tuple(
            {
                "path": each.path,
                "old": _plain(each.old),
                "old_place": str(each.old_place),
                "new": _plain(each.new),
                "new_place": str(each.new_place),
            }
            for each in document.replaced
        ),
        "unknown": dict(plan.unknown),
        "notes": (*plan.notes, *cost.notes),
        "cost": {
            "candidates": cost.candidates,
            "inner": cost.inner,
            "impossible": cost.impossible,
            "points": cost.points,
            "simulations": cost.simulations,
            "events": cost.events,
            "reconstructions": cost.reconstructions,
            "uncounted": cost.uncounted,
        },
    }


def _plain(raw: Raw) -> Json:
    if isinstance(raw, Mapping):
        return {key: _plain(value) for key, value in raw.items()}
    return tuple(map(_plain, raw)) if isinstance(raw, list) else raw


def _at(point: Point) -> Json:
    return {
        axis: _coordinate(value) for axis, value in point.coordinates if value != DEFAULTS.get(axis)
    }


def _coordinate(value: Coordinate) -> Json:
    if isinstance(value, tuple):
        return tuple(map(str, value))
    return _plain(written(value))


def _sample(plan: Plan, sample: Sample, points: list[Point]) -> Json:
    stages = {stage for point in points for stage in plan.jobs[point]}
    return {
        "source": sample.source,
        "files": sample.files,
        "events_per_point": sample.events,
        "skip": sample.skip,
        "points": tuple(map(_at, points)),
        "of_points": len(sample.points),
        "timeouts": {stage: sample.timeouts[stage] for stage in sample.timeouts if stage in stages},
        "changes_with": {
            stage: changed_by(plan, sample.name, stage)
            for stage in ("simulation", "reconstruction")
            if _several(plan) and stage in stages
        },
    }


def _run(run: Run) -> Json:
    return {
        "at": _at(run.at),
        "inputs": {
            key: tuple({"of": point.sample, "at": _at(point)} for point in points)
            for key, points in run.inputs.items()
        },
    }


def _parameter(parameter: Parameter, plan: Plan) -> Json:
    levels = plan.parameters.levels
    varied = next((level[parameter.name] for level in levels if parameter.name in level), None)
    return {
        "title": parameter.title,
        "unit": parameter.unit,
        "sets": tuple(map(str, parameter.targets)),
        "varied": None if varied is None else _domain(varied),
        "value": None if parameter.value is None else _coordinate(parameter.value),
        "formula": parameter.formula.text if parameter.formula else None,
    }


def explained_search(search: Search | None) -> Json:
    """What decides in ``search``, as data."""
    if search is None:
        return None

    def of(each: Objective | Limit) -> dict[str, Json]:
        return {
            "name": named(each.point),
            "metric": each.metric,
            "at": _at(each.point),
            "unit": each.unit,
        }

    return {
        "strategy": search.strategy,
        "settings": {}
        if search.own is None
        else cast(Json, thaw(freeze(dict(search.own.settings), "settings", ValueError))),
        "trials": search.trials,
        "seed": search.seed,
        "objectives": tuple(
            {**of(each), "title": each.title, "goal": each.goal} for each in search.objectives
        ),
        "constraints": tuple(
            {
                **of(each),
                "min": None if each.min is None else float(each.min),
                "max": None if each.max is None else float(each.max),
            }
            for each in search.limits
        ),
        "inner": explained_search(search.inner),
        "confirm": None
        if search.confirm is None
        else {"candidates": search.confirm.candidates, "events_factor": search.confirm.factor},
    }


def _domain(domain: Domain) -> Json:
    return _coordinate(domain) if isinstance(domain, Interval) else tuple(map(_coordinate, domain))
