"""Draw the figures of Studio's bundled results, and write what Studio is expected to show.

    pip install -r studio/requirements.txt && pip install --no-deps -e .
    python studio/scripts/examples.py          # write the files
    python studio/scripts/examples.py --check  # fail if a file is not what k4opt makes today

For each result ``src/examples/<name>.json`` (the JSON export of a study) it writes
``<name>.figures.json``: the views Studio offers, each as ``k4opt.visualization`` draws it, light
and dark, with the SHA-256 of the result they are drawn from. ``tests/expected.json`` holds every
value of the examples and of the synthetic study as k4opt words it, for Studio's own tests.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import plotly

from k4opt.optimization import StudyResults, TrialResult
from k4opt.visualization import trials_figure
from k4opt.visualization.text import duration, number, when

STUDIO = Path(__file__).resolve().parent.parent
EXAMPLES = STUDIO / "src" / "examples"
SYNTHETIC = STUDIO / "tests" / "fixtures" / "synthetic.json"
EXPECTED = STUDIO / "tests" / "expected.json"
FIGURES = ".figures.json"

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
SECONDS = (0, 0.00021178, 0.0625, 1, 4.12, 59.96, 60, 166.87, 89.5, 90.5, 3599.6, 7512, 100000)
TIMES = ("2026-12-09T00:33:53+00:00", "2026-11-03T16:29:25+01:00", "then")


def views(results: StudyResults) -> list[dict[str, object]]:
    """The views of ``results`` Studio offers: the first two objectives against each other, and
    each objective against the first parameter searched."""
    objectives = results.scope.criteria.objectives
    parameter = f"parameter:{results.scope.searched[0]}"
    axes: list[tuple[str, str | None, str | None]] = []
    if len(objectives) > 1:
        axes.append(("Trade-off", None, None))
    axes += [
        (results.names.objective(o.label), parameter, f"objective:{o.label}") for o in objectives
    ]
    return [
        {"title": title}
        | {
            theme: plain(trials_figure(results, x, y, dark=theme == "dark").to_json())
            for theme in ("light", "dark")
        }
        for title, x, y in axes
    ]


def plain(figure: str) -> dict[str, Any]:
    """A figure's data and layout, without Plotly's default template: Studio has its own."""
    data: dict[str, Any] = json.loads(figure)
    data["layout"].pop("template", None)
    return data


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
            called.parameter(p.name): number(trial.candidate[p.name], p.unit)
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


def made() -> dict[Path, dict[str, object]]:
    """Every file this script writes, by path."""
    files: dict[Path, dict[str, object]] = {}
    studies = {}
    for path in [*sorted(EXAMPLES.glob("*.json")), SYNTHETIC]:
        if path.name.endswith(FIGURES):
            continue
        data = path.read_bytes()
        results = StudyResults.from_dict(json.loads(data))  # checked, as k4opt reads any result
        studies[path.stem] = worded(results)
        if path != SYNTHETIC:
            files[path.with_name(path.stem + FIGURES)] = {
                "result": hashlib.sha256(data).hexdigest(),
                "plotly": plotly.__version__,
                "views": views(results),
            }
    files[EXPECTED] = {
        "numbers": [[*given, number(*given)] for given in NUMBERS],
        "durations": [[seconds, duration(seconds)] for seconds in SECONDS],
        "times": [[time, when(time)] for time in TIMES],
        "studies": studies,
    }
    return files


def _same(path: Path, content: dict[str, object]) -> bool:
    """Whether ``path`` holds ``content``, whichever version of Plotly wrote it."""
    if not path.is_file():
        return False
    held = json.loads(path.read_text(encoding="utf-8"))
    return {**held, "plotly": None} == {**json.loads(json.dumps(content)), "plotly": None}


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
        print("run python studio/scripts/examples.py and commit what it writes", file=sys.stderr)
    return 1 if check and stale else 0


if __name__ == "__main__":
    sys.exit(main())
