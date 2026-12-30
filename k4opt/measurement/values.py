"""What a measurement receives and returns: samples of events, values with uncertainties, bins."""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Self

from k4opt.study.errors import Place, StudyError
from k4opt.study.reading import List, Map, Raw
from k4opt.study.samples import MASSES, Coordinate
from k4opt.study.values import Interval as Span
from k4opt.study.values import Quantity, require_unit, value_of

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


def raw_of(value: object) -> Raw:
    """``value``, given in Python as a study file writes it, as if it came from one."""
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
        return _number(value, axis, unit) if isinstance(value, Quantity) else value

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
            given = axes[other]
            if isinstance(given, Span):
                raise TypeError(f"{axis} is not one value: the sample has {other} {given}")
            if isinstance(given, Quantity):
                sign = 1 if axis == "energy" else -1
                number = math.sqrt(given.to("GeV") ** 2 + sign * mass**2)
                return _parsed(f"{number!r} GeV")
        raise KeyError(f"no {axis}; there is {', '.join(axes) or 'nothing'}")


def _number(value: Quantity, axis: str, unit: str) -> float:
    try:
        require_unit(value, unit, axis, NOWHERE)
        return value.to(unit)
    except StudyError as exc:
        raise TypeError(exc.without_place()) from None
    except KeyError:
        raise TypeError(f"{axis}: unknown unit {unit}") from None


def _parsed(value: object) -> Coordinate:
    raw = raw_of(value)
    try:
        if isinstance(raw, List):
            x, y, z = (value_of(item, NOWHERE) for item in raw)
            if isinstance(x, Quantity) and isinstance(y, Quantity) and isinstance(z, Quantity):
                return (x, y, z)
        return value_of(raw, NOWHERE)
    except StudyError as exc:
        raise ValueError(exc.without_place()) from None


class Sample(_Located):
    """The events of one point. ``values`` are its axes and properties, written as in a study::

        Sample(events, energy="10 GeV", particle="gamma")

    ``files`` holds the files of exactly these events, for a class that opens them itself.
    """

    __slots__ = ("_events", "_values", "files", "name")

    def __init__(
        self,
        events: Iterable[Any] = (),
        name: str = "sample",
        files: Sequence[str | Path] = (),
        **values: object,
    ) -> None:
        self.name = name
        self.files = tuple(map(Path, files))
        self._events = events if isinstance(events, Sequence) else list(events)
        self._values = tuple((axis, _parsed(value)) for axis, value in values.items())

    def __iter__(self) -> Iterator[Any]:
        return iter(self._events)

    def __len__(self) -> int:
        return len(self._events)

    def __repr__(self) -> str:
        return f"<{self.name}: {len(self)} events>"

    def _axes(self) -> tuple[tuple[str, Coordinate], ...]:
        return self._values


@dataclass(frozen=True, slots=True)
class Value(_Located):
    """A number and its uncertainty (one standard deviation), if it has one.

    ``entries`` counts what it was made of. ``value`` is ``None`` if it could not be measured, for
    the reason ``why``. A value read from another measurement knows at which point it was measured
    (:meth:`at`).
    """

    value: Any  # a float, or None: never None in what a class is given
    uncertainty: float | None = None
    entries: int | None = None
    why: str = ""
    axes: tuple[tuple[str, Coordinate], ...] = ()

    def __post_init__(self) -> None:
        for name in ("value", "uncertainty"):
            number = getattr(self, name)
            if number is None:
                continue
            number = float(number)
            if not math.isfinite(number):
                raise ValueError(f"the {name} is {number}; for no result: Value.missing(why)")
            object.__setattr__(self, name, number)
        if self.uncertainty is not None and self.uncertainty < 0:
            raise ValueError(f"the uncertainty is {self.uncertainty}, below 0")
        if self.value is None and not self.why:
            raise ValueError("a value that is missing says why: Value.missing(why)")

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
        found = [bool(each) for each in passed]
        count = len(found)
        if not count:
            return cls.missing("nothing to count")
        a, b = sum(found) + 1, count - sum(found) + 1
        spread = math.sqrt(a * b / ((a + b) ** 2 * (a + b + 1)))
        return cls(sum(found) / count, spread, count)

    def _axes(self) -> tuple[tuple[str, Coordinate], ...]:
        return self.axes
