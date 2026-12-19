"""``trials_figure``: every trial where its values put it, as the study judged it (feasible,
infeasible, on its Pareto front), with its units, and what it cannot show said, not hidden."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("plotly")

from k4opt.optimization import StudyResults, TrialResult
from k4opt.problem import parse_problem
from k4opt.record import Assessment, Limit, ObjectiveValue
from k4opt.visualization import (
    TRIAL,
    VisualizationError,
    axis_choices,
    color_choices,
    trials_figure,
)
from tests.support.studies import split
from tests.unit.optimization.conftest import RADIUS, problem_document
from tests.unit.visualization.conftest import made_results

REPOSITORY = Path(__file__).resolve().parents[3]
EVALUATOR = "test.trade_off"


def study_of(
    directions: tuple[str, ...],
    trials: list[tuple[str, list[float] | None]],
    *,
    units: list[str] | None = None,
    constraint: float | None = None,
    parameter: dict[str, Any] | None = None,
    uncertainties: list[list[float | None]] | None = None,
) -> StudyResults:
    """A study of objectives ``analysis/m0``, ``m1``, ... in these directions, each trial
    ``(outcome, values)``, with the ``uncertainties`` of its values, if given; with
    ``constraint``, the limit ``m0 <= constraint``."""
    objectives = [("analysis", f"m{i}", d) for i, d in enumerate(directions)]
    limits = (
        [] if constraint is None else [{"stage": "analysis", "metric": "m0", "max": constraint}]
    )
    document = problem_document(objectives=objectives, constraints=limits, parameter=parameter)
    spec = parse_problem(split(document)[0])
    results = []
    for number, (outcome, values) in enumerate(trials):
        status = "valid" if outcome in ("feasible", "infeasible") else outcome
        candidate = {
            RADIUS: spec.parameters[0].choices[number % 2] if parameter else 100.0 + number
        }
        if values is None:
            results.append(TrialResult(number, status, candidate, message=f"{outcome} here"))
            continue
        measured = tuple(
            ObjectiveValue(
                EVALUATOR,
                "analysis",
                f"m{i}",
                d,
                v,
                (units or ["mm"] * 9)[number],
                uncertainties[number][i] if uncertainties else None,
            )
            for i, (d, v) in enumerate(zip(directions, values, strict=True))
        )
        bound = (
            ()
            if constraint is None
            else (
                Limit(
                    EVALUATOR,
                    "analysis",
                    "m0",
                    "max",
                    constraint,
                    "mm",
                    values[0],
                    None,
                    values[0] - constraint,
                    outcome == "feasible",
                ),
            )
        )
        assessment = Assessment(measured, bound, outcome == "feasible")
        results.append(
            TrialResult(number, status, candidate, assessment, record="r", sha256="0" * 64)
        )
    return made_results(document, results, "trade-0")


def traces(figure: Any) -> dict[str, Any]:
    return {trace.name: trace for trace in figure.data}


def numbers(trace: Any) -> list[int]:
    return [number for _, number in trace.customdata]


def notes(figure: Any) -> str:
    return " ".join(annotation.text for annotation in figure.layout.annotations)


@pytest.mark.parametrize(
    "directions",
    [
        ("minimize", "minimize"),
        ("minimize", "maximize"),
        ("maximize", "minimize"),
        ("maximize", "maximize"),
    ],
)
def test_two_objectives_show_the_front_and_its_step_line_in_their_directions(
    directions: tuple[str, str],
) -> None:
    signs = [1 if d == "minimize" else -1 for d in directions]
    points = [[1, 9], [2, 4], [4, 2], [9, 1], [5, 5], [8, 8]]  # a front of 4, in minimize space
    study = study_of(
        directions, [("feasible", [s * v for s, v in zip(signs, p, strict=True)]) for p in points]
    )
    assert study.pareto == (0, 1, 2, 3)
    figure = trials_figure(study)
    shown = traces(figure)
    assert numbers(shown["on the Pareto front"]) == [0, 1, 2, 3]
    assert numbers(shown["feasible"]) == [4, 5]
    line = shown["Pareto front"]
    assert line.line.shape == "hv" and figure.data[0] is line  # under the markers
    ordered = sorted(points[:4])  # by the first objective, to be minimized
    assert list(line.x) == [signs[0] * p[0] for p in ordered]
    assert list(line.y) == [signs[1] * p[1] for p in ordered]
    assert not notes(figure)  # the whole front, no projection


def test_three_objectives_are_a_projection_of_the_whole_front() -> None:
    study = study_of(
        ("minimize",) * 3,
        [("feasible", [1, 1, 9]), ("feasible", [2, 2, 1]), ("feasible", [3, 3, 0])],
    )
    figure = trials_figure(study)  # m0 against m1: trial 2 is dominated there, not in all three
    assert study.pareto == (0, 1, 2)
    assert numbers(traces(figure)["on the Pareto front"]) == [0, 1, 2]
    assert "Pareto front" not in [t.name for t in figure.data if t.mode == "lines"]
    assert "Pareto front of its 3 objectives, projected on these axes" in notes(figure)


def test_one_objective_is_shown_against_the_first_parameter() -> None:
    study = study_of(("maximize",), [("feasible", [1.0]), ("feasible", [3.0]), ("feasible", [2.0])])
    figure = trials_figure(study)
    assert figure.layout.xaxis.title.text.startswith(f"{RADIUS}<br>")
    assert figure.layout.yaxis.title.text.startswith("m0 [mm], maximize<br>")
    assert numbers(traces(figure)["on the Pareto front"]) == [1]  # the best one


def test_infeasible_trials_and_those_without_a_result_are_told_apart() -> None:
    study = study_of(
        ("minimize", "minimize"),
        [
            ("feasible", [1, 5]),
            ("infeasible", [6, 1]),
            ("feasible", [2, 6]),
            ("invalid", None),
            ("failed", None),
            ("running", None),
        ],
        constraint=4,
    )
    assert study.pareto == (0,)  # the infeasible trial 1 would win in b, but is not feasible
    figure = trials_figure(study)
    shown = traces(figure)
    infeasible = shown["infeasible (a limit violated)"]
    assert numbers(infeasible) == [1] and infeasible.marker.symbol == "x-thin-open"
    assert "violates m0 max 4 mm by 2 mm" in infeasible.hovertext[0]
    assert numbers(shown["feasible"]) == [2]
    assert "Not shown, without a value on these axes: 1 failed, 1 invalid, 1 running" in notes(
        figure
    )
    assert "Pareto front of its 2 objectives and 1 constraint, projected" not in notes(figure)
    parameters = trials_figure(study, f"parameter:{RADIUS}", f"parameter:{RADIUS}")
    assert numbers(traces(parameters)["no result"]) == [3, 4, 5]  # where they were proposed
    assert "invalid here" in traces(parameters)["no result"].hovertext[0]


def test_the_axes_carry_their_units_and_the_hover_every_value() -> None:
    study = study_of(("minimize", "minimize"), [("feasible", [1.5, 2.0])])
    figure = trials_figure(study)
    assert figure.layout.xaxis.title.text == (
        "m0 [mm], minimize<br><sup>test.trade_off · analysis</sup>"
    )
    hover = traces(figure)["on the Pareto front"].hovertext[0]
    assert hover.startswith("<b>trial 0</b>: feasible, on the Pareto front")
    assert f"{RADIUS} = 100" in hover and "m0 = 1.5 mm" in hover


def test_values_in_two_units_are_not_drawn_on_one_axis() -> None:
    study = study_of(
        ("minimize", "minimize"), [("feasible", [1, 2]), ("feasible", [2, 1])], units=["mm", "cm"]
    )
    with pytest.raises(VisualizationError, match=r"several units \(cm, mm\)"):
        trials_figure(study)


def test_an_axis_the_study_does_not_have_is_refused() -> None:
    study = study_of(("minimize", "minimize"), [("feasible", [1, 2])])
    assert axis_choices(study) == (
        "objective:test.trade_off/analysis/m0",
        "objective:test.trade_off/analysis/m1",
        f"parameter:{RADIUS}",
    )
    with pytest.raises(VisualizationError, match="has no axis 'objective:m2'"):
        trials_figure(study, "objective:m2")


def test_a_study_without_trials_says_so() -> None:
    figure = trials_figure(study_of(("minimize", "minimize"), []))
    assert not [trace for trace in figure.data if trace.mode == "markers"]
    assert "No trial has values on these axes yet" in notes(figure)
    one = trials_figure(study_of(("minimize", "minimize"), [("feasible", [1, 2])]))
    assert numbers(traces(one)["on the Pareto front"]) == [0]
    assert "Pareto front" not in traces(one)  # no line for one point


def test_a_categorical_parameter_is_a_category_axis() -> None:
    study = study_of(
        ("minimize",),
        [("feasible", [2]), ("feasible", [1])],
        parameter={
            "targets": {"geometry": "InnerTracker_Barrel_radius_1"},
            "type": "categorical",
            "choices": ["thin", "thick"],
        },
    )
    figure = trials_figure(study)
    assert figure.layout.xaxis.type == "category"
    assert sorted(x for t in figure.data for x in t.x) == ["thick", "thin"]


def test_a_real_study_is_drawn_from_its_published_snapshot_without_optuna(tmp_path: Path) -> None:
    from k4opt.optimization import load_results
    from k4opt.publication import publish
    from tests.support.studies import mixed_study

    results = load_results(mixed_study(tmp_path / "s"))
    publish(results, tmp_path / "pub")
    expected = without_template(trials_figure(results).to_json())
    code = f"""
