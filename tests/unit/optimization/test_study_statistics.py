"""A study's statistics: what every candidate is evaluated with, the events of each sample and the
seed every stage's derives from. Read from the study file, checked before anything is created,
recorded with the study, and every trial, recovered record and resume held to them."""

from __future__ import annotations

import copy
import io
import json
import re
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.cli import main
from k4opt.optimization import (
    OptimizationError,
    StudyConfigError,
    _trials,
    evaluate,
    load_results,
    load_study,
    optimize,
    parse_study,
)
from k4opt.problem import ProblemConfigError, Statistics, read_problem
from k4opt.problem.statistics import stage_seed
from tests.support import simulation
from tests.support.common import tree_digest
from tests.support.evaluators import cell_count
from tests.support.problems import ABOUT, GAMMA
from tests.support.studies import (
    budget,
    evaluation_study,
    optimize_problem,
    split,
    write_study,
)
from tests.unit.optimization.conftest import GUN, RADIUS, document, endings, summary

CELLS = ("test.cell_count", "ecal_barrel.mean_hit_cells", "minimize")
GRID = {RADIUS: [300.0]}
KEYS = ("evaluator", "metric", "direction")


@pytest.fixture
def simulated(write_problem: Callable[..., Path]) -> Path:
    """A problem whose radius sets the geometry, measured by ``test.cell_count`` on the
    simulation of one sample, ``gamma``."""
    path = write_problem(
        evaluators=[
            {
                "name": "test.cell_count",
                "stage": "simulation",
                "collections": {"hits": "ECalBarrelCollection"},
            }
        ],
        objectives=[CELLS],
    )
    data = yaml.safe_load(path.read_text())
    data["samples"] = {
        "gamma": {"generation": GUN | {"particle": "gamma"}, "simulation": {"executor": "ddsim"}}
    }
    path.write_text(yaml.safe_dump(data))
    return path


@pytest.fixture
def problem_file(simulated: Path) -> Path:
    """The problem of :func:`simulated`, as a problem file writes it (``plain.yaml``)."""
    problem, _ = split(yaml.safe_load(simulated.read_text()))
    path = simulated.with_name("plain.yaml")
    path.write_text(yaml.safe_dump(problem))
    return path


def run(problem: Path, output: Path, trials: int = 1, **kwargs: Any) -> Any:
    kwargs.setdefault("strategy", "grid")
    kwargs.setdefault("grid", GRID)
    return optimize_problem(
        problem,
        [cell_count()],
        output,
        **budget(trials, kwargs.get("resume", False)),
        **kwargs,
    )


def definition(output: Path, number: int = 0) -> dict[str, Any]:
    stage: dict[str, Any] = summary(output, number)["samples"]["gamma"]["stages"]["simulation"]
    return stage


# --- the study file ---------------------------------------------------------------------------


def study_document(**changes: Any) -> dict[str, Any]:
    return {
        "schema_version": "k4opt.study/v1alpha1",
        **ABOUT,
        "problem": "plain.yaml",
        "seed": 42,
        "events": {"gamma": 2},
        "optimization": {
            "parameters": {RADIUS: {"range": [100.0, 600.0]}},
            "objectives": [dict(zip(KEYS, CELLS, strict=True))],
        },
    } | changes


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"events": {}}, "events: how many events of gamma each candidate is evaluated on"),
        ({"events": {"gamma": 0}}, "events.gamma: must be a positive integer, got 0"),
        ({"events": {"gamma": -1}}, "events.gamma: must be a positive integer, got -1"),
        ({"events": {"gamma": "2"}}, "events.gamma: must be a positive integer, got '2'"),
        ({"events": {"gamma": 2.5}}, "events.gamma: must be a positive integer, got 2.5"),
        ({"events": {"gamma": 2, "pion": 2}}, "events.pion: the problem has no sample 'pion'"),
        ({"events": [2]}, "events: must be a whole number, or one for each sample"),
        ({"events": 0}, "events: must be a positive integer, got 0"),
        ({"events": True}, "events: must be a positive integer, got True"),
        ({"seed": None}, "seed: required, since gamma/simulation draw random numbers"),
        ({"seed": -3}, "seed: must be >= 0, got -3"),
        ({"seed": "42"}, "seed: must be an integer"),
    ],
)
def test_statistics_a_study_file_gets_wrong_are_refused_where_it_writes_them(
    problem_file: Path, changes: dict[str, Any], message: str
) -> None:
    study = study_document(**changes)
    if study.get("seed") is None:
        del study["seed"]
    with pytest.raises(StudyConfigError, match=re.escape(message)):
        parse_study(study, root=problem_file.parent)


