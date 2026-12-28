"""What an interrupted study finished is not made again: a resume reuses the stages of its trials
that never had a record, and so does another study given it, whatever ended them."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.execution import _session
from k4opt.optimization import OptimizationError, load_results
from tests.support import simulation, stack
from tests.support.common import scientific
from tests.support.evaluators import cell_count
from tests.support.studies import optimize_problem
from tests.support.tracing import needs_tracing
from tests.unit.optimization.conftest import (
    CELLS,
    GUN,
    RADIUS,
    Told,
    endings,
    evaluator_from,
    summary,
)

RADII = [200.0, 300.0, 400.0]
REPOSITORY = Path(__file__).resolve().parents[3]


@pytest.fixture
def problem(write_problem: Callable[..., Path]) -> Path:
    """A problem whose every candidate is simulated: its parameter is a radius of the geometry."""
    path = write_problem(
        evaluators=[
            {
                "name": "test.cell_count",
                "version": "1",
                "stage": "simulation",
                "collections": {"hits": "ECalBarrelCollection"},
            }
        ],
        objectives=[("test.cell_count", CELLS, "minimize")],
    )
    document = yaml.safe_load(path.read_text())
    document["samples"] = {
        "gamma": {"generation": GUN | {"particle": "gamma"}, "simulation": {"executor": "ddsim"}}
    }
    path.write_text(yaml.safe_dump(document))
    return path


def grid(problem: Path, output: Path, *evaluators: Any, **more: Any) -> Any:
    return optimize_problem(
        problem, list(evaluators) or [cell_count()], output, grid={RADIUS: RADII}, **more
    )


def interrupted(monkeypatch: pytest.MonkeyPatch, at: int, run: Callable[[], Any]) -> None:
    """``run`` a study, stopped as Ctrl-C stops it once the trial ``at`` is to be recorded."""
    publish = _session.publish

    def stopping(candidate: Any, *args: Any) -> Any:
        if candidate.workspace.root.name == f"trial-{at:06d}":
            raise KeyboardInterrupt
        return publish(candidate, *args)

    with monkeypatch.context() as patched:
        patched.setattr(_session, "publish", stopping)
        with pytest.raises(KeyboardInterrupt):
            run()


def reused(study: Path, number: int) -> dict[str, Any] | None:
    stage = summary(study, number)["samples"]["gamma"]["stages"]["simulation"]
    found: dict[str, Any] | None = stage.get("reused")
    return found


def test_a_resume_simulates_nothing_an_interrupted_trial_finished(
    tmp_path: Path, problem: Path, monkeypatch: pytest.MonkeyPatch, told: Told
) -> None:
    fake = simulation.install(monkeypatch)
    whole = grid(problem, tmp_path / "whole")
    expected, seen = len(fake.calls), len(told.told)
    output, said = tmp_path / "s", []
    for _ in range(2):  # stopped twice at the same trial
        resume = output.exists()
        interrupted(
            monkeypatch,
            1,
            lambda resume=resume: grid(problem, output, resume=resume, status=said.append),
        )
    assert endings(output) == ["recorded", None]
    moved = output.rename(tmp_path / "moved")  # its records and what it finished with it
    study = grid(problem, moved, resume=True, status=said.append)
    assert len(fake.calls) == 2 * expected == 6
    assert said.count("Found 1 completed stage from interrupted trials") == 2
    own = reused(moved, 1)
    assert own is not None and own["run_dir"] == "." and own["attempt"]
    assert [reused(moved, n) for n in (0, 2)] == [None, None]
    # the study is the one never interrupted: each trial told once, with the same result
    assert [(t.number, t.status) for t in study.trials] == [(n, "valid") for n in range(3)]
    assert [t.candidate for t in study.trials] == [t.candidate for t in whole.trials]
    assert [t.objectives for t in study.trials] == [t.objectives for t in whole.trials]
    assert [number for _, _, number, _ in told.told[seen:]] == [0, 1, 2]
    assert load_results(moved).to_dict() == study.to_dict()
    grid(problem, moved, resume=True)  # and resumes again: its records hold up
    assert len(fake.calls) == 6


def test_a_resume_that_reuses_the_directory_of_its_study_too_simulates_nothing_again(
    tmp_path: Path, problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    runs, output = tmp_path / "runs", tmp_path / "runs" / "s"
    interrupted(monkeypatch, 1, lambda: grid(problem, output, observe="none"))
    grid(problem, output, resume=True, observe="none", reuse=[runs])
    assert len(fake.calls) == 3
    own = reused(output, 1)
    assert own is not None and own["run_dir"] == "."


@needs_tracing
@pytest.mark.parametrize(
    ("observe", "stopped", "which"),
    [
        ("none", False, "gamma/simulation of trial-000000 and 2 more stages"),
        ("libraries", False, "gamma/simulation of trial-000000 and 2 more stages"),
        ("none", True, "gamma/simulation of trial-000000"),  # one without a result, no other
        ("files", True, None),
    ],
)
def test_a_resume_says_when_it_cannot_tell_whether_what_its_stages_read_changed(
    tmp_path: Path,
    problem: Path,
    monkeypatch: pytest.MonkeyPatch,
    observe: str,
    stopped: bool,
    which: str | None,
) -> None:
    stack.install(monkeypatch, tmp_path)
    output, warned = tmp_path / "s", []
    if stopped:
        interrupted(monkeypatch, 0, lambda: grid(problem, output, observe=observe))
    else:
        grid(problem, output, observe=observe)
    # whatever the resume itself observes, what the study made before stays unknown
    grid(problem, output, resume=True, observe=observe, warn=warned.append)
    said = [each for each in warned if "did not record all files" in each]
    assert len(said) == (which is not None)
    assert which is None or f"that {which} read" in said[0]


def test_a_study_with_nothing_to_find_again_says_nothing(
    tmp_path: Path, problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    said: list[str] = []
    grid(problem, tmp_path / "s", status=said.append)
    grid(problem, tmp_path / "s", resume=True, status=said.append)
    assert not [each for each in said if each.startswith("Found")]


PROBE = """
import os
from pathlib import Path
from k4opt.evaluation import Collection, Evaluator
from k4opt.execution.errors import UnexplainedLossError

