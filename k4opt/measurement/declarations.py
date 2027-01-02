"""What a class says of itself: its inputs, settings and metrics, as attributes of the class.

Type checkers see each as what it is in ``measure``: a collection is its name, events are a sample
(or a list of samples, if several are combined), and a setting has the type it is written with.
"""

from __future__ import annotations

import copy
from itertools import pairwise
from typing import Any, Literal, Self, get_args, get_origin, overload

from k4opt.measurement.values import NOWHERE, Bins, Interval, Sample, Value, raw_of
from k4opt.study.errors import Place, StudyError
from k4opt.study.reading import List, Map, Raw
from k4opt.study.schema import shown
from k4opt.study.values import NUMBER, UNITS, Quantity, require_unit, value_of
from k4opt.study.values import Interval as Span

type Stage = Literal["simulation", "reconstruction"]

NEEDED: Any = object()
"""The default of a setting that a study has to give."""


class Part:
    """An attribute of a class that k4Opt reads. Each class that has it gets a copy of its own
    (:meth:`named`), so that one declaration can serve several classes."""

    name = ""

    def named(self, name: str) -> Self:
        part = copy.copy(self)
        part.name = name
        return part


class Collection(Part):
    """A collection of EDM4hep objects of type ``type`` (``Link<Track,MCParticle>`` for a link).
    The study gives its name, or a list of names that are read one after the other."""

    def __init__(self, type: str, default: str | None = None) -> None:
        self.type, self.default = type, default

    @overload
    def __get__(self, instance: None, owner: type) -> Self: ...
    @overload
    def __get__(self, instance: object, owner: type) -> str | list[str]: ...
    def __get__(self, instance: object, owner: type) -> Self | str | list[str]:
        return self


class Input[T](Part):
    """What a class measures: one point, or, with ``along``, all points along that axis at once.

    One input of a class leads: the class is measured once for each of its points. The others say
    ``follows=True`` and supply what belongs to the same point.
    """

    along: str | None
    follows: bool
    min_points: int

    def _set(self, along: str | None, follows: bool, min_points: int) -> None:
        if min_points < 1:
            raise TypeError(f"min_points is at least 1, got {min_points}")
        if min_points > 1 and along is None:
            raise TypeError("min_points counts the points along an axis, so it needs along=")
        self.along, self.follows, self.min_points = along, follows, min_points

    @overload
    def __get__(self, instance: None, owner: type) -> Self: ...
    @overload
    def __get__(self, instance: object, owner: type) -> T: ...
    def __get__(self, instance: object, owner: type) -> Self | T:
        return self


class Events[T](Input[T]):
    """Events of ``stage`` with these collections of the class. ``min_events`` is the smallest
    number that can give a result."""

    collections: tuple[str, ...] = ()
    """The names of the collections, set by the class."""

    @overload
    def __init__(
        self: Events[Sample],
        stage: Stage,
        *collections: Collection,
        along: None = None,
        follows: bool = False,
        min_events: int = 1,
    ) -> None: ...
    @overload
    def __init__(
        self: Events[list[Sample]],
        stage: Stage,
        *collections: Collection,
        along: str,
        follows: bool = False,
        min_points: int = 1,
        min_events: int = 1,
    ) -> None: ...
    def __init__(
        self,
        stage: Stage,
        *collections: Collection,
        along: str | None = None,
        follows: bool = False,
        min_points: int = 1,
        min_events: int = 1,
    ) -> None:
        if stage not in ("simulation", "reconstruction"):
            raise TypeError(f"events are of 'simulation' or 'reconstruction', got {stage!r}")
        for collection in collections:
            if not isinstance(collection, Collection):
                raise TypeError(
                    f"events take Collection attributes of the class, got {collection!r}"
                )
        if min_events < 1:
            raise TypeError(f"min_events is at least 1, got {min_events}")
        self.stage, self.given, self.min_events = stage, collections, min_events
        self._set(along, follows, min_points)


