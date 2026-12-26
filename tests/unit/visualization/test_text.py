"""How a value reads: four significant digits, a count by its SI prefix, no unit of ``1``, times in
UTC as dates read."""

from __future__ import annotations

import pytest

from k4opt.visualization.text import choice, duration, number, when


@pytest.mark.parametrize(
    ("value", "unit", "uncertainty", "shown"),
    [
        (0.83412, "1", None, "0.8341"),
        (11.9136, "mm", None, "11.91 mm"),
        (0.864, None, 0.0123, "0.864 ± 0.012"),
        (5.0, "mm", 0, "5 ± 0 mm"),
        (125.1234, "GeV", 0.002, "125.1234 ± 0.002 GeV"),  # not 125.1: far from what it says
        (125.12345678, "GeV", 0.00213, "125.1235 ± 0.0021 GeV"),
        (123456.7, "mm", 0.5, "123456.7 ± 0.5 mm"),
        (1234567.8, None, 10.0, "1.234568 ± 1e-5 M"),
        (0.1 + 0.2, None, 1e-30, "0.3 ± 1e-30"),
        (9999.4, None, 12.0, "9999.4 ± 12"),
        (9999.6, None, 12.0, "9999.6 ± 12"),  # the prefix by the digits shown, not by four
        (999950, None, 12.0, "999.95 ± 0.012 k"),
        (16827574.8, "1", None, "16.83 M"),
        (16827574.8, None, 120000.0, "16.83 ± 0.12 M"),
        (15360309.9, "mm", None, "1.536e7 mm"),
        (2.5e-6, "m", None, "2.5e-6 m"),
        (42, "events", None, "42 events"),
        (12345, "mm", None, "12345 mm"),
        (12345.0, "mm", None, "12345 mm"),  # JSON read in a browser tells no 1.0 from 1
        (12340, None, None, "12.34 k"),
        (9999.4, None, None, "9999"),
        (9999.6, None, None, "10 k"),
        (999950, None, None, "1 M"),
        (999949, None, None, "999.9 k"),
        (-0.5, "mm", None, "-0.5 mm"),
        ("tungsten", None, None, "tungsten"),
        (True, None, None, "True"),
    ],
)
def test_a_number_is_worded_to_four_significant_digits_or_as_its_uncertainty_resolves(
    value: object, unit: str | None, uncertainty: float | None, shown: str
) -> None:
    assert number(value, unit, uncertainty) == shown


@pytest.mark.parametrize(
    ("seconds", "shown"),
    [
        (0.00023, "0.23 ms"),
        (0.996, "1 s"),
        (0.1666, "170 ms"),
        (0.9949, "990 ms"),
        (4.12, "4.1 s"),
        (59.96, "60 s"),
        (1756.8, "29 min 17 s"),
        (7512, "2 h 05 min"),
    ],
)
def test_a_duration_reads_in_its_largest_units(seconds: float, shown: str) -> None:
    assert duration(seconds) == shown


@pytest.mark.parametrize(
    ("value", "unit", "shown"),
    [
        (10001, None, "10001"),
        (10002.0, "1", "10002"),
        (0.12341, "mm", "0.12341 mm"),
        (True, None, "True"),
        ("thin", None, "thin"),
    ],
)
def test_a_choice_is_never_rounded(value: object, unit: str | None, shown: str) -> None:
    assert choice(value, unit) == shown


def test_a_time_is_a_date_in_utc() -> None:
    assert when("2026-11-03T15:29:25+00:00") == "3 Nov 2026, 15:29 UTC"
    assert when("2026-11-03T16:29:25+01:00") == "3 Nov 2026, 15:29 UTC"
    assert when("2026-11-03T15:29:25") == "3 Nov 2026, 15:29 UTC"
    assert when("then") == "then"  # no time: as it is