import sys
sys.modules["optuna"] = None  # importing it fails
from k4opt.publication import open_publication
from k4opt.visualization import trials_figure
publication = open_publication({str(tmp_path / "pub")!r})
(entry,) = publication.catalog().studies
print(trials_figure(publication.study(entry)).to_json(), end="")
assert not [m for m, held in sys.modules.items() if m.startswith("optuna") and held]
"""
    path = os.pathsep.join([str(REPOSITORY), os.environ.get("PYTHONPATH", "")])
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
        env=os.environ | {"PYTHONPATH": path},
    )
    assert result.returncode == 0, result.stderr
    assert without_template(result.stdout) == expected  # the figure of the study itself


def without_template(figure: str) -> dict[str, Any]:
    """A figure's data and layout, without the template a process makes the default."""
    data: dict[str, Any] = json.loads(figure)
    data["layout"].pop("template", None)
    return data


def test_the_feasible_trials_are_shaded_by_a_value_and_the_front_is_a_diamond() -> None:
    study = study_of(
        ("minimize", "minimize"),
        [("feasible", [1, 9]), ("feasible", [9, 1]), ("feasible", [9, 9]), ("infeasible", [0, 0])],
        constraint=10,
    )
    assert color_choices(study) == (
        TRIAL,
        "objective:test.trade_off/analysis/m0",
        "objective:test.trade_off/analysis/m1",
        "parameter:radius",
    )
    plain, shaded = trials_figure(study), trials_figure(study, color="parameter:radius")
    assert plain.layout.coloraxis.colorscale is None
    front, feasible = traces(shaded)["on the Pareto front"], traces(shaded)["feasible"]
    assert front.marker.symbol == "diamond" and front.marker.coloraxis == "coloraxis"
    assert list(front.marker.color) == [100.0, 101.0] and list(feasible.marker.color) == [102.0]
    infeasible = traces(shaded)["infeasible (a limit violated)"]
    assert infeasible.marker.coloraxis is None  # its own color: it is not to be compared
    assert shaded.layout.coloraxis.colorbar.title.text == RADIUS  # its title, no source line
    # the shade is the points'
    assert traces(shaded)["Pareto front"].line.color == "rgba(137, 135, 129, 0.4)"
    by_number = trials_figure(study, color=TRIAL, dark=True)
    assert list(traces(by_number)["feasible"].marker.color) == [2]
    assert by_number.layout.coloraxis.colorscale[0][1] == "#184f95"  # near the dark surface