@pytest.mark.parametrize(
    ("events", "expected"),
    [
        (5, (5, 5, 5)),
        ({"photons": 5, "pions": 2}, (5, 5, 2)),
        ({"photons_50gev": 1, "photons": 5, "pions": 2}, (5, 1, 2)),
        ({"photons_10gev": 3, "photons_50gev": 1, "pions": 2}, (3, 1, 2)),
    ],
)
def test_events_are_one_number_or_one_by_sample_a_scan_by_its_name(
    problem_file: Path, events: object, expected: tuple[int, int, int]
) -> None:
    data = yaml.safe_load(problem_file.read_text())
    photons = data["samples"].pop("gamma")
    pions = copy.deepcopy(photons)
    pions["generation"] |= {"particle": "pi0", "momentum": pions["generation"].pop("energy")}
    photons["generation"]["energy"] = {"values": [10, 50], "unit": "GeV"}
    data["samples"] = {"photons": photons, "pions": pions}
    data["evaluators"][CELLS[0]]["samples"] = ["photons", "pions"]
    problem_file.write_text(yaml.safe_dump(data, sort_keys=False))
    study = study_document(events=events)
    study["optimization"]["objectives"][0]["sample"] = "photons_50gev"
    names = ("photons_10gev", "photons_50gev", "pions")
    spec = parse_study(study, root=problem_file.parent)
    assert list(spec.statistics.events.items()) == list(zip(names, expected, strict=True))


def test_statistics_belong_to_the_study_not_its_optimization_nor_its_problem(
    problem_file: Path,
) -> None:
    study = study_document()
    study["optimization"]["events"] = {"gamma": 2}
    with pytest.raises(StudyConfigError, match=r"optimization: unknown key\(s\) \['events'\]"):
        parse_study(study, root=problem_file.parent)
    data = yaml.safe_load(problem_file.read_text())
    data["samples"]["gamma"]["simulation"]["events"] = 2
    problem_file.write_text(yaml.safe_dump(data))
    with pytest.raises(
        StudyConfigError,
        match=re.escape("samples.gamma.simulation.events: how many events a candidate is"),
    ):
        parse_study(study_document(), root=problem_file.parent)


def test_studies_of_one_problem_with_other_statistics_read_one_problem(
    problem_file: Path,
) -> None:
    few = parse_study(study_document(), root=problem_file.parent)
    many = parse_study(study_document(seed=7, events={"gamma": 2000}), root=problem_file.parent)
    assert few.problem == many.problem
    assert (few.statistics, many.statistics) == (
        Statistics(42, {"gamma": 2}),
        Statistics(7, {"gamma": 2000}),
    )


# --- a study made in Python --------------------------------------------------------------------


def test_a_study_made_in_python_with_statistics_that_do_not_fit_creates_nothing(
    tmp_path: Path, simulated: Path, problem_file: Path
) -> None:
    study = load_study(write_study(simulated, strategy="grid", grid=GRID))
    broken = replace(study, statistics=Statistics())  # what a StudySpec holds by default
    output = tmp_path / "s"
    with pytest.raises(StudyConfigError, match="the study's statistics: events: how many events"):
        optimize(broken, output, trials=1)
    assert not output.exists()
    check = load_study(evaluation_study(problem_file))
    with pytest.raises(StudyConfigError, match="the study's statistics: seed: required"):
        evaluate(replace(check, statistics=Statistics(None, {"gamma": 2})), output, values={})
    assert not output.exists()


# --- what a study records, and holds its trials to -------------------------------------------