class Results[T](Input[T]):
    """Results of other measurements, converted to ``unit``. Without one, all must have the same."""

    @overload
    def __init__(
        self: Results[Value], unit: str | None = None, *, along: None = None, follows: bool = False
    ) -> None: ...
    @overload
    def __init__(
        self: Results[list[Value]],
        unit: str | None = None,
        *,
        along: str,
        follows: bool = False,
        min_points: int = 1,
    ) -> None: ...
    def __init__(
        self,
        unit: str | None = None,
        *,
        along: str | None = None,
        follows: bool = False,
        min_points: int = 1,
    ) -> None:
        self.unit = unit
        self._set(along, follows, min_points)


class Geometry(Part):
    """The description of the detector."""

    def __get__(self, instance: object, owner: type) -> Any:
        return self


class Metric(Part):
    """A number that the class measures, in ``unit``, or in the unit of the :class:`Results` given
    in its place. With ``along`` it is a curve: one value for each entry of an input combined
    along that axis, or of the list or :class:`Bins` setting of that name."""

    def __init__(
        self, unit: str | Results[Any], text: str = "", *, along: str | None = None
    ) -> None:
        if not isinstance(unit, Results) and (not isinstance(unit, str) or not unit.strip()):
            raise TypeError("a metric needs a unit, '1' for a number without one")
        self.given, self.text, self.along = unit, text, along
        self.unit = unit if isinstance(unit, str) else ""
        self.unit_of: str | None = None  # the input whose unit it has, set by the class


class Artifact(Part):
    """A file that the class writes into ``self.workdir``, such as a histogram."""

    def __init__(self, text: str = "") -> None:
        self.text = text


