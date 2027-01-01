"""The lifecycle of a measurement, alike in the session's own process and in worker processes: its
``check`` once per evaluation, where the session runs, before anything of the candidate is
created; then one new instance per evaluation, where the evaluation runs, which checks its
settings again and measures. Logged by :class:`tests.support.measured.Checked` from whatever
process did it."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.execution import RunOutcome, RunRequest
from tests.support import stack
from tests.support.geometry import MINI_COMPACT
from tests.support.measurements import beside, entry
from tests.support.problems import statistics
from tests.support.specs import open_spec
from tests.unit.execution.test_parallel import mini_k4geo  # noqa: F401 - a fixture

RADIUS = "radius"
VALUES = [150.0, 300.0, 450.0]


def given(x: float) -> str:
    return json.dumps({"x": x})


def problem(path: Path, doc: dict[str, Any]) -> Path:
    """A problem whose radius sets the geometry and whose ``x`` what ``test.lifecycle`` is given,
    which reads no stage."""
    doc = copy.deepcopy(doc)
    doc["geometry"] = MINI_COMPACT
    doc["parameters"] = {
        RADIUS: {
            "targets": {"geometry": "InnerTracker_Barrel_radius_1"},
            "type": "continuous",
            "unit": "mm",
        },
        "x": {
            "type": "categorical",
            "choices": [given(x) for x in VALUES],
            "targets": {"evaluators": {"test.lifecycle": "given"}},
        },
    }
    lifecycle = entry("Checked")
    del lifecycle["settings"]["given"]
    doc["evaluators"] = {
        "test.lifecycle": lifecycle,
        "test.cell_count": entry("CellCount", {"events": "gamma"}),  # what simulates the sample
    }
    path.write_text(yaml.safe_dump(doc))
    beside(path.parent)
    return path


@pytest.mark.parametrize("workers", ["inline", 2])
def test_each_candidate_is_checked_here_and_measured_once_where_it_runs(
    tmp_path: Path, doc: dict[str, Any], monkeypatch: pytest.MonkeyPatch, workers: int | str
) -> None:
    log = tmp_path / "lifecycle.log"
    monkeypatch.setenv("MEASURED_LOG", str(log))
    stack.install(monkeypatch)
    path = problem(tmp_path / "p.yaml", doc)
    requests = [
        RunRequest({RADIUS: x, "x": given(x)}, tmp_path / f"c{i}", statistics(path))
        for i, x in enumerate(VALUES)
    ]
    with open_spec(path, workers=workers) as session:  # type: ignore[arg-type]
        assert not log.exists()  # binding the class created nothing and ran none of its code
        with session.evaluate_each(requests) as evaluations:
            outcomes = [outcome for _, outcome in evaluations]
    assert all(isinstance(o, RunOutcome) and o.candidate.status == "valid" for o in outcomes)
    lines = [line.split() for line in log.read_text().splitlines()]
    here = str(os.getpid())
    measured = [(pid, float(x)) for kind, pid, x in lines if kind == "measure"]
    checks = [(pid, float(x)) for kind, pid, x in lines if kind == "check"]
    # each measured once, with its own setting: never in the session's process with workers
    assert sorted(x for _, x in measured) == VALUES
    assert {pid == here for pid, _ in measured} == {workers == "inline"}
    # checked once in the session's own process, and once by the instance that measures
    assert sorted(x for pid, x in checks if pid == here) == (
        sorted(VALUES * 2) if workers == "inline" else VALUES
    )
    assert len(checks) == 2 * len(VALUES)
