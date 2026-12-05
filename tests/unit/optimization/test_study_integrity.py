"""What a study's records hold of what it was read with, and are checked against, on problem and
study files as a physicist writes them: the evaluator each binding's implementation declares, the
search domains a published study's trials must lie in, the titles of a nested study resumed with
others, and the problem a loaded study runs."""

from __future__ import annotations

import copy
import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.errors import K4OptError
from k4opt.optimization import (
    OptimizationError,
    StudyResults,
    load_results,
    load_study,
    optimize,
)
from k4opt.record import SUMMARY_NAME
from k4opt.workspace import ROOT_MARKER
from tests.support import simulation
from tests.support.geometry import MINI_COMPACT
from tests.support.problems import study_statistics
from tests.unit.optimization.conftest import GUN

SUPPORT = Path(__file__).resolve().parents[2] / "support"
SCHEMA = "k4opt.study/v1alpha1"
# a binding named otherwise than the evaluator its class declares (test.trade_off)
TRADE = {"evaluator": "trade", "stage": "analysis"}


def workspace(tmp_path: Path, problem: dict[str, Any], study: dict[str, Any]) -> Path:
    """A workspace of ``problem`` and ``study`` (``problem.yaml``, ``study.yaml``) with the test
    evaluators' files in it; the study file."""
    space = tmp_path / "space"
    space.mkdir()
    (space / ROOT_MARKER).touch()
    for name in ("trade_off.py", "cell_count.py", "candidate_check.py"):
        shutil.copy(SUPPORT / name, space / name)
    (space / "problem.yaml").write_text(yaml.safe_dump(problem), encoding="utf-8")
    path = space / "study.yaml"
    path.write_text(yaml.safe_dump(study, sort_keys=False), encoding="utf-8")
    return path


def traded(tmp_path: Path) -> Path:
    """A study of a radius of the geometry, which the binding ``trade`` reads as its ``x``, and
    a number of layers, searched on a grid of four points by ``trade``'s ``a``."""
    problem = {
        "schema_version": "k4opt.problem/v1alpha1",
        "geometry": MINI_COMPACT,
        "parameters": {
            "radius": {
                "type": "continuous",
                "targets": {
                    "geometry": "InnerTracker_Barrel_radius_1",
                    "evaluators": {"trade": "x"},
                },
            },
            "layers": {"type": "integer", "targets": {"geometry": "InnerTracker_Barrel_radius_0"}},
        },
        "evaluators": {"trade": {"implementation": "trade_off.py:TradeOff"}},
    }
    study = {
        "schema_version": SCHEMA,
        "problem": "problem.yaml",
        "optimization": {
            "parameters": {"radius": {"values": [200.0, 300.0]}, "layers": {"range": [1, 2]}},
            "objectives": [TRADE | {"metric": "a", "direction": "minimize"}],
            "strategy": {"name": "grid"},
        },
    }
    return workspace(tmp_path, problem, study)


def run(study: Path | Any, output: Path, **options: Any) -> StudyResults:
    return optimize(study, output, warn=lambda _: None, **options)


# --- the implementation of a binding ----------------------------------------------------------


def test_a_published_study_keeps_the_name_each_binding_s_implementation_declares(
    tmp_path: Path,
) -> None:
    run(traded(tmp_path), tmp_path / "s")
    study = load_results(tmp_path / "s")
    data = json.loads(study.to_json())
    (entry,) = data["study"]["implementations"].values()
    assert list(data["study"]["implementations"]) == ["trade"]  # by binding ...
    assert (entry["name"], entry["version"]) == ("test.trade_off", "1")  # ... of what it declares
    back = StudyResults.from_dict(copy.deepcopy(data))
    assert back.to_json() == study.to_json()  # the name read back as it was
    del data["study"]["implementations"]["trade"]["name"]  # part of the study's identity
    with pytest.raises(OptimizationError, match="identity digest is not that of its parts"):
        StudyResults.from_dict(data)


