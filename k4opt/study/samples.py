"""The physics events a study asks for: its samples, the points of each, and which events they are.

A point is one combination of the values of a gun (particle, energy or momentum, angles, vertex),
or one sample of files with the conditions its events were made at. All that a point is comes from
the values in the file: the name of a sample means nothing.
"""

from __future__ import annotations

import difflib
import hashlib
import itertools
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal, cast

from k4opt.ddsim import DdsimError
from k4opt.ddsim.command import CROSSING_ANGLE, managed_conflict, option_args
from k4opt.frozen import Json
from k4opt.study.document import Document
from k4opt.study.errors import Code, Place, StudyError
from k4opt.study.reading import List, Map, Raw
from k4opt.study.schema import SOURCES, seconds
from k4opt.study.values import Interval, Quantity, Value, require_unit, value_of

MASSES: Mapping[str, float] = {
    "gamma": 0.0,
    "geantino": 0.0,
    **dict.fromkeys(("e-", "e+"), 0.00051099895),
    **dict.fromkeys(("mu-", "mu+"), 0.1056583755),
    **dict.fromkeys(("pi-", "pi+"), 0.13957039),
    "pi0": 0.1349768,
    **dict.fromkeys(("kaon-", "kaon+"), 0.493677),
    **dict.fromkeys(("kaon0L", "kaon0S"), 0.497611),
    **dict.fromkeys(("proton", "anti_proton"), 0.93827208943),
    **dict.fromkeys(("neutron", "anti_neutron"), 0.93956542194),
}
"""The particles a gun fires, by their Geant4 names, and their masses in GeV."""

_COMMON_NAMES = {
    "photon": "gamma",
    "electron": "e-",
    "positron": "e+",
    "muon": "mu-",
    "antimuon": "mu+",
    "pion": "pi-, pi+ or pi0",
    "kaon": "kaon-, kaon+, kaon0L or kaon0S",
    "antiproton": "anti_proton",
    "antineutron": "anti_neutron",
}

MAX_POINTS = 100_000
"""How many points a sample may have, unless the person who starts the study allows more."""

type Vector = tuple[Quantity, Quantity, Quantity]
type Coordinate = Value | Vector
type Source = Literal["particle", "generated", "simulated", "reconstructed"]
type Stage = Literal["simulation", "reconstruction"]

_UNITS = {"energy": "GeV", "momentum": "GeV", "theta": "deg", "phi": "deg"}
_OF_GUNS = (*_UNITS, "vertex", "distribution")
_OF_FILES = ("at", "properties", "skip")
_CONDITIONS = ("particle", "sqrt_s", *_OF_GUNS)
_BEAM_SPOT = ("vertexOffset", "vertexSigma")
BEAM = (*_BEAM_SPOT, CROSSING_ANGLE)
"""Options of ddsim that change generated events."""
# what says it in a study file, for an option that k4Opt gives ddsim itself
_INSTEAD = (
    ("numberOfEvents", "how many events: events_per_point:"),
    ("skipNEvents", "leave out the first events of files: skip: in a sample"),
    ("random.", "random numbers: seed: at the top, and stream: in a sample"),
    ("compactFile", "the detector: geometry:"),
    ("inputFiles", "files of events: generated: in a sample"),
    ("gun.", "what a gun fires: the keys of the sample"),
    ("enableGun", "a gun: particle: in a sample"),
)


def _exact(number: int, unit: str) -> Quantity:
    return Quantity(Decimal(number), unit, unit)


# what a gun does unless a sample says otherwise. It says nothing about which events they are, so
# that writing it out changes none: these values never change
DEFAULTS: Mapping[str, Coordinate] = {
    "phi": Interval(_exact(0, "deg"), _exact(360, "deg")),
    "vertex": (_exact(0, "mm"), _exact(0, "mm"), _exact(0, "mm")),
}


