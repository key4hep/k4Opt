"""What an evaluator returns, and the result k4opt makes of it (:mod:`k4opt.evaluation.results`)."""

from __future__ import annotations

import math
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from k4opt.evaluation import (
    Efficiency,
    EvaluationContractError,
    EvaluationResult,
    Mean,
    Measurement,
    Result,
    Status,
    Value,
    conclude,
)

METRICS = {"cells": "1", "rms": "mm"}


def measured(given: Any) -> Measurement:
    """The measurement of the one metric ``m``, in mm unless it is an efficiency."""
    unit = "1" if isinstance(given, Efficiency) else "mm"
    (measurement,) = conclude({"m": given}, {"m": unit}).measurements
    return measurement


def test_each_metric_gets_the_declared_unit_and_the_uncertainty_the_evaluator_states() -> None:
    assert conclude({"cells": 3, "rms": Value(0.5, 0.1)}, METRICS) == EvaluationResult.valid(
        [Measurement("cells", 3, "1", None), Measurement("rms", 0.5, "mm", 0.1)]
    )


def test_a_mean_has_its_standard_error() -> None:
    m = measured(Mean([2, 4, 4, 4, 5, 5, 7, 9]))
    assert (m.value, m.unit) == (5, "mm")
    assert m.uncertainty == pytest.approx(math.sqrt(32 / 7) / math.sqrt(8))  # s with ddof=1
    assert measured(Mean([5, 5, 5])).uncertainty == 0
    assert measured(Mean([12])) == Measurement("m", 12.0, "mm", None)  # not a zero uncertainty
    assert measured(Mean([Fraction(1), Fraction(3)])).value == 2


def test_an_efficiency_has_an_uncertainty_even_if_every_event_passed_or_none() -> None:
    half = measured(Efficiency([True, False] * 500))
    assert half.value == 0.5
    assert half.uncertainty == pytest.approx(math.sqrt(0.25 / 1000), rel=0.01)
    for passed in (True, False):
        m = measured(Efficiency([passed] * 50))
        assert (m.value, m.uncertainty) == (float(passed), pytest.approx(0.0189, abs=1e-4))
    assert measured(Efficiency([True])).uncertainty == pytest.approx(math.sqrt(1 / 18))


@pytest.mark.parametrize("true", [0.003, 0.01, 0.5, 0.95, 0.997])
def test_the_uncertainty_of_an_efficiency_covers_the_truth_as_often_as_it_says(
    true: float,
) -> None:
    covered = 0.0
    for passed in range(143):
        m = measured(Efficiency([True] * passed + [False] * (142 - passed)))
        assert m.uncertainty is not None
        if abs(m.value - true) <= m.uncertainty:
            covered += math.comb(142, passed) * true**passed * (1 - true) ** (142 - passed)
    assert covered > 0.63  # of 0.68; s / sqrt(N) covers 0.28 of the outermost two


def test_entries_may_come_from_numpy_or_a_generator_and_are_taken_as_they_are_now() -> None:
    np = pytest.importorskip("numpy")
    m = measured(Mean(np.array([1, 2, 3])))
    assert (m.value, type(m.value)) == (2, float)
    assert measured(Efficiency(np.array([1, 2, 3]) > 1)).value == 2 / 3
    assert measured(Mean(n for n in (1, 2, 3))).value == 2
    values = [1.0, 3.0]
    mean = Mean(values)
    values.clear()
    assert measured(mean).value == 2


@pytest.mark.parametrize("empty", [Mean([]), Efficiency([])])
def test_a_metric_of_no_events_is_invalid_and_the_rest_is_kept(empty: Any, tmp_path: Path) -> None:
    files = {"plot": tmp_path / "plot.png"}
    result = conclude(Result({"cells": empty, "rms": 1.0}, artifacts=files), METRICS)
    assert (result.status, result.message) == (Status.INVALID, "cells: no events to measure")
    assert (result.measurements, result.artifacts) == ((Measurement("rms", 1.0, "mm"),), files)
    # what the evaluator itself says is the reason comes first
    assert conclude({"cells": empty}, METRICS, "no photon").message == "no photon"


def test_a_diagnostic_carries_its_own_unit_and_need_not_be_there() -> None:
    diagnostics: Any = {
        "e1": Mean([1.0, 3.0], unit="GeV"),
        "found": Efficiency([True]),
        "chi2": Value(9.5, unit="1"),
        "e2": Mean([], unit="GeV"),  # a layer without hits
    }
    result = conclude(Result({"cells": 3, "rms": 1}, diagnostics=diagnostics), METRICS)
    assert result.status is Status.VALID
    assert [(m.metric, m.value, m.unit) for m in result.measurements[2:]] == [
        ("e1", 2, "GeV"),
        ("found", 1, "1"),
        ("chi2", 9.5, "1"),
    ]


