"""What decides in a search: which values it makes small or large, which limits they have to meet,
and what must be measured for that."""

from __future__ import annotations

import math
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from k4opt.plan.classes import strategy_class
from k4opt.plan.inputs import Output, Run, select, some
from k4opt.plan.parameters import Parameter, Parameters
from k4opt.plan.settings import settings_of
from k4opt.strategy import Strategy
from k4opt.study.errors import Code, Place, StudyError
from k4opt.study.reading import List, Map, Raw
from k4opt.study.samples import DEFAULTS, Point
from k4opt.study.schema import near, shown
from k4opt.study.values import NUMBER, Interval, Quantity, Value, limit

STRATEGIES = ("optuna", "grid")
"""The strategies that k4Opt brings."""


@dataclass(frozen=True, slots=True)
class Objective:
    """A value that is made small, or large: ``metric`` at ``point``."""

    metric: str
    point: Point
    unit: str
    minimize: bool

    @property
    def goal(self) -> str:
        return "minimize" if self.minimize else "maximize"


@dataclass(frozen=True, slots=True)
class Limit:
    """What a value may be: ``metric`` at ``point`` from ``min`` to ``max``, in ``unit``, of which
    one may be missing."""

    metric: str
    point: Point
    unit: str
    min: Decimal | None
    max: Decimal | None

    @property
    def goal(self) -> str:
        """``max 5 mrad``."""
        return _ends(self.min, self.max, self.unit)

    def distance(self, value: float) -> float:
        """How far ``value`` is beyond the limit; 0 or less if it meets it."""
        return _distance(value, self.min, self.max)

    @property
    def size(self) -> float:
        """How large the limit is, whatever its sign."""
        return _size(self.min, self.max)


@dataclass(frozen=True, slots=True)
class Own:
    """A strategy of one's own: its class, the ``settings`` that the study gives it, and those of
    them that are ``files``."""

    cls: type[Strategy]
    settings: Mapping[str, Raw]
    files: Mapping[str, str]
    place: Place = field(compare=False)


@dataclass(frozen=True, slots=True)
class Search:
    """A search, written at ``place``: its ``objectives``, its ``limits`` in the order of the study
    (one for each point with ``at: every``), and its ``strategy``, which proposes at most
    ``trials`` candidates (``None``: as many as it has). ``own`` is that strategy if it is none of
    k4Opt's.

    ``deciding`` are the runs of measurements that must succeed, each by its measurement and its
    number: what objectives and limits read, all that this depends on, and what reads no events at
    all, which judges the detector. ``judging`` names these last."""

    place: Place = field(compare=False)
    objectives: tuple[Objective, ...]
    limits: tuple[Limit, ...]
    strategy: str
    own: Own | None
    trials: int | None
    deciding: frozenset[tuple[str, int]]
    judging: frozenset[str]