@dataclass(frozen=True, slots=True)
class Point:
    """One point of the sample ``sample``: its ``coordinates``, by axis, and ``properties``, facts
    that only travel along. ``varied`` names the axes in which the sample has several values."""

    sample: str
    coordinates: tuple[tuple[str, Coordinate], ...]
    properties: tuple[tuple[str, Value], ...] = field(default=())
    varied: tuple[str, ...] = field(default=(), compare=False)

    def get(self, axis: str) -> Coordinate | None:
        return next((value for name, value in self.coordinates if name == axis), None)

    def __str__(self) -> str:
        there = ((axis, self.get(axis)) for axis in self.varied)
        which = ", ".join(f"{axis}: {value}" for axis, value in there if value is not None)
        return f"{self.sample}[{which}]" if which else self.sample


@dataclass(frozen=True, slots=True)
class Sample:
    """One sample: where its events come from (``source``, and ``files`` as they are written, in the
    order they are read: by name, and the files a pattern stands for in its place), its points, and
    how its events are made.

    ``events`` is the number at each point after the first ``skip``, ``None`` if the study does not
    say: of files that is all they hold, and a gun needs a number. ``simulation``
    holds the options of ddsim, and ``reconstruction`` what the study says of k4run (``None`` if
    nothing), each joined with what is given for all samples. ``timeouts`` are the seconds each
    stage may run, if the study limits it.
    """

    name: str
    place: Place
    source: Source
    files: tuple[str, ...]
    points: tuple[Point, ...]
    stream: str | None
    skip: int
    events: int | None
    simulation: Map
    reconstruction: Map | None
    timeouts: Mapping[Stage, float]


def samples_of(document: Document, most: int = MAX_POINTS) -> dict[str, Sample]:
    """The samples of ``document`` by name, each with at most ``most`` points."""
    given = document.data.get("samples")
    return (
        {name: _sample(name, document.data, most) for name in given}
        if isinstance(given, Map)
        else {}
    )


def _section(data: Map, key: str) -> Map:
    value = data.get(key)
    return value if isinstance(value, Map) else Map()


def _whole(data: Map, key: str) -> int | None:
    value = data.get(key)
    return value if isinstance(value, int) else None


def _sample(name: str, study: Map, most: int) -> Sample:
    samples = _section(study, "samples")
    given, place = _section(samples, name), samples.places[name]
    source = next(key for key in SOURCES if key in given)
    gun = source == "particle"
    for key in _OF_FILES if gun else _OF_GUNS:
        if key in given:
            message = f"samples.{name}: {key} is for {'files' if gun else 'a particle gun'}"
            one = not gun and not isinstance(given[key], Map | List)
            hint = (
                f"what the events of the files are goes under at: {{{key}: ...}}" if one else None
            )
            raise _error("sample-invalid", message, given.places[key], hint)
    done = {"simulated": ("simulation",), "reconstructed": ("simulation", "reconstruction")}
    for key in done.get(source, ()):
        if key in given:
            message = f"samples.{name}: its events are already {source}, so {key} does nothing"
            raise _error("sample-invalid", message, given.places[key])
    points = _gun_points(name, given, place, most) if gun else (_file_point(name, given),)
    files = given[source]
    if isinstance(files, List):
        for path, at in zip(files, files.places, strict=True):
            if not gun and files.count(path) > 1:
                raise _error("sample-invalid", f"samples.{name} reads {path} twice", at)
    stream = given.get("stream")
    return Sample(
        name=name,
        place=place,
        source=source,  # type: ignore[arg-type]  # one of SOURCES
        files=() if gun else tuple(sorted(map(str, files if isinstance(files, List) else [files]))),
        points=points,
        stream=stream if isinstance(stream, str) else None,
        skip=_whole(given, "skip") or 0,
        events=_whole(given, "events_per_point") or _whole(study, "events_per_point"),
        simulation=_simulation(name, source, study, given),
        reconstruction=None if source == "reconstructed" else _reconstruction(study, given),
        timeouts=_timeouts(study, given),
    )


def _error(code: Code, message: str, place: Place, hint: str | None = None) -> StudyError:
    return StudyError(code, message, place, hint)


# --- points ----------------------------------------------------------------------------------


