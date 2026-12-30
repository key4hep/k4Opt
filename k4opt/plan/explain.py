"""What a study does, for people and for other programs, from its plan."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence

from k4opt.frozen import Json
from k4opt.measurement.declarations import Input
from k4opt.plan.cost import Cost
from k4opt.plan.inputs import Run
from k4opt.plan.parameters import Domain, Parameter
from k4opt.plan.plan import Measured, Plan
from k4opt.plan.settings import written
from k4opt.study.document import Replaced
from k4opt.study.reading import Raw
from k4opt.study.samples import DEFAULTS, Coordinate, Point, Sample
from k4opt.study.schema import shown
from k4opt.study.values import Interval


def explain(plan: Plan, cost: Cost) -> str:
    """What ``plan`` measures, on which events, and what it costs, as text."""
    document = plan.document
    title = document.data.get("title")
    scan = "scan" in document.data
    many = f"scan of {_count(cost.candidates, 'candidate')}" if scan else "one evaluation"
    parts = [f"{document.name}: {many}" + (f"\n{title}" if title else "")]
    each = "Measured for each candidate" if scan else "Measured"
    parts += [
        _part("Events", _table(_events(plan))),
        _part(each, _measured(plan)),
        _part("Varied", _table(_varied(plan))),
        _part("Fixed", _table(_fixed(plan))),
        _part("Replaced", (_replaced(replaced) for replaced in document.replaced)),
        _part("Not known here", (f"{name}: {why}" for name, why in plan.unknown.items())),
        _part("Note", plan.notes),
        _part("Cost", [_cost(plan, cost)]),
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


def _events(plan: Plan) -> Iterator[tuple[str, str, str]]:
    used = _used(plan)
    for name, points in used.items():
        sample = plan.samples[name]
        there = f"{len(points)} of {_count(len(sample.points), 'point')}"
        if axes := sample.points[0].varied:
            sizes = (f"{len({p.get(axis) for p in sample.points})} x {axis}" for axis in axes)
            there += f" ({', '.join(sizes)})"
        events = f"{_count(sample.events, 'event')} each" if sample.events else "all events"
        if sample.source != "particle":
            events = events.removesuffix(" each") + f" of {sample.source} files"
            if sample.skip:
                events += f", after the first {sample.skip:,}"
        yield name, there, events


def _used(plan: Plan) -> dict[str, list[Point]]:
    used: dict[str, list[Point]] = {}
    for point in plan.jobs:
        used.setdefault(point.sample, []).append(point)
    return used


def _measured(plan: Plan) -> Iterator[str]:
    rows: list[tuple[str, str]] = []
    for name, measured in plan.measurements.items():
        axes = _and(measured.runs[0].at.varied)
        times = "once" if len(measured.runs) == 1 else f"{len(measured.runs)}x"
        rows.append((name, times + (f", for each {axes}" if axes else "")))
        declared = measured.cls.k4opt
        for key, part in declared.inputs.items():
            rows.append((f"  {key}", _input(measured, key, part)))
    yield from _table(rows)


def _input(measured: Measured, key: str, part: Input[object]) -> str:
    names = dict.fromkeys(p.sample for run in measured.runs for p in run.inputs[key])
    text = ", ".join(names)
    if part.along is not None:
        text += " together" if part.along == "sample" else f", all values of {part.along} together"
    return text


def _and(names: Sequence[str]) -> str:
    return " and ".join(filter(None, (", ".join(names[:-1]), *names[-1:])))


def _varied(plan: Plan) -> Iterator[tuple[str, str, str]]:
    for level in plan.parameters.levels:
        for name, domain in level.items():
            values = str(domain) if isinstance(domain, Interval) else "; ".join(map(_text, domain))
            yield name, values, ", ".join(map(str, plan.parameters.reached(name)))


def _fixed(plan: Plan) -> Iterator[tuple[str, str, str]]:
    """The parameters with the same value in all candidates."""
    for name, value in plan.parameters.values({})[0].items():
        if not plan.parameters.each[name].moves:
            targets = plan.parameters.each[name].targets
            yield name, _text(value), ", ".join(map(str, targets))


def _text(value: Coordinate) -> str:
    return str(value).lower() if isinstance(value, bool) else str(value)


def _replaced(each: Replaced) -> str:
    new = "removed" if each.new is None else _short(each.new)
    return f"{each.path}: {_short(each.old)} ({each.old_place}), now {new} ({each.new_place})"


def _short(raw: Raw) -> str:
    if isinstance(raw, bool):
        return str(raw).lower()
    return shown(raw).strip("'") if isinstance(raw, str) else str(raw)


def _cost(plan: Plan, cost: Cost) -> str:
    parts = []
    if cost.simulations:
        events = f"{cost.events:,} events"
        if cost.uncounted:
            events = f"{events} and " * bool(cost.events) + f"all events of {_and(cost.uncounted)}"
        parts.append(f"{_count(cost.simulations, 'simulation')} ({events})")
    if cost.reconstructions:
        parts.append(_count(cost.reconstructions, "reconstruction"))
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
        "kind": "scan" if "scan" in document.data else "evaluation",
        "samples": {
            name: _sample(plan.samples[name], points) for name, points in _used(plan).items()
        },
        "measurements": {
            name: {
                "class": measured.cls.__name__,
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
        "notes": plan.notes,
        "cost": {
            "candidates": cost.candidates,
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


def _sample(sample: Sample, points: list[Point]) -> Json:
    return {
        "source": sample.source,
        "files": sample.files,
        "events_per_point": sample.events,
        "skip": sample.skip,
        "points": tuple(map(_at, points)),
        "of_points": len(sample.points),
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


def _domain(domain: Domain) -> Json:
    return _coordinate(domain) if isinstance(domain, Interval) else tuple(map(_coordinate, domain))