@pytest.mark.parametrize(
    ("part", "value", "message"),
    [
        (
            "name",
            "test.other",
            "evaluator 'trade' declares another evaluator name than the study's",
        ),
        ("version", "2", "evaluator 'trade' declares another version than the study's"),
        ("stage", "simulation", "evaluator 'trade' declares another stage than the study's"),
    ],
)
def test_a_record_whose_implementation_declares_otherwise_is_not_the_study_s(
    tmp_path: Path, part: str, value: str, message: str
) -> None:
    run(traded(tmp_path), tmp_path / "s")
    summary = tmp_path / "s" / "trial-000001" / SUMMARY_NAME
    record = json.loads(summary.read_text())
    record["implementations"]["trade"][part] = value
    summary.write_text(json.dumps(record))
    with pytest.raises(OptimizationError, match=message):
        load_results(tmp_path / "s")


# --- the search domains of a published study ----------------------------------------------------


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("radius", 250.0, "radius: 250.0 is not one of [200.0, 300.0]"),  # a continuous choice
        ("layers", 3, "layers: 3 is outside the range [1, 2]"),  # an integer interval
    ],
)
def test_a_published_trial_outside_the_study_s_domains_is_refused(
    tmp_path: Path, name: str, value: object, message: str
) -> None:
    # each value is one its parameter takes: only the study's domain refuses it
    run(traded(tmp_path), tmp_path / "s")
    data = json.loads(load_results(tmp_path / "s").to_json())
    data["trials"][0]["candidate"][name] = value
    with pytest.raises(OptimizationError, match=re.escape(f"does not hold up: {message}")):
        StudyResults.from_dict(data)


@pytest.mark.parametrize(
    "change",
    [
        lambda grid: grid.update(values={"radius": [10.0, 20.0], "layers": [1, 2]}),
        lambda grid: grid.update(points=3),
    ],
    ids=["axes", "points"],
)
def test_a_published_grid_other_than_the_study_s_domains_make_is_refused(
    tmp_path: Path, change: Any
) -> None:
    # its trials each lie in the domains, but the grid it says it ran is another
    run(traded(tmp_path), tmp_path / "s")
    data = json.loads(load_results(tmp_path / "s").to_json())
    StudyResults.from_dict(copy.deepcopy(data))
    change(data["study"]["strategy"])
    with pytest.raises(OptimizationError, match="is not its level's"):
        StudyResults.from_dict(data)


# --- a nested study resumed with other titles ---------------------------------------------------


def test_a_nested_study_resumed_with_other_titles_reads_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # titles only name things: a resume takes other ones, and the inner studies it makes then
    # belong to the study as those made before
    simulation.install(monkeypatch)
    problem = {
        "schema_version": "k4opt.problem/v1alpha1",
        "geometry": MINI_COMPACT,
        "parameters": {
            "radius": {
                "type": "continuous",
                "targets": {"geometry": "InnerTracker_Barrel_radius_1"},
            },
            "x": {"type": "continuous", "targets": {"evaluators": {"check": "x"}}},
        },
        "samples": {
            "gamma": {
                "generation": GUN | {"particle": "gamma"},
                "simulation": {"executor": "ddsim"},
            }
        },
        "evaluators": {
            "cells": {
                "implementation": "cell_count.py:CellCount",
                "stage": "simulation",
                "collections": {"hits": "ECalBarrelCollection"},
            },
            "check": {"implementation": "candidate_check.py:CandidateCheck"},
        },
    }
    seen = {"evaluator": "check", "stage": "analysis", "metric": "seen", "direction": "minimize"}
    cells = {"evaluator": "cells", "stage": "simulation", "metric": "ecal_barrel.mean_hit_cells"}
    study = {
        "schema_version": SCHEMA,
        "problem": "problem.yaml",
        **study_statistics(problem),
        "optimization": {
            "parameters": {"radius": {"values": [200.0, 300.0]}},
            "objectives": [cells | {"direction": "minimize", "title": "Hit cells"}],
            "strategy": {"name": "grid"},
            "inner": {
                "parameters": {"x": {"values": [1.5, 1.0]}},
                "trials": 2,
                "objective": seen | {"title": "Seen"},
            },
        },
    }
    path = workspace(tmp_path, problem, study)
    run(path, tmp_path / "s", trials=1)
    study["optimization"]["objectives"][0]["title"] = "Mean hit cells"
    study["optimization"]["inner"]["objective"]["title"] = "Seen value"
    path.write_text(yaml.safe_dump(study, sort_keys=False), encoding="utf-8")
    resumed = run(path, tmp_path / "s", trials=2, resume=True)
    assert len(resumed.trials) == 2  # the second trial's inner study made by the resume
    results = load_results(tmp_path / "s")
    assert [t.status for t in results.trials] == ["valid", "valid"]
    inner = json.loads((tmp_path / "s" / "inner" / "trial-000001" / "study.json").read_text())
    top = json.loads((tmp_path / "s" / "study.json").read_text())
    assert inner["optimization"] == top["optimization"]  # the titles the study was made with
    assert top["optimization"]["objectives"][0]["title"] == "Hit cells"


