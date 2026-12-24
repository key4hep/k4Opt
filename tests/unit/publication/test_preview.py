"""The small plot of a study in the catalog: what is drawn of which study, what stands for what,
and that it never judges a trial otherwise than the study does."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from k4opt.optimization import StudyResults, TrialResult
from k4opt.publication.catalog import _check
from k4opt.publication.preview import FORM, LARGEST, MOST_CHOICES, MOST_DOTS, STRIPS, preview
from k4opt.record import Assessment, ObjectiveValue
from tests.support.studies import split
from tests.unit.optimization.conftest import RADIUS, problem_document
from tests.unit.visualization.conftest import results_of, study_from

FIXTURES = Path(__file__).resolve().parents[3] / "studio" / "tests" / "fixtures"
ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
LENGTH = {
    "targets": {"geometry": "InnerTracker_Barrel_half_length_1"},
    "type": "continuous",
    "range": [0.0, 1000.0],
    "unit": "mm",
}

type Row = tuple[str, Any, Sequence[float] | None]


def made(
    rows: Sequence[Row],
    directions: Sequence[str] = ("minimize",),
    *,
    several: bool = False,
    strategy: str = "optuna",
    choices: Sequence[object] | None = None,
) -> StudyResults:
    """A study of the parameter ``radius`` (and ``length`` too, if ``several``), each trial
    ``(outcome, radius, values of the objectives m0, m1, ...)``, read back as any study is."""
    from k4opt.problem import parse_problem

    parameter = {"targets": {"geometry": "Study_radius"}, "title": "Radius"}
    values = [float(n) for n in range(5000)]
    document = problem_document(
        parameter=parameter
        | (
            {"type": "categorical", "choices": list(choices)}
            if choices
            else {"type": "continuous", "range": [0.0, 5000.0], "unit": "mm"}
        ),
        objectives=[("analysis", f"m{i}", way) for i, way in enumerate(directions)],
    )
    if several:
        document["parameters"]["length"] = LENGTH
    grid = dict.fromkeys(document["parameters"], values) if strategy == "grid" else None
    problem, study = split(document, strategy=strategy, grid=grid)
    trials = []
    for number, (outcome, radius, measured) in enumerate(rows):
        candidate = {RADIUS: radius} | ({"length": 1.0} if several else {})
        if measured is None:
            trials.append(TrialResult(number, outcome, candidate))
            continue
        objectives = tuple(
            ObjectiveValue("test.trade_off", "analysis", f"m{i}", way, value, "mm")  # type: ignore[arg-type]
            for i, (way, value) in enumerate(zip(directions, measured, strict=True))
        )
        judged = Assessment(objectives, (), outcome == "feasible")
        trials.append(TrialResult(number, "valid", candidate, judged))
    return results_of(study_from(parse_problem(problem), study["optimization"]), trials)


def drawn(results: StudyResults) -> dict[str, Any]:
    """The preview of ``results``, in the form the catalog has it."""
    found = json.loads(json.dumps(preview(results), allow_nan=False))
    assert isinstance(found, dict)
    _check(found, FORM, "the preview")
    return found


def at(text: str, axes: int = 2) -> list[tuple[float, ...]]:
    """The positions ``text`` writes, as a reader reads them."""
    digits = [ALPHABET.index(c) for c in text]
    steps = [high * 64 + low for high, low in zip(digits[::2], digits[1::2], strict=True)]
    shares = [round(step / 4095, 3) for step in steps]
    return list(zip(*[iter(shares)] * axes, strict=True))


FRONT: list[Row] = [
    ("feasible", 1.0, [0.0, 10.0]),
    ("feasible", 2.0, [5.0, 5.0]),
    ("feasible", 3.0, [10.0, 0.0]),
    ("feasible", 4.0, [10.0, 10.0]),
    ("infeasible", 5.0, [2.0, 2.0]),
    ("infeasible", 6.0, [20.0, 5.0]),  # beyond every feasible one
    ("failed", 7.0, None),
]


def test_two_objectives_are_drawn_one_against_the_other_with_the_front() -> None:
    results = made(FRONT, ("minimize", "minimize"))
    found = drawn(results)
    assert found["kind"] == "front" and found["line"] is None
    assert [(a["title"], a["unit"], a["direction"], a["ends"]) for a in found["axes"]] == [
        ("m0", "mm", "minimize", [0.0, 10.0]),
        ("m1", "mm", "minimize", [0.0, 10.0]),
    ]
    (points,) = found["points"]
    assert at(points["front"]) == [(0.0, 1.0), (0.5, 0.5), (1.0, 0.0)]
    assert len(at(points["front"])) == found["front"] == len(results.pareto) == 3
    assert at(points["feasible"]) == [(1.0, 1.0)]
    # better than the front, and yet not on it: it violates a limit
    assert at(points["infeasible"]) == [(0.2, 0.2)]
    assert found["outside"] == 1  # counted, not drawn; the failed one is in the entry's counts


def test_one_parameter_is_the_axis_of_one_objective() -> None:
    found = drawn(made([("feasible", 10.0, [4.0]), ("feasible", 20.0, [8.0])], ("maximize",)))
    assert found["kind"] == "parameter"
    radius, objective = found["axes"]
    assert (radius["title"], radius["unit"], radius["direction"]) == ("Radius", "mm", None)
    assert radius["ends"] == [10.0, 20.0] and objective["direction"] == "maximize"
    assert at(found["points"][0]["front"]) == [(1.0, 1.0)]
    assert at(found["points"][0]["feasible"]) == [(0.0, 0.0)]


@pytest.mark.parametrize("way", ["minimize", "maximize"])
def test_a_search_of_several_parameters_shows_its_progress(way: str) -> None:
    sign = 1 if way == "minimize" else -1
    rows: list[Row] = [
        ("infeasible", 1.0, [sign * 2.0]),  # good, but it counts for nothing
        ("feasible", 2.0, [sign * 9.0]),
        ("feasible", 3.0, [sign * 10.0]),
        ("feasible", 4.0, [sign * 5.0]),
        ("failed", 5.0, None),
        ("feasible", 6.0, [sign * 0.0]),
        ("feasible", 7.0, [sign * 0.0]),
        ("failed", 8.0, None),
    ]
    found = drawn(made(rows, (way,), several=True))
    assert found["kind"] == "progress"
    assert (found["axes"][0]["title"], found["axes"][0]["ends"]) == ("Trial", [0, 7])
    # only what is better than all before it, and feasible; the axis goes up either way
    height = {9: 0.9, 5: 0.5, 0: 0.0}
    up = {k: v if way == "minimize" else round(1 - v, 3) for k, v in height.items()}
    assert at(found["line"]) == [(0.143, up[9]), (0.429, up[5]), (0.714, up[0])]
    assert at(found["points"][0]["front"]) == [(0.714, up[0]), (0.857, up[0])]  # equally good
    assert found["front"] == 2


def test_the_order_of_a_grid_is_not_shown_as_progress() -> None:
    rows: list[Row] = [("feasible", float(n), [float(n % 3)]) for n in range(9)]
    found = drawn(made(rows, several=True, strategy="grid"))
    assert found["kind"] == "dots" and len(found["axes"]) == 1 and found["line"] is None
    (points,) = found["points"]  # every trial, also where they are equal: they are stacked
    assert at(points["front"], 1) == [(0.0,)] * 3
    assert at(points["feasible"], 1) == [(0.5,), (1.0,)] * 3
    many: list[Row] = [("feasible", float(n), [float(n)]) for n in range(MOST_DOTS + 1)]
    assert drawn(made(many, several=True, strategy="grid"))["kind"] == "strips"


def test_more_objectives_have_a_strip_each_and_the_front_of_all() -> None:
    ways = ["minimize", "maximize", "minimize", "minimize", "minimize", "minimize"]
    rows: list[Row] = [
        ("feasible", 1.0, [0.0, 0.0, 5.0, 5.0, 5.0, 9.0]),
        ("feasible", 2.0, [1.0, 1.0, 5.0, 5.0, 5.0, 9.0]),
        ("feasible", 3.0, [2.0, 0.0, 6.0, 5.0, 5.0, 0.0]),  # on it by the last objective alone
        ("feasible", 4.0, [2.0, 0.0, 6.0, 5.0, 5.0, 9.0]),
    ]
    found = drawn(made(rows, ways))
    assert found["kind"] == "strips" and found["front"] == 3
    assert [axis["title"] for axis in found["axes"]] == ["m0", "m1", "m2", "m3", "m4"][:STRIPS]
    assert at(found["points"][0]["front"], 1) == [(0.0,), (0.5,), (1.0,)]
    assert found["points"][0]["feasible"] == ""  # it lies under one on the front
    assert at(found["points"][3]["front"], 1) == [(0.5,)]  # the same value in every trial
    assert found["axes"][3]["ends"] == [5.0, 5.0]


def test_without_a_feasible_trial_nothing_is_best_and_all_are_shown() -> None:
    rows: list[Row] = [("infeasible", 1.0, [1.0, 2.0]), ("infeasible", 2.0, [3.0, 0.0])]
    found = drawn(made(rows, ("minimize", "minimize")))
    assert found["front"] == found["outside"] == 0
    assert found["points"][0]["front"] == found["points"][0]["feasible"] == ""
    assert at(found["points"][0]["infeasible"]) == [(0.0, 1.0), (1.0, 0.0)]
    progress = drawn(made([("infeasible", 1.0, [1.0])], several=True))
    assert progress["line"] == ""


@pytest.mark.parametrize("rows", [[], [("failed", 1.0, None)]])
def test_nothing_measured_gives_no_plot(rows: list[Row]) -> None:
    assert preview(made(rows)) is None


def test_a_feasible_outlier_stays_on_the_axis() -> None:
    rows: list[Row] = [("feasible", float(n), [float(n), -float(n)]) for n in range(5)]
    found = drawn(made([*rows, ("feasible", 9.0, [1e6, -4.0])], ("minimize", "minimize")))
    assert found["axes"][0]["ends"] == [0.0, 1e6] and found["outside"] == 0
    assert (1.0, 0.0) in at(found["points"][0]["feasible"])


def test_choices_have_a_column_each_in_the_order_the_study_gives_them() -> None:
    rows: list[Row] = [("feasible", c, [v]) for c, v in (("W", 2.0), ("Pb", 1.0), ("W", 3.0))]
    found = drawn(made(rows, choices=["W", "Cu", "Pb"]))
    axis = found["axes"][0]
    assert (axis["choices"], axis["ends"]) == (["W", "Cu", "Pb"], None)
    assert at(found["points"][0]["front"]) == [(0.833, 0.0)]
    assert at(found["points"][0]["feasible"]) == [(0.167, 0.5), (0.167, 1.0)]


def test_more_choices_than_can_be_named_leave_the_objective_alone() -> None:
    names = [f"material {n}" for n in range(1000)]
    rows: list[Row] = [("feasible", names[0], [1.0]), ("feasible", names[1], [2.0])]
    found = drawn(made(rows, choices=names[:MOST_CHOICES]))
    assert found["kind"] == "parameter" and len(found["axes"][0]["choices"]) == MOST_CHOICES
    found = drawn(made(rows, choices=names))
    assert found["kind"] == "dots" and [axis["title"] for axis in found["axes"]] == ["m0"]
    assert len(json.dumps(found)) < 500


@pytest.mark.parametrize("sign", [1, -1])
def test_the_line_ends_at_the_best_trial_however_close_the_one_before(sign: int) -> None:
    # beside the first value, the others lie at one place of the axis
    rows: list[Row] = [("feasible", float(n), [sign * v]) for n, v in enumerate((-1e17, 0.0, 1.0))]
    found = drawn(made(rows, ("maximize" if sign == 1 else "minimize",), several=True))
    assert at(found["line"])[-1] == at(found["points"][0]["front"])[0]
    assert at(found["line"])[-1][0] == 1.0  # the last trial


@pytest.mark.parametrize("edge", [1.0, 100.5 / 128])  # the end, and between two places it keeps
def test_the_line_has_no_place_twice(edge: float) -> None:
    values = sorted({0.0, edge - 1e-6, min(edge + 1e-6, 1.0), 1.0})
    rows: list[Row] = [("feasible", float(n), [-v]) for n, v in enumerate(values)]
    rows[1:1] = [("infeasible", 9.0, [0.0])] * 20_000  # the others are neighbors
    line = at(drawn(made(rows, several=True))["line"])
    assert len(line) == len(set(line)) == len(values) - 1


def test_the_front_is_drawn_as_finely_among_many_trials() -> None:
    front: list[Row] = [("feasible", 1.0, [n / 250, (50 - n) / 250]) for n in range(50)]
    others: list[Row] = [
        ("feasible", 2.0, [0.2 + (n % 70) / 87, 0.2 + (n // 70) / 87]) for n in range(4900)
    ]
    ways = ("minimize", "minimize")
    (few,), (many,) = (drawn(made(r, ways))["points"] for r in (front, front + others))
    assert len(at(many["front"])) == len(at(few["front"])) == 50


def test_a_mark_of_more_weight_covers_the_others_at_its_place() -> None:
    rows: list[Row] = [
        ("infeasible", 1.0, [0.0, 1.0]),
        ("feasible", 2.0, [0.0, 1.0]),
        ("feasible", 3.0, [1.0, 1.0]),
        ("infeasible", 4.0, [1.0, 1.0]),
        ("feasible", 5.0, [1.0, 0.0]),
    ]
    (points,) = drawn(made(rows, ("minimize", "minimize")))["points"]
    assert at(points["front"]) == [(0.0, 1.0), (1.0, 0.0)]
    assert at(points["feasible"]) == [(1.0, 1.0)] and points["infeasible"] == ""


@pytest.mark.parametrize(
    ("ways", "several"),
    [
        (("minimize",), False),
        (("minimize",), True),
        (("minimize",) * 2, False),
        (("minimize",) * 7, True),
    ],
)
def test_a_preview_is_small_however_many_trials_there_are(
    ways: tuple[str, ...], several: bool
) -> None:
    """As hard as it gets: every trial at a place of its own, each better than all before."""
    count = 5000
    rows: list[Row] = []
    for n in range(count):
        mixed = float((n * 7919) % count)
        measured = [-float(n) * (i + 1) if i % 2 == 0 else mixed for i in range(len(ways))]
        rows.append(("feasible" if n % 3 else "infeasible", mixed, measured))
    results = made(rows, ways, several=several)
    found = drawn(results)
    size = len(json.dumps(found, separators=(",", ":")))
    marks = sum(len(text) for each in found["points"] for text in each.values())
    assert LARGEST / 4 < marks <= LARGEST  # coarser, but not needlessly
    assert size < 7200
    if found["line"]:  # it still ends at the best trial
        assert at(found["line"])[-1] == at(found["points"][0]["front"])[-1]


def test_the_largest_and_the_smallest_numbers_have_a_place() -> None:
    big = 1.7e308
    rows: list[Row] = [("feasible", 1.0, [-big, 5e-324]), ("feasible", 2.0, [big, 0.0])]
    (points,) = drawn(made(rows, ("minimize", "minimize")))["points"]
    assert all(math.isfinite(share) for place in at(points["front"]) for share in place)
    assert at(points["front"])[1][0] == 1.0


@pytest.mark.parametrize(
    ("name", "kind"), [("quickstart", "front"), ("synthetic", "front"), ("nested", "front")]
)
def test_a_real_study_is_judged_as_it_says(name: str, kind: str) -> None:
    data: Mapping[str, Any] = json.loads((FIXTURES / f"{name}.json").read_bytes())
    results = StudyResults.from_dict(data)
    found = drawn(results)
    assert found["kind"] == kind and found["front"] == len(results.pareto)
    marks = [len(at(found["points"][0][of])) for of in ("front", "feasible", "infeasible")]
    assert sum(marks) + found["outside"] <= sum(t.objectives is not None for t in results.trials)
