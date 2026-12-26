"""k4Opt Studio shows what k4opt says: its own tests (``studio/tests``) compare it with files that
hold what k4opt makes of the studies in ``studio/tests/fixtures``, and the test here fails when
such a file is not what k4opt makes today. After a change that is meant, write them again:

    K4OPT_WRITE_STUDIO=1 python -m pytest tests/unit/visualization/test_studio.py

``expected.json`` holds every value of the studies as k4opt words it, of a nested one at every
level; ``figures.json`` what ``trials_figure`` draws of them on every pair of axes, in every color
and with some of the trials highlighted; ``parallel.json`` the axes and lines of
``parallel_figure``; ``effects.json`` the averages of a complete grid; ``catalog.json`` the
catalog of a publication of them.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from k4opt.optimization import About, StudyResults, TrialResult
from k4opt.optimization.effects import plan
from k4opt.publication import CATALOG_NAME, publish
from k4opt.visualization import (
    axis_choices,
    color_choices,
    default_axes,
    parallel_figure,
    trials_figure,
)
from k4opt.visualization.text import choice, duration, number, when

TESTS = Path(__file__).resolve().parents[3] / "studio" / "tests"

# what the catalog says of the fixtures, which are published snapshots: these do not say it
SAID = {
    "quickstart": About(
        "Two ECAL cell sizes in a few minutes",
        "The whole workflow with 50 photons for each cell size. Not a measurement.",
        ("calorimetry",),
    ),
    "synthetic": About(
        "Barrel radius against its inverse",
        "A made-up trade-off on a small geometry, with trials that end in every way.",
        ("test data",),
    ),
}

# numbers whose wording is easily got wrong: ties (rounded to even), exponents, prefixes, limits
NUMBERS: list[tuple[object, str | None, float | None]] = [
    (0.78125, None, None),
    (0.78135, None, None),
    (0.0001, "m", None),
    (0.00001234, "m", None),
    (0.00009999999, "m", None),
    (9999.96, "mm", None),
    (99999.5, "mm", None),
    (999999.5, "mm", None),
    (1234567, "mm", None),
    (1234567, "1", 12345.6),
    (9999.4, None, None),
    (9999.6, None, None),
    (-9999.6, None, 12.0),
    (999950, None, None),
    (999949, None, None),
    (10000, None, None),
    (999999999, None, None),
    (5e15, None, None),
    (-16827574.8, None, None),
    (0, "mm", 0),
    (0.5, "mm", 0.125),
    (3, None, 0.35),
    (125.12345678, "GeV", 0.00213),
    (-99.96, None, 0.0995),
    (123456.78125, "mm", 0.05),
    (1234567.8, None, 9.96),
    (0.1 + 0.2, None, 1e-30),
    (9999.4, None, 12.0),
    (9999.6, None, 12.0),
    (999950, None, 12.0),
    ("tungsten", None, None),
    (True, None, None),
]
CHOICES = (10001, 10002, 20.0, 0.12341, -3, 0.0001, True, "thin")
SECONDS = (
    0,
    0.00021178,
    0.996,
    0.9949,
    0.1666,
    0.0625,
    1,
    4.12,
    59.96,
    60,
    166.87,
    89.5,
    90.5,
    3599.6,
    7512,
    100000,
)
TIMES = (
    "2026-12-09T00:33:53+00:00",
    "2026-11-03T16:29:25+01:00",
    "2026-11-03T15:29:25",  # no offset: UTC, as k4opt takes it, whatever the reader's own zone
    "2026-11-03T15:29",
    "then",
)


def drawn(results: StudyResults) -> list[dict[str, object]]:
    """``trials_figure`` of ``results`` on every pair of axes, and on the first in every color and
    with every other trial highlighted."""
    axes = axis_choices(results)
    first = default_axes(results)
    some = [trial.number for trial in results.trials][::2]
    asked: list[tuple[str, str, str | None, list[int] | None]] = [
        (x, y, None, None) for x in axes for y in axes if x != y
    ]
    asked += [(*first, color, None) for color in color_choices(results)]
    asked += [(*first, color, some) for color in (None, color_choices(results)[0])]
    return [
        {
            "x": x,
            "y": y,
            "color": color,
            "highlight": highlight,
            "figure": _figure(trials_figure(results, x, y, color=color, highlight=highlight)),
        }
        for x, y, color, highlight in asked
    ]


def _figure(figure: Any) -> dict[str, object]:
    """What of ``figure`` is the study's: its points, the trials they stand for, and its words."""
    data = json.loads(figure.to_json())
    layout = data["layout"]
    bar = layout.get("coloraxis", {}).get("colorbar")
    return {
        "x": layout["xaxis"]["title"]["text"].split("<br>")[0],
        "y": layout["yaxis"]["title"]["text"].split("<br>")[0],
        "color": None if bar is None else bar["title"]["text"],
        "notes": [
            line
            for annotation in layout.get("annotations", [])
            for line in annotation["text"].split("<br>")
        ],
        "traces": [
            {
                "name": trace["name"],
                "rank": trace.get("legendrank"),
                "mode": trace["mode"],
                "trials": [number for _, number in trace.get("customdata", [])],
                "x": trace["x"],
                "y": trace["y"],
                "error_x": trace.get("error_x", {}).get("array"),
                "error_y": trace.get("error_y", {}).get("array"),
                "shape": trace.get("line", {}).get("shape"),
                "symbol": trace.get("marker", {}).get("symbol"),
                "shade": _shade(trace.get("marker", {})),
                "opacity": trace.get("marker", {}).get("opacity"),
                "hover": trace.get("hovertext"),
            }
            for trace in data["data"]
        ],
    }