def _file_point(name: str, given: Map) -> Point:
    at, properties = _section(given, "at"), _section(given, "properties")
    for part in (at, properties):
        if "vertex" in part:
            message = f"samples.{name}: vertex is where a gun stands, and files have none"
            raise _error("sample-invalid", message, part.places["vertex"])
    for key in properties:
        if key in _CONDITIONS:
            message = f"samples.{name}: {key} says how the events were made"
            raise _error("sample-invalid", message, properties.places[key], "it goes under at:")
        if key in at:
            message = f"samples.{name}: {key} is given under at: too"
            raise _error("sample-invalid", message, properties.places[key])
    return Point(
        name,
        tuple((key, _condition(name, key, raw, at.places[key])) for key, raw in at.items()),
        tuple((key, value_of(raw, properties.places[key])) for key, raw in properties.items()),
    )


def _condition(name: str, key: str, raw: Raw, place: Place) -> Value:
    value = value_of(raw, place)
    unit = {**_UNITS, "sqrt_s": "GeV"}.get(key)
    return value if unit is None else require_unit(value, unit, f"samples.{name}.at.{key}", place)


def _meant(particle: str) -> str:
    """A hint for ``particle``, which is none that a gun fires. Only a slip of one letter is
    guessed from the spelling: photon is most like proton."""
    if known := _COMMON_NAMES.get(particle.lower()):
        return f"write {known}"
    if close := difflib.get_close_matches(particle, MASSES, 1, 0.85):
        return f"did you mean {close[0]}?"
    return f"known: {', '.join(MASSES)}"


def _gun_points(name: str, given: Map, place: Place, most: int) -> tuple[Point, ...]:
    where = f"samples.{name}"
    if ("energy" in given) == ("momentum" in given):
        had = "has both energy and momentum" if "energy" in given else "needs energy or momentum"
        raise _error("sample-invalid", f"{where} {had}", place)
    if "theta" not in given:
        hint = "theta: a value, a list, or {min: ..., max: ...}"
        raise _error("sample-invalid", f"{where} needs theta", place, hint)
    axes: dict[str, list[Coordinate]] = {}
    for axis in ("particle", *_UNITS):
        if axis in given:
            axes[axis] = _axis(axis, where, given)
    for particle in axes["particle"]:
        if particle not in MASSES:
            at = given.places["particle"]
            hint = _meant(str(particle))
            raise _error("sample-invalid", f"unknown particle {particle}", at, hint)
    if "energy" in axes:
        _check_energies(axes, given.places["energy"])
    distribution = given.get("distribution")
    if distribution is None and any(isinstance(theta, Interval) for theta in axes["theta"]):
        message = f"{where}: theta is an interval, so say how it is filled"
        hint = "distribution: uniform (in theta), cos(theta) or eta"
        raise _error("sample-invalid", message, given.places["theta"], hint)
    _check_theta(axes["theta"], distribution == "eta", given.places["theta"])
    if "phi" in axes:
        _check_phi(axes["phi"], given.places["phi"])
    vertex = given.get("vertex")
    if isinstance(vertex, List):
        lengths = [
            _one(value_of(raw, at), "mm", f"{where}.vertex", at)
            for raw, at in zip(vertex, vertex.places, strict=True)
        ]
        axes["vertex"] = [(lengths[0], lengths[1], lengths[2])]
    count = math.prod(map(len, axes.values()))
    if count > most:
        hint = f"if that is meant: --max-points {count}"
        raise _error("points-many", f"{where} has {count:,} points, at most {most:,}", place, hint)

    varied = tuple(axis for axis, values in axes.items() if len(values) > 1)
    full = {**axes, **{axis: [value] for axis, value in DEFAULTS.items() if axis not in axes}}
    points = []
    for values in itertools.product(*full.values()):
        coordinates = dict(zip(full, values, strict=True))
        if isinstance(coordinates["theta"], Interval) and isinstance(distribution, str):
            coordinates["distribution"] = distribution
        points.append(Point(name, tuple(coordinates.items()), varied=varied))
    return tuple(points)


