"""What a measurement receives and returns: samples of events, values with uncertainties, bins."""

from __future__ import annotations

import math
import operator
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from types import MappingProxyType
from typing import Any, Self, cast

from k4opt.edm4hep import FileEvents
from k4opt.study.errors import Place, StudyError
from k4opt.study.reading import List, Map, Raw
from k4opt.study.samples import MASSES, Coordinate, Point
from k4opt.study.values import NUMBER, UNITS, Quantity, require_unit, value_of
from k4opt.study.values import Interval as Span
from k4opt.study.values import Value as Value_

NOWHERE = Place("", 0, 0)
"""The place of a value that Python code gave, not a file."""


@dataclass(frozen=True, slots=True)
class Interval:
    """From ``min`` to ``max``, as numbers in the unit that was asked for."""

    min: float
    max: float


class Bins(tuple[Interval, ...]):
    """Neighboring intervals, which a study writes as their edges."""

    __slots__ = ()


def raw_of(value: Any) -> Raw:
    """``value``, given in Python as a study file writes it, as if it came from one."""
    if hasattr(value, "tolist"):  # a number or an array of numpy
        value = value.tolist()
    if isinstance(value, dict):
        mapping = Map()
        for key, item in value.items():
            mapping.put(str(key), raw_of(item), NOWHERE)
        return mapping
    if isinstance(value, list | tuple):
        items = List()
        for item in value:
            items.put(raw_of(item), NOWHERE)
        return items
    if isinstance(value, float) and not math.isfinite(value):
        raise TypeError(f"{value} is no value")
    if isinstance(value, bool | int | float | str) or value is None:
        return value
    raise TypeError(f"write it as in a study file, such as '10 GeV', got {value!r}")


class _Located:
    """Something measured or simulated at a point: the values of its axes, by name."""

    __slots__ = ()

    def _axes(self) -> tuple[tuple[str, Coordinate], ...]:
        raise NotImplementedError

    def at(self, axis: str, unit: str = "1") -> Any:
        """The value of ``axis`` in ``unit``: a number, or a text such as the particle. The energy
        and the momentum of a gun follow from each other."""
        value = self._value(axis)
        if isinstance(value, Span):
            raise TypeError(f"{axis} is an interval, {value}: use interval({axis!r}, {unit!r})")
        if isinstance(value, tuple):
            raise TypeError(f"{axis} is {', '.join(map(str, value))}, not one value")
        if isinstance(value, Quantity):
            return _number(value, axis, unit)
        if unit != "1":
            raise TypeError(f"{axis} is {value}, which has no unit")
        return value

    def interval(self, axis: str, unit: str = "1") -> Interval:
        """Both ends of ``axis`` in ``unit``; the same number twice if it is one value."""
        value = self._value(axis)
        if isinstance(value, Span):
            return Interval(_number(value.min, axis, unit), _number(value.max, axis, unit))
        number = self.at(axis, unit)
        if not isinstance(number, float):
            raise TypeError(f"{axis} is {number}, not an interval")
        return Interval(number, number)

    def _value(self, axis: str) -> Coordinate:
        axes = dict(self._axes())
        if axis in axes:
            return axes[axis]
        other = {"energy": "momentum", "momentum": "energy"}.get(axis)
        mass = MASSES.get(str(axes.get("particle")))
        if other in axes and mass is not None:
            given, square = axes[other], mass**2 if axis == "energy" else -(mass**2)
            if isinstance(given, Span):
                return Span(_shifted(given.min, square), _shifted(given.max, square))
            if isinstance(given, Quantity):
                return _shifted(given, square)
        more = f"; it follows from {other} for a known particle" if other in axes else ""
        raise KeyError(f"no {axis}; there is {', '.join(axes) or 'nothing'}{more}")


def _shifted(value: Quantity, square: float) -> Quantity:
    """The energy for a momentum, or the momentum for an energy: ``square`` is the squared mass, or
    minus that."""
    result = value.to("GeV") ** 2 + square
    if result < 0:
        raise ValueError(f"an energy of {value} is below the mass")
    return cast(Quantity, _parsed(f"{math.sqrt(result)!r} GeV"))


