"""What Optuna's sampler is asked to search and what a strategy is told: distributions, objective
values and constraint values, and the declarations it refuses before a study starts."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

pytest.importorskip("optuna")

from optuna.distributions import (
    CategoricalDistribution,
    FloatDistribution,
    IntDistribution,
)

from k4opt.optimization import OptimizationError, parse_study
from k4opt.optimization._grid import level_values
from k4opt.optimization._optuna import TPE, search_space
from k4opt.optimization._scope import StudyScope, limit_names
from k4opt.optimization._trials import constraint_values, objective_values
from k4opt.problem import parse_problem
from k4opt.record import Assessment, Limit, ObjectiveValue
from tests.support.evaluators import candidate_check
from tests.support.problems import ABOUT, document, optimization, study_statistics
from tests.support.studies import optimize_problem, split, study_of
from tests.unit.optimization.conftest import Log, problem_document, summary

CHECK = [{"name": "test.candidate_check", "version": "1"}]
SEEN = [("analysis", "seen", "minimize")]


def grid_values(scope: StudyScope) -> dict[str, list[Any]]:
    """The values the grid of the study of ``scope`` takes (its level's)."""
    return level_values(scope.study, scope.level)


def space(document: dict[str, Any], **domains: Any) -> Any:
    """The search space of the one-document study ``document`` (its parameters searched in their
    range or values, or in ``domains``), as the study's own domains give it Optuna."""
    from k4opt.problem.domains import domain_of

    problem, study = split(document)
    spec = parse_problem(problem)
    declared = {p.name: p for p in spec.parameters}
    given = study["optimization"]["parameters"] | domains
    return search_space(
        spec, {name: domain_of(declared[name], raw, name) for name, raw in given.items()}
    )


def parameter(kind: str, **declared: Any) -> dict[str, Any]:
    # only the setting of the evaluator, which problem_document adds: it takes any number, the
    # geometry only those a double holds
    return {"targets": {}, "type": kind, **declared}


@pytest.mark.parametrize(
    ("declared", "distribution"),
    [
        (parameter("continuous", range=[100, 600.5], unit="mm"), FloatDistribution(100.0, 600.5)),
        (parameter("integer", range=[-3, 7]), IntDistribution(-3, 7)),
        (parameter("categorical", choices=["a", "b"]), CategoricalDistribution(["a", "b"])),
        (parameter("categorical", choices=[True, False]), CategoricalDistribution([True, False])),
        (
            parameter("categorical", choices=[1, 2.5, 2**60]),
            CategoricalDistribution([1, 2.5, 2**60]),
        ),
    ],
)
def test_each_parameter_is_searched_as_declared(
    declared: dict[str, Any], distribution: Any
) -> None:
    assert space(problem_document(parameter=declared)) == {"radius": distribution}


@pytest.mark.parametrize(
    ("kind", "choices", "distribution"),
    [
        ("continuous", [100, 250.5, 90], IntDistribution(0, 2)),
        ("integer", [3, 1], IntDistribution(0, 1)),
    ],
)
def test_a_number_searched_through_a_set_of_values_is_sampled_by_its_place_among_them(
    kind: str, choices: list[Any], distribution: Any
) -> None:
    # the parameter stays continuous (or integer) in the problem; the study searches a set
    document = problem_document(parameter=parameter(kind, range=[0, 1000]))
    assert space(document, radius={"values": choices}) == {"radius": distribution}


@pytest.mark.parametrize(
    ("declared", "message"),
    [
        (parameter("continuous", range=[0, 10**400]), "the bound 100000000000... (401 digits)"),
        (parameter("continuous", range=[0, 2**53 + 1]), "is no float"),
        (parameter("continuous", range=[-1e308, 1e308]), "too wide to sample"),
        (parameter("integer", range=[0, 2**53 + 1]), "beyond 2**53"),
    ],
)
def test_ranges_the_sampler_cannot_draw_exactly_are_refused(
    declared: dict[str, Any], message: str
) -> None:
    with pytest.raises(OptimizationError, match=re.escape(message)):
        space(problem_document(parameter=declared))


@pytest.mark.parametrize(
    "declared",
    [
        parameter("continuous", range=[100, 600]),
        parameter("integer", range=[100, 105]),
        parameter("categorical", choices=[150, 250.5, 400]),
    ],
)
def test_proposed_values_are_in_their_domain_with_their_type_and_recorded_as_proposed(
    tmp_path: Path, write_problem: Callable[..., Path], declared: dict[str, Any]
) -> None:
    problem = write_problem(parameter=declared, evaluators=CHECK, objectives=SEEN)
    log = Log()
    report = optimize_problem(
        problem, [candidate_check()], tmp_path / "s", trials=6, seed=3, **log.kwargs()
    )
    kinds = {"continuous": (float,), "integer": (int,), "categorical": (int, float)}[
        declared["type"]
    ]
    for trial in report.trials:
        (value,) = trial.candidate.values()
        assert type(value) in kinds and not isinstance(value, bool)
        if "range" in declared:
            low, high = declared["range"]
            assert low <= value <= high
        else:
            assert value in declared["choices"]
            assert type(value) is type(declared["choices"][declared["choices"].index(value)])
        # the record holds the candidate as the optimizer proposed it, type and all
        recorded = summary(tmp_path / "s", trial.number)["candidate"]
        assert recorded == dict(trial.candidate)
        assert [type(v) for v in recorded.values()] == [type(v) for v in trial.candidate.values()]


def test_optuna_searches_a_continuous_parameter_through_the_values_a_study_gives(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    declared = parameter("continuous", range=[100, 600])
    problem = write_problem(parameter=declared, evaluators=CHECK, objectives=SEEN)
    report = optimize_problem(
        problem,
        [candidate_check()],
        tmp_path / "s",
        trials=6,
        strategy="optuna",
        seed=3,
        grid={"radius": [150, 250.5]},  # the study's domain: these two values, as it gives them
    )
    values = [trial.candidate["radius"] for trial in report.trials]
    assert {(type(v), v) for v in values} <= {(int, 150), (float, 250.5)}
    assert report.study.domains(0)["radius"].values == (150, 250.5)


def assessment(*limits: Limit, objectives: tuple[ObjectiveValue, ...] = ()) -> Assessment:
    return Assessment(objectives, limits, all(limit.satisfied for limit in limits))


def limit(bound: str, normalized: float | None, satisfied: bool) -> Limit:
    margin = None if normalized is None else normalized * 0.5
    return Limit(
        "e",
        "simulation",
        "x.rms",
        bound,  # type: ignore[arg-type]
        1.0,
        "mm",
        2.0,
        0.1,
        margin,
        satisfied,
        scale=0.5,
        normalized=normalized,
    )


def objective(metric: str, value: float) -> ObjectiveValue:
    return ObjectiveValue("e", "analysis", metric, "minimize", value)


def test_the_normalized_margins_are_the_constraint_values() -> None:
    # the margins in units of the scale, never the physical margins (here half of them)
    told = constraint_values(assessment(limit("min", -1.0, True), limit("max", 0.25, False)))
    assert told == {"e/simulation/x.rms:min": -1.0, "e/simulation/x.rms:max": 0.25}
    assert constraint_values(assessment()) == {}


def test_a_margin_that_fits_no_float_in_units_of_its_scale_cannot_be_told() -> None:
    with pytest.raises(OptimizationError, match=r"e/simulation/x\.rms:max: the margin .* float"):
        constraint_values(assessment(limit("max", None, True)))


def test_objective_values_are_floats_in_the_problems_order() -> None:
    measured = (objective("b", 3), objective("a", 0.5))
    assert objective_values(assessment(objectives=measured)) == (3.0, 0.5)
    for value in (10**400, 2**53 + 1):  # too large for a float, or told as another value
        with pytest.raises(OptimizationError, match=r"e/analysis/a: no float holds .* exactly"):
            objective_values(assessment(objectives=(objective("a", value),)))
    assert objective_values(assessment(objectives=(objective("a", 2**53),))) == (2.0**53,)


def test_each_bound_of_a_constraint_is_a_limit_of_its_own() -> None:
    constraints = [
        {"stage": "analysis", "metric": "a", "min": 150, "max": 500, "unit": "mm", "scale": 50},
        {"stage": "analysis", "metric": "b", "max": 0.01, "scale": 0.001},
    ]
    problem, study = split(problem_document(constraints=constraints))
    searched = study_of(parse_problem(problem), study["optimization"])
    assert limit_names(searched.criteria(0)) == [
        "test.trade_off/analysis/a:min",
        "test.trade_off/analysis/a:max",
        "test.trade_off/analysis/b:max",
    ]


def test_whole_numbers_no_double_tells_apart_stay_two_values(tmp_path: Path) -> None:
    # a continuous parameter only an evaluator's setting reads takes any number: the study's
    # values reach the grid and Optuna as given, never rounded into one
    big = 2**53
    problem = document()
    problem["parameters"]["size"] = {  # type: ignore[index]
        "type": "continuous",
        "targets": {"evaluators": {"calo.single_particle_shower": "size"}},
    }
    (tmp_path / "problem.yaml").write_text(yaml.safe_dump(problem), encoding="utf-8")
    searched = {"size": {"values": [big, big + 1]}}
    study = parse_study(
        {
            "schema_version": "k4opt.study/v1alpha1",
            **ABOUT,
            "problem": "problem.yaml",
            **study_statistics(problem),
            "optimization": optimization() | {"parameters": searched},
        },
        root=tmp_path,
    )
    assert float(big) == float(big + 1)  # what a float would have made of them
    assert grid_values(StudyScope.of(study))["size"] == [big, big + 1]
    strategy = TPE(StudyScope.of(study), {"sampler": {"seed": 1}})
    proposed = []
    for number in range(2):
        proposal = strategy.propose(number)
        strategy.proposed(number, proposal)
        proposed.append(proposal.values["size"])
    assert sorted((type(value), value) for value in proposed) == [(int, big), (int, big + 1)]