def _axis(axis: str, where: str, given: Map) -> list[Coordinate]:
    """The values of one axis of a gun; an interval with a step is the values it stands for."""
    raw, place = given[axis], given.places[axis]
    items: Iterable[tuple[Raw, Place]] = (
        zip(raw, raw.places, strict=True) if isinstance(raw, List) else [(raw, place)]
    )
    values: dict[Coordinate, None] = {}
    for item, at in items:
        value = value_of(item, at)
        if axis in _UNITS:
            value = require_unit(value, _UNITS[axis], f"{where}.{axis}", at)
        several = (
            value.values() if isinstance(value, Interval) and value.step is not None else (value,)
        )
        for each in several:
            if each in values:
                raise _error("sample-invalid", f"{where}.{axis} has {each} twice", at)
            low = each.min if isinstance(each, Interval) else each
            if axis in ("energy", "momentum") and isinstance(low, Quantity) and low.value <= 0:
                raise _error("sample-invalid", f"{where}.{axis} must be larger than 0", at)
            values[each] = None
    return list(values)


def _one(value: Value, unit: str, what: str, place: Place) -> Quantity:
    found = require_unit(value, unit, what, place)
    if isinstance(found, Interval):
        raise _error("value-invalid", f"{what} takes one value, got {found}", place)
    return found


def _check_energies(axes: Mapping[str, list[Coordinate]], place: Place) -> None:
    """ddsim fires a particle by its momentum, so an energy has to be one the particle can have,
    and an interval of energies is not filled evenly."""
    for particle, energy in itertools.product(axes["particle"], axes["energy"]):
        mass = MASSES[str(particle)]
        if mass and isinstance(energy, Interval):
            message = f"an interval of energy is not possible for {particle}"
            hint = "ddsim fills it evenly in momentum: write momentum: {min: ..., max: ...}"
            raise _error("sample-invalid", message, place, hint)
        if isinstance(energy, Quantity) and energy.to("GeV") <= mass:
            message = (
                f"energy is the total energy, and {energy} is not above the mass of {particle}"
            )
            raise _error("sample-invalid", message, place, f"it is {mass:.6g} GeV")


def _check_theta(thetas: Iterable[Coordinate], eta: bool, place: Place) -> None:
    for theta in thetas:
        ends = (theta.min, theta.max) if isinstance(theta, Interval) else (theta,)
        for end in ends:
            assert isinstance(end, Quantity)  # as _axis made them
            degrees = end.to("deg")
            if not 0 <= degrees <= 180:
                raise _error(
                    "sample-invalid", f"theta goes from 0 deg to 180 deg, got {end}", place
                )
            if eta and len(ends) == 2 and not 0 < degrees < 180:
                message = f"eta has no limit at theta {end}, so it cannot be filled evenly"
                raise _error("sample-invalid", message, place)


def _check_phi(phis: Iterable[Coordinate], place: Place) -> None:
    directions: dict[float, Quantity] = {}
    for phi in phis:
        if isinstance(phi, Interval):
            if phi.max.to("deg") - phi.min.to("deg") > 360 + 1e-9:
                raise _error("sample-invalid", f"phi {phi} is more than a full circle", place)
        elif isinstance(phi, Quantity):
            same = directions.setdefault(round(phi.to("deg") % 360, 9) % 360, phi)
            if same is not phi:
                raise _error("sample-invalid", f"phi {same} and {phi} are one direction", place)


# --- how the events are made -------------------------------------------------------------------


def _over(everyone: Map, own: Map) -> Map:
    """What one sample has: what all are given, with its own over it. ``null`` leaves one out."""
    result = Map()
    for given in (everyone, own):
        for key, value in given.items():
            result.put(key, value, given.places[key])
    for key in [key for key, value in result.items() if value is None]:
        del result[key], result.places[key]
    return result