def _number(value: Quantity, axis: str, unit: str) -> float:
    if unit == NUMBER != value.unit:
        raise TypeError(f"{axis} is {value}: say in which unit, at({axis!r}, {value.written!r})")
    try:
        require_unit(value, unit, axis, NOWHERE)
        return value.to(unit)
    except StudyError as exc:
        raise TypeError(exc.without_place()) from None
    except KeyError:
        raise TypeError(f"{axis}: unknown unit {unit}") from None


def _parsed(value: object) -> Value_:
    try:
        return value_of(raw_of(value), NOWHERE)
    except StudyError as exc:
        raise ValueError(exc.without_place()) from None


def _axes_of(values: Mapping[str, object]) -> tuple[tuple[str, Coordinate], ...]:
    """The axes of one point, written as in a study."""
    axes: list[tuple[str, Coordinate]] = []
    for axis, value in values.items():
        if axis == "vertex" and isinstance(value, list | tuple) and len(value) == 3:
            lengths = (each if isinstance(each, Quantity) else _parsed(each) for each in value)
            axes.append((axis, tuple(lengths)))  # type: ignore[arg-type]
        elif isinstance(value, list | tuple):
            raise TypeError(f"{axis} takes one value: this is one point, not several")
        else:
            axes.append((axis, value if isinstance(value, Quantity | Span) else _parsed(value)))
    return tuple(axes)


class Sample(_Located):
    """The events of one point. ``values`` are its axes and properties, written as in a study::

        Sample(events, energy="10 GeV", particle="gamma")

    ``files`` holds the files of exactly these events, for a class that opens them itself.
    """

    __slots__ = ("_events", "_of", "_values", "files", "name")

    def __init__(
        self,
        events: Iterable[Any] = (),
        name: str = "sample",
        files: str | Path | Sequence[str | Path] = (),
        **values: object,
    ) -> None:
        self.name = name
        if isinstance(events, str | Path):
            raise TypeError(f"takes events, got {str(events)!r}; a file is files={str(events)!r}")
        self.files = tuple(map(Path, [files] if isinstance(files, str | Path) else files))
        self._events = events if isinstance(events, Sequence) else list(events)
        self._values = _axes_of(values)
        self._of: Sample | None = None  # the sample it reads with a class's collections

    @classmethod
    def read(
        cls, files: str | Path | Sequence[str | Path], name: str = "sample", **values: object
    ) -> Sample:
        """The events of EDM4hep ``files``, which a class reads with its own collections::

        Hits(photons=Sample.read("photons.edm4hep.root", energy="10 GeV"), hits="ECal")()
        """
        given = [files] if isinstance(files, str | Path) else files
        if remote := next((each for each in given if "://" in str(each)), None):
            raise ValueError(f"Sample.read takes paths, not {remote}: copy it with xrdcp")
        paths = [Path(each) for each in given]
        for path in paths:
            if not path.is_file():
                raise FileNotFoundError(f"no file {path}")
        sample = cls(FileEvents(paths), name, paths)
        sample._values = _axes_of(values)
        return sample

    def __iter__(self) -> Iterator[Any]:
        return iter(self._events)

    def __len__(self) -> int:
        return len(self._events)

    def __repr__(self) -> str:
        return f"<{self.name}: {len(self)} events>"

    def __eq__(self, other: object) -> bool:  # a curve may be keyed by either
        return isinstance(other, Sample) and _first(self) is _first(other)

    def __hash__(self) -> int:
        return object.__hash__(_first(self))

    def _axes(self) -> tuple[tuple[str, Coordinate], ...]:
        return self._values


def reading(sample: Sample, collections: Mapping[str, tuple[list[str], str]]) -> Sample:
    """``sample``, whose events of files are read with ``collections``: by attribute, the names of
    the collections and their type. A sample of other events stays as it is. The sample read is
    equal to ``sample``, so that the engine finds the entries of a curve the class keys by it."""
    if not isinstance(sample._events, FileEvents):
        return sample
    found = Sample(sample._events.reading(collections), sample.name, sample.files)
    found._values, found._of = sample._values, _first(sample)
    return found


def _first(sample: Sample) -> Sample:
    """The sample that ``sample`` reads with a class's collections, or itself."""
    return sample if sample._of is None else sample._of


def sample_of(
    name: str, axes: Mapping[str, object], events: Sequence[Any], files: Sequence[Path]
) -> Sample:
    """The ``events`` of a sample at ``axes``, written as in a study."""
    sample = Sample(events, name, files)
    sample._values = _axes_of(axes)
    return sample


