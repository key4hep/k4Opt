"""The units that a setting with a unit (:func:`~k4opt.evaluation.Setting`) may be written in.

A value is converted exactly in decimal, by a power of ten, so ``70`` keV in the problem becomes
the same float as the literal ``70e-6`` in GeV; only a degree is no power of ten of a radian.
EDM4hep stores energies in GeV, lengths in mm and times in ns, so those are the units an evaluator
usually declares.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from decimal import MAX_EMAX, MAX_PREC, MIN_EMIN, Context, Decimal

# wide enough that scaling by a power of ten never rounds, independent of decimal.getcontext()
_EXACT = Context(prec=MAX_PREC, Emax=MAX_EMAX, Emin=MIN_EMIN)

# the power of ten of each unit, per dimension
_UNITS: Mapping[str, Mapping[str, int]] = {
    "energy": {"eV": -9, "keV": -6, "MeV": -3, "GeV": 0, "TeV": 3},
    "length": {"um": -3, "mm": 0, "cm": 1, "m": 3},
    "angle": {"mrad": -3, "rad": 0},
    "time": {"ps": -3, "ns": 0, "us": 3, "ms": 6, "s": 9},
}
_DEGREE = "deg"
DIMENSIONS = tuple(_UNITS)


def dimension(unit: str) -> str | None:
    """The dimension of ``unit`` (``energy``, ``length``, ``angle``, ``time``), ``None`` for one
    that is not known."""
    if unit == _DEGREE:
        return "angle"
    return next((name for name, units in _UNITS.items() if unit in units), None)


def units(name: str) -> tuple[str, ...]:
    """The units of the dimension ``name``."""
    return (*_UNITS[name], *([_DEGREE] if name == "angle" else []))


def convert(value: int | float, unit: str, to: str) -> float:
    """``value`` in ``unit`` expressed in ``to``; both must be units of one dimension.

    The scaling is exact whatever the caller's decimal context; only the final ``float`` rounds,
    and a value beyond its range becomes infinite.
    """
    name = dimension(unit)
    assert name is not None
    assert dimension(to) == name
    if unit == to:
        return _float(value)
    if unit == _DEGREE:
        return convert(math.radians(_float(value)), "rad", to)
    if to == _DEGREE:
        return math.degrees(convert(value, unit, "rad"))
    # an int exactly; a float as its shortest spelling, so 0.1 keV is 100 eV and not 100.000...
    number = Decimal(value) if isinstance(value, int) else Decimal(repr(value))
    return float(number.scaleb(_UNITS[name][unit] - _UNITS[name][to], context=_EXACT))


def _float(value: int | float) -> float:
    try:
        return float(value)
    except OverflowError:  # an int beyond its range
        return -math.inf if value < 0 else math.inf