def _simulation(name: str, source: str, study: Map, sample: Map) -> Map:
    everyone = _section(_section(study, "simulation"), "with")
    for key in BEAM:
        if key in everyone:
            hint = (
                "for generated events, put it under simulation: of their sample; a gun has vertex:"
            )
            raise _error("option-refused", f"{key} changes the events", everyone.places[key], hint)
    options = _over(everyone, _section(_section(sample, "simulation"), "with"))
    if source in ("simulated", "reconstructed"):
        return Map()  # they are what they are
    for key, value in options.items():
        at = options.places[key]
        if key in BEAM:
            if source != "generated":
                message = f"samples.{name}: {key} changes the events; a gun has vertex:"
                raise _error("option-refused", message, at)
            if key in _BEAM_SPOT:
                if not (
                    isinstance(value, List) and len(value) == 4 and all(map(_is_number, value))
                ):
                    message = f"{key} takes four numbers, [x, y, z, t] in mm and ns"
                    raise _error("option-refused", message, at)
                continue
        check_free(key, at)
        try:
            option_args({key: "file" if isinstance(value, Map) else cast(Json, value)})
        except DdsimError as exc:
            raise _error("option-refused", str(exc), at) from None
    return options


def check_free(key: str, at: Place) -> None:
    """Raise if a study cannot give ddsim's option ``key``, written at ``at``."""
    if key.startswith("ui."):
        message = f"{key} runs commands of Geant4, which can change anything k4Opt sets"
        raise _error("option-refused", message, at)
    if key == "skipNEvents" or managed_conflict(f"--{key}"):
        message = f"{key} is an option that k4Opt sets itself"
        raise _error("option-refused", message, at, _instead(key))


def _instead(key: str) -> str | None:
    """What a study says in place of ``key``, an option of ddsim or the beginning of one."""
    for option, text in _INSTEAD:
        if key.startswith(option) or option.startswith(key):
            return text
    return None


def _is_number(value: Raw) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _reconstruction(study: Map, sample: Map) -> Map | None:
    everyone, own = _section(study, "reconstruction"), _section(sample, "reconstruction")
    if own.get("use") not in (None, everyone.get("use")):
        everyone = Map()  # another job: nothing given for the first is meant for it
    result = _over(everyone, own)
    if "timeout" in result:  # how long it may take, which is no part of the job
        del result["timeout"], result.places["timeout"]
    if "with" in result:
        options = _over(_section(everyone, "with"), _section(own, "with"))
        result.put("with", options, result.places["with"])
    return result or None


def _timeouts(study: Map, sample: Map) -> dict[Stage, float]:
    """How long each stage of ``sample`` may run: its own limit, else the one of all samples (of a
    reconstruction, only for the same job)."""
    found: dict[Stage, float] = {}
    for stage in ("simulation", "reconstruction"):
        own, everyone = _section(sample, stage), _section(study, stage)
        if own.get("use") not in (None, everyone.get("use")):
            everyone = Map()  # another job, as in _reconstruction
        given = own.get("timeout")
        if (limit := seconds(everyone.get("timeout") if given is None else given)) is not None:
            found[stage] = limit
    return found


# --- which events they are -----------------------------------------------------------------------


def identity(sample: Sample, point: Point) -> tuple[str, ...]:
    """Which events a point asks for, but for the study's seed: its stream and its gun, or the
    files as they are written and the first event read of them. Not the name of the sample, and
    nothing else of the study.

    The first event is part of it because the events of a job are numbered from 0: without it, two
    blocks of one file would be simulated with the same random numbers.
    """
    stream = f"stream={sample.stream}" if sample.stream else ""
    if sample.source != "particle":
        first = (f"first={sample.skip}",) if sample.skip else ()
        return (stream, *first, *(f"{sample.source}={path}" for path in sample.files))
    written = {
        axis: _canonical(value) for axis, value in point.coordinates if value != DEFAULTS.get(axis)
    }
    return (stream, *(f"{axis}={written[axis]}" for axis in sorted(written)))


def _canonical(value: Coordinate) -> str:
    if isinstance(value, tuple):
        return ", ".join(map(_canonical, value))
    if isinstance(value, Interval):
        return f"{_canonical(value.min)}..{_canonical(value.max)}"
    return value.canonical() if isinstance(value, Quantity) else str(value)


