"""The map of a study: one node for each task at each level, as the records of that level name it;
every read, what sets what (by the choice of a level below for the level above), what judges
each level; where each node is defined; how often each task runs anew; samples alike."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.optimization import StudyResults, StudySpec, load_results
from k4opt.optimization.errors import OptimizationError
from k4opt.optimization.studymap import StudyMap, planned_runs, study_map
from k4opt.problem import ProblemSpec, Statistics, parse_problem
from k4opt.problem.plan import judged_plan
from k4opt.problem.statistics import stage_seed
from tests.support.problems import SEED
from tests.support.studies import nested_study, offline, optimize_problem
from tests.unit.visualization.conftest import (
    example_optimization,
    example_problem,
    results_of,
    study_from,
)

type Change = Callable[[dict[str, Any]], None] | None

THRESHOLD = "MyDDMarlinPandora_10ns.Parameters[ECalMipThreshold]"
RESOLVED = "pi0_50gev/pi0/reconstruction/pi0.resolved"
CHOICE = "1/choice:ecal_mip_threshold"  # no task can be called so: no name of one holds a ":"
CUT = "1/choice:range_cut"


def nested(problem: Change = None, optimization: Change = None) -> StudySpec:
    """The nested example study (``studies/cld-pi0-nested.yaml``): the cell size of the geometry
    at the top, for each the Pandora threshold of the reconstruction tuned on 5 points; its
    problem changed by ``problem`` and its optimization by ``optimization``."""
    document, levels = example_problem("cld-pi0"), example_optimization("cld-pi0-nested")
    for change, data in ((problem, document), (optimization, levels)):
        if change is not None:
            change(data)
    return study_from(parse_problem(document), levels)


def example(name: str, optimization: Change = None) -> StudySpec:
    levels = example_optimization(name)
    if optimization is not None:
        optimization(levels)
    return study_from(parse_problem(example_problem(name)), levels)


def recorded(results: StudyResults, level: int = 0, found: Any = None) -> dict[str, Counter[str]]:
    """How the tasks of every trial at every level ended, by ``level/label``: ``ran`` or
    ``reused``, as their records say."""
    found = {} if found is None else found
    for trial in results.trials:
        for label, task in trial.tasks.items():
            found.setdefault(f"{level}/{label}", Counter())["reused" if task.reused else "ran"] += 1
        if trial.inner is not None:
            recorded(trial.inner, level + 1, found)
    return found


def test_each_level_has_the_tasks_its_records_name_and_none_runs_more_than_planned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    results = load_results(nested_study(tmp_path / "s", monkeypatch))
    map_ = study_map(results.study, len(results.trials))
    tasks = {n.id for n in map_.nodes if n.kind in ("geometry", "stage", "evaluator")}
    ran = recorded(results)
    assert tasks == set(ran)
    # what the level below runs is what its objective needs: no simulation
    assert {id for id in tasks if id.startswith("1/")} == {"1/geometry", "1/test.candidate_check"}
    runs = planned_runs(map_)
    assert {id: count["ran"] for id, count in ran.items() if id in runs} == runs  # each grid point


def test_a_task_runs_anew_for_each_trial_of_the_deepest_level_whose_parameters_reach_it() -> None:
    map_ = study_map(nested(), 8)
    fresh = {n.id: n.fresh for n in map_.nodes if n.kind in ("geometry", "stage", "evaluator")}
    assert fresh == {
        "0/geometry": 0,
        "0/pi0_50gev/generation": 0,  # fired inside the simulation
        "0/pi0_50gev/simulation": 0,
        "0/pi0_50gev/reconstruction": 0,  # with the threshold chosen for each cell size
        "0/pi0_50gev/pi0": 0,
        "0/readout": 0,
        "1/geometry": 1,  # nothing reuses a geometry: built for every candidate
        "1/pi0_50gev/generation": 0,
        "1/pi0_50gev/simulation": 0,  # one for each cell size, shared by its 5 thresholds
        "1/pi0_50gev/reconstruction": 1,
        "1/pi0_50gev/pi0": 1,
    }
    assert map_.node("0/pi0_50gev/generation").inside == "0/pi0_50gev/simulation"
    assert planned_runs(map_) == {
        "0/geometry": 8,
        "0/pi0_50gev/simulation": 8,
        "0/pi0_50gev/reconstruction": 8,
        "0/pi0_50gev/pi0": 8,
        "0/readout": 8,
        "1/geometry": 40,
        "1/pi0_50gev/simulation": 8,
        "1/pi0_50gev/reconstruction": 40,
        "1/pi0_50gev/pi0": 40,
    }
    assert [(level.searches, level.trials, level.replicate) for level in map_.levels] == [
        (("ecal_cell_size",), 8, 1),  # measured again on new events
        (("ecal_mip_threshold",), 5, 0),
    ]


def test_how_often_a_task_runs_is_not_known_before_the_trials_of_the_top_are() -> None:
    map_ = study_map(results_of(nested()).study)  # a record holds no budget at the top
    assert map_.levels[0].trials is None
    with pytest.raises(OptimizationError, match="give the number of trials"):
        planned_runs(map_)


def test_every_read_is_an_edge_and_those_another_path_implies_are_marked() -> None:
    study = nested()
    map_ = study_map(study)
    reads = {(e.source, e.target): e.implied for e in map_.edges if e.kind == "reads"}
    for level in (0, 1):
        for task in judged_plan(study.problem, study.judging(level)).tasks:
            for need in task.needs:
                assert (f"{level}/{need.label}", f"{level}/{task.id.label}") in reads
    assert len(reads) == sum(
        len(task.needs)
        for level in (0, 1)
        for task in judged_plan(study.problem, study.judging(level)).tasks
    )
    assert reads[("0/geometry", "0/pi0_50gev/simulation")] is False
    assert reads[("0/geometry", "0/pi0_50gev/reconstruction")] is True  # through the simulation
    assert reads[("0/pi0_50gev/reconstruction", "0/pi0_50gev/pi0")] is False


def test_what_a_level_below_chooses_sets_the_level_above_by_its_choice() -> None:
    map_ = study_map(nested())
    sets = {(e.source, e.target): (e.what, e.parameter) for e in map_.edges if e.kind == "sets"}
    assert sets == {
        ("parameter:ecal_cell_size", "0/geometry"): ("ECal_cell_size", "ecal_cell_size"),
        ("parameter:ecal_cell_size", "0/readout"): ("cell_size", "ecal_cell_size"),
        (CHOICE, "0/pi0_50gev/reconstruction"): (THRESHOLD, "ecal_mip_threshold"),
        # one value for each study of the level below: the trial's above
        ("parameter:ecal_cell_size", "1/geometry"): ("ECal_cell_size", "ecal_cell_size"),
        ("parameter:ecal_mip_threshold", "1/pi0_50gev/reconstruction"): (
            THRESHOLD,
            "ecal_mip_threshold",
        ),
    }
    choice = map_.node(CHOICE)
    assert (choice.by, choice.direction, choice.within, choice.chooses) == (
        RESOLVED,
        "maximize",
        (),
        ("ecal_mip_threshold",),
    )
    measures = {(e.source, e.target) for e in map_.edges if e.kind == "measures"}
    assert measures == {
        ("0/pi0_50gev/pi0", f"0/objective:{RESOLVED}"),
        ("0/readout", "0/objective:readout/geometry/ecal_barrel.channels"),
        ("1/pi0_50gev/pi0", CHOICE),
    }


def test_a_choice_keeps_its_best_within_the_constraints_and_says_by_what() -> None:
    def limited(levels: dict[str, Any]) -> None:
        levels["objectives"] = levels["objectives"][:1]
        levels["constraints"] = [
            {"evaluator": "readout", "stage": "geometry", "metric": "ecal_barrel.channels"}
            | {"max": 5.0e7, "unit": "1"}
        ]

    map_ = study_map(nested(optimization=limited))
    channels = "readout/geometry/ecal_barrel.channels"
    assert [n.id for n in map_.nodes if n.kind in ("objective", "constraint")] == [
        f"0/objective:{RESOLVED}",
        f"0/constraint:{channels}",
    ]
    assert map_.node(CHOICE).within == (channels,)
    # the level below now measures the channels too, to judge its trials by them
    assert ("1/readout", CHOICE) in {(e.source, e.target) for e in map_.edges}


def test_every_node_points_to_the_place_of_the_definition_it_stands_for() -> None:
    for study in (nested(), example("cld-ecal-bindings"), example("cld-ecal-pi0-rejection")):
        # its optimization as a study records it, with its strategies resolved
        recorded = offline(study).recorded()
        document = {"problem": study.problem.to_dict(), "optimization": recorded}
        for node in study_map(study).nodes:
            place: Any = document
            for step in node.defined:
                place = place[step]
            assert place is not None, node.id  # the geometry may be its file alone


def test_an_element_names_a_task_at_every_level_and_in_a_revision_that_moves_it() -> None:
    map_ = study_map(nested())
    by_element: dict[str, set[int | None]] = {}
    for node in map_.nodes:
        by_element.setdefault(node.element, set()).add(node.level)
    assert by_element["stage:pi0_50gev/reconstruction"] == {0, 1}
    assert by_element["evaluator:pi0@pi0_50gev"] == {0, 1}

    def flat(levels: dict[str, Any]) -> None:  # the threshold searched with the cell size
        inner = levels.pop("inner")
        levels["parameters"] |= inner["parameters"]
        levels["strategy"] = {"name": "grid"}
        levels["parameters"]["ecal_cell_size"] = {"values": [5.0, 10.0]}

    moved = study_map(nested(optimization=flat))
    elements = {node.element for node in moved.nodes}
    assert elements == set(by_element) - {"choice:ecal_mip_threshold"}
    assert moved.node("parameter:ecal_mip_threshold").level == 0


def test_the_map_of_a_study_is_that_of_its_record_read_back() -> None:
    study = nested()
    assert study_map(study, 8) == study_map(results_of(study).study, 8)


def test_samples_alike_but_for_their_options_and_events_are_alike() -> None:
    study = example("cld-ecal-bindings")
    assert study_map(study).alike == (("gamma_10gev", "gamma_50gev"),)
    spec = study.problem
    evaluated = Statistics(42, {"gamma_10gev": 1000, "gamma_50gev": 2000})
    other = study_from(spec, example_optimization("cld-ecal-bindings"), evaluated=evaluated)
    map_ = study_map(other)
    assert map_.alike == (("gamma_10gev", "gamma_50gev"),)
    events = {n.sample: n.events for n in map_.nodes if n.name == "simulation"}
    assert events == {"gamma_10gev": 1000, "gamma_50gev": 2000}


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda o: o["objectives"][1].update(title="Residual at 50 GeV"), id="title"),
        pytest.param(lambda o: o["objectives"][1].update(direction="maximize"), id="direction"),
    ],
)
def test_samples_measured_otherwise_are_not_alike(change: Callable[[dict[str, Any]], None]) -> None:
    assert study_map(example("cld-ecal-bindings", change)).alike == ()


def test_samples_set_otherwise_are_not_alike() -> None:
    document = example_problem("cld-ecal-bindings")
    document["parameters"]["range_cut"]["targets"]["simulation"] = {
        "option": "physics.rangecut",
        "samples": ["gamma_10gev"],
    }
    study = study_from(parse_problem(document), example_optimization("cld-ecal-bindings"))
    assert study_map(study).alike == ()


def test_samples_of_which_a_level_below_chooses_by_one_are_not_alike() -> None:
    """Both samples measure for the choice of the level below, by a constraint on each; the
    objective that choice keeps the best of is only one's: drawn as one, that would be hidden."""

    def inner(levels: dict[str, Any]) -> None:
        residual = {"stage": "simulation", "metric": "ecal_barrel.angular_residual"}
        levels["constraints"] = [
            {**residual, "sample": sample, "title": "Angular residual", "max": 1.0, "scale": 0.1}
            for sample in ("gamma_10gev", "gamma_50gev")
        ]
        levels["inner"] = {
            "parameters": {"range_cut": {"values": [0.5, 0.7]}},
            "objective": {**residual, "sample": "gamma_50gev", "direction": "minimize"},
            "strategy": {"name": "grid"},
        }
        del levels["parameters"]["range_cut"]

    study = example("cld-ecal-bindings", inner)
    map_ = study_map(study)
    measuring = {e.source for e in map_.edges if e.kind == "measures" and e.target == CUT}
    assert measuring == {"1/gamma_10gev/calo.photon", "1/gamma_50gev/calo.photon"}
    assert map_.alike == ()


