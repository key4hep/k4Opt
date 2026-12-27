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


def problem(tmp_path: Path, values: dict[str, str], **said: object) -> Path:
    """A problem that writes ``values``: with ``geometry.set``, or as one of ``geometry.changes``
    that has what is ``said``."""
    document = problem_document()
    written = {"changes": [{**said, "set": values}]} if said else {"set": values}
    document["geometry"] = {"file": MINI_COMPACT, **written}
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
    two = {"world_side": "7*m", "Study_layers": "120*mm"}
    output = tmp_path / "study"
    optimize_problem(problem(tmp_path, two), [trade_off()], output, trials=2, seed=1)
    reordered = problem(tmp_path, dict(reversed(two.items())))
    resumed = optimize_problem(reordered, [trade_off()], output, more=2, resume=True)
    assert [trial.status for trial in resumed.trials] == ["valid"] * 4
    load_results(output)  # every record holds up against the study


def test_a_study_goes_on_when_only_what_its_author_says_changed(tmp_path: Path) -> None:
    output = tmp_path / "study"
    optimize_problem(problem(tmp_path, SET), [trade_off()], output, trials=2, seed=1)
    for said in ({"title": "World"}, {"title": "World size", "description": "Room for all."}):
        optimize_problem(problem(tmp_path, SET, **said), [trade_off()], output, more=1, resume=True)
    results = load_results(output)  # every record holds up against the study
    assert [trial.status for trial in results.trials] == ["valid"] * 4
    assert results.problem.geometry_changes == ()  # it keeps the words it was made with
    other = problem(tmp_path, {"world_side": "7*m"}, title="World")
    with pytest.raises(OptimizationError, match=r"the problem's geometry changed"):
        optimize_problem(other, [trade_off()], output, more=1, resume=True)


def test_what_the_author_says_is_published_as_written(tmp_path: Path) -> None:
    output = tmp_path / "study"
    path = problem(tmp_path, SET, title="World size", description="Room for all.\nAlways.")
    optimize_problem(path, [trade_off()], output, trials=2, seed=1)
    publish(load_results(output), tmp_path / "pub")
    publication = open_publication(tmp_path / "pub")
    (entry,) = publication.catalog().studies
    (change,) = publication.study(entry).problem.geometry_changes
    assert (change.title, change.description) == ("World size", "Room for all.\nAlways.")


def test_each_trial_and_the_publication_say_what_set_wrote(tmp_path: Path) -> None:
    output = tmp_path / "study"
    optimize_problem(problem(tmp_path, SET), [trade_off()], output, trials=2, seed=1)
    results = load_results(output)
    assert dict(results.problem.geometry_values) == SET
    publish(results, tmp_path / "pub")
    publication = open_publication(tmp_path / "pub")
    (entry,) = publication.catalog().studies
    assert dict(publication.study(entry).problem.geometry_values) == SET
