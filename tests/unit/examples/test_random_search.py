"""The strategy of the guide "Write a search strategy": draws within the range, the same draws
for the same seed and trial, and refuses a parameter searched without a range."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from k4opt.optimization import Proposal, StudyContext, load_strategy
from k4opt.optimization._scope import StudyScope
from k4opt.problem import parse_problem
from tests.support.studies import split, study_of
from tests.unit.optimization.conftest import RADIUS, problem_document

RANDOM_SEARCH = (
    Path(__file__).resolve().parents[3]
    / "examples"
    / "workspace"
    / "strategies"
    / "random_search.py"
)


@pytest.fixture(scope="module")
def random_search() -> Any:
    return load_strategy(f"{RANDOM_SEARCH}:RandomSearch")


def context(**parameter: Any) -> StudyContext:
    problem, study = split(problem_document(parameter=parameter or None))
    return StudyContext.of(
        StudyScope.of(study_of(parse_problem(problem), study["optimization"])), "a-study"
    )


def test_it_draws_within_the_range_and_again_the_same(random_search: Any) -> None:
    study = context()
    low, high = study.domains[RADIUS].range
    first = [random_search(study).propose(trial) for trial in range(20)]
    again = [random_search(study).propose(trial) for trial in range(20)]
    assert all(isinstance(p, Proposal) and low <= p.values[RADIUS] <= high for p in first)
    assert [p.values for p in first] == [p.values for p in again]
    assert len({p.values[RADIUS] for p in first}) == 20