def test_a_map_of_two_nodes_of_one_id_is_refused() -> None:
    map_ = study_map(nested())
    with pytest.raises(OptimizationError, match="two nodes of the id 0/geometry"):
        StudyMap(map_.levels, (*map_.nodes, map_.node("0/geometry")), map_.edges)


def test_a_problem_alone_is_one_level_whose_evaluations_are_all_required() -> None:
    spec: ProblemSpec = parse_problem(example_problem("cld-pi0"))
    map_ = study_map(StudySpec.flat(spec))
    assert [(level.searches, level.trials) for level in map_.levels] == [((), None)]
    assert all(node.level is None for node in map_.nodes if node.kind == "parameter")
    assert not [node for node in map_.nodes if node.kind in ("objective", "constraint")]
    assert all(node.required for node in map_.nodes)


def test_the_map_is_json_and_says_how_often_each_task_runs_anew() -> None:
    data = json.loads(json.dumps(study_map(nested()).to_dict()))
    assert set(data) == {"levels", "nodes", "edges", "alike"}
    nodes = {node["id"]: node for node in data["nodes"]}
    assert nodes["1/pi0_50gev/simulation"]["fresh"] == 0
    assert "fresh" not in nodes["parameter:ecal_cell_size"]
    assert nodes[CHOICE]["defined"] == ["optimization", "inner", "objective"]
    implied = [e for e in data["edges"] if e.get("implied")]
    assert implied and all(e["kind"] == "reads" for e in implied)


