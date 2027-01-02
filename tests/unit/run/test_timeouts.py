"""Time limits of the stages and measurements of a study."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from k4opt.execution import _placement
from k4opt.plan import plan_of
from k4opt.plan.cost import cost_of
from k4opt.plan.explain import explain, explained
from k4opt.run.study import _differences, _unlimited
from k4opt.study import load
from tests.support import stack
from tests.support.in_place import K4OPT
from tests.unit.run.conftest import HITS, ONE, command, results, simulated, workspace

REPO = Path(__file__).parents[3]
LIMITED = ONE + "simulation: {timeout: 1 s}\n"
SLOW = '''

class Slow(Measurement):
    """Takes its time."""

    count = Metric("1")

    def measure(self):
        import time

        time.sleep(30)
        return {"count": 1}
'''


def test_a_simulation_that_runs_too_long_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = workspace(tmp_path, monkeypatch, sleep=30)
    [line] = results(root, LIMITED)
    assert line["outcome"] == "failed"
    assert line["why"].startswith("the simulation of g at energy 1 GeV failed: ")
    assert "ran longer than 1 s and was killed" in line["why"]


def test_a_higher_limit_repeats_what_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = workspace(tmp_path, monkeypatch, sleep=30, once=str(tmp_path / "slept"))
    [line] = results(root, LIMITED)
    assert line["outcome"] == "failed"
    [line] = results(root, LIMITED.replace("1 s", "1 h"), "--repeat-failed")
    assert line["outcome"] == "complete", line
    started = simulated(root)
    [line] = results(root, LIMITED.replace("1 s", "2 h"))  # its records are read as they are
    assert line["outcome"] == "complete" and simulated(root) == started
    [line] = results(root, LIMITED.replace("1 s", "3 h"), "--reuse", root / "runs/a", name="b")
    assert line["outcome"] == "complete" and simulated(root) == started


def test_adding_or_removing_the_only_limit_of_a_section_is_no_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = workspace(tmp_path, monkeypatch)
    own = ONE.replace("theta: 90 deg}", "theta: 90 deg, simulation: {timeout: 2 h}}")
    for text in (LIMITED.replace("1 s", "1 h"), ONE, own, ONE):
        [line] = results(root, text)
        assert line["outcome"] == "complete", line
    assert simulated(root) == 2


def limited(seconds: int | None) -> dict[str, object]:
    """A study with a limit at each place that takes one, or with none."""
    limit = {} if seconds is None else {"timeout": seconds}
    only = {"simulation": limit, "reconstruction": limit} if limit else {}  # sections of a limit
    sample = {"particle": "gamma", **only}
    study = {**only, "reconstruction": {"use": "r.py", **limit}, "samples": {"g": sample}}
    return study | {"measurements": {"m": {"use": "m.py:M", **limit}}}


@pytest.mark.parametrize(("then", "now"), [(None, 1), (1, None), (1, 2)])
def test_a_limit_anywhere_changes_no_study(then: int | None, now: int | None) -> None:
    def changes(old: dict[str, object], new: dict[str, object]) -> list[str]:
        return list(_differences(_unlimited(old), _unlimited(new), ()))

    assert changes(limited(then), limited(now)) == []
    other = limited(now) | {"reconstruction": {"use": "s.py"}}
    assert changes(limited(then), other) == ["reconstruction.use was r.py, and is s.py"]


def test_a_sample_has_a_limit_of_its_own(root: Path) -> None:
    text = LIMITED.replace("theta: 90 deg}", "theta: 90 deg, simulation: {timeout: 2 h}}")
    (root / "a.yaml").write_text(text)
    plan = plan_of(load(root / "a.yaml"))
    assert plan.samples["g"].timeouts == {"simulation": 7200}
    assert "simulation  at most 2 h each" in explain(plan, cost_of(plan))


def test_explain_shows_the_limits(root: Path) -> None:
    text = LIMITED.replace(HITS, HITS.replace("events: g}}", "events: g}, timeout: 10 min}"))
    (root / "a.yaml").write_text(text)
    plan = plan_of(load(root / "a.yaml"))
    told = explain(plan, cost_of(plan))
    assert "simulation  at most 1 s each" in told
    assert "m.py:Hits, 2x, for each energy, at most 10 min each" in told
    data = explained(plan, cost_of(plan))
    assert data["samples"]["g"]["timeouts"] == {"simulation": 1}
    assert data["measurements"]["hits"]["timeout"] == 600


@pytest.mark.parametrize("given", ["2", "2 hours", "0 s", "-1 min"])
def test_a_limit_needs_a_time(root: Path, given: str) -> None:
    (root / "a.yaml").write_text(ONE + f"simulation: {{timeout: {given}}}\n")
    code, out, _ = command("check", root / "a.yaml", "--json")
    assert code == 1
    error = json.loads(out)["error"]
    assert error["message"] == f"simulation.timeout takes a time such as 30 min or 2 h, got {given}"
    assert error["line"] == 9


SLOWLY = "k4opt: 1\nmeasurements: {slow: {use: 'm.py:Slow', timeout: 1 s}}\n"


@pytest.mark.copies
def test_a_limit_inline_is_refused_before_anything_is_copied(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    copied: list[object] = []
    monkeypatch.setattr(_placement, "copied", lambda *args, **kwargs: copied.append(args) or 1 / 0)
    with (root / "m.py").open("a") as file:
        file.write(SLOW)
    (root / "a.yaml").write_text(SLOWLY)
    code, out, _ = command("run", root / "a.yaml", "--workers", "inline", "--json")
    assert code == 1 and copied == []
    message = json.loads(out)["error"]["message"]
    assert message.startswith("measurements.slow.timeout: a measurement is stopped in time only")


def test_a_measurement_that_runs_too_long_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = workspace(tmp_path, monkeypatch)
    with (root / "m.py").open("a") as file:
        file.write(SLOW)
    (root / "a.yaml").write_text(SLOWLY)
    path = [str(stack.FAKE_STACK / "python"), str(REPO), os.environ.get("PYTHONPATH", "")]
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(path))
    done = subprocess.run(
        [*K4OPT, "run", str(root / "a.yaml"), "--workers", "1", "--json"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    [line] = json.loads(done.stdout)["candidates"]
    assert line["outcome"] == "failed"
    assert "ran longer than" in line["why"] and "1 s" in line["why"], line["why"]