def random_seed(seed: int, events: tuple[str, ...], stage: Stage, use: str) -> int:
    """The seed of ``stage`` for the events ``events`` (:func:`identity`) in a study of ``seed``:
    from 1 to 2^31 - 1, which ddsim and k4run take. ``use`` says what the events are for
    (``search``, ``confirm 1``, ...), so that each use has events of its own."""
    text = "\n".join((str(seed), *events, stage, use))
    return int.from_bytes(hashlib.sha256(text.encode()).digest()[:8]) % (2**31 - 1) + 1


def check_events(samples: Mapping[str, Sample], used: Iterable[Point], blocks: int = 1) -> None:
    """Raise :class:`StudyError` if two samples ask for the same events at the points ``used``
    without saying so. Of files, ``blocks`` times ``events`` are read. What only the number of
    events in each file tells, or a pattern and the names it stands for, is compared when the files
    are opened, not here."""
    guns: dict[tuple[str, ...], Point] = {}
    files: dict[str, Sample] = {}
    for point in used:
        sample = samples[point.sample]
        if sample.source == "particle":
            if sample.stream:
                continue  # the same stream twice says that the same events are meant
            first = guns.setdefault(identity(sample, point), point)
            if first.sample != point.sample:
                taken = {each.stream for each in samples.values()}
                names = (f"{sample.name}{more}" for more in ("", *(f"_{i}" for i in range(2, 99))))
                stream = next(name for name in names if name not in taken)
                raise _same_events(
                    samples[first.sample],
                    sample,
                    _which(point),
                    f"give {sample.name} a stream of its own, stream: {stream}",
                )
            continue
        if sample.name in files:
            continue
        for other in files.values():
            named = sample.stream is not None and sample.stream == other.stream
            if not named and (shared := _shared(sample, other, blocks)):
                more = f" and {len(shared) - 3} more" if len(shared) > 3 else ""
                which = f"in {', '.join(shared[:3])}{more}"
                raise _same_events(other, sample, which, _other_files(other, sample, blocks))
        files[sample.name] = sample


def _which(point: Point) -> str:
    shown = []
    for axis, value in point.coordinates:
        if value != DEFAULTS.get(axis):
            text = f"[{', '.join(map(str, value))}]" if isinstance(value, tuple) else str(value)
            shown.append(f"{axis}: {text}")
    return f"at {', '.join(shown)}"


def _shared(one: Sample, other: Sample, blocks: int) -> list[str]:
    """Files of which both read the same events. Only what is certain unopened: the first file if
    both start with it, the last if both read to its end, and all of a list that is the same."""
    if one.files == other.files:
        overlap = one.skip < _end(other, blocks) and other.skip < _end(one, blocks)
        return list(one.files) if overlap else []
    if one.events is None and other.events is None:
        if not (one.skip or other.skip):
            return [path for path in one.files if path in other.files]
        return [one.files[-1]] if one.files[-1] == other.files[-1] else []
    for reader, second in ((one, other), (other, one)):
        if not reader.skip and reader.events is None and set(second.files) <= set(reader.files):
            return list(second.files)
    first = one.files[0] == other.files[0] and not (one.skip or other.skip)
    return [one.files[0]] if first else []


def _end(sample: Sample, blocks: int) -> float:
    return math.inf if sample.events is None else sample.skip + sample.events * blocks


def _other_files(first: Sample, second: Sample, blocks: int) -> str:
    """What makes ``second`` read other events than ``first``."""
    if first.files != second.files:
        return "give each files of its own"
    if first.events is None:
        return (
            f"give {first.name} events_per_point:, for now it reads all, and {second.name} a skip: "
            "beyond them"
        )
    why = f", because the confirmations of {first.name} read that far" if blocks > 1 else ""
    return f"give {second.name} skip: {_end(first, blocks)}{why}"


def _same_events(first: Sample, second: Sample, which: str, own: str) -> StudyError:
    message = f"{first.name} and {second.name} ask for the same events {which}"
    hint = f"independent events: {own}\n    the same events on purpose: give both the same stream"
    return StudyError("events-shared", message, second.place, hint)