def test_a_stage_has_the_events_and_seed_its_level_s_trials_ran_with(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # a nested study whose both levels simulate: the top level evaluates its trials on new
    # events (replicate 1), the level below on the study's own (replicate 0)
    from tests.support import simulation
    from tests.support.evaluators import candidate_check, cell_count
    from tests.unit.optimization.conftest import GUN, RADIUS, problem_document

    cells = {"stage": "simulation", "metric": "ecal_barrel.mean_hit_cells"}
    document = problem_document(
        evaluators=[
            {
                "name": "test.cell_count",
                "version": "1",
                "stage": "simulation",
                "collections": {"hits": "ECalBarrelCollection"},
            },
            {"name": "test.candidate_check", "version": "1"},
        ],
        objectives=[("test.cell_count", *cells.values(), "minimize")],
    )
    document["parameters"][RADIUS]["targets"] = {"geometry": "InnerTracker_Barrel_radius_1"}
    document["parameters"]["x"] = {
        "type": "continuous",
        "range": [1.0, 2.0],
        "targets": {"evaluators": {"test.candidate_check": "x"}},
    }
    document["samples"] = {
        "gamma": {"generation": GUN | {"particle": "gamma"}, "simulation": {"executor": "ddsim"}}
    }
    tuned = {"evaluator": "test.cell_count", **cells, "direction": "minimize"}
    document["optimization"] = {
        "parameters": [RADIUS],
        "inner": {"parameters": ["x"], "trials": 2, "objective": tuned},
    }
    problem = tmp_path / "nested.yaml"
    problem.write_text(yaml.safe_dump(document))
    simulation.install(monkeypatch)
    grid = {RADIUS: [300.0], "x": [1.5, 1.0]}
    output = tmp_path / "s"
    implementations = [cell_count(), candidate_check()]
    optimize_problem(problem, implementations, output, trials=1, strategy="grid", grid=grid)
    top = load_results(output)
    inner = top.trial(0).inner
    assert inner is not None
    map_ = study_map(top.study)
    for results, level in ((top, 0), (inner, 1)):
        directory = results.directory
        assert directory is not None
        record = json.loads((directory / "trial-000000" / "summary.json").read_text())
        ran = record["samples"]["gamma"]["stages"]["simulation"]["definition"]
        node = map_.node(f"{level}/gamma/simulation")
        assert (node.events, node.seed) == (ran["events"], ran["seed"])
        assert ran["seed"] == stage_seed(SEED, "gamma", "simulation", map_.levels[level].replicate)
