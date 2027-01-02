"""The dimension of a DD4hep expression: whether ``2*ECal_cell_size + 1*mm`` is a length.

DD4hep reads a number without a unit in units of its own (cm, GeV, rad), so ``6.0`` written where
a detector says ``5.1*mm`` is 6 cm, and nothing complains. An expression is never evaluated here:
only its dimension is worked out, through the constants it names, and ``None`` says that it is not
known (a text, a function or a name that is not known here), which is never held against it.
"""

from __future__ import annotations

import ast
from collections.abc import Callable, Mapping, Sequence
from fractions import Fraction

from k4opt.geometry.numbers import without_cast

type Dimension = Mapping[str, Fraction]
"""The power of each base quantity (``length``, ``energy``, ``angle``, ...), none for a number."""

_BASE = {
    "length": "fm femtometer fermi angstrom nm nanometer um mum micron micrometer "
    "mm millimeter cm centimeter decimeter m meter km kilometer",
    "energy": "eV electronvolt keV kiloelectronvolt MeV megaelectronvolt GeV gigaelectronvolt "
    "TeV teraelectronvolt PeV petaelectronvolt",
    "angle": "rad radian mrad milliradian deg degree",
    "time": "picosecond ns nanosecond ms millisecond s second",
    "field": "tesla T gauss kilogauss",
}
_UNITS: dict[str, Dimension] = {
    unit: {base: Fraction(1)} for base, units in _BASE.items() for unit in units.split()
}
_UNITS |= {
    f"{unit}{power}": {"length": Fraction(power)}
    for unit in ("mm", "cm", "m", "km")
    for power in (2, 3)
}
_UNITS["pi"] = {}

_NUMBER = {"sin", "cos", "tan", "exp", "log", "log10", "sinh", "cosh", "tanh"}
_NUMBER |= {"floor", "ceil", "int", "round"}
_SAME = ("abs", "min", "max")
_NAMES = {
    "length": ("a length", "cm"),
    "energy": ("an energy", "GeV"),
    "angle": ("an angle", "rad"),
    "time": ("a time", "s"),
    "field": ("a magnetic field", "a unit of its own"),
}
"""What a base quantity is called, and what DD4hep reads a number for one in."""


def dimension(expression: str, constants: Callable[[str], Sequence[str]]) -> Dimension | None:
    """The dimension of ``expression``, ``None`` where it is not known. ``constants`` gives the
    text of every definition of a constant of the geometry."""
    return _of_text(expression, constants, {})


def described(dimension: Dimension) -> str:
    """``dimension`` for a person: ``a length``, ``a number without a unit``."""
    if not dimension:
        return "a number without a unit"
    return _named(dimension, "a quantity with a unit", "a unit of its own")[0]


def read_in(dimension: Dimension) -> str:
    """The unit DD4hep reads a number in that is given for a quantity of ``dimension``."""
    return _named(dimension, "", "a unit of its own")[1]


def _named(dimension: Dimension, name: str, unit: str) -> tuple[str, str]:
    (base, power), *more = dimension.items()
    return _NAMES[base] if power == 1 and not more else (name, unit)


def _of_text(
    text: str, constants: Callable[[str], Sequence[str]], known: dict[str, Dimension | None]
) -> Dimension | None:
    try:
        tree = ast.parse(without_cast(text).replace("^", "**"), mode="eval")
        found = _of(tree.body, constants, known)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    # an angle is a number to DD4hep (rad is 1): an arc, radius times angle, is a length
    if found is not None and found.keys() - {"angle"}:
        return _powers({base: power for base, power in found.items() if base != "angle"})
    return found


def _powers(powers: Mapping[str, Fraction]) -> Dimension:
    return {base: power for base, power in powers.items() if power}


def _of(
    node: ast.expr, constants: Callable[[str], Sequence[str]], known: dict[str, Dimension | None]
) -> Dimension | None:
    def of(each: ast.expr) -> Dimension | None:
        return _of(each, constants, known)

    match node:
        case ast.Constant(value=bool()):
            return None
        case ast.Constant(value=int() | float()):
            return {}
        case ast.Name(id=name):
            if name in _UNITS:
                return _UNITS[name]
            if name not in known:
                known[name] = None  # while it is worked out: of one defined by itself, not known
                found = [_of_text(text, constants, known) for text in constants(name)]
                if found and all(each == found[0] for each in found):
                    known[name] = found[0]
            return known[name]
        case ast.UnaryOp(op=ast.UAdd() | ast.USub(), operand=operand):
            return of(operand)
        case ast.BinOp(left=left, op=ast.Add() | ast.Sub(), right=right):
            return _common([of(left), of(right)])
        case ast.BinOp(left=left, op=ast.Mult() | ast.Div() as op, right=right):
            one, other = of(left), of(right)
            if one is None or other is None:
                return None
            sign = 1 if isinstance(op, ast.Mult) else -1
            return _powers(
                {
                    b: one.get(b, Fraction(0)) + sign * other.get(b, Fraction(0))
                    for b in {*one, *other}
                }
            )
        case ast.BinOp(left=left, op=ast.Pow(), right=ast.Constant(value=int() as power)):
            base = of(left)
            return None if base is None else _powers({b: p * power for b, p in base.items()})
        case ast.Call(func=ast.Name(id=name), args=[_, *_] as arguments, keywords=[]):
            if name in _NUMBER:
                return {}
            if name in _SAME:
                return _common([of(each) for each in arguments])
            if name == "sqrt" and (inner := of(arguments[0])) is not None:
                return _powers({b: p / 2 for b, p in inner.items()})
    return None


def _common(found: Sequence[Dimension | None]) -> Dimension | None:
    """The one dimension of the terms of a sum: of those known, which agree; an angle and a number
    are an angle (``pi/2 - 5*deg``)."""
    terms = [each for each in found if each is not None]
    plain = [{b: p for b, p in each.items() if b != "angle"} for each in terms]
    if not terms or any(each != plain[0] for each in plain):
        return None
    return max(terms, key=len)
