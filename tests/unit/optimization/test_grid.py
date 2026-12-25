"""The grid strategy: every combination of the values given for the searched parameters, one
after another in a fixed order, whatever the order in which trials end; it needs nothing of
Optuna, to run a study or to read it back."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.optimization import OptimizationError, StudyConfigError, load_results
from k4opt.optimization._grid import LIMIT, Grid, level_values
from k4opt.optimization._scope import StudyScope
from k4opt.problem import parse_problem
from tests.support.evaluators import TRADE_OFF, trade_off
from tests.support.in_place import IN_PLACE
from tests.support.studies import optimize_problem, split, study_of, write_study
from tests.unit.optimization.conftest import OUTCOME, RADIUS, ledger, left_running, problem_document

REPOSITORY = Path(__file__).resolve().parents[3]


def grid_values(scope: StudyScope) -> dict[str, list[Any]]:
    """The values the grid of the study of ``scope`` takes (its level's)."""
    return level_values(scope.study, scope.level)


def two_parameters(**world: Any) -> dict[str, Any]:
    """The trade-off problem with a second parameter, ``world``, which the geometry reads."""
    document = problem_document()
    declared = {"targets": {"geometry": "Study_layers"}, "type": "integer", "range": [1, 3]}
    document["parameters"]["world"] = {
        key: value for key, value in (declared | world).items() if value is not None
    }
    return document


def scope_of(document: dict[str, Any], **domains: Any) -> StudyScope:
    """The scope of a grid study of the one-document study ``document`` (:func:`split`) whose
    parameters are searched in ``domains`` where given, in their range otherwise."""
    problem, study = split(document)
    searched = study["optimization"]["parameters"] | domains
    study["optimization"]["parameters"] = searched
    return StudyScope.of(study_of(parse_problem(problem), study["optimization"]))


def test_the_grid_takes_each_value_of_the_finite_domains() -> None:
    values = grid_values(scope_of(two_parameters(), radius={"values": [300, 150.5]}))
    assert values == {RADIUS: [300, 150.5], "world": [1, 2, 3]}  # the given order is kept
    assert [type(v) for v in values[RADIUS]] == [int, float]  # as the study gives them
    choices = two_parameters(type="categorical", choices=["b", "a"], range=None)
    assert grid_values(scope_of(choices, radius={"values": [200.0]}))["world"] == ["b", "a"]
    subset = grid_values(scope_of(choices, radius={"values": [200.0]}, world={"values": ["a"]}))
    assert subset == {RADIUS: [200.0], "world": ["a"]}  # a categorical one's subset


def test_a_grid_of_a_continuous_interval_is_refused_when_the_study_is_read() -> None:
    problem, study = split(two_parameters())
    study["optimization"]["strategy"] = {"name": "grid"}
    message = "this level is searched by a grid, which takes each value of a finite domain"
    with pytest.raises(StudyConfigError, match=message):
        study_of(parse_problem(problem), study["optimization"])
    # the grid itself refuses it too, should a scope of another strategy reach it
    with pytest.raises(OptimizationError, match="radius is searched in a continuous range"):
        grid_values(scope_of(two_parameters()))


def test_a_grid_too_large_to_evaluate_is_refused_before_anything_is_made(
    tmp_path: Path,
) -> None:
    started = time.perf_counter()
    huge = scope_of(two_parameters(), radius={"values": [300.0]}, world={"range": [0, 10**15]})
    with pytest.raises(OptimizationError, match=r"has 1000000000000001 points \(radius 1 by world"):
        grid_values(huge)  # sized from its domains: nothing of 10**15 values is made
    assert time.perf_counter() - started < 5
    wide = [100.0 + n * 0.004 for n in range(LIMIT // 2)]
    with pytest.raises(OptimizationError, match=r"has 15000 points \(radius 5000 by world 3\)"):
        grid_values(scope_of(two_parameters(), radius={"values": wide}))
    problem = tmp_path / "p.yaml"
    problem.write_text(yaml.safe_dump(two_parameters()))
    with pytest.raises(OptimizationError, match="more than 10000"):
        optimize_problem(
            problem, [trade_off()], tmp_path / "s", trials=1, strategy="grid", grid={RADIUS: wide}
        )
    assert not (tmp_path / "s").exists()


def test_the_points_are_in_problem_order_the_last_parameter_varying_fastest(
    tmp_path: Path,
) -> None:
    problem = tmp_path / "p.yaml"
    problem.write_text(yaml.safe_dump(two_parameters(range=[1, 2])))
    grid = {RADIUS: [200.0, 300.0, 400.0]}
    report = optimize_problem(
        problem, [trade_off()], tmp_path / "s", trials=10, strategy="grid", grid=grid
    )
    assert [(t.candidate[RADIUS], t.candidate["world"]) for t in report.trials] == [
        (200.0, 1),
        (200.0, 2),
        (300.0, 1),
        (300.0, 2),
        (400.0, 1),
        (400.0, 2),
    ]
    assert report.exhausted and report.to_dict()["exhausted"] is True  # asked for a seventh
    document = json.loads((tmp_path / "s" / "study.json").read_text())
    assert document["strategy"] == {
        "name": "grid",
        "values": {RADIUS: [200.0, 300.0, 400.0], "world": [1, 2]},
        "points": 6,
    }
    assert "seed" not in json.dumps(document["strategy"])  # nothing of it is drawn at random


def test_a_resumed_grid_goes_on_from_its_next_point_and_ends_when_exhausted(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    grid = {RADIUS: [150.0, 250.0, 350.0, 450.0, 550.0]}
    first = optimize_problem(problem, [trade_off()], output, trials=2, strategy="grid", grid=grid)
    assert not first.exhausted
    # a session killed just after it proposed the third point
    left_running(output, problem, values={RADIUS: 350.0}, note={"point": 2})
    second = optimize_problem(problem, [trade_off()], output, more=1, resume=True)
    assert [(t.candidate[RADIUS], t.status, t.recovered) for t in second.trials] == [
        (150.0, "valid", False),
        (250.0, "valid", False),
        (350.0, "valid", True),  # evaluated again, as the trial of its point
        (450.0, "valid", False),
    ]
    third = optimize_problem(problem, [trade_off()], output, more=5, resume=True)
    assert [t.candidate[RADIUS] for t in third.trials] == grid[RADIUS]  # each once, in order
    assert third.exhausted and load_results(output).exhausted
    fourth = optimize_problem(problem, [trade_off()], output, more=1, resume=True)
    assert fourth.to_dict() == third.to_dict()  # nothing is left to propose


def test_a_grid_does_not_go_on_from_trials_that_are_not_its_points(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    grid = {RADIUS: [150.0, 250.0, 350.0]}
    optimize_problem(problem, [trade_off()], output, trials=1, strategy="grid", grid=grid)
    left_running(output, problem, values={RADIUS: 300.0}, note={"point": 1})
    # its value is not one of the grid's: refused as a trial of the study, before the grid is asked
    with pytest.raises(OptimizationError, match=r"trial 1 was proposed with radius: 300\.0 is not"):
        optimize_problem(problem, [trade_off()], output, more=1, resume=True)


def test_a_grid_whose_record_was_changed_does_not_resume(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    optimize_problem(
        problem, [trade_off()], output, trials=1, strategy="grid", grid={RADIUS: [150.0]}
    )
    path = output / "study.json"
    document = json.loads(path.read_text())
    document["strategy"]["points"] = 7
    path.write_text(json.dumps(document))
    with pytest.raises(
        OptimizationError, match=r"is not (the one its level's search domains make|its level's)"
    ):
        optimize_problem(problem, [trade_off()], output, more=1, resume=True)


def test_a_grid_with_fixed_values_searches_the_rest(tmp_path: Path) -> None:
    problem = tmp_path / "p.yaml"
    problem.write_text(yaml.safe_dump(two_parameters()))
    report = optimize_problem(
        problem,
        [trade_off()],
        tmp_path / "s",
        trials=5,
        strategy="grid",
        grid={"world": [3, 1]},
        fixed={RADIUS: 250.0},
    )
    assert [dict(t.candidate) for t in report.trials] == [
        {RADIUS: 250.0, "world": 3},
        {RADIUS: 250.0, "world": 1},
    ]
    assert [dict(e.values) for e in ledger(tmp_path / "s").entries] == [{"world": 3}, {"world": 1}]


def test_the_grid_proposes_in_order_whatever_the_order_trials_end_in() -> None:
    scope = scope_of(two_parameters(range=[1, 2]), radius={"values": [200.0, 300.0]})
    recorded = {"name": "grid", "values": {RADIUS: [200.0, 300.0], "world": [1, 2]}, "points": 4}
    grid = Grid(scope, recorded)
    proposals = []
    for number in range(4):
        proposal = grid.propose(number)
        assert grid.propose(number) == proposal  # asked again before it is kept: the same
        grid.proposed(number, proposal)  # type: ignore[arg-type]
        proposals.append(proposal)
    for number in (3, 0, 2):  # ended in another order: it learns nothing
        grid.tell(number, None)  # type: ignore[arg-type]
    assert [p.values for p in proposals] == [  # type: ignore[union-attr]
        {RADIUS: 200.0, "world": 1},
        {RADIUS: 200.0, "world": 2},
        {RADIUS: 300.0, "world": 1},
        {RADIUS: 300.0, "world": 2},
    ]
    from k4opt.optimization._proposal import EXHAUSTED

    assert grid.exhausted and grid.propose(4) is EXHAUSTED and grid.propose(5) is EXHAUSTED


def _python(code: str, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    """``code`` in a new process that cannot import Optuna, with the test environment."""
    from tests.support.geometry import MINI_GEO
    from tests.support.software import VIEW

    blocked = "import sys; sys.modules['optuna'] = None  # importing it fails\n"
    return subprocess.run(
        [sys.executable, "-c", blocked + code],
        cwd=REPOSITORY,
        capture_output=True,
        text=True,
        check=False,
        env=os.environ
        | {
            "K4GEO": str(MINI_GEO),
            "KEY4HEP_STACK": str(VIEW),
            "PYTHONPATH": os.pathsep.join([str(REPOSITORY), os.environ.get("PYTHONPATH", "")]),
        },
    )


def test_a_grid_study_runs_resumes_and_reads_back_without_optuna(
    tmp_path: Path, mixed_problem: Path
) -> None:
    output = tmp_path / "s"
    study = write_study(mixed_problem, strategy="grid")
    given = f"test.trade_off={TRADE_OFF}"
    code = f"""
{IN_PLACE}
from k4opt.cli import main
from k4opt.optimization import load_results
argv = ["optimize", {str(study)!r}, "--evaluator", {given!r}, "--trials", "2",
        "--output", {str(output)!r}]
assert main(argv) == 0
assert main(["optimize", {str(study)!r}, "--evaluator", {given!r}, "--trials", "12",
             "--resume", "--output", {str(output)!r}]) == 0
study = load_results({str(output)!r})
assert [t.outcome for t in study.trials] == {list(OUTCOME.values())!r}
assert study.exhausted
for action in (["show"], ["trial", "1"], ["export", "--format", "csv"]):
    assert main(["study", action[0], {str(output)!r}, *action[1:]]) == 0
assert not [m for m, held in sys.modules.items() if m.startswith("optuna") and held]
"""
    run = _python(code, tmp_path)
    assert run.returncode == 0, run.stderr
    assert "strategy:   grid of 12 points, exhausted" in run.stdout


def test_a_grid_changed_after_the_study_began_neither_reads_back_nor_resumes(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    from tests.support.common import tree_digest

    problem, output = write_problem(), tmp_path / "s"
    grid = {RADIUS: [150.0, 250.0, 350.0]}
    optimize_problem(problem, [trade_off()], output, trials=1, strategy="grid", grid=grid)
    path = output / "study.json"
    document = json.loads(path.read_text())
    # still a grid of the problem, and its first point is the trial's: only its ledger tells
    document["strategy"]["values"][RADIUS] = [150.0, 250.0, 450.0]
    path.write_text(json.dumps(document))
    before = tree_digest(output)
    # read back too: a grid is the one the study's domains make
    with pytest.raises(
        OptimizationError, match=r"is not (the one its level's search domains make|its level's)"
    ):
        load_results(output)
    with pytest.raises(
        OptimizationError, match=r"is not (the one its level's search domains make|its level's)"
    ):
        optimize_problem(problem, [trade_off()], output, more=2, resume=True)
    assert tree_digest(output) == before


def test_a_grid_run_to_its_last_point_is_exhausted_at_once(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    grid = {RADIUS: [150.0, 250.0]}
    report = optimize_problem(problem, [trade_off()], output, trials=2, strategy="grid", grid=grid)
    assert report.exhausted and ledger(output).exhausted  # whether asked for more or not
    again = optimize_problem(problem, [trade_off()], output, more=1, resume=True)
    assert again.to_dict() == report.to_dict()  # nothing new, and nothing reads otherwise


def test_a_grid_exhausted_by_a_session_that_was_killed_is_marked_so_on_resume(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    grid = {RADIUS: [150.0, 250.0]}
    optimize_problem(problem, [trade_off()], output, trials=1, strategy="grid", grid=grid)
    # killed after it kept the proposal of the last point, before it kept that it was the last
    left_running(output, problem, values={RADIUS: 250.0}, note={"point": 1})
    assert not ledger(output).exhausted
    resumed = optimize_problem(problem, [trade_off()], output, more=1, resume=True)
    # its last point evaluated again, under its number: the grid is complete
    assert resumed.exhausted and [t.status for t in resumed.trials] == ["valid", "valid"]
    assert [t.candidate[RADIUS] for t in resumed.trials] == grid[RADIUS]