def test_a_categorical_parameter_or_an_unknown_value_shades_nothing() -> None:
    parameter = {"type": "categorical", "choices": [100, 200]}
    study = study_of(("minimize",), [("feasible", [1.0]), ("feasible", [2.0])], parameter=parameter)
    assert color_choices(study) == (TRIAL, "objective:test.trade_off/analysis/m0")
    for key in ("parameter:radius", "objective:nothing"):
        with pytest.raises(VisualizationError, match="cannot be colored by"):
            trials_figure(study, color=key)


def test_a_highlight_leaves_the_other_trials_faint_and_rings_the_reference() -> None:
    study = study_of(
        ("minimize", "minimize"),
        [("feasible", [1, 9]), ("feasible", [9, 1]), ("feasible", [9, 9]), ("infeasible", [0, 0])],
        constraint=8,
    )
    figure = trials_figure(study, highlight=[1], reference=0)
    shown = traces(figure)
    assert list(shown["on the Pareto front"].marker.opacity) == [1.0, 1.0]  # 0 the reference
    assert list(shown["feasible"].marker.opacity) == [0.18]
    ring = shown["reference: trial 0"]
    assert list(ring.customdata) == [[study.id, 0]] and ring.marker.symbol == "circle-open"
    assert ring.marker.color == "#0b0b0b"  # the ink: an open symbol takes the marker's color
    assert traces(trials_figure(study))["feasible"].marker.opacity is None


