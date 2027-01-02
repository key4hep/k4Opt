"""How often a class is measured, and on which points: what a study gives its inputs.

A class is measured once for each point of its leading input, or for each group of points if it
combines them along an axis. Every other input supplies what has the same coordinates; what may
differ is named with ``every:``. Nothing is matched by position or by name.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal

from k4opt.fields import near
from k4opt.measurement.base import Declared
from k4opt.measurement.declarations import Events, Input, Metric, Results
from k4opt.measurement.values import NOWHERE
from k4opt.plan.parameters import Parameters, Target
from k4opt.study.errors import Code, Place, StudyError
from k4opt.study.reading import List, Map, Raw
from k4opt.study.samples import DEFAULTS, Coordinate, Point, Sample, identity
from k4opt.study.schema import shown
from k4opt.study.values import NUMBER, UNITS, Interval, Quantity, Value, value_of

SAMPLE = "sample"
"""The axis of an input that combines everything at the same conditions, such as backgrounds."""
METRIC = "metric"
NAMES = (SAMPLE, METRIC)
"""The axes that tell points apart by the name of their sample or metric."""


@dataclass(frozen=True, slots=True)
class Output:
    """The values of one metric: the points it is measured at, and its unit."""

    unit: str
    points: tuple[Point, ...]


@dataclass(frozen=True, slots=True)
class Run:
    """One time that a class is measured: at which point, and what each input receives."""

    at: Point
    inputs: Mapping[str, tuple[Point, ...]]


type Key = dict[str, Coordinate]
"""Coordinates by axis."""


@dataclass(frozen=True, slots=True)
class _Item:
    """One sample or metric that a study gives an input: the points of it that ``at`` leaves, and
    the axes for all of whose values it is used."""

    name: str
    at: Map
    every: frozenset[str]
    points: tuple[Point, ...]


@dataclass(frozen=True, slots=True)
class _Given:
    """All that a study gives one input."""

    name: str
    part: Input[object]
    place: Place
    items: tuple[_Item, ...]

    @property
    def points(self) -> list[Point]:
        return [point for item in self.items for point in item.points]

    @property
    def kind(self) -> str:
        return SAMPLE if isinstance(self.part, Events) else METRIC

    def error(self, code: Code, message: str, hint: str | None = None) -> StudyError:
        return StudyError(code, message, self.place, hint)


def runs_of(
    name: str,
    declared: Declared,
    given: Map,
    place: Place,
    samples: Mapping[str, Sample],
    outputs: Mapping[str, Output],
    parameters: Parameters,
) -> tuple[tuple[Run, ...], tuple[str, ...]]:
    """How often the measurement ``name``, written at ``place``, is made of its inputs ``given``
    (its ``with:``), and notes on what a reader may not expect. ``outputs`` holds the metrics of
    the measurements before it, and ``parameters`` what they change in the samples."""
    if not declared.inputs:
        return (Run(Point(name, ()), {}),), ()
    inputs = {}
    for key, part in declared.inputs.items():
        if key not in given:
            there = samples if isinstance(part, Events) else outputs
            what = "a sample" if isinstance(part, Events) else "a metric, measurement.metric"
            hint = f"{what}: {some(there)}" if there else None
            raise StudyError("key-missing", f"{name} needs {key}", place, hint)
        inputs[key] = _given(key, part, given[key], given.places[key], samples, outputs)
    lead = inputs.pop(declared.lead or "")
    if any(item.every for item in lead.items):
        raise lead.error("input-invalid", f"{lead.name} leads, so every: has no meaning for it")
    groups = _groups(lead)
    matches = {key: _Match(lead, groups, follower) for key, follower in inputs.items()}
    varied = _varied([key for key, _ in groups])
    made = _made(samples, parameters)
    runs = []
    for shared, points in groups:
        got = {
            lead.name: points,
            **{key: match.of(shared, points) for key, match in matches.items()},
        }
        for key, combined in got.items():
            follower = lead if key == lead.name else inputs[key]
            _check_combined(follower, combined, made, shared if len(groups) > 1 else {})
        at = _place_of(name, lead, shared, points, varied)
        runs.append(Run(at, {key: tuple(got[key]) for key in declared.inputs}))
    for match in matches.values():
        match.check_all_used()
    notes = [*_notes(lead, list(inputs.values()), samples, made), *_sizes(declared, runs)]
    return tuple(runs), tuple(f"{name}: {note}" for note in notes)


def outputs_of(
    name: str,
    declared: Declared,
    runs: Iterable[Run],
    given: Map,
    outputs: Mapping[str, Output],
    entries: Mapping[str, tuple[Coordinate, ...]],
) -> dict[str, Output]:
    """The metrics of the measurement ``name``, as others refer to them. ``entries`` holds the
    values of its settings that are lists, for the curves along them."""
    runs = tuple(runs)
    result = {}
    for key, metric in declared.metrics.items():
        metric_name = f"{name}.{key}"
        source = _source(declared, metric.along)
        points = []
        for run in runs:
            at = Point(metric_name, run.at.coordinates, run.at.properties, run.at.varied)
            if metric.along is None:
                points.append(at)
                continue
            if metric.along in dict(at.coordinates):
                message = (
                    f"{metric_name} is a curve along {metric.along}, in which {declared.lead} "
                    "has a value too"
                )
                hint = f"give the setting {metric.along} of the class another name"
                if metric.along == SAMPLE:
                    hint = f"write one measurement for each {declared.lead}"
                elif source:
                    hint = f"measure the curve of {source} with a class of its own"
                place = given.places.get(metric.along) or next(iter(given.places.values()))
                raise StudyError("input-invalid", message, place, hint)
            found: list[tuple[Coordinate, Key]] = (
                [
                    (_place(point, metric.along), _filling(point, metric.along))
                    for point in run.inputs[source]
                ]
                if source
                else [(value, {}) for value in entries[metric.along]]
            )
            times = Counter(value for value, _ in found)
            twice = next((value for value, count in times.items() if count > 1), None)
            if source and twice is not None:
                message = (
                    f"{metric_name} is a curve along {metric.along}, and {source} has several "
                    f"points of {_text(twice)}"
                )
                hint = "select one with at:, or give each a sample of its own"
                raise StudyError("points-mixed", message, given.places[source], hint)
            points += [
                Point(
                    metric_name,
                    (*at.coordinates, (metric.along, value), *more.items()),
                    tuple(each for each in at.properties if each[0] != metric.along),
                    (*at.varied, metric.along),
                )
                for value, more in found
            ]
        result[metric_name] = Output(_unit(declared, metric, given, outputs), tuple(points))
    return result


def _source(declared: Declared, along: str | None) -> str | None:
    """The input whose points a curve ``along`` an axis has: the leading one, or the first."""
    combined = [name for name, each in declared.inputs.items() if each.along == along]
    return declared.lead if declared.lead in combined else next(iter(combined), None)


def places_of(declared: Declared, run: Run, name: str) -> list[int | None]:
    """The place that each point of the input ``name`` has in a curve along its axis. Samples that
    go with those of another input, and are none of them, have none."""
    along = declared.inputs[name].along
    if along is None:
        return [None] * len(run.inputs[name])
    source = run.inputs[_source(declared, along) or name]
    there = {_place(point, along): i for i, point in enumerate(source)}
    return [there.get(_place(point, along)) for point in run.inputs[name]]


def _unit(declared: Declared, metric: Metric, given: Map, outputs: Mapping[str, Output]) -> str:
    if metric.unit_of is None:
        return metric.unit
    part = declared.inputs[metric.unit_of]
    if isinstance(part, Results) and part.unit:
        return part.unit
    reference, _ = _items(given[metric.unit_of], given.places[metric.unit_of])[0]
    return outputs[str(reference[METRIC] if isinstance(reference, Map) else reference)].unit


# --- what is given to one input -----------------------------------------------------------------


def _items(raw: Raw, place: Place) -> list[tuple[Raw, Place]]:
    return list(zip(raw, raw.places, strict=True)) if isinstance(raw, List) else [(raw, place)]


def _given(
    name: str,
    part: Input[object],
    raw: Raw,
    place: Place,
    samples: Mapping[str, Sample],
    outputs: Mapping[str, Output],
) -> _Given:
    """The points that ``raw`` names: a sample or a metric, or several, each with ``at:``."""
    given = _Given(name, part, place, ())
    known: Mapping[str, tuple[Point, ...]] = (
        {key: each.points for key, each in samples.items()}
        if isinstance(part, Events)
        else {key: each.points for key, each in outputs.items()}
    )
    items = []
    for item, at in _items(raw, place):
        reference = item[given.kind] if isinstance(item, Map) and given.kind in item else item
        if not isinstance(reference, str):
            message = f"{name} takes a {given.kind}, got {shown(item)}"
            raise StudyError("input-invalid", message, at)
        if reference not in known:
            hint = near(reference, known)
            raise StudyError("reference-unknown", f"there is no {given.kind} {reference}", at, hint)
        where = item.get("at") if isinstance(item, Map) else None
        where = where if isinstance(where, Map) else Map()
        axes = item.get("every") if isinstance(item, Map) else None
        every = frozenset(
            str(each) for each in (axes if isinstance(axes, List) else [axes]) if each
        )
        items.append(_Item(reference, where, every, select(reference, known[reference], where)))
    given = _Given(name, part, place, tuple(items))
    if not items:
        raise given.error("input-invalid", f"{name} is empty")
    if isinstance(part, Results):
        _check_units(given, list(dict.fromkeys(outputs[each.name].unit for each in items)))
    if isinstance(part, Events):
        for each in dict.fromkeys(item.name for item in items):
            events = samples[each].events
            if events is not None and events < part.min_events:
                message = f"{name} needs {part.min_events} events per point, {each} has {events}"
                raise given.error("events-few", message)
    seen = set[Point]()
    for point in given.points:
        if point in seen:
            raise given.error("points-mixed", f"{told(point)} is given twice to {name}")
        seen.add(point)
        _check_axis(given, point)
    return given


def select(name: str, points: tuple[Point, ...], at: Map) -> tuple[Point, ...]:
    """Those of ``points``, the points of ``name``, that have the values ``at``."""
    for axis, raw in at.items():
        wanted, place = value_of(raw, at.places[axis]), at.places[axis]
        there = {value: None for point in points if (value := _axis(point, axis)) is not None}
        if not there:
            axes = dict.fromkeys(key for p in points for key, _ in (*p.coordinates, *p.properties))
            hint = near(axis, axes) if axes else "leave out at:"
            raise StudyError("reference-unknown", f"{name} has no {axis}", place, hint)
        points = tuple(point for point in points if _axis(point, axis) == wanted)
        if not points:
            message = f"{name} has no {axis}: {shown(raw)}"
            raise StudyError("reference-unknown", message, place, f"it has {some(there)}")
    return points


def _check_units(given: _Given, units: list[str]) -> None:
    def base(unit: str) -> str:
        return UNITS[unit][0] if unit in UNITS else unit

    wanted = given.part.unit if isinstance(given.part, Results) else None
    if wanted is None:
        if len(units) > 1:
            message = f"{given.name} takes results in one unit, got {', '.join(units)}"
            raise given.error("unit-wrong", message)
        return
    for unit in units:
        if base(unit) != base(wanted) and {base(unit), base(wanted)} != {"deg", "rad"}:
            message = f"{given.name} takes results in {wanted}, got {unit}"
            raise given.error("unit-wrong", message)


def _check_axis(given: _Given, point: Point) -> None:
    """Raise if ``point`` has no place on the axis along which ``given`` is combined."""
    along = given.part.along
    if along is None or along == SAMPLE:
        return
    value = _axis(point, along)
    if value is None:
        axes = ", ".join(axis for axis, _ in (*point.coordinates, *point.properties)) or "none"
        other = {"energy": "momentum", "momentum": "energy"}.get(along)
        hint = f"it has {axes}"
        if other and isinstance(given.part, Events) and point.get(other) is not None:
            hint = f"write {along}: in the sample instead of {other}:"
        message = f"{given.name} is combined along {along}, which {point.sample} does not have"
        raise given.error("points-mixed", message, hint)
    energies = along in ("energy", "momentum") and isinstance(given.part, Events)
    if energies and isinstance(value, Interval):
        message = f"{given.name} is combined along {along}, so each point needs one value"
        raise given.error("points-mixed", f"{message}; {point.sample} has {value}")


def _place(point: Point, along: str) -> Coordinate:
    """Where ``point`` is on a curve ``along`` an axis, or along the samples."""
    value = _axis(point, along)
    return point.sample if value is None else value


def _axis(point: Point, axis: str) -> Coordinate | None:
    """The value of ``axis`` at ``point``: a coordinate or a property."""
    axes = (*point.coordinates, *point.properties)
    return next((value for name, value in axes if name == axis), None)


def _filling(point: Point, axis: str | None) -> Key:
    """How ``point`` fills an interval of ``axis``: it belongs to the value on that axis."""
    how = point.get("distribution") if axis == "theta" else None
    return {} if how is None else {"distribution": how}


def _belonging(axis: str | None) -> tuple[str, ...]:
    """``axis`` and the axes that say something of its value only."""
    return ("theta", "distribution") if axis == "theta" else (str(axis),)


def told(point: Point) -> str:
    """``point`` in a message: ``muons at energy: 5 GeV``, without the defaults of a gun."""
    axes = [(axis, value) for axis, value in point.coordinates if value != DEFAULTS.get(axis)]
    return f"{point.sample} at {_at(axes)}" if axes else point.sample


def _at(axes: Iterable[tuple[str, Coordinate]]) -> str:
    return ", ".join(f"{axis}: {_text(value)}" for axis, value in axes)


def _text(value: Coordinate | None) -> str:
    if value is None:
        return "no value"
    if isinstance(value, tuple):
        return f"[{', '.join(map(str, value))}]"
    return str(value).lower() if isinstance(value, bool) else str(value)


def some(values: Iterable[Coordinate | None]) -> str:
    """``values`` as far as a message shows them."""
    found = [_text(each) for each in values]
    more = f" and {len(found) - 8} more" if len(found) > 8 else ""
    return "; ".join(found[:8]) + more


# --- groups: what is combined --------------------------------------------------------------------


def _key(point: Point) -> Key:
    """The coordinates of ``point``. Files that do not say phi and vertex are as a gun is."""
    key = dict(point.coordinates)
    return {**(DEFAULTS if "theta" in key else {}), **key}


def _same(key: Key) -> frozenset[tuple[str, Coordinate]]:
    """``key`` to compare: a gun's default counts as not given."""
    return frozenset((axis, value) for axis, value in key.items() if value != DEFAULTS.get(axis))


