"""Quantities, intervals and their units."""

from __future__ import annotations

import math
from decimal import Decimal, localcontext

import pytest

from k4opt.study import (
    Interval,
    Place,
    Quantity,
    StudyError,
    Value,
    limit,
    parse,
    require_unit,
    value_of,
)
from k4opt.study.values import UNITS

HERE = Place("study.yaml", 1, 1)


def value(written: str) -> Value:
    document = parse(f"a: {written}", "study.yaml")
    return value_of(document["a"], document.places["a"])


def quantity(written: str) -> Quantity:
    found = value(written)
    assert isinstance(found, Quantity)
    return found


def interval(written: str) -> Interval:
    found = value(written)
    assert isinstance(found, Interval)
    return found


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("10 GeV", "10000 MeV"),
        ("10 GeV", "1e1 GeV"),
        ("0.1 mm", "100 um"),
        ("85 deg", "85.0 deg"),
        ("50 mrad", "0.05 rad"),
        ("5 1/ab", "5000 1/fb"),
        ("5 %", "0.05"),
        ("0 mm", "-0 mm"),
        ("4", "4.0"),
    ],
)
def test_a_quantity_is_what_it_amounts_to_not_how_it_is_written(one: str, other: str) -> None:
    assert quantity(one) == quantity(other)
    assert hash(quantity(one)) == hash(quantity(other))


def test_degrees_never_equal_radians() -> None:
    assert quantity("0 deg") != quantity("0 rad")
    assert quantity("180 deg").to("rad") == math.pi
    assert quantity("1 rad").to("deg") == math.degrees(1)
    assert quantity("90 deg").to("mrad") == pytest.approx(500 * math.pi)


def test_a_quantity_is_converted_exactly_whatever_the_decimal_context() -> None:
    with localcontext(prec=2):
        assert quantity("70.123 keV").to("GeV") == 70.123e-6
        assert quantity("70.123 keV").value == Decimal("0.000070123")
        assert str(quantity("70.123 keV")) == "70.123 keV"
    with pytest.raises(ValueError, match="10 GeV is no quantity in mm"):
        quantity("10 GeV").to("mm")


@pytest.mark.parametrize(
    ("written", "shown"),
    [
        ("10.0 GeV", "10 GeV"),
        ("1e3 MeV", "1000 MeV"),
        ("-0.0", "0"),
        ("1e30 GeV", "1E+30 GeV"),
        ("5 %", "5 %"),
        ("{max: 95 deg, min: 85.0 deg}", "{min: 85 deg, max: 95 deg}"),
        ("{min: 1, max: 3, step: 1}", "{min: 1, max: 3, step: 1}"),
    ],
)
def test_a_value_is_shown_in_the_unit_it_was_written_in(written: str, shown: str) -> None:
    assert str(value(written)) == shown


def test_a_text_and_a_boolean_stay_what_they_are() -> None:
    assert value("cos(theta)") == "cos(theta)"
    assert value("e-") == "e-"
    assert value("true") is True


@pytest.mark.parametrize(
    ("written", "code", "hint"),
    [
        ("10GeV", "number-invalid", "write 10 GeV"),
        ("10*GeV", "number-invalid", "write 10 GeV"),
        ("10 * GeV", "number-invalid", "write 10 GeV"),
        ("10 Gev", "unit-unknown", "did you mean 10 GeV?"),
        ("10Gev", "unit-unknown", "did you mean 10 GeV?"),
        ("5 µm", "unit-unknown", "did you mean 5 um?"),
        ("90°", "unit-unknown", "did you mean 90 deg?"),
        ("'10'", "number-invalid", "write 10 without quotes"),
        ("5 µrad", "unit-unknown", "did you mean 5 urad?"),
        ("5 μb", "unit-unknown", "did you mean 5 ub?"),
        # nothing is guessed that would change the number or the size of the unit
        ("1.2.3", "number-invalid", None),
        ("1.2.3 GeV", "number-invalid", None),
        ("1,5 GeV", "number-invalid", None),
        ("10^3 GeV", "number-invalid", None),
        ("5-7 GeV", "number-invalid", None),
        ("2*5 GeV", "number-invalid", None),
        ("1 000 mm", "number-invalid", None),
        ("5 fb-1", "number-invalid", None),
        ("5 km", "number-invalid", None),
        ("5 Mm", "number-invalid", None),
        ("5 PB", "number-invalid", None),
        ("5 PeV", "number-invalid", None),
        ("5 mm^2", "number-invalid", None),
        ("2026-12-30", "number-invalid", None),
        ("3 of 4", "number-invalid", None),
        ("5 1", "number-invalid", None),
        ("1_000 mm", "number-invalid", None),
        ("1e301 GeV", "number-invalid", ""),
        ("1e-301 GeV", "number-invalid", ""),
        ("1e999999999 GeV", "number-invalid", ""),
        ("1e99999999999999999999 GeV", "number-invalid", ""),
        ("[1 mm, 2 mm]", "value-invalid", ""),
        ("null", "value-invalid", ""),
    ],
)
def test_what_is_no_quantity_is_refused_with_the_right_form(
    written: str, code: str, hint: str | None
) -> None:
    with pytest.raises(StudyError) as caught:
        value(written)
    assert (caught.value.code, caught.value.place) == (code, HERE)
    if hint is None:
        assert (caught.value.hint or "").startswith("a quantity is a number such as 1.5")
    else:
        assert (caught.value.hint or "") == hint