def search_of(
    data: Map,
    outputs: Mapping[str, Output],
    runs: Mapping[str, tuple[Run, ...]],
    makes: Mapping[Point, tuple[str, int]],
    without_events: frozenset[str],
    unknown: Mapping[str, str],
    parameters: Parameters,
    root: Path,
) -> Search | None:
    """The search of the study ``data``, ``None`` if it is none. ``makes`` says which run of which
    measurement has a value, ``without_events`` names the measurements that read none, and
    ``unknown`` those that cannot be planned here, of which nothing is said."""
    block = data.get("optimize")
    if not isinstance(block, Map):
        return None
    place = data.places["optimize"]
    objectives: dict[Objective, None] = {}
    for raw, at in _entries(block, "objectives"):
        goal = "minimize" if "minimize" in raw else "maximize"
        for metric, point in _points(raw, goal, at, outputs, unknown):
            found = Objective(metric, point, outputs[metric].unit, goal == "minimize")
            if any(each.point == point for each in objectives):
                raise _error("points-mixed", f"{named(point)} is given twice as an objective", at)
            objectives[found] = None
    limits: list[Limit] = []
    for raw, at in _entries(block, "constraints"):
        if not {"min", "max"} & raw.keys():
            raise _error("key-missing", "a constraint needs a limit", at, "min: or max:")
        for metric, point in _points(raw, "metric", at, outputs, unknown):
            unit = outputs[metric].unit
            low, high = (
                limit(raw[key], unit, metric, raw.places[key]) if key in raw else None
                for key in ("min", "max")
            )
            if low is not None and high is not None and low > high:
                message = f"max of {metric}, {shown(raw['max'])}, is below its min"
                raise _error("value-outside", message, raw.places["max"])
            limits.append(Limit(metric, point, unit, low, high))
    strategy, own = _strategy(block, root, parameters, len(objectives), len(limits))
    trials = block.get("trials")
    assert trials is None or isinstance(trials, int)
    if trials is None and strategy != "grid":
        message = "how many candidates may the search measure?"
        raise _error("key-missing", message, place, "trials: in optimize")
    needed = {makes[each.point] for each in objectives} | {makes[each.point] for each in limits}
    needed |= {(name, i) for name in without_events for i in range(len(runs[name]))}
    return Search(
        place,
        tuple(objectives),
        tuple(limits),
        strategy,
        own,
        trials,
        _with_sources(needed, runs, makes),
        without_events,
    )


def named(point: Point) -> str:
    """The value at ``point``, as a person is told of it: ``calo.residual at energy: 5 GeV``,
    without what all values of the metric share."""
    there = [(axis, point.get(axis)) for axis in point.varied]
    at = ", ".join(f"{axis}: {value}" for axis, value in there if value is not None)
    return f"{point.sample} at {at}" if at else point.sample


def _error(code: Code, message: str, place: Place, hint: str | None = None) -> StudyError:
    return StudyError(code, message, place, hint)


def _entries(block: Map, key: str) -> Iterator[tuple[Map, Place]]:
    given = block.get(key)
    if isinstance(given, List):
        for raw, place in zip(given, given.places, strict=True):
            assert isinstance(raw, Map)  # by the shape of the file
            yield raw, place


def _points(
    raw: Map, key: str, place: Place, outputs: Mapping[str, Output], unknown: Mapping[str, str]
) -> Iterator[tuple[str, Point]]:
    """The points that ``raw`` names of the metric at its ``key``: one, or with ``at: every`` all
    there are."""
    metric, where = str(raw[key]), raw.places[key]
    if metric.partition(".")[0] in unknown:
        return
    if metric not in outputs:
        hint = near(metric, outputs)
        raise _error("reference-unknown", f"there is no metric {metric}", where, hint)
    at = raw.get("at")
    points = select(metric, outputs[metric].points, at if isinstance(at, Map) else Map())
    if len(points) > 1 and at != "every":
        axes = {
            axis: dict.fromkeys(point.get(axis) or DEFAULTS.get(axis) for point in points)
            for axis in dict.fromkeys(axis for p in points for axis, _ in p.coordinates)
        }
        several = {axis: values for axis, values in axes.items() if len(values) > 1}
        which = ", ".join(f"{axis}: ..." for axis in several)
        lines = [f"say which with at: {{{which}}}" + ", or at: every" * (key == "metric")]
        lines += [f"{axis}: {some(values)}" for axis, values in several.items()]
        message = f"{metric} has {len(points)} values" + " there" * isinstance(at, Map)
        raise _error("points-ambiguous", message, where, "\n    ".join(lines))
    for point in points:
        yield metric, point


