"""The scope of a study: what it searches, what it fixes and how its trials are judged, for a flat
study and for a study of each level of a nested one, which is started for a candidate of the
levels above and so fixes their values."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from k4opt.optimization import OptimizationError, StudySpec
from k4opt.optimization._scope import StudyScope
from k4opt.problem import Domain, parse_problem
from tests.support.problems import document, optimization
from tests.support.studies import study_of

SETTING = {"type": "continuous", "unit": "GeV"}
DOMAIN = {"range": [0.1, 1.0]}


def nested(fixed: dict[str, Any] | None = None) -> StudySpec:
    """Three levels: the cell size, then a threshold, then a cut, each searched for every
    candidate of the level above; the problem's one objective picks at every level. With
    ``fixed``, a fourth parameter ``pitch`` is held at one value."""
    doc: dict[str, Any] = document()
    for name in ("threshold", "cut", "pitch"):
        doc["parameters"][name] = copy.deepcopy(SETTING) | {
            "targets": {"evaluators": {"calo.single_particle_shower": name}}
        }
    spec = parse_problem(doc)
    levels = optimization() | {
        "inner": {
            "parameters": {"threshold": DOMAIN},
            "trials": 5,
            "objective": "a.rms",
            "inner": {"parameters": {"cut": DOMAIN}, "trials": 3, "objective": "a.rms"},
        }
    }
    held = {"pitch": 0.5} if fixed is None else fixed
    return study_of(spec, levels, held)


def test_a_flat_study_searches_every_parameter_but_those_it_fixes() -> None:
    study = study_of(parse_problem(document()), optimization())
    scope = StudyScope.of(study)
    assert (scope.level, scope.searched, dict(scope.fixed), scope.replicate) == (
        0,
        ("ecal_cell_size",),
        {},
        0,
    )
    assert scope.domains == {"ecal_cell_size": Domain(range=(4.0, 8.0))}
    assert scope.criteria == study.criteria(0)
    assert [o.metric for o in scope.criteria.objectives] == ["a.rms"]
    assert scope.judging == study.judging(0) and scope.judging.diagnostics
    assert scope.candidate({"ecal_cell_size": 5.0}) == {"ecal_cell_size": 5.0}


def test_a_study_of_each_level_fixes_the_values_of_the_levels_above() -> None:
    study = nested()
    top = StudyScope.of(study)
    assert (top.searched, top.replicate, dict(top.fixed)) == (
        ("ecal_cell_size",),
        2,
        {"pitch": 0.5},
    )
    middle = StudyScope.of(
        study,
        {"pitch": 0.5, "ecal_cell_size": 5.0},
        level=1,
        parent={"study": "a", "trial": 3},
        path=(3,),
    )
    assert (middle.searched, middle.replicate, middle.criteria) == (
        ("threshold",),
        1,
        study.criteria(1),
    )
    assert not middle.judging.diagnostics
    assert dict(middle.parent or {}) == {"study": "a", "trial": 3} and middle.path == (3,)
    # without the cut, which the studies of the level below choose
    assert middle.candidate({"threshold": 0.5}) == {
        "ecal_cell_size": 5.0,
        "threshold": 0.5,
        "pitch": 0.5,
    }
    last = StudyScope.of(
        study, {"threshold": 0.5, "pitch": 0.5, "ecal_cell_size": 5.0}, level=2, path=(3, 0)
    )
    assert (last.searched, last.replicate) == (("cut",), 0)
    assert list(last.fixed) == ["ecal_cell_size", "threshold", "pitch"]  # in problem order
    assert StudyScope.recorded(study, {"scope": last.to_dict()}) == last


@pytest.mark.parametrize(
    ("fixed", "level", "message"),
    [
        (
            {"pitch": 0.5},
            1,
            "a study of level 1 is started for a candidate of the levels above, so it needs "
            "the value of ecal_cell_size",
        ),
        ({"pitch": 0.5, "ecal_cell_size": 5.0}, 2, "it needs the value of threshold"),
        (
            {"pitch": 0.5, "ecal_cell_size": 5.0, "cut": 0.2},
            1,
            "cut are searched by this level or one below it",
        ),
        ({"pitch": 0.5, "threshold": 0.5}, 0, "threshold are searched by this level"),
        ({"ecal_cell_size": 5.0}, 1, "the study holds pitch = 0.5, not None"),
        ({"pitch": 0.7, "ecal_cell_size": 5.0}, 1, "the study holds pitch = 0.5, not 0.7"),
        ({"pitch": 0.5, "nope": 1.0}, 0, "nope is no parameter of the problem"),
        ({}, 3, "the study's levels are 0 to 2"),
    ],
)
def test_what_a_scope_may_not_be(fixed: dict[str, Any], level: int, message: str) -> None:
    with pytest.raises(OptimizationError, match=message):
        StudyScope.of(nested(), fixed, level=level, path=(0,) * level)


@pytest.mark.parametrize(
    ("path", "parent"),
    [
        ((), None),
        ((1, 2), None),
        ((-1,), None),
        ((True,), None),
        ((2,), {"study": "a", "trial": 3}),
    ],
)
def test_a_study_is_reached_by_a_trial_of_each_level_above(path: Any, parent: Any) -> None:
    with pytest.raises(OptimizationError, match="path: a study of level 1 is reached by 1"):
        StudyScope.of(
            nested(), {"pitch": 0.5, "ecal_cell_size": 5.0}, level=1, path=path, parent=parent
        )


def test_a_recorded_scope_must_be_the_one_its_study_makes() -> None:
    study = nested()
    scope = StudyScope.of(study, {"pitch": 0.5, "ecal_cell_size": 5.0}, level=1, path=(4,))
    for change in (
        lambda d: d.update(replicate=0),
        lambda d: d.update(searched=["threshold", "cut"]),
    ):
        recorded = scope.to_dict()
        change(recorded)
        with pytest.raises(OptimizationError, match="but its problem makes it"):
            StudyScope.recorded(study, {"scope": recorded})
