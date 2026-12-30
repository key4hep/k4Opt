"""How often a class is measured, and on which points: what a study gives its inputs.

A class is measured once for each point of its leading input, or for each group of points if it
combines them along an axis. Every other input supplies what has the same coordinates; what may
differ is named with ``every:``. Nothing is matched by position or by name.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from k4opt.measurement.base import Declared
from k4opt.measurement.declarations import Events, Input, Metric, Results
from k4opt.study.errors import Code, Place, StudyError
from k4opt.study.reading import List, Map, Raw
from k4opt.study.samples import DEFAULTS, Coordinate, Point, Sample, identity
from k4opt.study.schema import near, shown
from k4opt.study.values import UNITS, Interval, value_of

SAMPLE = "sample"
"""The axis of an input that combines everything at the same conditions, such as backgrounds."""
METRIC = "metric"
NAMES = (SAMPLE, METRIC)
"""What tells points apart that have the same coordinates."""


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
"""The coordinates that all points of a group share."""


@dataclass(slots=True)
class _Given:
    """What a study gives one input: its points, in the groups the class combines."""

    name: str
    part: Input[object]
    place: Place
    every: frozenset[str]
    units: tuple[str, ...]
    groups: list[tuple[Key, list[Point]]] = field(default_factory=list)

    @property
    def points(self) -> Iterable[Point]:
        return (point for _, points in self.groups for point in points)

    def error(self, code: Code, message: str, hint: str | None = None) -> StudyError:
        return StudyError(code, message, self.place, hint)


def runs_of(
    name: str,
    declared: Declared,
    given: Map,
    place: Place,
    samples: Mapping[str, Sample],
    outputs: Mapping[str, Output],
) -> tuple[tuple[Run, ...], tuple[str, ...]]:
    """How often the measurement ``name``, written at ``place``, is made of its inputs ``given``
    (its ``with:``), and notes on what a reader may not expect. ``outputs`` holds the metrics of
    the measurements before it."""
    if not declared.inputs:
        return (Run(Point(name, ()), {}),), ()
    inputs = {}
    for key, part in declared.inputs.items():
        if key not in given:
            there = samples if isinstance(part, Events) else outputs
            what = "a sample" if isinstance(part, Events) else "a metric, measurement.metric"
            hint = f"{what}: {_some(there)}" if there else None
            raise StudyError("key-missing", f"{name} needs {key}", place, hint)
        inputs[key] = _given(key, part, given[key], given.places[key], samples, outputs)
        _group(inputs[key], samples)
    lead = inputs.pop(declared.lead or "")
    if lead.every:
        raise lead.error("input-invalid", f"{lead.name} leads, so every: has no meaning for it")
    matches = {key: _Match(lead, follower) for key, follower in inputs.items()}
    varied = _varied([key for key, _ in lead.groups])
    runs = []
    for shared, points in lead.groups:
        got = {lead.name: tuple(points)}
        for each, match in matches.items():
            got[each] = tuple(match.of(shared, points))
        runs.append(
            Run(_place_of(name, shared, points, varied), {n: got[n] for n in declared.inputs})
        )
    for match in matches.values():
        match.check_all_used()
    notes = [*_notes(lead, list(inputs.values()), samples), *_sizes(declared, runs)]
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
        combined = [n for n, each in declared.inputs.items() if each.along == metric.along]
        source = declared.lead if declared.lead in combined else next(iter(combined), None)
        points = []
        for run in runs:
            at = Point(metric_name, run.at.coordinates, run.at.properties, run.at.varied)
            if metric.along is None:
                points.append(at)
                continue
            if metric.along in dict(at.coordinates):
                message = (
                    f"{metric_name} is a curve along {metric.along}, which its events have too"
                )
                hint = f"give the setting {metric.along} of the class another name"
                place = given.places.get(metric.along) or next(iter(given.places.values()))
                raise StudyError("input-invalid", message, place, hint)
            values = dict.fromkeys(
                [_axis(point, metric.along) or point.sample for point in run.inputs[source]]
                if source
                else entries[metric.along]
            )
            points += [
                Point(
                    metric_name,
                    (*at.coordinates, (metric.along, value)),
                    at.properties,
                    (*at.varied, metric.along),
                )
                for value in values
            ]
        result[metric_name] = Output(_unit(declared, metric, given, outputs), tuple(points))
    return result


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
    kind = SAMPLE if isinstance(part, Events) else METRIC
    known: Mapping[str, tuple[Point, ...]] = (
        {key: each.points for key, each in samples.items()}
        if isinstance(part, Events)
        else {key: each.points for key, each in outputs.items()}
    )
    points: list[Point] = []
    every: set[str] = set()
    units: dict[str, None] = {}
    for item, at in _items(raw, place):
        reference = item[kind] if isinstance(item, Map) and kind in item else item
        if not isinstance(reference, str):
            message = f"{name} takes a {kind}, got {shown(item)}"
            raise StudyError("input-invalid", message, at)
        if reference not in known:
            hint = near(reference, known)
            raise StudyError("reference-unknown", f"there is no {kind} {reference}", at, hint)
        found = known[reference]
        if isinstance(item, Map):
            if isinstance(where := item.get("at"), Map):
                found = select(reference, found, where)
            axes = item.get("every")
            every |= {str(axis) for axis in (axes if isinstance(axes, List) else [axes]) if axis}
        points += found
        if isinstance(part, Results):
            units[outputs[reference].unit] = None
    result = _Given(name, part, place, frozenset(every), tuple(units))
    if isinstance(part, Results):
        _check_units(result, part.unit)
    seen = set[Point]()
    for point in points:
        if point in seen:
            raise result.error("points-mixed", f"{_shown(point)} is given twice to {name}")
        seen.add(point)
    result.groups = [({}, points)]
    return result


def select(name: str, points: tuple[Point, ...], at: Map) -> tuple[Point, ...]:
    """Those of ``points``, the points of ``name``, that have the values ``at``."""
    for axis, raw in at.items():
        wanted, place = value_of(raw, at.places[axis]), at.places[axis]
        there = {value: None for point in points if (value := _axis(point, axis)) is not None}
        if not there:
            axes = dict.fromkeys(key for p in points for key, _ in (*p.coordinates, *p.properties))
            raise StudyError("reference-unknown", f"{name} has no {axis}", place, near(axis, axes))
        points = tuple(point for point in points if _axis(point, axis) == wanted)
        if not points:
            message = f"{name} has no {axis}: {shown(raw)}"
            raise StudyError("reference-unknown", message, place, f"it has {_some(there)}")
    return points


def _check_units(given: _Given, wanted: str | None) -> None:
    def base(unit: str) -> str:
        return UNITS[unit][0] if unit in UNITS else unit

    if wanted is None:
        if len(given.units) > 1:
            message = f"{given.name} takes results in one unit, got {', '.join(given.units)}"
            raise given.error("unit-wrong", message)
        return
    angles = {"deg", "rad"}
    for unit in given.units:
        if base(unit) != base(wanted) and {base(unit), base(wanted)} != angles:
            message = f"{given.name} takes results in {wanted}, got {unit}"
            raise given.error("unit-wrong", message)


def _axis(point: Point, axis: str) -> Coordinate | None:
    """The value of ``axis`` at ``point``: a coordinate or a property."""
    axes = (*point.coordinates, *point.properties)
    return next((value for name, value in axes if name == axis), None)


def _named(point: Point) -> str:
    return str(_axis(point, SAMPLE) or point.sample)


def _shown(point: Point) -> str:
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


def _some(values: Iterable[Coordinate | None]) -> str:
    """``values`` as far as a message shows them."""
    found = [_text(each) for each in values]
    more = f" and {len(found) - 8} more" if len(found) > 8 else ""
    return "; ".join(found[:8]) + more


# --- groups: what is combined --------------------------------------------------------------------


def _group(given: _Given, samples: Mapping[str, Sample]) -> None:
    """Put the points of ``given`` into the groups that the class receives at once."""
    part, along, points = given.part, given.part.along, list(given.points)
    several = len({point.sample for point in points}) > 1
    groups: dict[frozenset[tuple[str, Coordinate]], tuple[Key, list[Point]]] = {}
    for point in points:
        if along not in (None, SAMPLE):
            _check_axis(given, point, str(along))
        key = dict(point.coordinates)
        if "theta" in key:  # files that do not say it are taken to be as a gun is
            key = {**key, **{axis: value for axis, value in DEFAULTS.items() if axis not in key}}
        if isinstance(part, Results):
            key |= {axis: value for axis, value in point.properties if axis in NAMES}
        if along is None and several:
            key[SAMPLE if isinstance(part, Events) else METRIC] = point.sample
        for axis in (along, "particle") if along == SAMPLE else (along,):
            key.pop(str(axis), None)
        groups.setdefault(frozenset(key.items()), (key, []))[1].append(point)
    for key, group in groups.values():
        if along is None and len(group) > 1:
            message = f"nothing tells {_shown(group[0])} and {_shown(group[1])} apart"
            raise given.error("points-ambiguous", f"{given.name}: {message}")
        if along not in (None, SAMPLE):
            _check_combined(given, str(along), group, samples)
        if len(group) < part.min_points:
            where = (
                f" at {_at(each for each in key.items() if each[0] != 'particle')}" if key else ""
            )
            message = (
                f"{given.name} needs {part.min_points} values of {along}, and has {len(group)}"
            )
            raise given.error("points-mixed", message + (where if len(groups) > 1 else ""))
    if isinstance(part, Events):
        for name in dict.fromkeys(point.sample for point in points):
            events = samples[name].events
            if events is not None and events < part.min_events:
                message = (
                    f"{given.name} needs {part.min_events} events per point, {name} has {events}"
                )
                raise given.error("events-few", message)
    given.groups = list(groups.values())


def _check_axis(given: _Given, point: Point, along: str) -> None:
    value = _axis(point, along)
    if value is None:
        axes = ", ".join(axis for axis, _ in (*point.coordinates, *point.properties)) or "none"
        other = {"energy": "momentum", "momentum": "energy"}.get(along)
        hint = f"it has {axes}"
        if other and point.get(other) is not None:
            hint = f"write {along}: in the sample instead of {other}:"
        message = f"{given.name} is combined along {along}, which {point.sample} does not have"
        raise given.error("points-mixed", message, hint)
    energies = along in ("energy", "momentum") and isinstance(given.part, Events)
    if energies and isinstance(value, Interval):
        message = f"{given.name} is combined along {along}, so each point needs one value"
        raise given.error("points-mixed", f"{message}; {point.sample} has {value}")


def _check_combined(
    given: _Given, along: str, group: list[Point], samples: Mapping[str, Sample]
) -> None:
    """Points that one fit combines differ in ``along`` and in nothing else."""
    seen: dict[Coordinate | None, Point] = {}
    for point in group:
        value = _axis(point, along)
        if value in seen:
            message = f"{given.name} has {along}: {_text(value)} twice"
            if point.sample != seen[value].sample:
                message += f", in {seen[value].sample} and {point.sample}"
            raise given.error("points-mixed", message)
        seen[value] = point
    if not isinstance(given.part, Events):
        return
    names = list(dict.fromkeys(point.sample for point in group))
    for name in names[1:]:
        if found := _difference(samples[names[0]], samples[name], given.part):
            key, one, other = found
            message = (
                f"{given.name} combines {names[0]} and {name}, which differ in {key}: "
                f"{one}, {other}"
            )
            raise given.error("points-mixed", message)


def _difference(one: Sample, other: Sample, part: Events[object]) -> tuple[str, str, str] | None:
    """The first option in which the events of two samples are made differently, as far as the
    study says how they are made."""
    stages = ["simulation"] * (not {one.source, other.source} & {"simulated", "reconstructed"})
    if part.stage == "reconstruction" and "reconstructed" not in (one.source, other.source):
        stages.append("reconstruction")
    for stage in stages:
        a, b = (_options(getattr(sample, stage)) for sample in (one, other))
        for key in dict.fromkeys((*a, *b)):
            if a.get(key, "not given") != b.get(key, "not given"):
                return f"{stage}.{key}", a.get(key, "not given"), b.get(key, "not given")
    return None


def _options(given: Map | None) -> dict[str, str]:
    result: dict[str, str] = {}
    for key, value in (given or {}).items():
        if key == "with" and isinstance(value, Map):
            result |= {name: shown(each) for name, each in value.items()}
        else:
            result[key] = shown(value)
    return result


# --- matching: what goes with the leading input --------------------------------------------------


class _Match:
    """Finds the points of ``follower`` that go with a group of ``lead``."""

    def __init__(self, lead: _Given, follower: _Given) -> None:
        self.lead, self.follower = lead, follower
        self.axis = None if lead.part.along == SAMPLE else lead.part.along
        events = any(isinstance(each.part, Events) for each in (lead, follower))
        self.names = {METRIC, SAMPLE} if events else {METRIC}
        self.free = {*self.names, follower.part.along, self.axis, *follower.every}
        whatever = SAMPLE in (lead.part.along, follower.part.along)
        if whatever or len({point.get("particle") for point in lead.points}) == 1:
            self.free.add("particle")  # otherwise each particle goes with its own
        self.used = set[int]()
        self.groups: dict[frozenset[tuple[str, Coordinate]], list[int]] = {}
        for number, (key, _) in enumerate(follower.groups):
            self.groups.setdefault(self._compared(key), []).append(number)
        self._check_every()
        self._check_names()

    def _compared(self, key: Key) -> frozenset[tuple[str, Coordinate]]:
        """What has to be the same: a gun's default counts as not given, as files do not say it."""
        return frozenset(
            (axis, value)
            for axis, value in key.items()
            if axis not in self.free and value != DEFAULTS.get(axis)
        )

    def _check_every(self) -> None:
        known = dict.fromkeys(
            axis
            for given in (self.lead, self.follower)
            for p in given.points
            for axis, _ in p.coordinates
        )
        for axis in sorted(self.follower.every):
            if axis not in known and axis not in NAMES:
                message = f"every: {axis} is no axis of {self.lead.name} or {self.follower.name}"
                raise self.follower.error("reference-unknown", message, near(axis, known))

    def _check_names(self) -> None:
        """Groups of the leading input that differ only in the name of their sample do not say
        what belongs to them."""
        lead, names = self.lead, self.names - self.follower.every
        seen: dict[frozenset[tuple[str, Coordinate]], Point] = {}
        for key, (first, *_) in lead.groups:
            bare = frozenset((axis, value) for axis, value in key.items() if axis not in names)
            other = seen.setdefault(bare, first)
            if other is not first:
                kind = SAMPLE if SAMPLE in key else METRIC
                message = (
                    f"{lead.name} gets {_named(other)} and {_named(first)}, which differ only "
                    f"in their name: nothing says what of {self.follower.name} belongs to which"
                )
                hint = self._serves_all([kind])
                if isinstance(lead.part, Events) and first.get("particle") is None:  # files
                    hint = "say it with at: in the samples, for example at: {sqrt_s: 240 GeV}"
                raise lead.error("points-ambiguous", message, hint)

    def of(self, key: Key, points: list[Point]) -> list[Point]:
        found = self.groups.get(self._compared(key), [])
        if not found:
            raise self._nothing(key)
        if len(found) > 1:
            raise self._several(found)
        its = self.follower.groups[found[0]]
        self._check_covered(points, *its)
        self.used.add(found[0])
        return its[1]

    def _check_covered(self, points: list[Point], key: Key, its: list[Point]) -> None:
        """All values that the leading input combines need theirs, unless one serves all."""
        axis = self.axis
        if axis is None or axis in self.follower.every:
            return
        combined = dict.fromkeys(_axis(point, axis) for point in points)
        there = dict.fromkeys(
            [_axis(point, axis) for point in its]
            if self.follower.part.along == axis
            else [key.get(axis)]
        )
        if combined.keys() != there.keys():
            message = (
                f"{self.lead.name} combines {axis}: {_some(combined)}, "
                f"but {self.follower.name} has {_some(there)}"
            )
            raise self.follower.error("points-unmatched", message, self._serves_all([axis]))

    def _nothing(self, key: Key) -> StudyError:
        mine = dict(self._compared(key))
        nearest: list[str] = []
        other: dict[str, Coordinate] = {}
        for compared in self.groups:
            its = dict(compared)
            differ = [axis for axis in (*key, *its) if mine.get(axis) != its.get(axis)]
            if not nearest or len(differ) < len(nearest):
                nearest, other = list(dict.fromkeys(differ)), its
        axis = nearest[0]
        default = DEFAULTS.get(axis)
        message = (
            f"{self.follower.name} is at {axis}: {_text(other.get(axis, default))}, "
            f"{self.lead.name} at {_text(mine.get(axis, default))}"
        )
        return self.follower.error("points-unmatched", message, self._serves_all(nearest))

    def _several(self, found: list[int]) -> StudyError:
        keys = [self.follower.groups[number][0] for number in found]
        axis = next(iter(_varied(keys)), SAMPLE)
        message = f"{self.follower.name} has {len(found)} for each {self.lead.name}, one is needed"
        there = dict.fromkeys(key.get(axis) for key in keys)
        hint = f"select one with at: {{{axis}: ...}}; it has {_some(there)}"
        if axis in self.names:
            hint = f"give one of {_some(there)}, or say with at: in the samples what differs"
        return self.follower.error("points-ambiguous", message, hint)

    def _serves_all(self, axes: list[str]) -> str:
        kind = SAMPLE if isinstance(self.follower.part, Events) else METRIC
        name = next(iter(self.follower.points)).sample
        named = sorted({*axes, *self.follower.every})
        every = named[0] if len(named) == 1 else f"[{', '.join(named)}]"
        return f"if one serves all: {self.follower.name}: {{{kind}: {name}, every: {every}}}"

    def check_all_used(self) -> None:
        for number, (_, points) in enumerate(self.follower.groups):
            if number not in self.used:
                message = (
                    f"{_shown(points[0])} is given to {self.follower.name}, "
                    f"but no {self.lead.name} goes with it"
                )
                raise self.follower.error("points-unmatched", message, "leave it out with at:")


