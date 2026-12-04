"""A study file: its problem, the values it holds, its levels (each parameter fixed or in exactly
one, each inner level with its trials and the objective that picks its best trial), its strategy
and the criteria a candidate is judged by at each level; and that the problem means the same
whichever study reads it."""

from __future__ import annotations

import copy
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.frozen import thaw
from k4opt.optimization import (
    Level,
    StrategySpec,
    StudyConfigError,
    StudySpec,
    load_study,
    parse_study,
    study_of,
)
from k4opt.problem import Criteria, Objective, read_problem
from k4opt.problem.models import essential
from tests.support.problems import document

THRESHOLD = {
    "type": "continuous",
    "bounds": [0.1, 1.0],
    "unit": "GeV",
    "targets": {"evaluators": {"calo.single_particle_shower": "threshold"}},
}
SCHEMA = "k4opt.study/v1alpha1"


@pytest.fixture
def problem() -> dict[str, Any]:
    """A problem with a second parameter, the shower's threshold."""
    doc: dict[str, Any] = document()
    doc["parameters"]["threshold"] = copy.deepcopy(THRESHOLD)
    return doc


@pytest.fixture
def nested() -> dict[str, Any]:
    """The study document of :func:`problem` tuning the threshold for each cell size."""
    return {
        "schema_version": SCHEMA,
        "problem": "problem.yaml",
        "optimization": {
            "parameters": ["ecal_cell_size"],
            "inner": {"parameters": ["threshold"], "trials": 5},
        },
    }


@pytest.fixture
def parse(tmp_path: Path, problem: dict[str, Any]) -> Callable[[dict[str, Any]], StudySpec]:
    """Parse a study document of the problem, as it is when the study is parsed."""

    def parsed(study: dict[str, Any]) -> StudySpec:
        (tmp_path / "problem.yaml").write_text(yaml.safe_dump(problem), encoding="utf-8")
        return parse_study(study, root=tmp_path)

    return parsed


def reject(parse: Callable[[dict[str, Any]], StudySpec], study: object, message: str) -> None:
    with pytest.raises(StudyConfigError, match=re.escape(message)):
        parse(study)  # type: ignore[arg-type]


def test_a_nested_study_has_its_levels_and_their_criteria(
    parse: Any, nested: dict[str, Any]
) -> None:
    study = parse(nested)
    (objective,) = study.problem.objectives
    assert study.optimization == Level(
        ("ecal_cell_size",), inner=Level(("threshold",), trials=5, objective=objective)
    )
    assert [level.parameters for level in study.levels] == [("ecal_cell_size",), ("threshold",)]
    assert study.depth == 1
    assert study.strategy == StrategySpec("optuna")  # stated by default
    # the problem's one objective picks the best trial of each inner study, by default
    assert study.criteria(0) == Criteria(study.problem.objectives, study.problem.constraints)
    assert study.criteria(1) == Criteria((objective,), study.problem.constraints)
    assert [j.diagnostics for j in study.judgings] == [True, False]
    for level in (2, -1, True, 1.0):  # True is no level 1
        with pytest.raises(ValueError, match="the study's levels are 0 to 1"):
            study.criteria(level)
    assert study.recorded() == {
        "fixed": {},
        "parameters": ["ecal_cell_size"],
        "inner": {"parameters": ["threshold"], "trials": 5, "objective": objective.to_dict()},
    }


def test_a_flat_study_searches_every_parameter_not_fixed(
    parse: Any, nested: dict[str, Any]
) -> None:
    flat = {"schema_version": SCHEMA, "problem": "problem.yaml"}
    study = parse(flat)
    assert study.parameters_of(0) == ("ecal_cell_size", "threshold") and study.depth == 0
    held = parse(flat | {"fixed": {"threshold": 0.5}})
    assert held.parameters_of(0) == ("ecal_cell_size",) and dict(held.fixed) == {"threshold": 0.5}
    # the deepest level may leave its parameters out: it searches the rest
    del nested["optimization"]["inner"]["parameters"]
    assert parse(nested).parameters_of(1) == ("threshold",)


def test_the_problem_means_the_same_whatever_study_reads_it(
    tmp_path: Path, parse: Any, nested: dict[str, Any]
) -> None:
    flat = parse({"schema_version": SCHEMA, "problem": "problem.yaml"})
    deep = parse(nested)
    alone = read_problem(tmp_path / "problem.yaml")
    assert flat.problem == deep.problem == alone
    assert essential(flat.problem.to_dict()) == essential(deep.problem.to_dict())


def test_an_inner_objective_may_be_any_metric_and_stays_out_of_the_top_criteria(
    parse: Any, nested: dict[str, Any]
) -> None:
    nested["optimization"]["inner"]["objective"] = {
        "stage": "simulation",
        "metric": "a.efficiency",
        "direction": "maximize",
    }
    study = parse(nested)
    shower = "calo.single_particle_shower"
    inner = Objective(shower, "simulation", "a.efficiency", "maximize", sample="gamma")
    assert study.criteria(1).objectives == (inner,)
    assert inner.ref not in study.problem.references  # the top level is judged without it
    assert study.inner_objectives == (inner,)