def _groups(lead: _Given) -> list[tuple[Key, list[Point]]]:
    """The points of the leading input that are measured together, each group with the coordinates
    it shares. Names are among them only if nothing else tells two groups apart."""
    along = lead.part.along
    keys = [_key(point) for point in lead.points]
    if along is None and len(set(map(_same, keys))) < len(keys):
        for key, point in zip(keys, lead.points, strict=True):
            key[lead.kind] = point.sample
    groups: dict[frozenset[tuple[str, Coordinate]], tuple[Key, list[Point]]] = {}
    for key, point in zip(keys, lead.points, strict=True):
        for axis in (SAMPLE, "particle") if along == SAMPLE else _belonging(along):
            key.pop(axis, None)
        groups.setdefault(_same(key), (key, []))[1].append(point)
    for _, group in groups.values():
        if along is None and len(group) > 1:
            message = f"nothing tells {told(group[0])} and {told(group[1])} apart"
            raise lead.error("points-ambiguous", f"{lead.name}: {message}")
    return list(groups.values())


def _check_combined(
    given: _Given, group: list[Point], made: Mapping[str, _Made], shared: Key
) -> None:
    """Points that are combined along an axis differ in it, and in nothing else."""
    part, along = given.part, given.part.along
    if len(group) < part.min_points:
        axes = [each for each in shared.items() if each[1] != DEFAULTS.get(each[0])]
        where = f" at {_at(axes)}" if axes else ""
        message = f"{given.name} needs {part.min_points} values of {along}, and has {len(group)}"
        raise given.error("points-mixed", message + where)
    if along is None:
        return
    if along == SAMPLE:
        _check_samples(given, group)
        return
    seen: dict[Coordinate | None, Point] = {}
    for point in group:
        value = _axis(point, along)
        if value in seen:
            message = f"{given.name} has {along}: {_text(value)} twice"
            if point.sample != seen[value].sample:
                message += f", in {seen[value].sample} and {point.sample}"
            raise given.error("points-mixed", message)
        seen[value] = point
    if not isinstance(part, Events):
        return
    names = list(dict.fromkeys(point.sample for point in group))
    for name in names[1:]:
        if found := _difference(made[names[0]], made[name], part):
            key, one, other = found
            message = (
                f"{given.name} combines {names[0]} and {name}, which differ in {key}: "
                f"{one}, {other}"
            )
            raise given.error("points-mixed", message)


