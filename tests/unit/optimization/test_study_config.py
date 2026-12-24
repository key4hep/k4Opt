"""A study file: its problem, the values it holds, its levels (each parameter searched by one
level in its search domain, fixed, or at the problem's default; each inner level with its trials
and the objective that picks its best trial), its strategy and the criteria a candidate is judged
by at each level; and that the problem means the same whichever study reads it."""

from __future__ import annotations

import copy
import re
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.optimization import (
    About,
    Level,
    OptimizationError,
    StrategySpec,
    StudyConfigError,
    StudySpec,
    load_study,
    parse_study,
)
from k4opt.optimization._config import recorded_about, recorded_study
from k4opt.optimization._scope import StudyScope
from k4opt.optimization._strategy import resolve
from k4opt.problem import Criteria, Domain, Objective, read_problem
from k4opt.problem.models import essential
from tests.support.problems import ABOUT, EVENTS, SEED, document, optimization

THRESHOLD = {
    "type": "continuous",
    "unit": "GeV",
    "targets": {"evaluators": {"calo.single_particle_shower": "threshold"}},
}
SCHEMA = "k4opt.study/v1alpha1"
EVALUATED = {"seed": SEED, "events": {"gamma": EVENTS}}
"""What the studies of :func:`problem` evaluate every candidate with."""
CELLS = {"range": [4.0, 8.0]}
CUT = {"range": [0.1, 1.0]}


@pytest.fixture
def problem() -> dict[str, Any]:
    """A problem with a second parameter, the shower's threshold, which has no default."""
    doc: dict[str, Any] = document()
    doc["parameters"]["threshold"] = copy.deepcopy(THRESHOLD)
    return doc


@pytest.fixture
def nested() -> dict[str, Any]:
    """The study document of :func:`problem` tuning the threshold for each cell size, by the
    study's one objective."""
    return {
        "schema_version": SCHEMA,
        **ABOUT,
        "problem": "problem.yaml",
        **EVALUATED,
        "optimization": optimization() | {"inner": {"parameters": {"threshold": CUT}, "trials": 5}},
    }