class SettingPart(Part):
    """A setting. ``type`` is set by the class that declares it."""

    type: Any = None

    def __init__(
        self, unit: str | None, text: str, default: object, min: object, max: object
    ) -> None:
        if unit is not None and unit not in UNITS:
            raise TypeError(f"unknown unit {unit!r}; known: {', '.join(UNITS)}")
        self.unit = NUMBER if unit is None else unit
        self.goes_on = unit is None
        self.text, self.default, self.min, self.max = text, default, min, max

    def over(self, before: SettingPart) -> SettingPart:
        """What this says over the setting ``before`` of a parent class: without a unit, it changes
        only what it names."""
        if not self.goes_on:
            return self
        part = before.named(self.name)
        part.text = self.text or before.text
        for key in ("min", "max"):
            if getattr(self, key) is not None:
                setattr(part, key, getattr(self, key))
        if self.default is not NEEDED:
            part.default = self.default
        return part

    def prepare(self, kind: object) -> None:
        """Set the type and check that default and limits fit it."""
        number = _numbers(kind)
        if self.unit != NUMBER and not number:
            raise TypeError(f"{self.name} is {_kind_name(kind)}, which has no unit")
        self.type = kind
        for key in ("default", "min", "max"):
            setattr(self, key, _bare(getattr(self, key)))
        bounds = [self._bound(each) for each in (self.min, self.max) if each is not None]
        if bounds and not number:
            raise TypeError(f"{self.name} is {_kind_name(kind)}, which has no min or max")
        if len(bounds) == 2 and bounds[0] > bounds[1]:
            raise TypeError(f"{self.name}: min {self.min} is above max {self.max}")
        if self.default is not NEEDED:
            self.convert(raw_of(self.default), NOWHERE)

    def convert(self, raw: Raw, place: Place) -> Any:
        """``raw``, written at ``place`` as a study writes it, as ``measure`` receives it."""
        return self._convert(raw, self.type, place)

    def _bound(self, bound: object) -> float:
        # 0 is the same in every unit
        return 0.0 if bound == 0 else self._quantity(raw_of(bound), NOWHERE)

    def _quantity(self, raw: Raw, place: Place) -> float:
        value = require_unit(value_of(raw, place), self.unit, self.name, place)
        if isinstance(value, Quantity):
            return value.to(self.unit)
        raise StudyError("value-invalid", f"{self.name} takes one value, got {value}", place)

    def _limited(self, raw: Raw, place: Place) -> float:
        number = self._quantity(raw, place)
        for bound, word, sign in ((self.min, "at least", 1), (self.max, "at most", -1)):
            if bound is not None and sign * (number - self._bound(bound)) < 0:
                message = f"{self.name} must be {word} {bound}, got {shown(raw)}"
                raise StudyError("value-invalid", message, place)
        return number

    def _convert(self, raw: Raw, kind: object, place: Place) -> Any:
        if kind is float:
            return self._limited(raw, place)
        if kind is int:
            number = self._limited(raw, place)
            if not number.is_integer():
                raise self._wrong("a whole number", raw, place)
            return raw if isinstance(raw, int) else int(number)  # a float holds only 53 bits
        if kind is bool or kind is str:
            if not isinstance(raw, bool if kind is bool else str):
                raise self._wrong("true or false" if kind is bool else "a text", raw, place)
            return raw
        if kind is Interval:
            value = require_unit(value_of(raw, place), self.unit, self.name, place)
            if not isinstance(value, Span) or value.step is not None:
                raise self._wrong("{min: ..., max: ...}", raw, place)
            assert isinstance(raw, Map)  # as it is an interval
            low, high = (self._limited(raw[end], raw.places[end]) for end in ("min", "max"))
            return Interval(low, high)
        items = raw if isinstance(raw, List) else None
        if kind is Bins:
            if items is None or len(items) < 2:
                raise self._wrong("a list of bin edges", raw, place)
            edges = [self._limited(x, at) for x, at in zip(items, items.places, strict=True)]
            if any(low >= high for low, high in pairwise(edges)):
                raise self._wrong("bin edges in rising order", raw, place)
            return Bins(Interval(a, b) for a, b in pairwise(edges))
        (each,) = get_args(kind)
        if items is None:
            return [self._convert(raw, each, place)]
        return [self._convert(x, each, at) for x, at in zip(items, items.places, strict=True)]

    def _wrong(self, wanted: str, raw: Raw, place: Place) -> StudyError:
        return StudyError("value-invalid", f"{self.name} takes {wanted}, got {shown(raw)}", place)


def _bare(value: Any) -> Any:
    """``value`` without the types of numpy."""
    if hasattr(value, "tolist"):
        return value.tolist()
    if isinstance(value, dict):
        return {key: _bare(each) for key, each in value.items()}
    return [_bare(each) for each in value] if isinstance(value, list | tuple) else value


def _numbers(kind: object) -> bool:
    """Whether a setting of type ``kind`` holds numbers; raises for a type that none has."""
    if kind in (float, int, Interval, Bins):
        return True
    if kind in (bool, str):
        return False
    if get_origin(kind) is list and len(get_args(kind)) == 1:
        return _numbers(get_args(kind)[0])
    raise TypeError(
        f"a setting is float, int, str, bool, Interval, Bins or a list of these, not {kind}"
    )


def _kind_name(kind: object) -> str:
    return kind.__name__ if isinstance(kind, type) and get_origin(kind) is None else str(kind)


def Setting(  # noqa: N802  (a type checker lets a function return what the annotation says)
    unit: str | None = None,
    text: str = "",
    *,
    default: object = NEEDED,
    min: object = None,
    max: object = None,
) -> Any:
    """A setting that a study gives, in ``unit``: ``threshold: float = Setting("GeV")``. Default and
    limits are written as in a study (``default="70 keV"``); the class receives plain numbers in
    ``unit``, or without one. ``text`` says what it is. In a subclass, ``Setting(default="1 MeV")``
    keeps the unit and all else that the parent says."""
    return SettingPart(unit, text, default, min, max)