def _check_samples(given: _Given, group: list[Point]) -> None:
    """Raise if one metric of one sample at one point is combined twice, as if it were of two
    samples. Different metrics of one measurement are no such case."""
    seen: dict[tuple[Coordinate, str, frozenset[tuple[str, Coordinate]]], Point] = {}
    for point in group:
        name, metric = _axis(point, SAMPLE) or point.sample, point.sample.rpartition(".")[2]
        first = seen.setdefault((name, metric, _same(_key(point))), point)
        if first is not point:
            message = (
                f"{given.name} has sample: {_text(name)} twice, in {first.sample} and "
                f"{point.sample}"
            )
            raise given.error("points-mixed", message, "give each sample once")


@dataclass(frozen=True, slots=True)
class _Made:
    """How the events of a sample are made: its source, and by stage each option with what it means
    and how a message shows it."""

    source: str
    options: Mapping[str, Mapping[str, tuple[object, str]]]


_NOT_GIVEN = (None, "not given")


def _made(samples: Mapping[str, Sample], parameters: Parameters) -> dict[str, _Made]:
    """How the events of each of ``samples`` are made, with what ``parameters`` set."""
    fixed, _ = parameters.values({})
    result = {}
    for name, sample in samples.items():
        options = {
            "simulation": _stated(sample.simulation),
            "reconstruction": _stated(sample.reconstruction or Map()),
        }
        for key, parameter in parameters.each.items():
            for target in parameter.targets if parameter.known else ():
                if target.kind not in options or target.of not in (None, name):
                    continue
                if parameter.moves:
                    given: tuple[object, str] = (key, target.unit), f"the parameter {key}"
                else:
                    given = received(fixed[key], target), str(fixed[key])
                options[target.kind][str(target) if target.file else target.option] = given
        result[name] = _Made(sample.source, options)
    return result


