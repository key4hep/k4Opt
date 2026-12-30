"""The numbers that DD4hep expressions come to."""

from __future__ import annotations

import math

import pytest

from k4opt.geometry import GeometrySource
from k4opt.geometry.numbers import ExpressionError, UnsupportedError, number
from tests.support.geometry import MINI_COMPACT, MINI_GEO

CONSTANTS = {
    "cell": ["5.1*mm"],
    "gap": ["1*cm"],
    "layers": ["40"],
    "thickness": ["layers*(cell + 2*mm)"],
    "twice": ["1*mm", "2*mm"],
    "same": ["3*mm", "3*mm"],
    "loop": ["loop + 1*mm"],
    "readout": ["system:5,side:-2"],
}


@pytest.mark.parametrize(
    ("expression", "unit", "expected"),
    [
        ("60*mm", "mm", 60),
        ("-2.5e1*um", "mm", -0.025),
        ("thickness", "mm", 284),
        ("thickness/2 - gap", "cm", 13.2),
        ("2*layers^2", "1", 3200),
        ("-layers^2", "1", -1600),
        ("sqrt(gap*gap)", "mm", 10),
        ("max(cell, gap)", "mm", 10),
        ("3*tesla", "tesla", 3),
        ("500*keV", "MeV", 0.5),
        ("same", "mm", 3),
        ("180*deg", "rad", math.pi),
        ("tan(45*deg)", "1", 1),
        ("6*mm2", "mm2", 6),
        ("007 + 100", "1", 107),
        ("1.05*0.5", "1", 0.525),
    ],
)
def test_the_number_of_an_expression(expression: str, unit: str, expected: float) -> None:
    def constants(name: str) -> list[str]:
        return CONSTANTS.get(name, [])

    assert number(expression, constants) / number(unit, constants) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("expression", "message"),
    [
        ("unknown*2", "the constant unknown is not defined"),
        ("twice", "the constant twice is defined more than once"),
        ("loop", "the constant loop is defined by itself"),
        ("readout", "has no value"),
        ("1/0", "has no value"),
        ("2^3^2", "is not understood here"),
        ("sqrt(-1)", "has no value"),
        ("1e400", "has no value"),
        ("", "has no value"),
        ("True", "is not understood here"),
        ("sqrt(1, 2)", "is not understood here"),
        ("cell > 3 ? 1 : 2", "has no value"),
        ("__import__('os')", "is not understood here"),
    ],
)
def test_what_has_no_number(expression: str, message: str) -> None:
    with pytest.raises(ExpressionError, match=message):
        number(expression, lambda name: CONSTANTS.get(name, []))


def test_a_constant_that_is_changed_changes_those_made_of_it() -> None:
    catalog = GeometrySource(MINI_COMPACT, root=MINI_GEO).discover()
    unit = catalog.number("mm")
    assert catalog.number("2*InnerTracker_Barrel_radius_0") / unit == pytest.approx(254)
    changed = {"constants.InnerTracker_Barrel_radius_0": "13*cm"}
    assert catalog.number("2*InnerTracker_Barrel_radius_0", changed) / unit == pytest.approx(260)


@pytest.mark.parametrize("text", ["5*mm*-1", "2^-1", "--3", "1_000", "5*mm # wide", "7//2"])
def test_what_only_python_reads(text: str) -> None:
    with pytest.raises(ExpressionError, match="has no value"):
        number(text, lambda name: ())


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("(int) 44", 44),
        ("2*(int) layers", 6),
        ("int(3.7)", 3),
        ("int(-3.7)", -3),
        ("round(-2.5)", -3),
        ("2*(-3)", -6),
        ("1e-3", 0.001),
        ("layer_1*2", 14),
        ("2*T", 2e-13),
    ],
)
def test_as_dd4hep_reads_it(text: str, value: float) -> None:
    constants = {"layers": ["3"], "layer_1": ["7"]}
    assert number(text, lambda name: constants.get(name, ())) == pytest.approx(value)


def test_a_name_that_dd4hep_knows_is_not_said_to_be_missing() -> None:
    with pytest.raises(UnsupportedError):
        number("2*volt", lambda name: ())
    assert number("2*A", lambda name: ["3"]) == 6  # a constant of the detector
