"""Write tests/fixtures/synthetic.json: a study of made-up numbers whose trials end in every way a
record can, for Studio's tests: its numbers are no physics.

    pip install -r studio/requirements.txt pytest && pip install --no-deps -e .
    PYTHONPATH=. python studio/scripts/synthetic.py

It runs the mixed study of k4opt's own tests (``tests/support/studies.py``), so every run gives it
another id. Some uncertainties are then added, one of them zero, and the rest left out; and one
trial is made worse than another in both objectives, since no trial of that study is.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from k4opt.optimization import StudyResults, load_results
from k4opt.publication.exposure import public_snapshot
from tests.support.studies import mini_environment, mixed_study

FIXTURE = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "synthetic.json"

# the uncertainty of each objective (a, b) of a trial; a trial not named records none
DOMINATED, WORSE = 7, 0.0035  # its second objective
UNCERTAINTIES = {0: (12.5, 0.00025), 1: (0, None), 5: (None, 0.0001)}


def main() -> None:
    with tempfile.TemporaryDirectory() as scratch, pytest.MonkeyPatch.context() as patch:
        mini_environment(patch)
        data = load_results(mixed_study(Path(scratch) / "synthetic")).to_dict()
    for trial in data["trials"]:  # type: ignore[attr-defined]
        measured = [m for task in trial["tasks"].values() for m in task["measurements"]]
        for metric, value in zip("ab", UNCERTAINTIES.get(trial["number"], ()), strict=False):
            judged = trial["assessment"]
            for entry in [*measured, *(judged["objectives"] or ()), *judged["limits"]]:
                if entry["metric"] == metric:
                    entry["uncertainty"] = value
        if trial["number"] == DOMINATED:
            trial["pareto"] = False
            for entry in [*measured, *trial["assessment"]["objectives"]]:
                if entry["metric"] == "b":
                    entry["value"] = WORSE
    data["pareto"].remove(DOMINATED)  # type: ignore[attr-defined]
    shown = public_snapshot(StudyResults.from_dict(data))  # it still holds together
    assert not shown.findings
    assert not shown.paths
    FIXTURE.write_text(shown.text, encoding="utf-8")


if __name__ == "__main__":
    main()
