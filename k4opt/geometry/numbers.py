"""The number that a DD4hep expression comes to: ``2*ECal_cell_size + 1*mm``.

As DD4hep itself reads it, in its units: a length in cm, an energy in GeV, an angle in rad, a time
in s. So the number of ``60*mm`` is 6, and that of ``60*mm`` divided by that of ``1*mm`` is 60.
"""

from __future__ import annotations

import ast
import math
import operator
import re
from collections.abc import Callable, Mapping, Sequence

_UNITS: dict[str, float] = {
    **dict.fromkeys(("angstrom",), 1e-8),
    **dict.fromkeys(("nm", "nanometer"), 1e-7),
    **dict.fromkeys(("um", "micrometer", "micron", "mum"), 1e-4),
    **dict.fromkeys(("mm", "millimeter"), 0.1),
    **dict.fromkeys(("cm", "centimeter"), 1.0),
    **dict.fromkeys(("m", "meter"), 100.0),
    **dict.fromkeys(("decimeter",), 10.0),
    **dict.fromkeys(("fm", "femtometer", "fermi"), 1e-13),
    **dict.fromkeys(("km", "kilometer"), 1e5),
    **dict.fromkeys(("eV", "electronvolt"), 1e-9),
    **dict.fromkeys(("keV", "kiloelectronvolt"), 1e-6),
    **dict.fromkeys(("MeV", "megaelectronvolt"), 1e-3),
    **dict.fromkeys(("GeV", "gigaelectronvolt"), 1.0),
    **dict.fromkeys(("TeV", "teraelectronvolt"), 1e3),
    **dict.fromkeys(("PeV", "petaelectronvolt"), 1e6),
    **dict.fromkeys(("rad", "radian"), 1.0),
    **dict.fromkeys(("mrad", "milliradian"), 1e-3),
    **dict.fromkeys(("deg", "degree"), math.pi / 180),
    "picosecond": 1e-12,
    **dict.fromkeys(("ns", "nanosecond"), 1e-9),
    **dict.fromkeys(("ms", "millisecond"), 1e-3),
    **dict.fromkeys(("s", "second"), 1.0),
    "tesla": 1e-13,
    "gauss": 1e-17,
    "kilogauss": 1e-14,
    "T": 1e-13,
    "pi": math.pi,
}
_UNITS |= {
    f"{unit}{power}": _UNITS[unit] ** power for unit in ("mm", "cm", "m", "km") for power in (2, 3)
}
_OTHERS = (  # noqa: SIM905
    "barn mbarn millibarn microbarn nanobarn picobarn steradian sr hertz kilohertz megahertz Hz "
    "kHz MHz coulomb C joule J kilogram gram milligram kg g mg watt W newton N pascal bar mbar "
    "atmosphere Pa ampere milliampere microampere nanoampere A megavolt kilovolt volt V kV MV "
    "ohm farad millifarad microfarad nanofarad picofarad F weber Wb henry H kelvin K mole mol "
    "becquerel curie Bq Ci gray Gy candela lumen lux e gamma liter L cL mL microsecond "
    "S siemens"
).split()
"""Names that DD4hep knows and no number is worked out for."""


def _round(value: float) -> float:
    """As in C++: a half away from zero."""
    return math.copysign(math.floor(abs(value) + 0.5), value)


_FUNCTIONS: Mapping[str, tuple[int, Callable[..., float]]] = {
    "abs": (1, abs),
    "min": (2, min),
    "max": (2, max),
    "pow": (2, math.pow),
    "atan2": (2, math.atan2),
    "int": (1, math.trunc),
    "round": (1, _round),
    **{name: (1, getattr(math, name)) for name in ("sqrt", "exp", "log", "log10", "floor", "ceil")},
    **{
        name: (1, getattr(math, name))
        for name in ("sin", "cos", "tan", "asin", "acos", "atan", "sinh", "cosh", "tanh")
    },
}
_OPERATORS: Mapping[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: math.pow,
}


_LEADING_ZEROS = re.compile(r"(?<![\w.])0+(?=\d)")
_PYTHON_ONLY = re.compile(r"[-+*/^]\s*[-+]|//|#|(?<![\w.])\d[\d.]*_")
"""What Python reads and DD4hep does not: a sign after an operator, a comment, ``1_000``."""


class ExpressionError(ValueError):
    """An expression whose number is not known here: a text, or a name nothing defines."""


class UnsupportedError(ExpressionError):
    """An expression of a form that is not understood here."""


def without_cast(text: str) -> str:
    """``text`` without each ``(int)``, which DD4hep leaves out."""
    return text.replace("(int)", "").strip()


def number(expression: str, constants: Callable[[str], Sequence[str]]) -> float:
    """What ``expression`` comes to. ``constants`` gives the text of every definition of a constant
    of the geometry."""
    return _of_text(expression, constants, {})


def _of_text(
    text: str, constants: Callable[[str], Sequence[str]], known: dict[str, float | None]
) -> float:
    plain = without_cast(text)
    if _PYTHON_ONLY.search(plain):
        raise ExpressionError(f"{text!r} has no value")
    try:
        tree = ast.parse(_LEADING_ZEROS.sub("", plain).replace("^", "**"), mode="eval")
        found = float(_of(tree.body, constants, known))
    except ExpressionError:
        raise
    except (SyntaxError, ValueError, ArithmeticError, RecursionError, MemoryError):
        raise ExpressionError(f"{text!r} has no value") from None
    if not math.isfinite(found):
        raise ExpressionError(f"{text!r} has no value")
    return found


def _of(
    node: ast.expr, constants: Callable[[str], Sequence[str]], known: dict[str, float | None]
) -> float:
    match node:
        case ast.Constant(value=int() | float() as value) if not isinstance(value, bool):
            return value
        case ast.Name(id=name):
            return _UNITS[name] if name in _UNITS else _constant(name, constants, known)
        case ast.UnaryOp(op=ast.UAdd() | ast.USub() as op, operand=operand):
            value = _of(operand, constants, known)
            return -value if isinstance(op, ast.USub) else value
        case ast.BinOp(op=ast.Pow(), right=ast.BinOp(op=ast.Pow())):
            pass  # DD4hep starts from the left, Python from the right
        case ast.BinOp(left=left, op=op, right=right) if type(op) in _OPERATORS:
            return _OPERATORS[type(op)](_of(left, constants, known), _of(right, constants, known))
        case ast.Call(func=ast.Name(id=name), args=arguments, keywords=[]):
            count, function = _FUNCTIONS.get(name, (-1, abs))
            if len(arguments) == count:
                return function(*(_of(each, constants, known) for each in arguments))
    raise UnsupportedError(f"{ast.unparse(node)!r} is not understood here")


def _constant(
    name: str, constants: Callable[[str], Sequence[str]], known: dict[str, float | None]
) -> float:
    if name not in known:
        known[name] = None  # while it is worked out
        texts = dict.fromkeys(constants(name))
        if not texts and name in _OTHERS:
            raise UnsupportedError(f"{name!r} is not understood here")
        if len(texts) != 1:
            how = "is defined more than once" if texts else "is not defined"
            raise ExpressionError(f"the constant {name} {how}")
        known[name] = _of_text(next(iter(texts)), constants, known)
    value = known[name]
    if value is None:
        raise ExpressionError(f"the constant {name} is defined by itself")
    return value
