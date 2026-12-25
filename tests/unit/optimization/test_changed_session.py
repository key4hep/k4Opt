"""What all trials run on changes while a study runs (a package is installed): the study stops, no
trial is spent on it, and once it is as it was a resume ends where an undisturbed study would."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from k4opt.optimization import OptimizationError, _trials
from tests.support import stack
from tests.support.evaluators import candidate_check, cell_count, trade_off
from tests.support.studies import optimize_problem
from tests.support.tracing import needs_tracing
from tests.unit.optimization.conftest import RADIUS
from tests.unit.optimization.test_nested import nested_problem


@pytest.fixture
def installing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[int], Path]:
    """Has a module appear on ``PYTHONPATH`` once two trials of a level ended; says where."""
    site = tmp_path / "site"
    site.mkdir()
    (site / "before.py").write_text("")
    monkeypatch.setenv("PYTHONPATH", f"{site}{os.pathsep}{os.environ.get('PYTHONPATH', '')}")
    module, report, ended = site / "unrelated.py", _trials.report, list[int]()

    def at(level: int) -> Path:
        def reported(study: Any, number: int) -> Any:
            told = report(study, number)
            if study.scope.level == level:
                ended.append(number)
                if len(ended) == 2:
                    module.write_text("")
            return told

        monkeypatch.setattr(_trials, "report", reported)
        return module

    return at


def test_a_trial_during_which_the_software_changed_is_evaluated_again(
    tmp_path: Path, write_problem: Callable[..., Path], installing: Callable[[int], Path]
) -> None:
    problem, output, module = write_problem(), tmp_path / "s", installing(0)
    grid = {RADIUS: [100.0, 200.0, 300.0, 400.0]}
    with pytest.raises(
        OptimizationError,
        match=r"trial 2 stops the study \(trial-000002 was left running: .* the software changed",
    ):
        optimize_problem(problem, [trade_off()], output, grid=grid)
    with pytest.raises(OptimizationError, match="it ran on other software"):  # it is still there
        optimize_problem(problem, [trade_off()], output, resume=True)
    module.unlink()
    report = optimize_problem(problem, [trade_off()], output, resume=True)
    assert [(trial.status, trial.candidate[RADIUS]) for trial in report.trials] == [
        ("valid", radius) for radius in grid[RADIUS]
    ]


def test_an_inner_study_does_not_choose_its_best_without_the_trial_that_was_under_way(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    installing: Callable[[int], Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stack.install(monkeypatch)
    problem, output, module = nested_problem(write_problem), tmp_path / "s", installing(1)
    evaluators = [cell_count(), candidate_check()]
    grid = {RADIUS: [200.0], "x": [1.5, 2.0, 1.0]}  # the best, 1.0, is evaluated last
    with pytest.raises(OptimizationError, match="the software changed"):
        optimize_problem(problem, evaluators, output, trials=1, grid=grid, events=2)
    module.unlink()
    report = optimize_problem(problem, evaluators, output, trials=1, resume=True, events=2)
    (trial,) = report.trials
    assert (trial.status, trial.candidate["x"]) == ("valid", 1.0)


@needs_tracing
def test_a_file_earlier_trials_did_not_find_leaves_the_trial_under_way_unfinished(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    override = tmp_path / "override.json"  # an optional one: a ~/.rootrc, say
    stack.install(monkeypatch, **{"*": {"read": [str(override)]}})
    problem, output = nested_problem(write_problem), tmp_path / "s"
    evaluators, report, ended = [cell_count(), candidate_check()], _trials.report, list[int]()

    def reported(study: Any, number: int) -> Any:
        told = report(study, number)
        if study.scope.level == 0:
            ended.append(number)
        if len(ended) == 1:
            override.write_text("{}")
        return told

    grid = {RADIUS: [200.0, 300.0], "x": [1.0]}
    with monkeypatch.context() as patched:
        patched.setattr(_trials, "report", reported)
        with pytest.raises(OptimizationError, match=r"(?s)was left running.*override\.json"):
            optimize_problem(problem, evaluators, output, trials=2, grid=grid, events=2)
    override.unlink()
    again = optimize_problem(problem, evaluators, output, trials=2, resume=True, events=2)
    assert [(trial.status, trial.candidate[RADIUS]) for trial in again.trials] == [
        ("valid", 200.0),
        ("valid", 300.0),
    ]