def _stated(given: Map) -> dict[str, tuple[object, str]]:
    result: dict[str, tuple[object, str]] = {}
    for key, value in given.items():
        if key == "with" and isinstance(value, Map):
            result |= {name: (meant(each), shown(each)) for name, each in value.items()}
        else:
            result[key] = meant(value), shown(value)
    return result


def meant(raw: Raw) -> object:
    """``raw``, so that all ways to write the same option are equal."""
    if isinstance(raw, List):
        return tuple(map(meant, raw))
    try:
        return value_of(raw, NOWHERE)
    except StudyError:
        return repr(raw)


def received(value: Value, target: Target) -> Value:
    """What ``target`` receives for ``value``: the bare number, if it takes one."""
    if target.unit is None or not isinstance(value, Quantity):
        return value
    return Quantity(Decimal(repr(value.to(target.unit))), NUMBER, NUMBER)


def _difference(one: _Made, other: _Made, part: Events[object]) -> tuple[str, str, str] | None:
    """The first option in which the events of two samples are made differently, as far as the
    study says how they are made."""
    stages = ["simulation"] * (not {one.source, other.source} & {"simulated", "reconstructed"})
    if part.stage == "reconstruction" and "reconstructed" not in (one.source, other.source):
        stages.append("reconstruction")
    for stage in stages:
        a, b = one.options[stage], other.options[stage]
        for key in dict.fromkeys((*a, *b)):
            (first, shows), (second, against) = a.get(key, _NOT_GIVEN), b.get(key, _NOT_GIVEN)
            if first != second:
                return f"{stage}.{key}", shows, against
    return None