def test_a_study_records_its_statistics_and_each_trial_the_stages_it_made_with_them(
    tmp_path: Path, simulated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    output = tmp_path / "s"
    run(simulated, output, events=2, evaluation_seed=7)
    assert document(output)["statistics"] == {"seed": 7, "events": {"gamma": 2}}
    assert summary(output, 0)["statistics"] == {"seed": 7, "events": {"gamma": 2}}
    made = definition(output)["definition"]
    assert (made["events"], made["seed"]) == (2, stage_seed(7, GAMMA, "simulation"))
    assert load_results(output).statistics == Statistics(7, {"gamma": 2})


def test_a_record_left_with_other_statistics_refuses_the_resume_that_would_recover_it(
    tmp_path: Path, simulated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # a record valid on its own (another study's, of the same candidate, problem and code, but
    # of more events) left where a session killed before keeping it would leave this study's
    simulation.install(monkeypatch)
    other = tmp_path / "other"
    run(simulated, other, events=3)

    class Crash(BaseException):
        pass

    output = tmp_path / "s"
    with monkeypatch.context() as patched:
        patched.setattr(_trials, "report", lambda *a, **k: (_ for _ in ()).throw(Crash))
        with pytest.raises(Crash):
            run(simulated, output, events=2)
    assert endings(output) == [None]
    record = summary(other, 0)
    record["run"] = {"study": document(output)["id"], "trial": 0}
    (output / "trial-000000" / "summary.json").write_text(json.dumps(record))
    with pytest.raises(OptimizationError, match="was evaluated with the statistics"):
        run(simulated, output, resume=True, events=2)
    assert endings(output) == [None]  # left for a person


@pytest.mark.parametrize(
    "changes", [{"events": 3}, {"evaluation_seed": 43}], ids=["events", "seed"]
)
def test_a_study_resumes_only_with_the_statistics_it_was_made_with(
    tmp_path: Path, simulated: Path, monkeypatch: pytest.MonkeyPatch, changes: dict[str, Any]
) -> None:
    simulation.install(monkeypatch)
    output = tmp_path / "s"
    run(simulated, output, events=2)
    before = tree_digest(output)
    changes.setdefault("events", 2)
    with pytest.raises(OptimizationError, match="the study's events or seed changed"):
        run(simulated, output, 2, resume=True, **changes)
    assert tree_digest(output) == before
    resumed = run(simulated, output, 1, resume=True, events=2)  # as made: it goes on
    assert [t.status for t in resumed.trials] == ["valid"]


def test_another_strategy_proposes_otherwise_and_evaluates_on_the_same_events(
    tmp_path: Path, simulated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the grid of one value against one of two, in another order: other strategies, other
    # trial numbers, and the candidate they share made from the same stages
    simulation.install(monkeypatch)
    run(simulated, tmp_path / "one", grid={RADIUS: [300.0]})
    run(simulated, tmp_path / "two", 2, grid={RADIUS: [200.0, 300.0]})
    alone, second = definition(tmp_path / "one", 0), definition(tmp_path / "two", 1)
    assert summary(tmp_path / "two", 1)["candidate"] == {RADIUS: 300.0}
    assert alone["definition"] == second["definition"]
    assert alone["signature"]["sha256"] == second["signature"]["sha256"]


# --- a study that evaluates one candidate -----------------------------------------------------


def command(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(list(argv), stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


def test_a_study_without_optimization_is_explained_and_run_by_evaluate_alone(
    tmp_path: Path, simulated: Path, problem_file: Path
) -> None:
    check = evaluation_study(problem_file, events=2000, seed=5, fixed={RADIUS: 300.0})
    code, out, err = command("explain", str(check))
    assert (code, err) == (0, "")
    lines = [" ".join(line.split()) for line in out.splitlines()]
    assert lines[0].startswith("plain.study · problem trade ─")  # the study's name
    assert f"{RADIUS} = 300 (fixed) → geometry Study_radius" in lines
    # its one candidate: its events and seed, what runs, and nothing of a search
    assert "The one candidate · evaluation seed 5" in lines
    assert "gamma · 2,000 events" in lines and "Search" not in lines
    code, _, err = command("optimize", str(check), "--output", str(tmp_path / "o"))
    assert code == 1 and "run it with k4opt evaluate" in err
    code, _, err = command("evaluate", str(check), "--param", f"{RADIUS}=200", "--dry-run")
    assert code == 1 and f"the study fixes {RADIUS} = 300.0" in err
    searching = write_study(simulated, strategy="grid", grid=GRID)
    code, _, err = command("evaluate", str(searching), "--dry-run")
    assert code == 1 and "run it with k4opt optimize" in err
    code, _, err = command("evaluate", str(problem_file), "--dry-run")
    assert code == 1 and "is a problem" in err and "name it in a study" in err
    assert not (tmp_path / "o").exists()


def test_a_problem_holds_no_statistics_whatever_its_studies_evaluate_with(
    problem_file: Path,
) -> None:
    data = yaml.safe_load(problem_file.read_text())
    data["samples"]["gamma"]["simulation"]["seed"] = 1
    problem_file.write_text(yaml.safe_dump(data))
    with pytest.raises(ProblemConfigError, match="study's, not the problem's"):
        read_problem(problem_file)