def _strategy(
    block: Map, root: Path, parameters: Parameters, objectives: int, constraints: int
) -> tuple[str, Own | None]:
    """The strategy as the study names it, and what it is if it is one of its own."""
    given = block["strategy"]
    assert isinstance(given, Map)
    use, place, settings = str(given["use"]), given.places["use"], given.get("with")
    settings = settings if isinstance(settings, Map) else Map()
    if ":" not in use:
        if use not in STRATEGIES:
            message = f"there is no strategy {use}"
            hint = f"one of {', '.join(STRATEGIES)}, or a class: strategies/FILE.py:CLASS"
            raise _error("reference-unknown", message, place, hint)
        for name in settings:
            raise _error("key-unknown", f"{use} has no setting {name}", settings.places[name])
        return use, None
    cls = strategy_class(use, root, place)
    known = settings_of(cls.__name__, cls.k4opt, settings, place, None, root)
    if known.open:
        name = next(iter(known.open))
        message = f"{name} is a setting of a strategy, which knows no detector"
        raise _error("input-invalid", message, settings.places[name])
    level = parameters.levels[0]
    listed = [n for n, d in level.items() if not isinstance(d, Interval) or d.step is not None]
    for flag, needed, what in (
        ("several_objectives", objectives > 1, f"{objectives} objectives"),
        ("constraints", constraints > 0, "constraints"),
        ("discrete", bool(listed), f"a list or steps for {', '.join(listed)}"),
    ):
        if needed and not getattr(cls, flag):
            message = f"{cls.__name__} does not say that it can handle {what}"
            raise _error("class-invalid", message, place, f"if it can: {flag} = True in the class")
    files = {
        name: str(known.known[name])
        for name, each in settings.items()
        if isinstance(each, Map) and "file" in each
    }
    return use, Own(cls, known.known, files, place)


def _with_sources(
    needed: set[tuple[str, int]],
    runs: Mapping[str, tuple[Run, ...]],
    makes: Mapping[Point, tuple[str, int]],
) -> frozenset[tuple[str, int]]:
    """``needed`` and all runs whose values these read."""
    found, ahead = set(needed), list(needed)
    while ahead:
        name, i = ahead.pop()
        for points in runs[name][i].inputs.values():
            new = {makes[point] for point in points if point in makes} - found
            found |= new
            ahead += new
    return frozenset(found)


def _ends(low: Decimal | None, high: Decimal | None, unit: str) -> str:
    of = "" if unit == NUMBER else f" {unit}"
    ends = [
        f"{key} {end:f}{of}" if len(end.as_tuple().digits) <= 6 else f"{key} {float(end):.6g}{of}"
        for key, end in (("min", low), ("max", high))
        if end is not None  # one that was converted may have any number of digits
    ]
    return ", ".join(ends)


def _distance(value: float, low: Decimal | None, high: Decimal | None) -> float:
    beyond = [] if low is None else [float(low) - value]
    return max(beyond if high is None else [*beyond, value - float(high)])


def _size(low: Decimal | None, high: Decimal | None) -> float:
    return max(abs(float(end)) for end in (low, high) if end is not None)


# --- the limits of formulas -----------------------------------------------------------------------


class Formulas:
    """The limits of the formulas that change in a search."""

    def __init__(self, parameters: Parameters) -> None:
        self._all = parameters
        self._each = [
            each
            for each in parameters.each.values()
            if each.formula is not None and each.moves and (each.min or each.max)
        ]

    @property
    def sizes(self) -> list[float]:
        return [_size(*_limits(each)) for each in self._each]

    def distances(self, chosen: Mapping[str, Value]) -> list[float]:
        """How far the candidate ``chosen`` is beyond each limit, infinitely far where a formula
        has no value."""
        values = self._all.values(chosen)[0]
        found = []
        for each in self._each:
            value = values.get(each.name)
            if isinstance(value, Quantity):
                found.append(_distance(value.to(_unit(each)), *_limits(each)))
            else:
                found.append(math.inf)
        return found


def _unit(parameter: Parameter) -> str:
    """The unit in which the limits of ``parameter`` are written."""
    end = parameter.min or parameter.max
    assert end is not None
    return end.written


def _limits(parameter: Parameter) -> tuple[Decimal | None, Decimal | None]:
    unit = _unit(parameter)
    ends = (parameter.min, parameter.max)
    low, high = (None if end is None else Decimal(repr(end.to(unit))) for end in ends)
    return low, high