# --- matching: what goes with the leading input --------------------------------------------------


class _Match:
    """Finds the points of ``follower`` that go with a group of ``lead``."""

    def __init__(
        self, lead: _Given, groups: list[tuple[Key, list[Point]]], follower: _Given
    ) -> None:
        self.lead, self.groups, self.follower = lead, groups, follower
        self.names = [name for name in NAMES if any(name in key for key, _ in groups)]
        self.axes = [
            axis
            for axis in dict.fromkeys((lead.part.along, follower.part.along))
            if axis is not None and axis != SAMPLE
        ]
        self.free = {*NAMES, *(b for axis in self.axes for b in _belonging(axis))}
        self.free -= set(self.names)
        whatever = SAMPLE in (lead.part.along, follower.part.along)
        if whatever or len({point.get("particle") for point in lead.points}) == 1:
            self.free.add("particle")  # otherwise each particle goes with its own
        self.used = set[Point]()
        self.points: list[dict[frozenset[tuple[str, Coordinate]], list[Point]]] = []
        for item in follower.items:
            found: dict[frozenset[tuple[str, Coordinate]], list[Point]] = {}
            for point in item.points:
                found.setdefault(self._compared(self._named(point), item), []).append(point)
            self.points.append(found)
        self._check_every()

    def _named(self, point: Point) -> Key:
        """The coordinates of ``point``, with its name if the leading input needs names."""
        key = _key(point)
        if self.follower.kind in self.names:
            key.setdefault(self.follower.kind, point.sample)
        return key

    def _compared(self, key: Key, item: _Item) -> frozenset[tuple[str, Coordinate]]:
        free = self.free.union(*(_belonging(axis) for axis in item.every))
        return _same({axis: value for axis, value in key.items() if axis not in free})

    def _check_every(self) -> None:
        points = [*self.lead.points, *self.follower.points]
        known = dict.fromkeys(axis for point in points for axis, _ in point.coordinates)
        known |= dict.fromkeys(self.names)
        for axis in sorted({axis for item in self.follower.items for axis in item.every}):
            if axis not in known and axis != self.follower.kind:
                message = f"every: {axis} is no axis of {self.lead.name} or {self.follower.name}"
                raise self.follower.error("reference-unknown", message, near(axis, known))

    def of(self, key: Key, points: list[Point]) -> list[Point]:
        """What goes with the group ``points`` of the leading input, which share ``key``."""
        found = [
            (item, point)
            for item, there in zip(self.follower.items, self.points, strict=True)
            for point in there.get(self._compared(key, item), ())
        ]
        if not found:
            raise self._nothing(key)
        for axis in self.axes:
            self._check_axis(axis, points, found)
        along = self.follower.part.along
        if along != SAMPLE:
            own = _belonging(along)
            keys = {
                _same({a: v for a, v in _key(point).items() if a not in own}) for _, point in found
            }
            if len(keys) > 1 or (along is None and len(found) > 1):
                raise self._several([item for item, _ in found], [point for _, point in found])
        self.used.update(point for _, point in found)
        return [point for _, point in found]

    def _check_axis(self, axis: str, points: list[Point], found: list[tuple[_Item, Point]]) -> None:
        """An axis that one of the two combines has the same values on both sides, unless the study
        says that the events serve all of them."""
        for part in _belonging(axis):
            mine = {(_axis(point, axis), _axis(point, part)) for point in points}
            named = [
                (item, (_axis(point, axis), _axis(point, part)))
                for item, point in found
                if not item.every & {axis, part}
            ]
            if part != axis:  # what is said of a value: only of those that are compared
                compared = {value for _, (value, _) in named}
                mine = {values for values in mine if values[0] in compared}
            if not named or {values for _, values in named} == mine:
                continue
            wrong = next((item for item, values in named if values not in mine), named[0][0])
            here = some(
                dict.fromkeys(
                    _axis(point, part)
                    for point in points
                    if (_axis(point, axis), _axis(point, part)) in mine
                )
            )
            there = some(dict.fromkeys(value for _, (_, value) in named))
            verbs = [
                "combines" if given.part.along == part else "has"
                for given in (self.lead, self.follower)
            ]
            message = f"{self.lead.name} {verbs[0]} {part}: {here}, but {self.follower.name} "
            message += f"{verbs[1]} {there}"
            raise self.follower.error("points-unmatched", message, _serves_all([wrong], self, part))

    def _nothing(self, key: Key) -> StudyError:
        """The error for a group that nothing goes with: what is nearest, and how it differs."""
        lead, follower = self.lead, self.follower
        nearest: tuple[_Item, list[str], Key] | None = None
        least = (0, 0)  # how many axes differ, the names of samples and metrics last
        for item in follower.items:
            mine = dict(self._compared(key, item))
            for point in item.points:
                its = dict(self._compared(self._named(point), item))
                order = dict.fromkeys((*key, *its))
                differ = [axis for axis in order if mine.get(axis) != its.get(axis)]
                many = len([axis for axis in differ if axis not in self.names]), len(differ)
                if nearest is None or many < least:
                    nearest, least = (item, differ, self._named(point)), many
        assert nearest is not None  # no input is empty
        item, differ, other = nearest
        axes = sorted(differ, key=lambda axis: axis in self.names)  # what is no name first
        axis = axes[0]
        there = dict.fromkeys(self._named(point).get(axis) for point in follower.points)
        if axis in self.names:
            ours = dict.fromkeys(self._names_of_lead(axis))
            alike = self._alike(axis)
            if alike and not ours.keys() & there.keys():
                return self._unnamed(axis, *alike)
        mine_, its_ = key.get(axis), other.get(axis)
        if mine_ is None:
            message = f"{follower.name} is at {axis}: {_text(its_)}, and {lead.name} says no {axis}"
        elif its_ is None:
            message = (
                f"{lead.name} is at {axis}: {_text(mine_)}, and {follower.name} says no {axis}"
            )
        elif mine_ in there:
            message = f"{follower.name} has {axis}: {_text(mine_)} only at other values of "
            message += f"{' and '.join(axes[1:]) or 'other axes'}"
        else:
            message = (
                f"{lead.name} is at {axis}: {_text(mine_)}, and {follower.name} has {some(there)}"
            )
        return follower.error("points-unmatched", message, _serves_all([item], self, *axes))

    def _names_of_lead(self, axis: str) -> list[Coordinate]:
        keys = [key for key, _ in self.groups]
        return [key[axis] for key in keys if axis in key]

    def _nameless(self, key: Key, item: _Item) -> frozenset[tuple[str, Coordinate]]:
        """What tells ``key`` apart but for its name, to compare it with ``item``."""
        key = {axis: value for axis, value in key.items() if axis not in self.names}
        return self._compared(key, item)

    def _alike(self, name: str) -> tuple[Key, Key] | None:
        """Two groups of the leading input that differ only in ``name``."""
        seen: dict[frozenset[tuple[str, Coordinate]], Key] = {}
        for key, _ in self.groups:
            first = seen.setdefault(_same({a: v for a, v in key.items() if a != name}), key)
            if first is not key:
                return first, key
        return None

    def _unnamed(self, axis: str, first: Key, key: Key) -> StudyError:
        """The error if ``first`` and ``key`` of the leading input differ only in their name."""
        message = (
            f"{self.lead.name} gets {_text(first.get(axis))} and {_text(key.get(axis))}, which "
            "differ only in their name: "
            f"nothing says what of {self.follower.name} belongs to which"
        )
        fitting = [
            item
            for item in self.follower.items
            if axis not in item.every
            and {self._nameless(key, item) for key, _ in self.groups}
            & {self._nameless(self._named(point), item) for point in item.points}
        ]
        hint = f"{_serves_all(fitting, self, axis)}; otherwise write one measurement for each"
        if isinstance(self.lead.part, Events) and self.lead.points[0].get("particle") is None:
            hint += ", or say with at: in the samples what differs"  # they are files
        return self.follower.error("points-ambiguous", message, hint)

    def _several(self, items: list[_Item], points: list[Point]) -> StudyError:
        keys = [_key(point) for point in points]
        axis = next(iter(_varied(keys)), self.follower.kind)
        message = f"{self.follower.name} has {len(points)} for each {self.lead.name}, one is needed"
        if axis == self.follower.kind and axis not in keys[0]:
            there = some(dict.fromkeys(point.sample for point in points))
            return self.follower.error("points-ambiguous", message, f"give one of {there}")
        if isinstance(keys[0].get(axis), tuple):  # at: takes no vertex
            hint = "select one with at: {sample: ...}"
        else:
            there = some(dict.fromkeys(key.get(axis) for key in keys))
            hint = f"select one with at: {{{axis}: ...}}; it has {there}"
        if any(axis in item.every for item in items) and any(
            axis in dict(p.coordinates) for p in self.lead.points
        ):
            hint = f"leave out every: {axis}, so that each goes with its own, or {hint}"
        return self.follower.error("points-ambiguous", message, hint)

    def check_all_used(self) -> None:
        for item in self.follower.items:
            for point in item.points:
                if point in self.used:
                    continue
                message = (
                    f"{told(point)} is given to {self.follower.name}, "
                    f"but no {self.lead.name} goes with it"
                )
                hint = "leave it out"
                if needed := [each for each in item.points if each in self.used]:
                    hint += self._only(item, point, needed)
                    raise self.follower.error("points-unmatched", message, hint)
                own = self._nameless(self._named(point), item)
                some = [self._compared(key, item) for key, _ in self.groups]
                if more := next((sorted(dict(key - own)) for key in some if own < key), None):
                    as_ = _written(item, self, *more)
                    hint += f", or write it as {as_} to use it for all"
                raise self.follower.error("points-unmatched", message, hint)

    def _only(self, item: _Item, unused: Point, needed: list[Point]) -> str:
        """How ``item`` is written without the point ``unused``, if one axis tells it from all that
        are ``needed``."""
        keys = [_key(point) for point in needed]
        values = {
            axis: list(dict.fromkeys(key.get(axis) for key in keys))
            for axis, value in _key(unused).items()
            if not isinstance(value, tuple)  # at: takes no vertex
            and all(key.get(axis) not in (None, value) for key in keys)
        }
        if not values and (name := _axis(unused, SAMPLE)):
            names = dict.fromkeys(_axis(point, SAMPLE) for point in needed)
            values = {SAMPLE: list(names)} if names.keys().isdisjoint((name, None)) else {}
        if not values:
            return ""
        axis = min(values, key=lambda axis: len(values[axis]))
        if len(values[axis]) > 8:
            return ""
        each = [_written(item, self, at={axis: _text(value)}) for value in values[axis]]
        return f": write {each[0] if len(each) == 1 else f'[{", ".join(each)}]'}"