def test_an_inner_objective_is_named_by_metric_or_label(
    parse: Any, problem: dict[str, Any], nested: dict[str, Any]
) -> None:
    problem["objectives"].append(
        {"stage": "simulation", "metric": "a.mean", "direction": "maximize"}
    )
    for name in ("a.mean", "gamma/calo.single_particle_shower/simulation/a.mean"):
        nested["optimization"]["inner"]["objective"] = name
        study = parse(nested)
        assert study.criteria(1).objectives == (study.problem.objectives[1],)


def test_three_levels(parse: Any, problem: dict[str, Any], nested: dict[str, Any]) -> None:
    cut = copy.deepcopy(THRESHOLD)
    cut["targets"] = {"evaluators": {"calo.single_particle_shower": "cut"}}
    problem["parameters"]["cut"] = cut
    nested["optimization"]["inner"]["inner"] = {"parameters": ["cut"], "trials": 3}
    study = parse(nested)
    assert study.depth == 2
    assert [level.trials for level in study.levels] == [None, 5, 3]
    assert study.criteria(2) == study.criteria(1)


def test_strategies_and_their_settings(parse: Any, nested: dict[str, Any]) -> None:
    flat = {"schema_version": SCHEMA, "problem": "problem.yaml"}
    grid = {"name": "grid", "settings": {"values": {"ecal_cell_size": [5.0, 6.0]}}}
    study = parse(flat | {"optimization": {"strategy": grid}})
    assert study.strategy.name == "grid" and thaw(study.strategy.settings) == grid["settings"]
    assert study.trials is None  # a grid's every point
    optuna = parse(flat | {"optimization": {"strategy": {"name": "optuna"}, "trials": 9}})
    assert (optuna.strategy.settings, optuna.trials) == ({}, 9)
    own = {"implementation": "strategies/mine.py:Mine", "settings": {"step": 0.1}}
    custom = parse(flat | {"optimization": {"strategy": own}})
    assert custom.strategy.implementation is not None
    assert custom.strategy.implementation.endswith("/strategies/mine.py:Mine")  # by the root
    package = parse(flat | {"optimization": {"strategy": {"implementation": "pkg.mod:Mine"}}})
    assert package.strategy.implementation == "pkg.mod:Mine"


def _level(**update: Any) -> Callable[[dict[str, Any]], None]:
    return lambda d: d["optimization"].update(update)


def _inner(**update: Any) -> Callable[[dict[str, Any]], None]:
    return lambda d: d["optimization"]["inner"].update(update)


REFUSED: dict[str, tuple[Callable[[dict[str, Any]], object], str]] = {
    "no parameters above an inner level": (
        lambda d: d["optimization"].pop("parameters"),
        "optimization.parameters: missing: only the deepest level may leave its parameters out",
    ),
    "empty parameters": (
        _inner(parameters=[]),
        "optimization.inner.parameters: must list at least one parameter",
    ),
    "unknown parameter": (
        lambda d: d["optimization"]["inner"]["parameters"].append("pitch"),
        "optimization.inner.parameters[1]: 'pitch' is no parameter of the problem; its "
        "parameters are ecal_cell_size, threshold",
    ),
    "listed twice": (
        lambda d: d["optimization"]["inner"]["parameters"].append("threshold"),
        "optimization.inner.parameters[1]: 'threshold' is listed twice",
    ),
    "in two levels": (
        lambda d: d["optimization"]["inner"]["parameters"].append("ecal_cell_size"),
        "optimization.inner.parameters: 'ecal_cell_size' is in optimization.parameters already",
    ),
    "fixed and searched": (
        lambda d: d.update(fixed={"threshold": 0.5}),
        "optimization.inner.parameters: 'threshold' is in fixed already",
    ),
    "a value outside its domain": (
        lambda d: d.update(fixed={"threshold": 9.0}),
        "fixed: fixed: threshold",
    ),
    "an objective at the top": (
        _level(objective="a.rms"),
        "optimization.objective: the problem's objectives judge the top level",
    ),
    "no inner trials": (
        lambda d: d["optimization"]["inner"].pop("trials"),
        "optimization.inner: missing trials: how many trials each study of this level runs",
    ),
    "no trial": (_inner(trials=0), "optimization.inner.trials"),
    "an unknown objective": (
        _inner(objective="a.mean"),
        "'a.mean' is no objective of the problem "
        "(gamma/calo.single_particle_shower/simulation/a.rms)",
    ),
    "an unknown key": (_inner(sampler="tpe"), "optimization.inner"),
    "a strategy of each level": (
        _inner(strategy={"name": "grid"}),
        "optimization.inner.strategy: a strategy of each level of its own is still to come (#95)",
    ),
    "a strategy of one's own with levels": (
        _level(strategy={"implementation": "pkg.mod:Mine"}),
        "optimization.strategy: a strategy of one's own runs a study without inner levels",
    ),
    "both a name and an implementation": (
        _level(strategy={"name": "grid", "implementation": "pkg.mod:Mine"}),
        "needs exactly one of name:",
    ),
    "an unknown strategy": (_level(strategy={"name": "cmaes"}), "optimization.strategy.name"),
    "an unknown setting": (
        _level(strategy={"name": "optuna", "settings": {"sampler": "tpe"}}),
        "unknown setting(s) ['sampler'] of the strategy optuna",
    ),
    "a seed out of range": (
        _level(strategy={"name": "optuna", "settings": {"seed": 2**32}}),
        "optimization.strategy.settings.seed: must be in [0, 2**32)",
    ),
    "an implementation going up": (
        lambda d: d["optimization"].update(strategy={"implementation": "../s.py:S"}),
        "must not go up with '..'",
    ),
    "another schema": (lambda d: d.update(schema_version="k4opt.study/v9"), "unsupported version"),
    "a problem going up": (lambda d: d.update(problem="../problem.yaml"), "must not go up"),
    "a problem that is not there": (lambda d: d.update(problem="none.yaml"), "no such file"),
}