class Probe(Evaluator):
    name = "test.cell_count"
    version = "1"
    stage = "simulation"
    collections = {"hits": Collection("SimCalorimeterHit")}
    metrics = {"ecal_barrel.mean_hit_cells": "1"}

    def evaluate(self, request):
"""

BROKEN = f"""{PROBE}
        return {{"no.such_metric": 1.0}}
"""

LOSING = f"""{PROBE}
        mark = Path(os.environ["PYTEST_K4OPT_LOST"])
        if not mark.exists():
            mark.write_text("lost")
            raise UnexplainedLossError("killed from outside")
        return {{"ecal_barrel.mean_hit_cells": 1.0}}
"""


@needs_tracing
def test_what_a_trial_that_ended_as_an_error_finished_serves_a_study_with_the_evaluator_mended(
    tmp_path: Path, problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    broken = evaluator_from(tmp_path / "evaluators", "broken", BROKEN)
    with pytest.raises(Exception, match="which the class does not declare"):
        grid(problem, tmp_path / "s", broken)
    assert endings(tmp_path / "s") == ["error"] and len(fake.calls) == 1
    grid(problem, tmp_path / "mended", reuse=[tmp_path / "s"])
    assert len(fake.calls) == 3  # two of the three
    taken = reused(tmp_path / "mended", 0)
    assert taken is not None and taken["by_footprint"] is True
    assert taken["run_dir"] == str(tmp_path / "s" / "trial-000000")


def test_a_trial_of_another_study_put_in_place_of_one_gives_it_nothing(
    tmp_path: Path, problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    for name in ("a", "b"):
        interrupted(monkeypatch, 0, lambda name=name: grid(problem, tmp_path / name))
    shutil.rmtree(tmp_path / "b" / "trial-000000")
    shutil.copytree(tmp_path / "a" / "trial-000000", tmp_path / "b" / "trial-000000")
    grid(problem, tmp_path / "b", resume=True)
    assert len(fake.calls) == 2 + 3 and reused(tmp_path / "b", 0) is None


def test_a_trial_whose_evaluator_is_lost_is_not_simulated_again(
    tmp_path: Path, problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    monkeypatch.setenv("PYTEST_K4OPT_LOST", str(tmp_path / "lost"))
    probe = evaluator_from(tmp_path / "evaluators", "losing", LOSING)
    study = grid(problem, tmp_path / "s", probe)
    assert (tmp_path / "lost").exists() and [t.status for t in study.trials] == ["valid"] * 3
    assert len(fake.calls) == 3
    own = reused(tmp_path / "s", 0)
    assert own is not None and own["run_dir"] == "."


KILLED = """
import os, signal, sys, types
sys.path.insert(0, sys.argv[1])
tests = types.ModuleType("tests")
tests.__path__ = [os.path.join(sys.argv[1], "tests")]
sys.modules["tests"] = tests
from pathlib import Path
import pytest
from k4opt.execution import _drive, _session
from tests.support import stack
from tests.support.evaluators import cell_count
from tests.support.studies import optimize_problem

stack.install(pytest.MonkeyPatch())
problem, output, where, at = sys.argv[2:6]
module, name = {"accepting": (_drive, "accept"), "keeping": (_session, "keep_stage")}[
    where.split()[1]
]
real, seen = getattr(module, name), []

def crash(*args):
    seen.extend(1 for each in args if getattr(each, "name", None) == "simulation")
    last = len(seen) == int(at) and any(getattr(a, "name", None) == "simulation" for a in args)
    if last and where.startswith("before"):
        os.kill(os.getpid(), signal.SIGKILL)
    real(*args)
    if last:
        os.kill(os.getpid(), signal.SIGKILL)