@pytest.mark.parametrize(
    ("written", "code", "column", "words"),
    [
        ("{min: 1 mm}", "interval-invalid", 1, "has no max"),
        ("{}", "interval-invalid", 1, "has no min"),
        ("{min: 1 mm, max: 2 mm, steps: 3}", "interval-invalid", 27, "not 'steps'"),
        ("{min: 1 mm, max: many}", "interval-invalid", 16, "must be a quantity, got 'many'"),
        ("{min: 1 mm, max: {min: 1, max: 2}}", "interval-invalid", 16, "must be a quantity"),
        ("{min: 1 mm, max: 2mm}", "number-invalid", 16, "2mm"),
        ("{min: 1, max: 2 mm}", "unit-wrong", 13, "min is 1, but max is 2 mm"),
        ("{min: 1 deg, max: 2 rad}", "unit-wrong", 17, "min is 1 deg, but max is 2 rad"),
        ("{min: 1 mm, max: 2 mm, step: 1}", "unit-wrong", 27, "but step is 1"),
        ("{min: 0 %, max: 100 %, step: 1}", "unit-wrong", 27, "min is 0 %, but step is 1"),
        ("{min: 0, max: 5 %}", "unit-wrong", 13, "min is 0, but max is 5 %"),
        ("{min: 2 mm, max: 1 mm}", "interval-invalid", 16, "must be larger than min"),
        ("{min: 1 mm, max: 1000 um}", "interval-invalid", 16, "must be larger than min"),
        ("{min: 1 mm, max: 2 mm, step: 0 mm}", "interval-invalid", 27, "larger than 0"),
        ("{min: 1 mm, max: 2 mm, step: 0.3 mm}", "interval-invalid", 27, "whole number of steps"),
        ("{min: 0, max: 100000, step: 1}", "interval-invalid", 26, "more than 100,000 values"),
        ("{min: 0, max: 1e200, step: 1e-200}", "interval-invalid", 25, "more than 100,000"),
    ],
)
def test_an_interval_that_means_nothing_is_refused(
    written: str, code: str, column: int, words: str
) -> None:
    with pytest.raises(StudyError, match=words) as caught:
        value(written)
    assert (caught.value.code, caught.value.place) == (code, Place("study.yaml", 1, column))


def test_the_steps_of_an_interval_are_exact_and_hold_both_ends() -> None:
    steps = interval("{min: 0.1 mm, max: 700 um, step: 0.2 mm}").values()
    assert [str(each) for each in steps] == ["0.1 mm", "0.3 mm", "0.5 mm", "0.7 mm"]
    assert steps[-1] == quantity("700 um")
    assert len(interval("{min: 1, max: 100000, step: 1}").values()) == 100_000
    with pytest.raises(ValueError, match="continuous"):
        interval("{min: 1, max: 2}").values()


def test_intervals_are_equal_as_their_ends_are() -> None:
    assert interval("{min: 1 cm, max: 2 cm}") == interval("{max: 20 mm, min: 10 mm}")
    assert interval("{min: 1, max: 2}") != interval("{min: 1, max: 2, step: 1}")