@pytest.mark.parametrize("case", sorted(REFUSED))
def test_what_a_study_may_not_say(parse: Any, nested: dict[str, Any], case: str) -> None:
    edit, message = REFUSED[case]
    edit(nested)
    reject(parse, nested, message)


def test_a_parameter_left_out_needs_a_level(
    parse: Any, problem: dict[str, Any], nested: dict[str, Any]
) -> None:
    cut = copy.deepcopy(THRESHOLD)
    cut["targets"] = {"evaluators": {"calo.single_particle_shower": "cut"}}
    problem["parameters"]["cut"] = cut
    reject(parse, nested, "optimization: the parameter(s) cut are neither fixed nor searched")


def test_levels_need_events_made_from_seeds(
    parse: Any, problem: dict[str, Any], nested: dict[str, Any]
) -> None:
    problem["samples"]["gamma"]["generation"] = {"file": "zh.hepmc"}
    reject(
        parse,
        nested,
        "optimization.inner: the best trial of each inner study is evaluated again on new "
        "events, but samples.gamma reads its generation from a file",
    )


def test_several_objectives_need_an_inner_objective(
    parse: Any, problem: dict[str, Any], nested: dict[str, Any]
) -> None:
    problem["objectives"].append(
        {"stage": "simulation", "metric": "a.mean", "direction": "maximize"}
    )
    reject(parse, nested, "the problem has the objectives")


def test_a_metric_of_several_objectives_is_named_by_label(
    parse: Any, problem: dict[str, Any], nested: dict[str, Any]
) -> None:
    problem["samples"]["pion"] = copy.deepcopy(problem["samples"]["gamma"])
    problem["samples"]["pion"]["simulation"]["seed"] = 43
    problem["evaluators"][0]["samples"] = ["gamma", "pion"]
    problem["objectives"] = [
        {"sample": "gamma", "stage": "simulation", "metric": "a.rms", "direction": "minimize"},
        {"sample": "pion", "stage": "simulation", "metric": "a.rms", "direction": "minimize"},
    ]
    problem["constraints"][0]["sample"] = "gamma"
    nested["optimization"]["inner"]["objective"] = "a.rms"
    reject(parse, nested, "'a.rms' is the metric of the objectives gamma/")
    nested["optimization"]["inner"]["objective"] = (
        "pion/calo.single_particle_shower/simulation/a.rms"
    )
    assert parse(nested).criteria(1).objectives[0].sample == "pion"


def test_a_study_file_says_where_its_problem_is_and_is_named_by_its_stem(
    tmp_path: Path, problem: dict[str, Any], nested: dict[str, Any]
) -> None:
    (tmp_path / "problem.yaml").write_text(yaml.safe_dump(problem), encoding="utf-8")
    (tmp_path / "tuned.yaml").write_text(yaml.safe_dump(nested), encoding="utf-8")
    study = load_study(tmp_path / "tuned.yaml")
    assert study.name == "tuned" and study.runnable
    assert study.problem_path == tmp_path / "problem.yaml"
    assert study.root == study.problem_root == tmp_path
    assert [source.name for source in study.sources] == ["tuned.yaml"]


def test_direct_mode_is_a_flat_study_of_the_flags(tmp_path: Path, problem: dict[str, Any]) -> None:
    (tmp_path / "problem.yaml").write_text(yaml.safe_dump(problem), encoding="utf-8")
    study = study_of(tmp_path / "problem.yaml", fixed={"threshold": 0.5}, trials=4)
    assert study.parameters_of(0) == ("ecal_cell_size",) and study.trials == 4
    assert study.strategy == StrategySpec(authored=False)  # the recorded one on a resume
    grid = study_of(tmp_path / "problem.yaml", strategy="grid", settings={"values": {}})
    assert grid.strategy == StrategySpec("grid", None, {"values": {}}, authored=False)
    with pytest.raises(StudyConfigError, match="nothing to search"):
        study_of(tmp_path / "problem.yaml", fixed={"threshold": 0.5, "ecal_cell_size": 5.0})
