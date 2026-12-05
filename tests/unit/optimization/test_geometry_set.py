"""A study of a problem with ``geometry.set`` is made with what it writes: a resume after it
changed is refused, and a publication of the study says what it wrote."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from k4opt.optimization import OptimizationError, load_results
from k4opt.publication import open_publication, publish
from tests.support.evaluators import trade_off
from tests.support.geometry import MINI_COMPACT
from tests.support.studies import optimize_problem
from tests.unit.optimization.conftest import problem_document

SET = {"world_side": "2*InnerTracker_Barrel_radius_1 + 1*m"}


def problem(tmp_path: Path, values: dict[str, str]) -> Path:
    document = problem_document()
    document["geometry"] = {"file": MINI_COMPACT, "set": values}
    path = tmp_path / "problem.yaml"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    return path


def test_a_resume_after_set_changed_is_refused(tmp_path: Path) -> None:
    output = tmp_path / "study"
    optimize_problem(problem(tmp_path, SET), [trade_off()], output, trials=2, seed=1)
    other = problem(tmp_path, {"world_side": "2*InnerTracker_Barrel_radius_1 + 2*m"})
    with pytest.raises(OptimizationError, match=r"the problem's geometry changed"):
        optimize_problem(other, [trade_off()], output, more=1, resume=True)
    # with what it was made with, it goes on
    resumed = optimize_problem(problem(tmp_path, SET), [trade_off()], output, more=1, resume=True)
    assert len(resumed.trials) == 3


def test_a_resume_after_set_was_reordered_goes_on(tmp_path: Path) -> None:
    # the same values written in another order are the same problem: the resume is accepted,
    # and so are the records of the trials it makes
    two = {"world_side": "7*m", "InnerTracker_Barrel_radius_0": "120*mm"}
    output = tmp_path / "study"
    optimize_problem(problem(tmp_path, two), [trade_off()], output, trials=2, seed=1)
    reordered = problem(tmp_path, dict(reversed(two.items())))
    resumed = optimize_problem(reordered, [trade_off()], output, more=2, resume=True)
    assert [trial.status for trial in resumed.trials] == ["valid"] * 4
    load_results(output)  # every record holds up against the study


def test_each_trial_and_the_publication_say_what_set_wrote(tmp_path: Path) -> None:
    output = tmp_path / "study"
    optimize_problem(problem(tmp_path, SET), [trade_off()], output, trials=2, seed=1)
    results = load_results(output)
    assert dict(results.problem.geometry_set) == SET
    publish(results, tmp_path / "pub")
    publication = open_publication(tmp_path / "pub")
    (entry,) = publication.catalog().studies
    assert dict(publication.study(entry).problem.geometry_set) == SET