@pytest.mark.parametrize(
    ("returned", "message"),
    [
        ({"cells": [1, 2, 3]}, r"'cells' is a list of 3 entries\. Say how to combine them: Mean\("),
        ({"cells": (0.95, 0.01)}, r"a tuple of 2 entries.*Value\(value, uncertainty\)"),
        ({"cell": 3, "rms": 1}, "returned 'cell', which the class does not declare, and not 'cel"),
        ({"cells": 1, "rms": 1, "x": 1}, "'x', which the class does not declare. Correct"),
        ({"rms": Value(1, unit="mm")}, r"'rms' is a metric.*declares \(mm\); leave out unit="),
        ({"cells": Mean([True, False])}, r"Mean of true and false.*Efficiency\(passed\)"),
        ({"cells": Mean([True, 0.5])}, "Mean of true and false"),
        ({"cells": Efficiency([True, 1])}, r"got 1; .* Mean\(values\)"),  # type: ignore[list-item]
        ({"cells": Efficiency([True, None])}, "got None; "),  # type: ignore[list-item]
        ({"cells": Efficiency([True, None, 2])}, "got None; "),  # type: ignore[list-item]
        ({"rms": Efficiency([True])}, "a fraction from 0 to 1, but metrics declares its unit as"),
        ({"cells": Mean([1.0, math.inf])}, "'cells': a value of its Mean must be finite"),
        ({"cells": Mean([10**400, 1])}, "'cells': values too large to average"),
        ({"cells": math.nan}, "measurement cells: value must be finite"),
        ({"cells": "a"}, "measurement cells: value must be a number, got 'a'"),
        ({"cells": True}, "measurement cells: value must be a number, got True"),
        ({"cells": None}, "measurement cells: value must be a number, got None"),
        ({"cells": Value(1, -1)}, "measurement cells: uncertainty must not be negative"),
        (Result(diagnostics={"x": 1}), "diagnostic 'x' needs its unit"),
        # an empty selection excuses no mistake: the next candidate would stop the study
        (Result(diagnostics={"e1": Mean([])}), "diagnostic 'e1' needs its unit"),
        (Result(diagnostics={"e1": Mean([], unit="")}), "unit"),
        (Result(diagnostics={"a/b": Efficiency([])}), "must start with a letter or digit"),
        ({"cells": Mean([])}, "did not return 'rms', which the class declares"),
        (Result(diagnostics={"rms": Value(1, unit="mm")}), "'rms' under diagnostics, but the cl"),
        (Result(diagnostics={"a/b": Value(1, unit="mm")}), "must start with a letter or digit"),
        (None, "must return {metric: value} or a Result, got NoneType"),
        ([1, 2], "must return {metric: value} or a Result, got list"),
        (EvaluationResult.invalid("no"), r"got EvaluationResult; .*self\.invalid"),
    ],
)
def test_what_is_no_result_is_refused_and_says_what_to_return(returned: Any, message: str) -> None:
    with pytest.raises(EvaluationContractError, match=message):
        conclude(returned, METRICS)


@pytest.mark.parametrize("given", [5.2, "abc", {"a": 1}, None])
def test_a_mean_needs_a_list(given: Any) -> None:
    with pytest.raises(EvaluationContractError, match="Mean needs a list with one entry per event"):
        Mean(given)


def test_a_numpy_scalar_array_is_no_list() -> None:
    np = pytest.importorskip("numpy")
    with pytest.raises(EvaluationContractError, match="Mean needs a list"):
        Mean(np.array(3.0))


def test_an_array_with_a_row_per_event_is_no_list_of_entries() -> None:
    np = pytest.importorskip("numpy")
    passed = np.array([[True, False], [True, True]])
    with pytest.raises(EvaluationContractError, match="counts True and False, got array"):
        measured(Efficiency(passed))
    for rows in (passed, passed * 1.0):
        with pytest.raises(EvaluationContractError, match="must be a number, got array"):
            measured(Mean(rows))


def test_a_result_given_to_invalid_may_lack_metrics_but_holds_no_mistake() -> None:
    kept = conclude({"cells": 3}, METRICS, "no fit")
    assert kept == EvaluationResult.invalid("no fit", [Measurement("cells", 3, "1")])
    with pytest.raises(EvaluationContractError, match=r"given 'cell', which .* declare\. Correct"):
        conclude({"cell": 3}, METRICS, "no fit")
    with pytest.raises(EvaluationContractError, match=r"self\.invalid\(\) must be .* got list"):
        conclude([3], METRICS, "no fit")