# --- points of results, and notes -----------------------------------------------------------------


def _varied(keys: list[Key]) -> tuple[str, ...]:
    first = keys[0]
    axes = dict.fromkeys(axis for key in keys for axis in key)
    return tuple(a for a in axes if any(key.get(a) != first.get(a) for key in keys))


def _place_of(name: str, key: Key, points: list[Point], varied: tuple[str, ...]) -> Point:
    """Where a result stands: the coordinates its points share, and the properties they all have."""
    shared = [each for each in points[0].properties if all(each in p.properties for p in points)]
    shared = [each for each in shared if each[0] not in NAMES]
    shared += [(axis, value) for axis, value in key.items() if axis in NAMES]  # type: ignore[misc]
    coordinates = tuple((axis, value) for axis, value in key.items() if axis not in NAMES)
    return Point(name, coordinates, tuple(shared), varied)


def _notes(lead: _Given, followers: list[_Given], samples: Mapping[str, Sample]) -> Iterable[str]:
    for each in followers:
        if each.every:
            yield f"{each.name} is used for every {' and '.join(sorted(each.every))}"
        if not isinstance(each.part, Events) or not isinstance(lead.part, Events):
            continue
        kinds = [
            dict.fromkeys(str(p.get("particle") or "") for p in given.points)
            for given in (lead, each)
        ]
        if kinds[0].keys() != kinds[1].keys() and not any("" in kind for kind in kinds):
            yield (f"{lead.name} is {', '.join(kinds[0])}, {each.name} is {', '.join(kinds[1])}")
        names = [dict.fromkeys(point.sample for point in given.points) for given in (lead, each)]
        differ = next(
            (
                (one, other, found[0])
                for one in names[0]
                for other in names[1]
                if (found := _difference(samples[one], samples[other], each.part))
            ),
            None,
        )
        if differ:
            yield f"{differ[0]} and {differ[1]} are made differently: {differ[2]}"
        if _events(lead, samples) & _events(each, samples):
            yield f"{lead.name} and {each.name} read the same events"
    names_ = {p.sample for given in (lead, *followers) for p in given.points if p.sample in samples}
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
        if part.along in (None, SAMPLE):
            continue
        sizes: dict[tuple[str, ...], Run] = {}
        for run in runs:
            values = tuple(sorted(_text(_axis(p, str(part.along))) for p in run.inputs[name]))
            sizes.setdefault(values, run)
        if len(sizes) > 1:
            found = [
                f"{len(values)} at {_at((a, v) for a in run.at.varied if (v := _axis(run.at, a)))}"
                for values, run in sizes.items()
            ]
            yield f"{name} has not the same values of {part.along} everywhere: {_some(found)}"
