"""The dimension of a DD4hep expression (:mod:`k4opt.geometry.dimensions`)."""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from k4opt.geometry.dimensions import described, dimension, read_in

CONSTANTS = {
    "cell": ["5.1*mm"],
    "gap": ["5*mm", "7*mm"],  # defined twice, of one kind
    "mixed": ["5*mm", "7"],
    "layers": ["40"],
    "thickness": ["layers*(cell + 2*gap)"],
    "loop": ["loop + 1*mm"],
    "one": ["other"],
    "other": ["one"],
    "readout": ["system:5,side:-2,layer:6"],
}


def constants(name: str) -> Sequence[str]:
    return CONSTANTS.get(name, ())


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("5.1*mm", "a length"),
        (" -2 * ( 3.5*cm ) ", "a length"),
        ("thickness", "a length"),
        ("thickness/2 - 1*um", "a length"),
        ("sqrt(cell^2 + gap**2)", "a length"),
        ("max(cell, unknown)", "a length"),
        ("cell*50*deg", "a length"),  # an arc
        ("thickness*tan(pi/8)", "a length"),
        ("50.18*degree", "an angle"),
        ("pi/2 - 5*deg", "an angle"),
        ("2*tesla", "a magnetic field"),
        ("3*GeV", "an energy"),
        ("cell*gap", "a quantity with a unit"),
        ("2*mm2", "a quantity with a unit"),
        ("43*2", "a number without a unit"),
        ("cell/gap", "a number without a unit"),
        ("layers", "a number without a unit"),
        ("0.0*mm", "a length"),
        ("0", "a number without a unit"),
        ("floor(thickness/cell)", "a number without a unit"),
        ("mixed", None),
        ("loop", "a length"),  # which its other term says
        ("one", None),
        ("unknown", None),
        ("cell + 3", None),
        ("cell > 3 ? 1 : 2", None),
        ("readout", None),
        ("Silicon", None),
        ("true", None),
        ("", None),
    ],
)
def test_the_dimension_of_an_expression(expression: str, expected: str | None) -> None:
    found = dimension(expression, constants)
    assert (None if found is None else described(found)) == expected


def test_a_long_chain_of_constants_is_followed_once() -> None:
    asked: list[str] = []

    def chain(name: str) -> Sequence[str]:
        asked.append(name)
        level = int(name[1:])
        return [f"c{level + 1} + c{level + 1} - c{level + 1}/2"] if level < 60 else ["1*mm"]

    found = dimension("c0", chain)
    assert found is not None and described(found) == "a length" and read_in(found) == "cm"
    assert len(asked) == 61