# --- the problem a loaded study runs ------------------------------------------------------------


def test_a_study_runs_the_problem_it_was_read_with_its_implementations_included(
    tmp_path: Path,
) -> None:
    path = traded(tmp_path)
    study = load_study(path)
    # another file of the same class: the same scientific problem, but other code to run, which
    # must not even be imported
    space = path.parent
    sentinel = tmp_path / "imported"
    code = (space / "trade_off.py").read_text()
    (space / "experimental.py").write_text(f"open({str(sentinel)!r}, 'w').close()\n{code}")
    problem = space / "problem.yaml"
    problem.write_text(problem.read_text().replace("trade_off.py:", "experimental.py:"))
    with pytest.raises(K4OptError, match="changed since it was read"):
        run(study, tmp_path / "s")
    assert not sentinel.exists() and not (tmp_path / "s").exists()
    run(load_study(path), tmp_path / "s")  # read again, it runs
    assert sentinel.exists()


def test_a_study_runs_its_problem_in_the_order_it_was_read(tmp_path: Path) -> None:
    # the parameters reordered: the candidates of the study read before would not be the
    # session's, and the first record would be refused only after it ran
    path = traded(tmp_path)
    study = load_study(path)
    problem = path.parent / "problem.yaml"
    document = yaml.safe_load(problem.read_text())
    document["parameters"] = dict(reversed(document["parameters"].items()))
    problem.write_text(yaml.safe_dump(document, sort_keys=False))
    with pytest.raises(K4OptError, match="changed since it was read"):
        run(study, tmp_path / "s")
    assert not (tmp_path / "s").exists()


@pytest.mark.parametrize(("then", "now"), [(0, 0.0), (0.0, 0)])
def test_a_resume_with_a_setting_of_another_json_type_is_refused(
    tmp_path: Path, then: object, now: object
) -> None:
    # 0 and 0.0 are one value to Python, two to JSON and to the study's identity: an evaluator
    # may read them otherwise, so the study's trials would not be of one problem
    path = traded(tmp_path)
    problem = path.parent / "problem.yaml"
    document = yaml.safe_load(problem.read_text())
    document["evaluators"]["trade"]["settings"] = {"invalid_below": then}
    problem.write_text(yaml.safe_dump(document, sort_keys=False))
    run(path, tmp_path / "s", trials=1)
    document["evaluators"]["trade"]["settings"] = {"invalid_below": now}
    problem.write_text(yaml.safe_dump(document, sort_keys=False))
    with pytest.raises(
        OptimizationError, match=r"cannot resume .*the problem's evaluators changed"
    ):
        run(path, tmp_path / "s", trials=2, resume=True)


def test_a_record_of_a_problem_with_a_value_of_another_json_type_is_not_the_study_s(
    tmp_path: Path,
) -> None:
    path = traded(tmp_path)
    problem = path.parent / "problem.yaml"
    document = yaml.safe_load(problem.read_text())
    document["evaluators"]["trade"]["settings"] = {"invalid_below": 0}
    problem.write_text(yaml.safe_dump(document, sort_keys=False))
    run(path, tmp_path / "s")
    summary = tmp_path / "s" / "trial-000001" / SUMMARY_NAME
    record = json.loads(summary.read_text())
    record["problem"]["definition"]["evaluators"]["trade"]["settings"]["invalid_below"] = False
    summary.write_text(json.dumps(record))
    with pytest.raises(OptimizationError, match="made for another problem: its evaluators differ"):
        load_results(tmp_path / "s")