def value_of_point(
    axes: Mapping[str, object],
    value: float | None,
    uncertainty: float | None = None,
    entries: int | None = None,
    why: str = "",
    files: Mapping[str, Path] = MappingProxyType({}),
) -> Value:
    """A value that was measured at ``axes``, written as in a study, with the ``files`` that were
    written with it."""
    return Value(value, uncertainty, entries, why, axes, files)


def converted(number: float, unit: str, to: str) -> float:
    """``number`` of ``unit`` in the unit ``to``, one of the same kind; units that k4Opt does not
    know are the same one."""
    if unit == to:
        return number
    base, exponent = UNITS[unit]
    return Quantity(Decimal(repr(float(number))).scaleb(exponent), base, unit).to(to)


def sample_at(point: Point, events: Sequence[Any] = (), files: Sequence[Path] = ()) -> Sample:
    """The ``events`` of ``point`` of a study, as a class receives them."""
    sample = Sample(events, point.sample, files)
    sample._values = (*point.coordinates, *point.properties)
    return sample


@dataclass(frozen=True, slots=True)
class Value(_Located):
    """A number and its uncertainty (one standard deviation), if it has one.

    ``entries`` counts what it was made of. ``value`` is ``None`` if it could not be measured, for
    the reason ``why``. A value read from another measurement knows at which point it was measured
    (:meth:`at`); a test says it with ``axes={"theta": "20 deg"}``. Its ``files`` are those that
    measurement wrote with it, by the name of their :class:`Artifact`; a test gives them with
    ``files={"histogram": "h.json"}``.
    """

    value: Any  # a float, or None: never None in what a class is given
    uncertainty: float | None = None
    entries: int | None = None
    why: str = ""
    axes: Mapping[str, object] = field(default_factory=dict, repr=False, compare=False)
    files: Mapping[str, Path] = field(default_factory=dict, repr=False, compare=False)
    _at: tuple[tuple[str, Coordinate], ...] = field(init=False)

    def __post_init__(self) -> None:
        for name in ("value", "uncertainty"):
            number = getattr(self, name)
            if number is None:
                continue
            if isinstance(number, str):
                raise TypeError(f"the {name} is the text {number!r}, not a number")
            number = float(number)
            if not math.isfinite(number):
                raise ValueError(f"the {name} is {number}; for no result: Value.missing(why)")
            object.__setattr__(self, name, number)
        if self.entries is not None:
            object.__setattr__(self, "entries", operator.index(self.entries))
        if self.uncertainty is not None and self.uncertainty < 0:
            raise ValueError(f"the uncertainty is {self.uncertainty}, below 0")
        if self.value is None and not self.why:
            raise ValueError("a value that is missing says why: Value.missing(why)")
        if self.value is None and self.uncertainty is not None:
            raise ValueError("a value that is missing has no uncertainty")
        object.__setattr__(self, "_at", _axes_of(self.axes))
        files = {str(name): Path(path) for name, path in self.files.items()}
        object.__setattr__(self, "files", MappingProxyType(files))

    @classmethod
    def missing(cls, why: str) -> Self:
        """No value, for the reason ``why``."""
        return cls(None, why=why)

    @classmethod
    def mean(cls, numbers: Iterable[Any]) -> Self:
        """The mean of ``numbers`` and its standard error."""
        found = [float(number) for number in numbers]
        count = len(found)
        if not count:
            return cls.missing("nothing to average")
        mean = math.fsum(found) / count
        if count == 1:
            return cls(mean, None, 1)
        variance = math.fsum((number - mean) ** 2 for number in found) / (count - 1)
        return cls(mean, math.sqrt(variance / count), count)

    @classmethod
    def fraction(cls, passed: Iterable[object]) -> Self:
        """The share of ``passed`` that is true. The uncertainty is the standard deviation of the
        Beta distribution with a flat prior, which is not 0 when all or none passed."""
        found = list(passed)
        if any(each not in (0, 1) for each in found):
            raise ValueError("a fraction is made of true and false, one for each entry")
        count, true = len(found), sum(map(bool, found))
        if not count:
            return cls.missing("nothing to count")
        a, b = true + 1, count - true + 1
        spread = math.sqrt(a * b / ((a + b) ** 2 * (a + b + 1)))
        return cls(true / count, spread, count)

    def _axes(self) -> tuple[tuple[str, Coordinate], ...]:
        return self._at
