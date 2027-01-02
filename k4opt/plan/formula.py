"""Formulas of parameters: ``pitch / sqrt(12)``, ``r1 + 2 * gap + 3 mm``.

Numbers, quantities, names of parameters, ``+ - * / ( )`` and ``sqrt``. Units are computed with the
values, so that a sum of a length and an angle is an error when the study is read.
"""

from __future__ import annotations

import ast
import keyword
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Context, Decimal, DecimalException, localcontext
from fractions import Fraction

from k4opt.study.errors import Place, StudyError, shown
from k4opt.study.values import NUMBER, NUMBER_PATTERN, UNITS, Quantity, value_of

type _Powers = dict[str, Fraction]
"""A unit: the base units it is made of, each with its power."""

_HELD = "ξ"  # stands for a number in the text that Python reads; no name of a study has it
_UNIT = "|".join(sorted(map(re.escape, set(UNITS) - {NUMBER}), key=len, reverse=True))
_NUMBER = re.compile(
    rf"(?<![\w.])({NUMBER_PATTERN.removeprefix('[-+]?')})(\s+(?:{_UNIT})(?![\w%])|\s*[A-Za-zµμ°%]\w*)?"
)
_CONTEXT = Context(prec=28)
_NOTHING = Decimal("1e-20")
"""The share of two numbers below which their difference comes from rounding only."""


class FormulaError(ValueError):
    """A formula has no value for these parameters, such as the root of a negative number."""


@dataclass(frozen=True)
class Formula:
    """A formula as it is written, and the parameters it uses, in the order they appear."""

    text: str
    place: Place
    names: tuple[str, ...]
    _tree: ast.expr
    _held: tuple[Quantity, ...]

    def unit(self, units: Mapping[str, str]) -> str:
        """The base unit of the result, if its parameters are in ``units``."""
        powers = self._unit(self._tree, units)
        if not powers:
            return NUMBER
        if powers == {"pb": -1}:
            return "1/pb"
        [(unit, power), *more] = powers.items()
        if more or power != 1:
            raise self._error(f"{self.text} is in {_text(powers)}, which is no known unit")
        return unit

    def value(self, values: Mapping[str, Quantity], unit: str) -> Quantity:
        """The result, in ``unit``, for the parameters ``values``."""
        with localcontext(_CONTEXT):
            try:
                result = self._value(self._tree, values)
            except DecimalException:
                given = ", ".join(f"{name} = {values[name]}" for name in self.names)
                raise FormulaError(f"{self.text} has no value for {given}") from None
        written = (each.written for each in (*values.values(), *self._held) if each.unit == unit)
        return Quantity(result, unit, next(written, unit))

    def _unit(self, node: ast.expr, units: Mapping[str, str]) -> _Powers:
        match node:
            case ast.Name(name):
                unit = units[name] if name in units else self._number(name).unit
                _, inverse, of = unit.rpartition("1/")
                return {} if unit == NUMBER else {of: Fraction(-1 if inverse else 1)}
            case ast.UnaryOp(operand=inner):
                return self._unit(inner, units)
            case ast.Call(args=[inner]):
                return {unit: power / 2 for unit, power in self._unit(inner, units).items()}
            case ast.BinOp(left, op, right):
                a, b = self._unit(left, units), self._unit(right, units)
                if isinstance(op, ast.Add | ast.Sub):
                    if a != b:
                        one, other = _shown(left, self._held), _shown(right, self._held)
                        message = f"{one} is in {_text(a)}, and {other} in {_text(b)}"
                        raise self._error(message)
                    return a
                sign = 1 if isinstance(op, ast.Mult) else -1
                powers = {unit: a.get(unit, Fraction(0)) + sign * b.get(unit, 0) for unit in a | b}
                return {unit: power for unit, power in powers.items() if power}
        raise AssertionError(node)

    def _value(self, node: ast.expr, values: Mapping[str, Quantity]) -> Decimal:
        match node:
            case ast.Name(name):
                return (values[name] if name in values else self._number(name)).value
            case ast.UnaryOp(op, inner):
                value = self._value(inner, values)
                return -value if isinstance(op, ast.USub) else value
            case ast.Call(args=[inner]):
                return self._value(inner, values).sqrt()
            case ast.BinOp(left, op, right):
                a, b = self._value(left, values), self._value(right, values)
                if isinstance(op, ast.Add | ast.Sub):
                    result = a + b if isinstance(op, ast.Add) else a - b
                    rounded = abs(result) < _NOTHING * max(abs(a), abs(b))
                    return Decimal(0) if rounded else result
                return a * b if isinstance(op, ast.Mult) else a / b
        raise AssertionError(node)

    def _number(self, name: str) -> Quantity:
        return self._held[int(name.removeprefix(_HELD))]

    def _error(self, message: str) -> StudyError:
        return StudyError("formula-invalid", message, self.place)