def _written(item: _Item, match: _Match, *axes: str, at: Mapping[str, str] | None = None) -> str:
    """``item`` as it is written to use it for all values of ``axes``, or only for the values
    ``at``, whatever it says already."""
    where = {axis: shown(raw) for axis, raw in item.at.items()} | dict(at or {})
    parts = [f"{match.follower.kind}: {item.name}"]
    if where:
        parts.append(f"at: {{{', '.join(f'{axis}: {value}' for axis, value in where.items())}}}")
    if every := sorted({*axes, *item.every}):
        parts.append(f"every: {every[0] if len(every) == 1 else f'[{", ".join(every)}]'}")
    return f"{{{', '.join(parts)}}}"


def _serves_all(items: list[_Item], match: _Match, *axes: str) -> str:
    if len(items) == 1:
        [item] = items
        return f"if {item.name} serves all, write it as {_written(item, match, *axes)}"
    names = " and ".join(item.name for item in items)
    each = ", ".join(_written(item, match, *axes) for item in items)
    return f"if {names} serve all, write [{each}]"


# --- points of results, and notes -----------------------------------------------------------------


def _varied(keys: list[Key]) -> tuple[str, ...]:
    first = keys[0]
    axes = dict.fromkeys(axis for key in keys for axis in key)
    return tuple(a for a in axes if any(key.get(a) != first.get(a) for key in keys))


