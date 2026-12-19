"""Write what Studio is expected to show, by asking k4opt: the tests compare Studio with it.

    pip install -r studio/requirements.txt && pip install --no-deps -e .
    python studio/scripts/expected.py          # write the files
    python studio/scripts/expected.py --check  # fail if a file is not what k4opt makes today

``tests/expected.json`` holds every value of the studies in ``tests/fixtures`` as k4opt words it;
``tests/figures.json`` what ``k4opt.visualization.trials_figure`` draws of them on every pair of
axes and in every color; ``tests/catalog.json`` the catalog of a publication of them.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from k4opt.optimization import StudyResults, TrialResult
from k4opt.publication import CATALOG_NAME, publish
from k4opt.visualization import axis_choices, color_choices, default_axes, trials_figure
from k4opt.visualization.text import choice, duration, number, when

STUDIO = Path(__file__).resolve().parent.parent
STUDIES = [STUDIO / "tests" / "fixtures" / f"{name}.json" for name in ("quickstart", "synthetic")]
EXPECTED = STUDIO / "tests" / "expected.json"
FIGURES = STUDIO / "tests" / "figures.json"
CATALOG = STUDIO / "tests" / "catalog.json"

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
    (999950, None, None),
    (999949, None, None),
    (10000, None, None),
    (999999999, None, None),
    (5e15, None, None),
    (-16827574.8, None, None),
    (0, "mm", 0),
    (0.5, "mm", 0.125),
    (3, None, 0.35),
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
    """``trials_figure`` of ``results`` on every pair of axes, and in every color on the first."""
    axes = axis_choices(results)
    asked: list[tuple[str, str, str | None]] = [(x, y, None) for x in axes for y in axes if x != y]
    asked += [(*default_axes(results), color) for color in color_choices(results)]
    return [
        {
            "x": x,
            "y": y,
            "color": color,
            "figure": _figure(trials_figure(results, x, y, color=color)),
        }
        for x, y, color in asked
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
                "mode": trace["mode"],
                "trials": [number for _, number in trace.get("customdata", [])],
                "x": trace["x"],
                "y": trace["y"],
                "error_x": trace.get("error_x", {}).get("array"),
                "error_y": trace.get("error_y", {}).get("array"),
                "shape": trace.get("line", {}).get("shape"),
                "symbol": trace.get("marker", {}).get("symbol"),
                "shade": _shade(trace.get("marker", {})),
                "hover": trace.get("hovertext"),
            }
            for trace in data["data"]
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
    }


def catalog(studies: dict[str, StudyResults]) -> dict[str, object]:
    """The catalog ``k4opt publish`` writes of ``studies``, published a day after each other."""
    with tempfile.TemporaryDirectory() as directory:
        for results in studies.values():
            publish(results, directory)
        data: dict[str, Any] = json.loads(Path(directory, CATALOG_NAME).read_text("utf-8"))
        days = {results.id: day for day, results in enumerate(studies.values(), start=1)}
    data["studies"].sort(key=lambda entry: days[entry["id"]])
    for entry in data["studies"]:
        entry["published"] = f"2026-12-0{days[entry['id']]}T12:00:00+00:00"
        entry["software"] = None  # when it was checked is in it
    return data


def made() -> dict[Path, dict[str, object]]:
    """Every file this script writes, by path."""
    studies = {
        path.stem: StudyResults.from_dict(json.loads(path.read_bytes()))  # checked, as any result
        for path in STUDIES
    }
    return {
        EXPECTED: {
            "numbers": [[*given, number(*given)] for given in NUMBERS],
            "choices": [[value, choice(value)] for value in CHOICES],
            "durations": [[seconds, duration(seconds)] for seconds in SECONDS],
            "times": [[time, when(time)] for time in TIMES],
            "studies": {name: worded(results) for name, results in studies.items()},
        },
        CATALOG: catalog(studies),
        FIGURES: {name: drawn(results) for name, results in studies.items()},
    }


def _same(path: Path, content: dict[str, object]) -> bool:
    return path.is_file() and json.loads(path.read_text(encoding="utf-8")) == json.loads(
        json.dumps(content)
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--check", action="store_true", help="write nothing, fail on a difference")
    check = parser.parse_args().check
    stale = [(path, content) for path, content in made().items() if not _same(path, content)]
    for path, content in stale:
        if not check:
            text = json.dumps(content, ensure_ascii=False, indent=1) + "\n"
            path.write_text(text, encoding="utf-8")
        print(f"{'not current' if check else 'written'}: {path.relative_to(STUDIO)}")
    if check and stale:
        print("run python studio/scripts/expected.py and commit what it writes", file=sys.stderr)
    return 1 if check and stale else 0


if __name__ == "__main__":
    sys.exit(main())