def flat(**optimized: Any) -> dict[str, Any]:
    """A flat study of :func:`problem` searching both parameters, with ``optimized`` changed."""
    searched = {"ecal_cell_size": CELLS, "threshold": CUT}
    return {
        "schema_version": SCHEMA,
        **ABOUT,
        "problem": "problem.yaml",
        **EVALUATED,
        "optimization": optimization() | {"parameters": searched} | optimized,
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
    (objective,) = study.objectives
    assert objective.metric == "a.rms"
    cells, cut = Domain(range=(4.0, 8.0)), Domain(range=(0.1, 1.0))
    optuna = StrategySpec("optuna")  # stated by default, and taken by the level below
    assert study.optimization == Level(
        {"ecal_cell_size": cells},
        inner=Level(
            {"threshold": cut},
            trials=5,
            objective=objective,
            strategy=replace(optuna, inherited=True),
        ),
        strategy=optuna,
    )
    assert [level.parameters for level in study.levels] == [
        {"ecal_cell_size": cells},
        {"threshold": cut},
    ]
    assert study.all_domains == {"ecal_cell_size": cells, "threshold": cut}
    assert study.depth == 1
    # the study's one objective picks the best trial of each inner study, by default
    assert study.criteria(0) == Criteria(study.objectives, study.constraints)
    assert [c.metric for c in study.constraints] == ["a.cells"]
    assert study.criteria(1) == Criteria((objective,), study.constraints)
    assert [j.diagnostics for j in study.judgings] == [True, False]
    for level in (2, -1, True, 1.0):  # True is no level 1
        with pytest.raises(ValueError, match="the study's levels are 0 to 1"):
            study.criteria(level)
    seeded = resolve(replace(study, optimization=_seeded(study.optimization, 7)))
    top = dict(seeded.strategies[0].record or {})
    assert (top["name"], top["seed"], top["drawn"], top["inherited"]) == ("optuna", 7, False, False)
    assert dict(seeded.strategies[1].record or {}) == top | {"inherited": True}
    assert seeded.recorded() == {
        "fixed": {},
        "objectives": [objective.to_dict()],
        "constraints": [c.to_dict() for c in study.constraints],
        "parameters": {"ecal_cell_size": {"range": [4.0, 8.0]}},
        "strategy": top,
        "inner": {
            "parameters": {"threshold": {"range": [0.1, 1.0]}},
            "trials": 5,
            "objective": objective.to_dict(),
            "strategy": top | {"inherited": True},
        },
    }


def _seeded(level: Level, seed: int) -> Level:
    """``level`` with the seed ``seed`` stated at its top."""
    return replace(level, strategy=replace(level.strategy, seed=seed))


def test_what_a_study_does_not_search_is_fixed_or_at_the_problems_default(
    parse: Any, problem: dict[str, Any]
) -> None:
    threshold = flat(parameters={"threshold": CUT})
    study = parse(threshold)
    assert study.parameters_of(0) == ("threshold",) and study.depth == 0
    assert dict(study.fixed) == {"ecal_cell_size": 6.0}  # the problem's default
    held = parse(threshold | {"fixed": {"ecal_cell_size": 5.0}})
    assert dict(held.fixed) == {"ecal_cell_size": 5.0}  # the study's value wins
    # a parameter without a default is searched or fixed by the study
    reject(
        parse,
        flat(parameters={"ecal_cell_size": CELLS}),
        "fixed: threshold is neither searched by a level, fixed by the study nor given a default "
        "by the problem: fix it, or search it",
    )
    assert dict(
        parse(flat(parameters={"ecal_cell_size": CELLS}) | {"fixed": {"threshold": 0.3}}).fixed
    ) == {"threshold": 0.3}


def test_a_search_domain_is_an_interval_or_a_set_of_values_the_parameter_takes(
    parse: Any, problem: dict[str, Any]
) -> None:
    problem["parameters"]["physics"] = {
        "type": "categorical",
        "choices": ["FTFP_BERT", "QGSP_BERT"],
        "default": "FTFP_BERT",
        "targets": {"simulation": "physics.list"},
    }
    del problem["samples"]["gamma"]["simulation"]["physics.list"]
    # a continuous parameter searched through a finite set: the problem is unchanged
    study = parse(flat(parameters={"ecal_cell_size": {"values": [4, 5.5]}, "threshold": CUT}))
    assert study.domains(0)["ecal_cell_size"] == Domain(values=(4, 5.5))
    every = parse(flat(parameters={"physics": {}}) | {"fixed": {"threshold": 0.3}})
    assert every.domains(0)["physics"] == Domain(values=("FTFP_BERT", "QGSP_BERT"))
    subset = parse(
        flat(parameters={"physics": {"values": ["QGSP_BERT"]}}) | {"fixed": {"threshold": 0.3}}
    )
    assert subset.domains(0)["physics"] == Domain(values=("QGSP_BERT",))
    for searched, message in (
        (
            {"physics": {"values": ["QBBC"]}},
            "optimization.parameters.physics.values[0]: not a value it takes",
        ),
        ({"physics": {"range": [0, 1]}}, "a categorical parameter is searched by its values"),
        ({"threshold": {}}, "a continuous parameter needs range: [low, high] or values: [...]"),
        ({"threshold": {"range": [1.0, 0.1]}}, "optimization.parameters.threshold.range"),
        ({"threshold": {"range": [0.1, 1.0], "values": [0.5]}}, "needs one of range:"),
    ):
        reject(parse, flat(parameters=searched) | {"fixed": {"ecal_cell_size": 5.0}}, message)


def test_the_problem_means_the_same_whatever_study_reads_it(
    tmp_path: Path, parse: Any, nested: dict[str, Any]
) -> None:
    one = parse(flat())
    other = parse(flat(parameters={"ecal_cell_size": {"values": [5.0]}, "threshold": CUT}))
    deep = parse(nested)
    alone = read_problem(tmp_path / "problem.yaml")
    assert one.problem == other.problem == deep.problem == alone
    assert essential(one.problem.to_dict()) == essential(deep.problem.to_dict())
    # what differs is the study's: its configuration, compared on a resume
    assert one.compared() != other.compared() != deep.compared()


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
    assert inner not in study.criteria(0).objectives  # the top level is judged without it
    assert study.inner_objectives == (inner,)
    assert study.all_objectives == (*study.objectives, inner)


def test_an_inner_objective_is_named_by_metric_or_label(parse: Any, nested: dict[str, Any]) -> None:
    nested["optimization"]["objectives"].append(
        {"stage": "simulation", "metric": "a.mean", "direction": "maximize"}
    )
    for name in ("a.mean", "gamma/calo.single_particle_shower/simulation/a.mean"):
        nested["optimization"]["inner"]["objective"] = name
        study = parse(nested)
        assert study.criteria(1).objectives == (study.objectives[1],)


def test_three_levels(parse: Any, problem: dict[str, Any], nested: dict[str, Any]) -> None:
    cut = copy.deepcopy(THRESHOLD)
    cut["targets"] = {"evaluators": {"calo.single_particle_shower": "cut"}}
    problem["parameters"]["cut"] = cut
    nested["optimization"]["inner"]["inner"] = {"parameters": {"cut": CUT}, "trials": 3}
    study = parse(nested)
    assert study.depth == 2
    assert [level.trials for level in study.levels] == [None, 5, 3]
    assert study.criteria(2) == study.criteria(1)


def test_strategies_and_their_settings(parse: Any) -> None:
    grid = parse(
        flat(
            parameters={"ecal_cell_size": {"values": [5.0, 6.0]}, "threshold": {"values": [0.5]}},
            strategy={"name": "grid"},
        )
    )
    assert grid.strategies == (StrategySpec("grid"),)
    assert grid.trials is None and grid.budget(0) == 2  # a grid's every point
    optuna = parse(flat(strategy={"name": "optuna", "seed": 3}, trials=9))
    assert (optuna.strategies[0].seed, optuna.trials) == (3, 9)
    assert parse(flat()).budget(0) is None  # the run is given its total: --trials
    own = {"implementation": "strategies/mine.py:Mine", "seed": 5, "settings": {"step": 0.1}}
    custom = parse(flat(strategy=own))
    (stated,) = custom.strategies
    assert stated.implementation is not None and stated.seeded
    assert stated.implementation.endswith("/strategies/mine.py:Mine")  # by the root
    assert (stated.seed, dict(stated.settings)) == (5, {"step": 0.1})
    package = parse(flat(strategy={"implementation": "pkg.mod:Mine"}))
    assert package.strategies[0].implementation == "pkg.mod:Mine"


def test_each_level_states_its_strategy_or_takes_the_one_above_whole(
    parse: Any, problem: dict[str, Any], nested: dict[str, Any]
) -> None:
    cut = copy.deepcopy(THRESHOLD)
    cut["targets"] = {"evaluators": {"calo.single_particle_shower": "cut"}}
    problem["parameters"]["cut"] = cut
    own = {"implementation": "pkg.mod:Mine", "seed": 4, "settings": {"step": 0.1}}
    nested["optimization"]["strategy"] = own
    nested["optimization"]["inner"]["inner"] = {
        "parameters": {"cut": {"values": [0.1, 0.2, 0.3]}},
        "strategy": {"name": "grid"},
    }
    study = parse(nested)
    top, middle, bottom = study.strategies
    # left out: the level above's whole, settings and seed; stated: replaced, nothing merged
    assert middle == replace(top, inherited=True)
    assert (middle.seed, dict(middle.settings)) == (4, {"step": 0.1})
    assert bottom == StrategySpec("grid") and not bottom.settings
    # a grid without trials runs every point; the levels that state trials run so many
    assert [study.budget(level) for level in range(3)] == [None, 5, 3]
    nested["optimization"]["inner"]["inner"]["trials"] = 2  # a limited grid
    assert parse(nested).budget(2) == 2
    # a level below a grid takes the grid, and so must search finite domains
    nested["optimization"]["strategy"] = {"name": "optuna"}
    nested["optimization"]["inner"]["strategy"] = {"name": "grid"}
    del nested["optimization"]["inner"]["inner"]["strategy"]
    reject(
        parse, nested, "optimization.inner.parameters.threshold: this level is searched by a grid"
    )
    nested["optimization"]["inner"]["parameters"] = {"threshold": {"values": [0.5, 1.0]}}
    assert parse(nested).strategies[1:] == (
        StrategySpec("grid"),
        StrategySpec("grid", inherited=True),
    )


def _level(**update: Any) -> Callable[[dict[str, Any]], None]:
    return lambda d: d["optimization"].update(update)


def _inner(**update: Any) -> Callable[[dict[str, Any]], None]:
    return lambda d: d["optimization"]["inner"].update(update)


REFUSED: dict[str, tuple[Callable[[dict[str, Any]], object], str]] = {
    "no parameters above an inner level": (
        lambda d: d["optimization"].pop("parameters"),
        "optimization: missing required key(s) ['parameters']",
    ),
    "no objectives": (
        lambda d: d["optimization"].pop("objectives"),
        "optimization: missing required key(s) ['objectives']",
    ),
    "empty parameters": (
        _inner(parameters={}),
        "optimization.inner.parameters: must name at least one parameter to search",
    ),
    "parameters listed": (
        _inner(parameters=["threshold"]),
        "optimization.inner.parameters: must be a mapping",
    ),
    "unknown parameter": (
        lambda d: d["optimization"]["inner"]["parameters"].update(pitch=CUT),
        "optimization.inner.parameters.pitch: 'pitch' is no parameter of the problem; its "
        "parameters are ecal_cell_size, threshold",
    ),
    "in two levels": (
        lambda d: d["optimization"]["inner"]["parameters"].update(ecal_cell_size=CELLS),
        "optimization.inner.parameters.ecal_cell_size: is in optimization.parameters already",
    ),
    "fixed and searched": (
        lambda d: d.update(fixed={"threshold": 0.5}),
        "optimization.inner.parameters.threshold: is in fixed already",
    ),
    "a value it does not take": (
        lambda d: d.update(fixed={"threshold": "high"}),
        "fixed: threshold",
    ),
    "an objective at the top": (
        _level(objective="a.rms"),
        "optimization: unknown key(s) ['objective']",
    ),
    "no inner trials": (
        lambda d: d["optimization"]["inner"].pop("trials"),
        "optimization.inner: missing trials: how many trials each study of this level runs",
    ),
    "no trial": (_inner(trials=0), "optimization.inner.trials"),
    "an unknown objective": (
        _inner(objective="a.mean"),
        "'a.mean' is no objective of the study "
        "(gamma/calo.single_particle_shower/simulation/a.rms)",
    ),
    "an unknown key": (_inner(sampler="tpe"), "optimization.inner"),
    "a grid of an interval below": (
        _inner(strategy={"name": "grid"}),
        "optimization.inner.parameters.threshold: this level is searched by a grid",
    ),
    "no inner trials of a strategy of one's own": (
        lambda d: (
            d["optimization"]["inner"].pop("trials")
            and d["optimization"]["inner"].update(strategy={"implementation": "pkg.mod:Mine"})
        ),
        "optimization.inner: missing trials: how many trials each study of this level runs",
    ),
    "a seed of a grid": (
        _inner(strategy={"name": "grid", "seed": 1}),
        "optimization.inner.strategy.seed: a grid draws nothing at random: it takes no seed",
    ),
    "a seed as a setting": (
        _level(strategy={"name": "optuna", "settings": {"seed": 1}}),
        "optimization.strategy.settings: the strategy optuna takes no settings, got ['seed'] "
        "(its seed is the strategy's seed:, beside its name)",
    ),
    "an unknown key of a strategy": (
        _inner(strategy={"name": "optuna", "sampler": "tpe"}),
        "optimization.inner.strategy: unknown key(s) ['sampler']",
    ),
    "both a name and an implementation": (
        _level(strategy={"name": "grid", "implementation": "pkg.mod:Mine"}),
        "needs exactly one of name:",
    ),
    "an unknown strategy": (_level(strategy={"name": "cmaes"}), "optimization.strategy.name"),
    "an unknown setting": (
        _level(strategy={"name": "optuna", "settings": {"sampler": "tpe"}}),
        "the strategy optuna takes no settings, got ['sampler']",
    ),
    "a grid of settings": (
        _level(strategy={"name": "grid", "settings": {"values": {}}}),
        "the strategy grid takes no settings, got ['values']",
    ),
    "a grid of an interval": (
        _level(strategy={"name": "grid"}),
        "optimization.parameters.ecal_cell_size: this level is searched by a grid, which takes "
        "each value of a finite domain",
    ),
    "a seed out of range": (
        _level(strategy={"name": "optuna", "seed": 2**32}),
        "optimization.strategy.seed: must be in [0, 2**32)",
    ),
    "an implementation going up": (
        lambda d: d["optimization"].update(strategy={"implementation": "../s.py:S"}),
        "must not go up with '..'",
    ),
    "another schema": (lambda d: d.update(schema_version="k4opt.study/v9"), "unsupported version"),
    "a problem's schema": (
        lambda d: d.update(schema_version="k4opt.problem/v1alpha1"),
        "this is a problem, not a study",
    ),
    "no k4opt schema": (
        lambda d: d.update(schema_version="v1alpha1"),
        "is not a k4opt study schema",
    ),
    "a problem going up": (lambda d: d.update(problem="../problem.yaml"), "must not go up"),
    "a problem that is not there": (lambda d: d.update(problem="none.yaml"), "no such file"),
}


@pytest.mark.parametrize("case", sorted(REFUSED))
def test_what_a_study_may_not_say(parse: Any, nested: dict[str, Any], case: str) -> None:
    edit, message = REFUSED[case]
    edit(nested)
    reject(parse, nested, message)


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


def test_several_objectives_need_an_inner_objective(parse: Any, nested: dict[str, Any]) -> None:
    nested["optimization"]["objectives"].append(
        {"stage": "simulation", "metric": "a.mean", "direction": "maximize"}
    )
    reject(parse, nested, "the study has the objectives")


def test_a_metric_of_several_objectives_is_named_by_label(
    parse: Any, problem: dict[str, Any], nested: dict[str, Any]
) -> None:
    problem["samples"]["pion"] = copy.deepcopy(problem["samples"]["gamma"])
    problem["evaluators"]["calo.single_particle_shower"]["samples"] = ["gamma", "pion"]
    nested["events"] = {"gamma": EVENTS, "pion": EVENTS}
    nested["optimization"]["objectives"] = [
        {"sample": "gamma", "stage": "simulation", "metric": "a.rms", "direction": "minimize"},
        {"sample": "pion", "stage": "simulation", "metric": "a.rms", "direction": "minimize"},
    ]
    nested["optimization"]["constraints"][0]["sample"] = "gamma"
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


def test_a_study_composed_of_files_says_where_a_wrong_value_is(
    tmp_path: Path, problem: dict[str, Any], nested: dict[str, Any]
) -> None:
    (tmp_path / ".k4opt-root").write_text("")
    (tmp_path / "problem.yaml").write_text(yaml.safe_dump(problem), encoding="utf-8")
    (tmp_path / "levels").mkdir()
    inner = nested["optimization"].pop("inner")
    (tmp_path / "levels" / "inner.yaml").write_text(yaml.safe_dump(inner), encoding="utf-8")
    optimized = yaml.safe_dump({"optimization": nested["optimization"]}, sort_keys=False)
    study_file = tmp_path / "tuned.yaml"
    study_file.write_text(
        f"schema_version: {SCHEMA}\n{yaml.safe_dump(ABOUT)}problem: problem.yaml\nseed: {SEED}\n"
        f"events: {{gamma: {EVENTS}}}\n{optimized}"
        "  inner: !include levels/inner.yaml\n",
        encoding="utf-8",
    )
    study = load_study(study_file)
    assert study.depth == 1
    assert [source.name for source in study.sources] == ["tuned.yaml", "levels/inner.yaml"]
    inner["trials"] = 0
    (tmp_path / "levels" / "inner.yaml").write_text(yaml.safe_dump(inner), encoding="utf-8")
    with pytest.raises(StudyConfigError, match=r"optimization\.inner\.trials.*levels/inner\.yaml"):
        load_study(study_file)


def test_a_study_reads_no_code_of_its_problem_or_strategy(
    tmp_path: Path, problem: dict[str, Any]
) -> None:
    sentinel = tmp_path / "imported"
    code = f"open({str(sentinel)!r}, 'w').close()\nclass Mine:\n    pass\n"
    (tmp_path / "mine.py").write_text(code, encoding="utf-8")
    (tmp_path / "shower.py").write_text(code.replace("Mine", "Shower"), encoding="utf-8")
    problem["evaluators"]["calo.single_particle_shower"]["implementation"] = "shower.py:Shower"
    (tmp_path / "problem.yaml").write_text(yaml.safe_dump(problem), encoding="utf-8")
    study = flat(strategy={"implementation": "mine.py:Mine"})
    (tmp_path / "study.yaml").write_text(yaml.safe_dump(study), encoding="utf-8")
    from k4opt.cli import main

    assert load_study(tmp_path / "study.yaml").strategies[0].custom
    import io

    out, err = io.StringIO(), io.StringIO()
    for argv in (
        ["explain", str(tmp_path / "study.yaml"), "--trials", "2"],
        ["explain", str(tmp_path / "problem.yaml")],
    ):
        assert main(argv, stdout=out, stderr=err) == 0, err.getvalue()
    assert not sentinel.exists()


# --- the values a study holds, its record, its root -----------------------------------------


GUN = {"type": "continuous", "unit": "GeV", "targets": {"generation": "energy"}}


def test_a_held_value_its_destination_refuses_is_refused_before_anything_runs(
    tmp_path: Path, problem: dict[str, Any]
) -> None:
    # the gun's energy goes where a searched one would: a study that searches [-10, 10] is
    # refused, and so is one that holds -10, which every candidate would take
    del problem["samples"]["gamma"]["generation"]["energy"]
    problem["parameters"]["energy"] = GUN | {"default": 10.0}
    (tmp_path / "problem.yaml").write_text(yaml.safe_dump(problem), encoding="utf-8")

    def parsed(study: dict[str, Any]) -> StudySpec:
        return parse_study(study, root=tmp_path)

    assert dict(parsed(flat()).fixed) == {"energy": 10.0}
    reject(
        parsed,
        flat(
            parameters={"ecal_cell_size": CELLS, "threshold": CUT, "energy": {"range": [-10, 10]}}
        ),
        "parameters.energy: at its end -10, samples.gamma.generation.energy.value",
    )
    reject(
        parsed,
        flat() | {"fixed": {"energy": -10.0}},
        "fixed.energy: -10.0, samples.gamma.generation.energy.value",
    )
    problem["parameters"]["energy"]["default"] = -10.0  # the problem's default, held
    (tmp_path / "problem.yaml").write_text(yaml.safe_dump(problem), encoding="utf-8")
    reject(
        parsed,
        flat(),
        "problem: parameters.energy: -10.0, samples.gamma.generation.energy.value",
    )
    # a value of its own in the study replaces the default the gun refuses
    assert dict(parsed(flat() | {"fixed": {"energy": 5.0}}).fixed) == {"energy": 5.0}


def test_a_default_the_geometry_gives_is_held_once_known_and_checked(
    parse: Any, problem: dict[str, Any]
) -> None:
    problem["parameters"]["radius"] = {
        "type": "continuous",
        "unit": "mm",
        "default": "geometry",
        "targets": {"geometry": "Study_radius"},
    }
    study = parse(flat())
    assert study.pending == ("radius",) and "radius" not in study.fixed
    assert dict(study.settled({"radius": 400.0}).fixed) == {"radius": 400.0}
    # the geometry holds none: why, from the problem resolved, and what to do
    with pytest.raises(StudyConfigError, match=re.escape("R: an expression; or search radius")):
        study.settled({}, {"radius": "R: an expression"})
    # a value the geometry reads as a double, which cannot hold this one exactly
    with pytest.raises(
        StudyConfigError, match=re.escape("parameters.radius: the value is written as text")
    ):
        study.settled({"radius": 2**53 + 1})


def test_a_recorded_study_holds_every_parameter_once(parse: Any, nested: dict[str, Any]) -> None:
    study = resolve(parse(nested))
    recorded = study.recorded()
    read = recorded_study(study.problem, recorded)
    assert read.recorded() == recorded
    assert [s.kind for s in read.strategies] == ["optuna", "optuna"]
    assert [s.seed for s in read.strategies] == [s.seed for s in study.strategies]
    twice = copy.deepcopy(recorded)
    twice["parameters"] = {"threshold": {"range": [0.1, 1.0]}}  # searched by both levels
    with pytest.raises(StudyConfigError, match=re.escape("is in optimization.parameters already")):
        recorded_study(study.problem, twice)
    held_and_searched = copy.deepcopy(recorded) | {"fixed": {"threshold": 0.5}}
    with pytest.raises(StudyConfigError, match=re.escape("is in fixed already")):
        recorded_study(study.problem, held_and_searched)
    # a parameter neither searched nor held: a study without trials holds none that says so
    flat_record = copy.deepcopy(recorded)
    del flat_record["inner"]
    with pytest.raises(
        StudyConfigError,
        match=re.escape("threshold is neither searched by a level nor held by the study"),
    ):
        recorded_study(study.problem, flat_record)


def test_a_study_read_against_a_relative_root_does_not_follow_the_working_directory(
    tmp_path: Path, problem: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    space = tmp_path / "space"
    (space / "strategies").mkdir(parents=True)
    (space / "strategies" / "mine.py").write_text("class Mine:\n    pass\n", encoding="utf-8")
    (space / "problem.yaml").write_text(yaml.safe_dump(problem), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    study = parse_study(flat(strategy={"implementation": "strategies/mine.py:Mine"}), root="space")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)  # what a caller may do between reading a study and running it
    assert study.root == study.problem_root == space
    assert study.problem_path == space / "problem.yaml"
    assert study.strategies[0].implementation == f"{space / 'strategies' / 'mine.py'}:Mine"
    for path in (study.root, study.problem_root, study.problem_path):
        assert path is not None and path.is_absolute() and path.exists()


def test_an_inner_study_holds_what_it_inherits_in_the_domain_of_the_level_above(
    parse: Any, nested: dict[str, Any]
) -> None:
    study = parse(nested)  # the cell size searched in [4, 8] above the threshold
    parent = {"study": "top", "trial": 0}
    assert StudyScope.of(
        study, {"ecal_cell_size": 5.0}, level=1, parent=parent, path=(0,)
    ).fixed == {"ecal_cell_size": 5.0}
    # a value the parameter takes, but no candidate of the level above could have given it
    with pytest.raises(
        OptimizationError,
        match=re.escape("fixed: ecal_cell_size: 100.0 is outside the range [4.0, 8.0]"),
    ):
        StudyScope.of(study, {"ecal_cell_size": 100.0}, level=1, parent=parent, path=(0,))


def test_a_recorded_study_runs_a_strategy_of_a_kind_k4opt_has(
    parse: Any, nested: dict[str, Any]
) -> None:
    study = resolve(parse(nested))
    recorded = study.recorded()
    for named in ({"name": "annealing"}, {}, None, {"name": "optuna"}):
        broken = copy.deepcopy(recorded)
        broken["inner"]["strategy"] = named
        with pytest.raises(StudyConfigError, match=r"optimization\.inner\.strategy: "):
            recorded_study(study.problem, broken)
    drawn = copy.deepcopy(recorded)
    drawn["strategy"]["seed"] = 2**32
    with pytest.raises(StudyConfigError, match=re.escape("is no seed in [0, 2**32)")):
        recorded_study(study.problem, drawn)


@pytest.mark.parametrize("value", [False, 0, []])
def test_fixed_values_are_a_mapping(parse: Any, value: object) -> None:
    reject(parse, flat() | {"fixed": value}, "fixed: must be a mapping")
    assert dict(parse(flat() | {"fixed": None}).fixed) == {}  # an empty fixed: holds nothing


@pytest.mark.parametrize("value", [False, 0, {}, "none"])
def test_constraints_are_a_list(parse: Any, value: object) -> None:
    # malformed, they would otherwise judge every candidate feasible
    with pytest.raises(StudyConfigError, match=re.escape("optimization.constraints")):
        parse(flat(constraints=value))
    for empty in (None, []):
        assert parse(flat(constraints=empty)).constraints == ()


# --- what its authors say of a study --------------------------------------------------------------


def test_a_study_says_what_it_is_about_and_may_name_who_made_it(parse: Any) -> None:
    said = {
        "title": "Cells and thresholds",
        "description": "Are finer cells worth it\nonce the threshold is tuned?\n",
        "topics": ["calorimetry", "cost"],
    }
    description = "Are finer cells worth it once the threshold is tuned?"
    about = parse(flat() | said).about
    assert about == About("Cells and thresholds", description, ("calorimetry", "cost"))
    assert about.to_dict() == said | {"description": description}  # it names no one
    named = parse(flat() | said | {"authors": ["Ada Example", "Ben Example"]}).about
    assert named.authors == ("Ada Example", "Ben Example")
    assert recorded_about(named.to_dict()) == named
    assert recorded_about(None) is None


@pytest.mark.parametrize("key", ["title", "description", "topics"])
def test_no_study_goes_without_saying_what_it_is_about(parse: Any, key: str) -> None:
    study = flat()
    del study[key]
    reject(parse, study, f"missing {key}: every study says what it is about")
    reject(parse, flat() | {key: None}, f"{key}: must")


@pytest.mark.parametrize(
    ("said", "message"),
    [
        ({"title": ""}, "title: must be a non-empty string"),
        ({"title": "a\nb"}, "title: must be one line"),
        ({"title": "x" * 201}, "title: is 201 characters long; at most 200"),
        ({"description": " "}, "description: must be a non-empty string"),
        ({"description": "x " * 600}, "description: is 1199 characters long; at most 1000"),
        ({"topics": []}, "topics: must name at least one topic"),
        ({"topics": "cost"}, "topics: must be a list, got str"),
        ({"topics": ["cost", "Cost"]}, "topics[1]: 'Cost' is there twice"),
        ({"topics": [["cost"]]}, "topics[0]: must be a non-empty string, got list"),
        ({"authors": ["Ada Example", ""]}, "authors[1]: must be a non-empty string"),
        ({"authors": ["Ada <ada@example.org>"]}, "authors[0]: is a name, without an e-mail"),
        ({"author": "Ada Example"}, "unknown key(s) ['author']"),
    ],
)
def test_what_a_study_may_not_say_of_itself(
    parse: Any, said: dict[str, object], message: str
) -> None:
    reject(parse, flat() | said, message)


@pytest.mark.parametrize(
    "recorded",
    [[], {}, ABOUT | {"title": " A"}, ABOUT | {"authors": []}, ABOUT | {"contact": "x"}],
)
def test_a_record_of_what_a_study_says_is_as_k4opt_writes_it(recorded: object) -> None:
    with pytest.raises(StudyConfigError, match="about"):
        recorded_about(recorded)