def _place_of(
    name: str, lead: _Given, key: Key, points: list[Point], varied: tuple[str, ...]
) -> Point:
    """Where a result stands: the coordinates its points share, and the properties they all have.
    The name of its sample is one of these, so that ``at:`` can select by it."""
    shared = [each for each in points[0].properties if all(each in p.properties for p in points)]
    several = len(lead.items) > 1 and lead.part.along is None
    if several and lead.kind not in key:
        shared = [each for each in shared if each[0] != lead.kind]
        shared.append((lead.kind, points[0].sample))
    return Point(name, tuple(key.items()), tuple(shared), varied)


def _notes(
    lead: _Given,
    followers: list[_Given],
    samples: Mapping[str, Sample],
    made: Mapping[str, _Made],
) -> Iterable[str]:
    for each in followers:
        for item in each.items:
            if item.every:
                what = each.name if len(each.items) == 1 else f"{item.name} in {each.name}"
                yield f"{what} is used for every {' and '.join(sorted(item.every))}"
        kinds = [
            dict.fromkeys(str(p.get("particle") or "") for p in given.points)
            for given in (lead, each)
        ]
        if kinds[0].keys() != kinds[1].keys() and not any("" in kind for kind in kinds):
            yield f"{lead.name} is {', '.join(kinds[0])}, {each.name} is {', '.join(kinds[1])}"
        if not isinstance(each.part, Events) or not isinstance(lead.part, Events):
            continue
        names = [dict.fromkeys(item.name for item in given.items) for given in (lead, each)]
        differ = next(
            (
                (one, other, found[0])
                for one in names[0]
                for other in names[1]
                if (found := _difference(made[one], made[other], each.part))
            ),
            None,
        )
        if differ:
            yield f"{differ[0]} and {differ[1]} are made differently: {differ[2]}"
        if _events(lead, samples) & _events(each, samples):
            yield f"{lead.name} and {each.name} read the same events"
    names_ = {
        item.name
        for given in (lead, *followers)
        if isinstance(given.part, Events)
        for item in given.items
    }
    bare = [
        n
        for n in sorted(names_)
        if samples[n].source != "particle" and not samples[n].points[0].coordinates
    ]
    if bare and len(names_) > 1:
        yield f"nothing says at which conditions {' and '.join(bare)} were made (at:)"


def _events(given: _Given, samples: Mapping[str, Sample]) -> set[tuple[str, ...]]:
    return {identity(samples[point.sample], point) for point in given.points}


def _sizes(declared: Declared, runs: list[Run]) -> Iterable[str]:
    """Where an input combines more points at one place than at another."""
    for name, part in declared.inputs.items():
        if part.along is None:
            continue
        sizes: dict[tuple[str, ...], Run] = {}
        for run in runs:
            values = tuple(sorted(_text(_axis(p, str(part.along))) for p in run.inputs[name]))
            sizes.setdefault(("",) * len(values) if part.along == SAMPLE else values, run)
        if len(sizes) > 1:
            found = []
            for values, run in sizes.items():
                axes = [(a, v) for a in run.at.varied if (v := _axis(run.at, a)) is not None]
                found.append(f"{len(values)} at {_at(axes) or 'no conditions'}")
            what = f"values of {part.along}" if part.along != SAMPLE else "number of samples"
            yield f"{name} has not the same {what} everywhere: {some(found)}"