setattr(module, name, crash)
optimize_problem(
    problem, [cell_count()], output, grid={"radius": %s}, workers=2, events=2,
    resume=Path(output).exists(),
)
"""


@pytest.mark.parametrize(
    ("where", "again"),
    [
        ("before accepting", 1),  # what it made was never accepted: made again
        ("after accepting", 1),  # nothing says what it was made from yet: made again
        ("before keeping", 1),
        ("after keeping", 0),  # from here on it is never made again
    ],
)
def test_a_coordinator_killed_as_it_takes_a_simulation(
    tmp_path: Path,
    problem: Path,
    monkeypatch: pytest.MonkeyPatch,
    where: str,
    again: int,
) -> None:
    from tests.support import stack

    output = tmp_path / "s"

    def killed(at: int) -> None:
        arguments = [str(REPOSITORY), str(problem), str(output), where, str(at)]
        done = subprocess.run(
            [sys.executable, "-c", KILLED % RADII, *arguments],
            cwd=REPOSITORY,
            env=dict(os.environ),
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert done.returncode == -9, done.stderr
        (output / ".lock").unlink()  # a person's word that nothing works on the study any more

    def kept() -> int:
        return len(list(output.glob("trial-*/samples/gamma/simulation/attempts/*.stage.json")))

    killed(1)
    assert kept() == 1 - again
    killed(1)  # and once more, as the resume takes its first
    assert kept() == 2 * (1 - again)
    stack.install(monkeypatch)
    study = grid(problem, output, resume=True, workers=2)
    assert [(t.number, t.status) for t in study.trials] == [(n, "valid") for n in range(3)]
    assert kept() == 3  # each accepted once
    for path in output.rglob("*.stage.json"):
        assert json.loads(path.read_text())["run"]["study"]
    assert sum(reused(output, n) is not None for n in range(3)) == 2 * (1 - again)


@pytest.mark.parametrize("on", ["resume", pytest.param("reuse", marks=needs_tracing)])
def test_a_nested_study_interrupted_at_every_level_simulates_once(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    told: Told,
    on: str,
) -> None:
    from tests.unit.optimization.test_nested import nested_problem, run

    path = nested_problem(write_problem)
    document = yaml.safe_load(path.read_text())
    del document["optimization"]["inner"]["objective"]  # both levels judged by the simulation
    path.write_text(yaml.safe_dump(document))
    fake = simulation.install(monkeypatch)
    whole = run(path, tmp_path / "whole", 1, "grid")
    assert len(fake.calls) == 2  # the inner trials' one, and the new events of the selected
    output, seen = tmp_path / "s", len(told.told)

    publish, stops = _session.publish, ["inner", "s"]

    def stopping(candidate: Any, *args: Any) -> Any:  # first below the top, then at the top
        parent = candidate.workspace.root.parent
        level = "inner" if parent.parent.name == "inner" else parent.name
        if stops and level == stops[0]:
            stops.pop(0)
            raise KeyboardInterrupt
        return publish(candidate, *args)

    monkeypatch.setattr(_session, "publish", stopping)
    for resume in (False, True):
        with pytest.raises(KeyboardInterrupt):
            run(path, output, 1 - resume, "grid", resume=resume)
    assert len(fake.calls) == 4 and not stops
    if on == "reuse":  # neither the top trial nor what it stands for is given by name
        study = run(path, tmp_path / "again", 1, "grid", reuse=[output])
    else:
        study = run(path, output, 0, resume=True)
        told_again = [(level, number) for level, _, number, _ in told.told[seen:]]
        assert told_again == [(level, number) for level, _, number, _ in told.told[:seen]]
    assert len(fake.calls) == 4
    (trial,), (expected,) = study.trials, whole.trials
    assert trial.selected["values"] == expected.selected["values"]
    assert trial.objectives == expected.objectives
    assert [t.status for t in trial.inner.trials] == [t.status for t in expected.inner.trials]


def test_an_interrupted_study_records_what_one_never_interrupted_does(
    tmp_path: Path, problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    grid(problem, tmp_path / "whole")
    interrupted(monkeypatch, 2, lambda: grid(problem, tmp_path / "s"))
    grid(problem, tmp_path / "s", resume=True)
    how = frozenset({"run", "reused", "outputs", "observed", "argv", "returncode", "timeout"})
    how |= {"events_read", "logs"}
    one, other = (scientific(summary(tmp_path / name, 2), how) for name in ("whole", "s"))
    assert one == other


def test_a_resume_still_refuses_a_study_whose_record_changed(
    tmp_path: Path, problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    interrupted(monkeypatch, 1, lambda: grid(problem, tmp_path / "s"))
    record = tmp_path / "s" / "trial-000000" / "summary.json"
    record.write_text(record.read_text().replace('"valid"', '"invalid"', 1))
    with pytest.raises(OptimizationError, match="trial"):
        grid(problem, tmp_path / "s", resume=True)
