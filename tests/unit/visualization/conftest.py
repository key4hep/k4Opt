"""Shared fixtures of the visualization tests, and studies made by hand: a study's definition,
recorded and read back as :func:`~k4opt.optimization.load_results` reads one, without a run."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.evaluation import Scalar
from k4opt.frozen import FrozenMap, freeze
from k4opt.optimization import StudyResults, StudySpec, TrialResult
from k4opt.optimization._config import _effective, _top
from k4opt.optimization._results import pareto_front
from k4opt.optimization._scope import StudyScope
from k4opt.problem import ProblemSpec, Statistics, parse_problem, read_problem
from k4opt.yamlio import compose
from tests.support.problems import statistics
from tests.support.studies import mini_environment, offline, split

WORKSPACE = Path(__file__).resolve().parents[3] / "examples" / "workspace"
GEOMETRY_DEFAULTS: Mapping[str, Scalar] = {"ecal_cell_size": 5.1}
"""What CLD's geometry gives the parameters of the examples whose default is its own."""


@pytest.fixture(autouse=True)
def mini_k4geo(monkeypatch: pytest.MonkeyPatch) -> None:
    mini_environment(monkeypatch)


def example_problem(name: str) -> dict[str, Any]:
    """The problem document ``examples/workspace/problems/<name>.yaml``, composed: plain data a
    test may change, with the stage of each evaluator, which its class says."""
    path = WORKSPACE / "problems" / f"{name}.yaml"
    data = compose(path, WORKSPACE).data
    assert isinstance(data, dict)
    for entry in read_problem(path).evaluators:
        if entry.stage is not None:
            data["evaluators"][entry.binding]["stage"] = entry.stage
    return data


def example_optimization(name: str) -> dict[str, Any]:
    """The ``optimization`` of the study ``examples/workspace/studies/<name>.yaml``."""
    study = yaml.safe_load((WORKSPACE / "studies" / f"{name}.yaml").read_text(encoding="utf-8"))
    optimization: dict[str, Any] = study["optimization"]
    return optimization


def example_statistics(name: str) -> Statistics:
    """What the study ``examples/workspace/studies/<name>.yaml`` evaluates every candidate with."""
    study = yaml.safe_load((WORKSPACE / "studies" / f"{name}.yaml").read_text(encoding="utf-8"))
    return Statistics(study.get("seed"), study.get("events") or {})


def study_from(
    spec: ProblemSpec,
    optimization: Mapping[str, Any],
    *,
    fixed: Mapping[str, Scalar] | None = None,
    name: str = "s",
    evaluated: Statistics | None = None,
) -> StudySpec:
    """The study of ``spec`` an ``optimization`` (and ``fixed`` values) of a study file make, its
    settled with :data:`GEOMETRY_DEFAULTS`, evaluating with ``evaluated`` (the tests' statistics
    by default): as ``load_study`` reads it, without a problem file."""
    level, objectives, constraints = _top(dict(optimization), spec, root=WORKSPACE)
    held, pending = _effective(spec, level, fixed or {})
    study = StudySpec(
        spec,
        level,
        objectives,
        constraints,
        fixed=held,
        name=name,
        statistics=evaluated or statistics(spec),
        pending=pending,
    )
    return study.settled(GEOMETRY_DEFAULTS)


def made_study(document: Mapping[str, Any], name: str = "s") -> StudySpec:
    """The flat study of the one-document notation ``document`` (as
    :func:`tests.support.studies.split` reads it): every parameter searched in its domain, judged
    by the document's objectives and constraints."""
    problem, study = split(document)
    return study_from(parse_problem(problem), study["optimization"], name=name)


def results_of(study: StudySpec, trials: Sequence[TrialResult] = ()) -> StudyResults:
    """A study of ``study`` with ``trials``, read back as if from its ``study.json``: its
    optimization and scope recorded as a study records them, its Pareto front computed. A flat
    study (:meth:`StudySpec.flat`) records neither, as a document made by hand."""
    name = study.name or "s"
    if not study.objectives:
        document: Mapping[str, Any] = FrozenMap({})
        front: tuple[int, ...] = ()
    else:
        study = offline(study)  # its strategies as a study records them, without Optuna
        scope = StudyScope.of(study)
        recorded = {
            "name": name,
            "statistics": study.statistics.to_dict(),
            "optimization": study.recorded(),
            "scope": scope.to_dict(),
            "strategy": {"name": study.strategies[0].kind},
        }
        held = freeze(recorded, "study", ValueError)
        assert isinstance(held, Mapping)
        document, front = held, pareto_front(trials, scope.criteria)
    return StudyResults(name, "id", "now", study.problem, document, tuple(trials), front)


def made_results(
    document: Mapping[str, Any], trials: Sequence[TrialResult], name: str = "s"
) -> StudyResults:
    """:func:`results_of` the :func:`made_study` of ``document``."""
    return results_of(made_study(document, name), trials)