def formula_of(text: str, place: Place) -> Formula:
    """The formula ``text``, written at ``place``."""
    if "#" in text:
        message = "a formula has no comments"
        raise StudyError(
            "formula-invalid",
            message,
            place,
            "write it above the parameter, as a comment of the file",
        )
    held: list[Quantity] = []

    def hold(found: re.Match[str]) -> str:
        number, unit = found[1], found[2]
        # a bare number is read as one of mm, which is exact, and its unit left out
        text = f"{number} mm" if unit is None else re.sub(r"\s+", " ", found[0])
        value = value_of(text, place)
        assert isinstance(value, Quantity)
        held.append(Quantity(value.value, NUMBER, NUMBER) if unit is None else value)
        return f" {_HELD}{len(held) - 1} "

    try:
        if _HELD in text:
            raise ValueError
        tree = ast.parse(" ".join(_NUMBER.sub(hold, text).split()), mode="eval").body
        names: dict[str, None] = {}
        _check(tree, names, held, place)
    except RecursionError:
        raise _refused(f"{shown(text)} is too long", place) from None
    except (SyntaxError, ValueError):
        if word := next(filter(keyword.iskeyword, re.findall(r"\w+", text)), None):
            message = f"{word} means something else in a formula"
            hint = "if it is a parameter, give it another name"
            raise StudyError("formula-invalid", message, place, hint) from None
        raise _refused(f"cannot read {shown(text)}", place) from None
    return Formula(text, place, tuple(names), tree, tuple(held))


def _check(node: ast.expr, names: dict[str, None], held: Sequence[Quantity], place: Place) -> None:
    """Raise for what no formula has, and collect the parameters in ``names``."""
    match node:
        case ast.Name(name):
            if not name.startswith(_HELD):
                names[name] = None
        case ast.UnaryOp(ast.USub() | ast.UAdd(), inner):
            _check(inner, names, held, place)
        case ast.Call(ast.Name("sqrt"), [inner], []):
            _check(inner, names, held, place)
        case ast.BinOp(left, ast.Add() | ast.Sub() | ast.Mult() | ast.Div(), right):
            _check(left, names, held, place)
            _check(right, names, held, place)
        case _:
            raise _refused(f"cannot compute {shown(_shown(node, held))}", place)


def _refused(message: str, place: Place) -> StudyError:
    hint = "a formula has numbers, quantities, parameters, + - * / ( ) and sqrt()"
    return StudyError("formula-invalid", message, place, hint)


def _shown(node: ast.expr, held: Sequence[Quantity]) -> str:
    """``node`` as a person writes it."""
    return re.sub(rf"{_HELD}(\d+)", lambda found: str(held[int(found[1])]), ast.unparse(node))


def _text(powers: _Powers) -> str:
    each = [unit if power == 1 else f"{unit}^{power}" for unit, power in powers.items()]
    return " ".join(each) or "no unit"