def lines(results: StudyResults) -> dict[str, object]:
    """``parallel_figure`` of ``results``: its trials, the feasible ones, and what each has on every
    axis, a choice as it reads, and by what it is colored."""
    (trace,) = json.loads(parallel_figure(results).to_json())["data"]
    return {
        "trials": [trial.number for trial in results.trials if trial.outcome == "feasible"],
        "colors": trace["line"]["color"],
        "isReversed": trace["line"]["reversescale"],
        "axes": [
            {
                "label": axis["label"],
                "values": [axis["ticktext"][at] for at in axis["values"]]
                if "ticktext" in axis
                else axis["values"],
            }
            for axis in trace["dimensions"]
        ],
    }


def _shade(marker: dict[str, Any]) -> object:
    return marker["color"] if "coloraxis" in marker else None


def worded(results: StudyResults) -> dict[str, object]:
    """Every value of ``results`` Studio shows, as k4opt words it."""
    return {
        "id": results.id,
        "name": results.name,
        "created": when(results.created),
        "parent": results.scope.parent and dict(results.scope.parent),
        "path": list(results.scope.path),
        "trials": [_trial(results, trial) for trial in results.trials],
    }


def _trial(results: StudyResults, trial: TrialResult) -> dict[str, object]:
    called = results.names
    assessment = trial.assessment
    objectives = () if assessment is None else assessment.objectives or ()
    limits = () if assessment is None else assessment.limits
    return {
        "number": trial.number,
        "outcome": trial.outcome,
        "pareto": trial.number in results.pareto,
        "parameters": {
            called.parameter(p.name): (choice if p.kind == "categorical" else number)(
                trial.candidate[p.name], p.unit
            )
            for p in results.problem.parameters
            if p.name in trial.candidate
        },
        "objectives": {
            called.objective(o.label): {
                "text": number(o.value, o.unit, o.uncertainty),
                "value": o.value,
                "uncertainty": o.uncertainty,
                "unit": o.unit,
            }
            for o in objectives
        },
        "limits": [
            {
                "constraint": called.constraint(limit.label),
                "bound": limit.bound,
                "limit": number(limit.limit, limit.unit),
                "value": None if limit.value is None else number(limit.value, limit.unit),
                "satisfied": limit.satisfied,
            }
            for limit in limits
        ],
        "time": None if trial.elapsed_seconds is None else duration(trial.elapsed_seconds),
        "stages": {label: duration(seconds) for label, seconds in trial.stage_seconds.items()},
        "message": trial.message,
        "selected": trial.selected
        and {"study": trial.selected["study"], "trial": trial.selected["trial"]},
        "inner": trial.inner and worded(trial.inner),
    }


def averages(results: StudyResults) -> dict[str, object]:
    """The averages k4opt makes of ``results``, whichever software is installed."""
    return plan(results).run() | {"made_with": {"k4opt": "of today"}}


def catalog(studies: dict[str, StudyResults], directory: Path) -> dict[str, object]:
    """The catalog ``k4opt publish`` writes of ``studies``, published a day after each other."""
    for name, results in studies.items():
        publish(results, directory, about=SAID[name])
    data: dict[str, Any] = json.loads((directory / CATALOG_NAME).read_text(encoding="utf-8"))
    days = {results.id: day for day, results in enumerate(studies.values(), start=1)}
    data["studies"].sort(key=lambda entry: days[entry["id"]])
    for entry in data["studies"]:
        entry["published"] = f"2026-12-0{days[entry['id']]}T12:00:00+00:00"
        entry["software"] = None  # when it was checked is in it
    return data


@pytest.fixture
def studies() -> dict[str, StudyResults]:
    return {name: _read(name) for name in ("quickstart", "synthetic")}


def _read(name: str) -> StudyResults:
    path = TESTS / "fixtures" / f"{name}.json"
    return StudyResults.from_dict(json.loads(path.read_bytes()))


def test_studio_is_compared_with_what_k4opt_makes_today(
    studies: dict[str, StudyResults], tmp_path: Path
) -> None:
    nested = _read("nested")
    inner = nested.trials[0].inner
    assert inner is not None
    made = {
        "expected.json": {
            "numbers": [[*given, number(*given)] for given in NUMBERS],
            "choices": [[value, choice(value)] for value in CHOICES],
            "durations": [[seconds, duration(seconds)] for seconds in SECONDS],
            "times": [[time, when(time)] for time in TIMES],
            "studies": {
                name: worded(results) for name, results in {**studies, "nested": nested}.items()
            },
        },
        "figures.json": {
            name: drawn(results) for name, results in {**studies, "inner": inner}.items()
        },
        "parallel.json": {
            name: lines(results) for name, results in {**studies, "grid": _read("grid")}.items()
        },
        "effects.json": averages(_read("grid")),
        "catalog.json": catalog(studies, tmp_path),
    }
    texts = {
        name: json.dumps(content, ensure_ascii=False, indent=1) + "\n"
        for name, content in made.items()
    }
    if os.environ.get("K4OPT_WRITE_STUDIO"):
        for name, text in texts.items():
            (TESTS / name).write_text(text, encoding="utf-8")
    stale = [
        name
        for name, text in texts.items()
        if not (TESTS / name).exists()
        or json.loads((TESTS / name).read_text(encoding="utf-8")) != json.loads(text)
    ]
    assert not stale, "not what k4opt makes today: write them again, as this file's docstring says"
