"""Quantities with units, exact in decimal, and intervals of them.

``10 GeV`` and ``10000 MeV`` are one quantity: both are the decimal 10 in GeV. Degrees and radians
are both angles, but no quantity in degrees equals one in radians, since the conversion is not
exact.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from decimal import MAX_EMAX, MAX_PREC, MIN_EMIN, Context, Decimal, InvalidOperation
from fractions import Fraction

from k4opt.study.errors import Place, StudyError, short, shown
from k4opt.study.reading import List, Map, Raw

# sums, products and powers of ten are exact in it, whatever decimal.getcontext() is
_EXACT = Context(prec=MAX_PREC, Emax=MAX_EMAX, Emin=MIN_EMIN)

NUMBER = "1"
"""The unit of a bare number."""

UNITS: Mapping[str, tuple[str, int]] = {
    **{u: ("GeV", e) for u, e in {"eV": -9, "keV": -6, "MeV": -3, "GeV": 0, "TeV": 3}.items()},
    **{u: ("mm", e) for u, e in {"um": -3, "mm": 0, "cm": 1, "m": 3}.items()},
    **{u: ("ns", e) for u, e in {"ps": -3, "ns": 0, "us": 3, "ms": 6, "s": 9}.items()},
    "deg": ("deg", 0),
    **{u: ("rad", e) for u, e in {"urad": -6, "mrad": -3, "rad": 0}.items()},
    "T": ("T", 0),
    **{u: ("pb", e) for u, e in {"fb": -3, "pb": 0, "nb": 3, "ub": 6, "mb": 9, "b": 12}.items()},
    **{u: ("1/pb", e) for u, e in {"1/pb": 0, "1/fb": 3, "1/ab": 6}.items()},
    "%": (NUMBER, -2),
    NUMBER: (NUMBER, 0),
}
"""The base unit of each unit, and the power of ten it is of it."""

MAX_VALUES = 100_000
"""How many values an interval with a step may stand for."""

_ANGLES = ("deg", "rad")
_DIGITS_AT_MOST = 280  # before the point or after it: in every unit well inside what a float holds
NUMBER_PATTERN = r"[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?"
_QUANTITY = re.compile(rf"({NUMBER_PATTERN})(.*)", re.DOTALL)
_STARTS_AS_NUMBER = re.compile(r"[-+]?\.?[0-9]")
_SPELLINGS = {"°": "deg", "degree": "deg", "degrees": "deg", "percent": "%"}
_NOT_A_UNIT = re.compile(r"[-+.,_^]|\s*[0-9]")  # after a number, what goes on with it


@dataclass(frozen=True, slots=True)
class Quantity:
    """A number with a unit: ``value`` in the base unit ``unit`` (``1`` for a bare number).
    ``written`` is the unit it was written in, which makes no difference to what it is."""

    value: Decimal
    unit: str
    written: str = field(compare=False)

    def to(self, unit: str) -> float:
        """The number in ``unit``, one that :func:`require_unit` accepts for it."""
        base, exponent = UNITS[unit]
        value = self.value
        if base != self.unit:
            if {base, self.unit} != set(_ANGLES):
                raise ValueError(f"{self} is no quantity in {unit}")
            convert = math.radians if base == "rad" else math.degrees
            value = Decimal(convert(float(value)))
        return float(value.scaleb(-exponent, _EXACT))

    def canonical(self) -> str:
        """One text for all ways to write the same quantity."""
        return (
            f"{abs(self.value) if self.value == 0 else self.value.normalize(_EXACT):f} {self.unit}"
        )

    def rounded(self) -> Quantity:
        """With as many digits as a person may want to see, for one that was computed."""
        base, exponent = UNITS[self.written]
        number = Decimal(f"{self.to(self.written):.12g}")
        return Quantity(number.scaleb(exponent), base, self.written)

    def __str__(self) -> str:
        number = self.value.scaleb(-UNITS[self.written][1], _EXACT).normalize(_EXACT)
        plain = number == 0 or -7 < number.adjusted() < 16
        text = f"{abs(number) if number == 0 else number:{'f' if plain else ''}}"
        return text if self.written == NUMBER else f"{text} {self.written}"


@dataclass(frozen=True, slots=True)
class Interval:
    """From ``min`` to ``max``, both of one base unit: every value between them, or, with a
    ``step``, those that many apart, both ends included."""

    min: Quantity
    max: Quantity
    step: Quantity | None = None

    @property
    def unit(self) -> str:
        return self.min.unit

    def values(self) -> tuple[Quantity, ...]:
        """The values an interval with a step stands for."""
        if self.step is None:
            raise ValueError(f"{self} is continuous")
        first, step = self.min, self.step.value
        count = int(_steps(self.min, self.max, self.step)) + 1
        return tuple(
            Quantity(_EXACT.add(first.value, _EXACT.multiply(step, i)), first.unit, first.written)
            for i in range(count)
        )

    def __str__(self) -> str:
        step = "" if self.step is None else f", step: {self.step}"
        return f"{{min: {self.min}, max: {self.max}{step}}}"


type Value = bool | str | Quantity | Interval


def value_of(raw: Raw, place: Place) -> Value:
    """What ``raw``, written at ``place``, stands for: a quantity, an interval
    (``{min: ..., max: ...}``, with a ``step`` if it is one of steps), or the text or boolean it
    is. A text that starts like a number but is no quantity is an error."""
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int | float):
        return _checked(raw if isinstance(raw, int) else repr(raw), NUMBER, place)
    if isinstance(raw, str):
        return _quantity(raw, place) if _STARTS_AS_NUMBER.match(raw) else raw
    if isinstance(raw, Map):
        return _interval(raw, place)
    found = "a list" if isinstance(raw, List) else "nothing"
    raise StudyError("value-invalid", f"one value belongs here, not {found}", place)


def require_unit(value: Value, unit: str, what: str, place: Place) -> Quantity | Interval:
    """``value``, if it can be given in ``unit``: ``what`` takes a value in that unit. An angle
    may be in degrees or radians; a bare number is not taken for a percentage."""
    wanted = "a number" if unit == NUMBER else f"a value in {unit}"
    if not isinstance(value, Quantity | Interval):
        got = str(value).lower() if isinstance(value, bool) else shown(value)
        raise StudyError("value-invalid", f"{what} takes {wanted}, got {got}", place)
    base = UNITS[unit][0]
    ends = (value,) if isinstance(value, Quantity) else (value.min, value.max)
    bare = any(end.written == NUMBER for end in ends)
    if {value.unit, base} == set(_ANGLES) or (value.unit == base and not (bare and unit == "%")):
        return value
    if bare:
        hint = f"write {value} {unit}" if isinstance(value, Quantity) else "give both ends a unit"
        if unit == "deg" and isinstance(value, Quantity) and 0 < abs(value.value) < 7:
            hint = f"write {value} deg, or {value} rad"
        if unit == "%" and isinstance(value, Quantity) and 0 < abs(value.value) <= 1:
            hint = f"write {value} %, or {replace(value, written='%')} if it is a share of 1"
        raise StudyError(
            "unit-missing", f"{what} takes {wanted}, got {value} without a unit", place, hint
        )
    raise StudyError("unit-wrong", f"{what} takes {wanted}, got {value}", place)


def limit(raw: Raw, unit: str, what: str, place: Place) -> Decimal:
    """The number ``raw`` in ``unit``, the unit ``what`` is measured in. One that is not in
    :data:`UNITS` (``% sqrt(GeV)``) is not converted: ``raw`` has to name it exactly so."""
    if unit in UNITS:
        value = require_unit(value_of(raw, place), unit, what, place)
        if isinstance(value, Interval):
            raise StudyError("value-invalid", f"{what} takes one value, got {value}", place)
        base, exponent = UNITS[unit]
        if value.unit != base:
            return Decimal(repr(value.to(unit)))
        return value.value.scaleb(-exponent, _EXACT)
    found = _QUANTITY.fullmatch(raw) if isinstance(raw, str) else None
    if found and found[2].startswith(" ") and found[2].strip(" ") == unit:
        return _checked(found[1], NUMBER, place).value
    given = raw if isinstance(raw, str) else value_of(raw, place)
    if isinstance(given, bool | Interval):
        got = str(given).lower() if isinstance(given, bool) else given
        raise StudyError("value-invalid", f"{what} takes one value in {unit}, got {got}", place)
    got = shown(given) if isinstance(given, str) else short(str(given))
    message = f"{what} is measured in {unit}, got {got}"
    raise StudyError("unit-wrong", message, place, f"write a number, a space and {unit}")


def _checked(written: str | int, unit: str, place: Place) -> Quantity:
    """The number ``written`` in ``unit``, if it is one that can be computed with."""
    base, exponent = UNITS[unit]
    try:
        number = Decimal(written)
        if number == 0 or abs(number.adjusted()) < _DIGITS_AT_MOST:
            return Quantity(number.scaleb(exponent, _EXACT), base, unit)
    except InvalidOperation:  # an exponent beyond what a Decimal holds
        pass
    message = f"{short(str(written))} is beyond the range of numbers"
    raise StudyError("number-invalid", message, place)


def _quantity(text: str, place: Place) -> Quantity:
    found = _QUANTITY.fullmatch(text)
    assert found is not None  # it starts as one
    number, rest = found[1], found[2]
    unit = rest.strip(" ")
    if rest.startswith(" ") and unit in UNITS and unit != NUMBER:
        return _checked(number, unit, place)
    if not unit:
        hint = f"write {short(number)} without quotes"
        raise StudyError("number-invalid", f"{shown(text)} is a text, not a number", place, hint)
    if not _NOT_A_UNIT.match(rest):  # the number is right, and what follows it is not
        bare = unit.lstrip("* ")
        if bare in UNITS and bare != NUMBER:
            message = f"{shown(text)} is not how a quantity is written"
            raise StudyError("number-invalid", message, place, f"write {short(number)} {bare}")
        if (same := _spelled(bare)) is not None:
            message = f"unknown unit {short(bare)} in {shown(text)}"
            hint = f"did you mean {short(number)} {same}?"
            raise StudyError("unit-unknown", message, place, hint)
    known = ", ".join(u for u in UNITS if u != NUMBER)
    message = f"{shown(text)} starts with a number, but is no quantity"
    hint = f"a quantity is a number such as 1.5 or 2e3, a space and one of the units {known}"
    raise StudyError("number-invalid", message, place, hint)


def _spelled(unit: str) -> str | None:
    """The unit that ``unit`` is another way of writing, if it is clear which."""
    if unit in _SPELLINGS:
        return _SPELLINGS[unit]
    plain = re.sub("^[µμ]", "u", unit)
    if plain in UNITS:
        return plain
    same = [u for u in UNITS if u.casefold() == plain.casefold()]
    # Mm is no slip of the pen for mm, nor PB for pb: another first letter is another size
    sized = len(plain) > 1 and same and plain[0] in "mMpP" and plain[0] != same[0][0]
    return same[0] if len(same) == 1 and not sized else None


def _interval(raw: Map, place: Place) -> Interval:
    for key in raw:
        if key not in ("min", "max", "step"):
            message = f"an interval has min, max and step, not {shown(key)}"
            if key == "file":
                message = "this takes a value or a range of values, and no file"
            raise StudyError("interval-invalid", message, raw.places[key])
    ends: dict[str, Quantity] = {}
    for key, item in raw.items():
        value = value_of(item, raw.places[key])
        if not isinstance(value, Quantity):
            got = shown(value) if isinstance(value, str) else str(value).lower()
            message = f"{key} of an interval must be a quantity, got {got}"
            raise StudyError("interval-invalid", message, raw.places[key])
        ends[key] = value
    for key in ("min", "max"):
        if key not in ends:
            raise StudyError("interval-invalid", f"the interval has no {key}", place)
    low, high, step = ends["min"], ends["max"], ends.get("step")
    for key, value in ends.items():
        if value.unit != low.unit or (value.written == "%") != (low.written == "%"):
            message = f"min is {low}, but {key} is {value}"
            hint = "give min, max and step the same kind of unit"
            raise StudyError("unit-wrong", message, raw.places[key], hint)
    if low.value >= high.value:
        message = f"max, {high}, must be larger than min, {low}"
        raise StudyError("interval-invalid", message, raw.places["max"])
    if step is not None:
        at = raw.places["step"]
        if step.value <= 0:
            raise StudyError("interval-invalid", f"step must be larger than 0, got {step}", at)
        steps = _steps(low, high, step)
        if steps.denominator != 1:
            message = f"from {low} to {high} is not a whole number of steps of {step}"
            raise StudyError("interval-invalid", message, at)
        if steps >= MAX_VALUES:
            message = f"more than {MAX_VALUES:,} values"
            raise StudyError("interval-invalid", message, at)
    return Interval(low, high, step)


def _steps(low: Quantity, high: Quantity, step: Quantity) -> Fraction:
    return (Fraction(high.value) - Fraction(low.value)) / Fraction(step.value)