def test_a_study_of_a_level_below_is_drawn_by_the_objective_it_is_judged_by(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.optimization import load_results
    from k4opt.visualization import axis_choices, default_axes, history_figure
    from tests.support.studies import nested_study

    inner = load_results(nested_study(tmp_path / "s", monkeypatch)).trial(0).inner
    assert inner is not None
    seen = "objective:test.candidate_check/analysis/seen"
    objectives = [key for key in axis_choices(inner) if key.startswith("objective:")]
    assert objectives == [seen]  # not the cells the level above compares
    # the parameter it searches first, the one the level above fixed after it
    assert [key for key in axis_choices(inner) if key.startswith("parameter:")] == [
        "parameter:x",
        "parameter:radius",
    ]
    assert default_axes(inner) == ("parameter:x", seen)
    trials_figure(inner)
    history_figure(inner)


def test_a_point_names_its_trial_among_those_of_every_study(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import plotly.graph_objects as go
    import plotly.io as pio

    from k4opt.optimization import load_results
    from k4opt.visualization import default_axes
    from tests.support.studies import nested_study

    top = load_results(nested_study(tmp_path / "s", monkeypatch))
    below = [trial.inner for trial in top.trials if trial.inner is not None]
    studies = {study.id: study for study in (top, *below)}
    assert len(below) == 2 and len(studies) == 3  # each with a trial 0
    # the points of all of them in one figure, in another order, as its JSON holds them
    drawn = [trace for study in studies.values() for trace in trials_figure(study).data]
    figure = pio.from_json(go.Figure(drawn[::-1]).to_json())
    named = []
    for trace in figure.data:
        for x, hover, (study_id, number) in zip(
            trace.x, trace.hovertext or (), trace.customdata or (), strict=False
        ):
            study = studies[study_id]
            parameter = default_axes(study)[0].removeprefix("parameter:")
            assert study.trial(number).candidate[parameter] == x
            assert hover.startswith(f"<b>trial {number}</b>")
            named.append((study_id, number))
    assert sorted(named) == sorted((s.id, t.number) for s in studies.values() for t in s.trials)


def test_the_analysis_of_a_study_of_a_level_below_is_over_what_it_searches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.optimization import load_results
    from k4opt.visualization import VisualizationError, parallel_figure, rank_figure, slice_figure
    from tests.support.studies import nested_study

    inner = load_results(nested_study(tmp_path / "s", monkeypatch)).trial(0).inner
    assert inner is not None
    (dimension, *_) = parallel_figure(inner).data[0].dimensions
    assert dimension.label == "x" and len(parallel_figure(inner).data[0].dimensions) == 2
    assert len([axis for axis in slice_figure(inner).layout if axis.startswith("xaxis")]) == 1
    with pytest.raises(VisualizationError, match="the study searches 1"):
        rank_figure(inner)


def test_the_model_of_a_study_of_a_level_below_is_what_that_level_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.optimization import load_results
    from k4opt.visualization import task_graph
    from tests.support.studies import nested_study

    top = load_results(nested_study(tmp_path / "s", monkeypatch))
    inner = top.trial(0).inner
    assert inner is not None
    graph = {node.id: node for node in task_graph(inner, stack=False).nodes}
    measured = [id for id in graph if id.startswith(("objective:", "constraint:"))]
    assert measured == ["objective:test.candidate_check/analysis/seen"]
    # what only the level above reads is not run at this level
    assert "gamma/test.cell_count" not in graph and "gamma/simulation" not in graph
    radius = top.trial(0).candidate["radius"]
    assert graph["parameter:radius"].details == (f"fixed: {radius:.4g}",)  # no unit
    whole = {node.id for node in task_graph(top, stack=False).nodes}
    assert {"gamma/test.cell_count", "gamma/simulation"} <= whole


def bars(trace: Any, axis: str) -> list[float | None] | None:
    """The lengths of the error bars of ``trace`` along ``axis`` (``x`` or ``y``), ``None`` if it
    draws none."""
    drawn = trace[f"error_{axis}"].array
    return None if drawn is None else list(drawn)


def test_each_objective_has_its_own_uncertainty_as_its_error_bar() -> None:
    study = study_of(
        ("minimize", "minimize"),
        [("feasible", [1, 9]), ("feasible", [9, 1])],
        uncertainties=[[0.1, 0.9], [0.2, 0.8]],
    )
    m0, m1 = axis_choices(study)[:2]
    front = traces(trials_figure(study))["on the Pareto front"]
    assert (bars(front, "x"), bars(front, "y")) == ([0.1, 0.2], [0.9, 0.8])
    assert front.error_x.type == front.error_y.type == "data"  # lengths, no percentages
    assert front.error_x.symmetric is not False and front.error_x.arrayminus is None
    turned = traces(trials_figure(study, m1, m0))["on the Pareto front"]
    assert (bars(turned, "x"), bars(turned, "y")) == ([0.9, 0.8], [0.1, 0.2])


def test_a_parameter_has_no_error_bars_on_either_axis() -> None:
    study = study_of(
        ("minimize",), [("feasible", [1]), ("feasible", [2])], uncertainties=[[3], [4]]
    )
    objective, parameter = axis_choices(study)
    shown = traces(trials_figure(study))  # the objective against the parameter
    assert bars(shown["on the Pareto front"], "x") is None
    assert bars(shown["on the Pareto front"], "y") == [3] and bars(shown["feasible"], "y") == [4]
    turned = traces(trials_figure(study, objective, parameter))["feasible"]
    assert bars(turned, "x") == [4] and bars(turned, "y") is None


def test_an_uncertainty_of_zero_is_recorded_and_a_missing_one_is_not() -> None:
    import plotly.io as pio

    study = study_of(
        ("minimize", "minimize"),
        [("feasible", [1, 9]), ("feasible", [5, 5]), ("feasible", [9, 1])],
        uncertainties=[[0.5, None], [None, None], [0, None]],
    )
    figure = trials_figure(study)
    for drawn in (figure, pio.from_json(figure.to_json())):  # as a page reads it, too
        front = traces(drawn)["on the Pareto front"]
        assert bars(front, "x") == [0.5, None, 0]
        assert bars(front, "y") is None  # no trial recorded one: no error bars at all
        # Plotly.js draws None as a bar of no length: only without caps does it leave no mark
        assert front.error_x.width == 0
    recorded, missing, zero = traces(figure)["on the Pareto front"].hovertext
    assert "m0 = 1 ± 0.5 mm" in recorded
    assert "m0 = 5 mm" in missing and "±" not in missing
    assert "m0 = 9 ± 0 mm" in zero


def test_only_highlighted_trials_and_the_reference_keep_their_error_bars() -> None:
    study = study_of(
        ("minimize", "minimize"),
        [("feasible", [1, 9]), ("feasible", [5, 5]), ("feasible", [9, 1]), ("feasible", [9, 9])],
        uncertainties=[[0.1, 0.2], [0.3, 0.4], [0.5, 0.6], [0.7, 0.8]],
    )
    shown = traces(trials_figure(study, highlight=[2], reference=0))
    front = shown["on the Pareto front"]
    assert numbers(front) == [0, 1, 2]
    assert (bars(front, "x"), bars(front, "y")) == ([0.1, None, 0.5], [0.2, None, 0.6])
    assert bars(shown["feasible"], "x") is None and bars(shown["feasible"], "y") is None
    ring = shown["reference: trial 0"]  # around the mark, which has the bars
    assert bars(ring, "x") is None and bars(ring, "y") is None


@pytest.mark.parametrize("options", [{}, {"color": TRIAL}, {"dark": True}])
def test_every_error_bar_is_on_the_trial_its_point_names(options: dict[str, Any]) -> None:
    # every group in the study's order turn by turn, the front not in the order of its line
    trials = [
        ("feasible", [9, 1]),
        ("infeasible", [20, 2]),
        ("feasible", [9, 9]),
        ("failed", None),
        ("feasible", [1, 9]),
        ("infeasible", [30, 3]),
        ("feasible", [8, 8]),
        ("feasible", [4, 4]),
    ]
    recorded = [[0.1 * n if n != 4 else None, 0.01 * n if n != 5 else 0] for n in range(8)]
    study = study_of(("minimize", "minimize"), trials, constraint=10, uncertainties=recorded)
    figure = trials_figure(study, **options)
    marks = [trace for trace in figure.data if trace.customdata is not None]
    assert [numbers(trace) for trace in marks] == [[0, 4, 7], [2, 6], [1, 5]]
    for trace in marks:
        points = zip(
            trace.customdata, trace.x, trace.y, bars(trace, "x"), bars(trace, "y"), strict=True
        )
        for (study_id, number), x, y, along_x, along_y in points:
            m0, m1 = study.trial(number).assessment.objectives
            assert study_id == study.id and (x, y) == (m0.value, m1.value)
            assert (along_x, along_y) == (m0.uncertainty, m1.uncertainty) == tuple(recorded[number])
    line = traces(figure)["Pareto front"]
    assert bars(line, "x") is None and bars(line, "y") is None
    assert line.line.color != marks[0].error_x.color  # it runs along the bars: they stay visible


def test_the_notes_keep_their_distance_from_the_axis_however_tall_the_figure_is() -> None:
    study = study_of(("minimize", "minimize"), [("feasible", [1, 2]), ("failed", None)])
    figure = trials_figure(study)
    (note,) = figure.layout.annotations
    assert (note.yref, note.y, note.yanchor) == ("paper", 0, "top")  # from the axis, in pixels
    assert -figure.layout.margin.b < note.yshift < 0


def test_choices_that_round_alike_are_told_apart_on_hover() -> None:
    parameter = {"type": "categorical", "choices": [10001, 10002]}
    study = study_of(("minimize",), [("feasible", [1.0]), ("feasible", [2.0])], parameter=parameter)
    hovers = [text for t in trials_figure(study).data for text in t.hovertext or ()]
    assert sorted(line for text in hovers for line in text.split("<br>") if RADIUS in line) == [
        f"{RADIUS} = 10001",
        f"{RADIUS} = 10002",
    ]