@pytest.mark.parametrize(
    ("written", "unit", "code", "words"),
    [
        ("90", "deg", "unit-missing", "x takes a value in deg, got 90 without a unit"),
        ("5", "%", "unit-missing", "x takes a value in %, got 5 without a unit"),
        ("{min: 1, max: 2}", "mm", "unit-missing", "without a unit"),
        ("70 mm", "GeV", "unit-wrong", "x takes a value in GeV, got 70 mm"),
        ("70 mm", "1", "unit-wrong", "x takes a number, got 70 mm"),
        ("{min: 1 mm, max: 2 mm}", "GeV", "unit-wrong", "got {min: 1 mm, max: 2 mm}"),
        ("many", "GeV", "value-invalid", "x takes a value in GeV, got 'many'"),
        ("true", "1", "value-invalid", "x takes a number, got true"),
    ],
)
def test_a_value_in_another_unit_is_refused(written: str, unit: str, code: str, words: str) -> None:
    with pytest.raises(StudyError) as caught:
        require_unit(value(written), unit, "x", HERE)
    assert caught.value.code == code and words in caught.value.message
    if code == "unit-missing" and "{" not in written:
        assert caught.value.hint == f"write {written} {unit}"


def test_a_share_without_a_unit_is_not_repaired_by_a_guess() -> None:
    for written, share in [("0.05", "5 %"), ("0.9999999", "99.99999 %")]:
        with pytest.raises(StudyError) as caught:
            require_unit(value(written), "%", "x", HERE)
        assert caught.value.hint == f"write {written} %, or {share} if it is a share of 1"


def test_a_value_in_a_unit_of_the_same_kind_is_taken() -> None:
    for written, unit in [("70 keV", "GeV"), ("90 deg", "rad"), ("5 %", "1"), ("5 %", "%")]:
        assert require_unit(value(written), unit, "x", HERE) == value(written)
    assert quantity("5 %").to("1") == 0.05 and quantity("0.05").to("%") == 5


@pytest.mark.parametrize(
    ("raw", "unit", "number"),
    [
        ("18 % sqrt(GeV)", "% sqrt(GeV)", "18"),
        ("5 mrad", "rad", "0.005"),
        ("5 mrad", "mrad", "5"),
        ("500 MeV", "GeV", "0.5"),
        ("180 deg", "rad", repr(math.pi)),
        (0.3, "1", "0.3"),
    ],
)
def test_a_limit_is_the_number_in_the_unit_of_the_metric(
    raw: str | float, unit: str, number: str
) -> None:
    assert limit(raw, unit, "x", HERE) == Decimal(number)


@pytest.mark.parametrize(
    ("raw", "unit", "hint"),
    [
        (18, "% sqrt(GeV)", "write a number, a space and % sqrt(GeV)"),
        ("18 %", "% sqrt(GeV)", "write a number, a space and % sqrt(GeV)"),
        ("18% sqrt(GeV)", "% sqrt(GeV)", "write a number, a space and % sqrt(GeV)"),
        ("1,5 % sqrt(GeV)", "% sqrt(GeV)", "write a number, a space and % sqrt(GeV)"),
        ("low", "% sqrt(GeV)", "write a number, a space and % sqrt(GeV)"),
        (5, "%", "write 5 %"),
        (5, "mrad", "write 5 mrad"),
        ("5 mm", "mrad", None),
    ],
)
def test_a_limit_in_another_unit_is_refused(raw: str | int, unit: str, hint: str | None) -> None:
    with pytest.raises(StudyError) as caught:
        limit(raw, unit, "x", HERE)
    assert caught.value.code.startswith("unit-") and caught.value.hint == hint


@pytest.mark.parametrize("unit", ["mm", "% sqrt(GeV)"])
@pytest.mark.parametrize("written", ["{min: 1 mm, max: 2 mm}", "true", "null", "[1]"])
def test_a_limit_is_one_value(written: str, unit: str) -> None:
    document = parse(f"a: {written}", "study.yaml")
    with pytest.raises(StudyError) as caught:
        limit(document["a"], unit, "x", HERE)
    assert caught.value.code == "value-invalid"


def test_a_message_stays_short_and_shows_what_cannot_be_seen() -> None:
    with pytest.raises(StudyError) as caught:
        value(f"'{'1x' * 10_000}'")
    assert len(str(caught.value)) < 400
    with pytest.raises(StudyError, match=r"'10\\xa0GeV' starts with a number"):
        value("10\u00a0GeV")


def test_every_unit_reads_back() -> None:
    for unit in UNITS:
        written = "3" if unit == "1" else f"3 {unit}"
        assert str(quantity(written)) == written and quantity(written).to(unit) == 3
