"""The JSON form of a study: no location leaves the machine with it, and
``StudyResults.from_dict`` reads it back, checked, as the study it is."""

from __future__ import annotations

import copy
import io
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

pytest.importorskip("optuna")

from k4opt.optimization import About, OptimizationError, StudyResults, load_results
from k4opt.optimization._export import LARGEST, export, room_beside
from k4opt.optimization._identity import digest
from k4opt.optimization._study import PORTABLE, portable
from k4opt.optimization.about import correct
from k4opt.revision import Origin
from tests.support.common import git, requires_git
from tests.support.evaluators import trade_off
from tests.support.problems import ABOUT
from tests.support.studies import optimize_problem
from tests.unit.optimization.conftest import evaluator_from, left_running


def run(problem: Path, output: Path, trials: int) -> None:
    optimize_problem(problem, [trade_off()], output, trials=trials, seed=1)


def strings(value: object) -> list[str]:
    """Every string a JSON value holds, keys included."""
    if isinstance(value, dict):
        return [s for key, item in value.items() for s in [key, *strings(item)]]
    if isinstance(value, list):
        return [s for item in value for s in strings(item)]
    return [value] if isinstance(value, str) else []


def test_the_json_form_names_no_location_and_keeps_the_identity(
    tmp_path: Path, mixed_problem: Path
) -> None:
    run(mixed_problem, tmp_path / "s", 6)
    study = load_results(tmp_path / "s")
    data = json.loads(study.to_json())
    held = strings(data)
    assert not [s for s in held if str(tmp_path) in s]
    # what starts with / is an XPath of the geometry: the stack is named by its build, not its path
    absolute = {s for s in held if s.startswith("/")}
    assert absolute == {target["locator"] for target in data["study"]["geometry"]["targets"]}
    assert "environment" not in data["study"] and "id" in data["study"]["software"]
    document = json.loads((tmp_path / "s" / "study.json").read_text())
    assert any(str(tmp_path) in s for s in strings(document))  # study.json itself has them
    assert data["study"] == portable(document)
    assert digest(data["study"]) == document["identity"]  # locations are no part of it
    assert set(data["study"]) == set(PORTABLE) - {"edits"}  # only where parameters set files
    assert set(data["study"]["software"]) == {"id", "build", "system"}  # variables can be private
    assert data["study"]["strategy"] == document["strategy"]  # it names no location
    assert all("path" not in entry["source"] for entry in data["study"]["implementations"].values())
    assert all(set(trial["record"] or {}) <= {"id", "sha256"} for trial in data["trials"])


@requires_git
def test_what_a_study_is_about_and_where_it_comes_from_leave_with_it(
    tmp_path: Path, mixed_problem: Path
) -> None:
    document = yaml.safe_load(mixed_problem.read_text())
    mixed_problem.write_text(yaml.safe_dump(document | {"about": {"authors": ["Ada Example"]}}))
    run(mixed_problem, tmp_path / "first", 1)  # writes the study and the problem
    folder, stem = mixed_problem.parent, mixed_problem.stem
    study, problem = f"{stem}.study.yaml", f"{stem}.problem.yaml"
    git(folder, "init", "--quiet")
    git(folder, "add", study, problem)
    git(folder, "commit", "--quiet", "--message", "files")
    git(folder, "remote", "add", "origin", "https://ada:s3cret@github.com/key4hep/k4OptHub.git")
    run(mixed_problem, tmp_path / "s", 1)
    text = load_results(tmp_path / "s").to_json()
    assert "s3cret" not in text and str(tmp_path) not in text
    back = StudyResults.from_dict(json.loads(text))
    assert back.about is not None
    assert back.about.to_dict() == ABOUT | {"authors": ["Ada Example"]}
    commit = git(folder, "rev-parse", "HEAD").strip()
    origin = Origin("https://github.com/key4hep/k4OptHub", commit, ".")
    assert dict(back.origins) == {"study": origin, "problem": origin}
    before = load_results(tmp_path / "first")  # made before there was a repository
    assert dict(before.origins) == {"study": None, "problem": None}
    assert before.document["identity"] == back.document["identity"]  # neither is part of it


def test_an_export_leaves_room_for_what_was_corrected(tmp_path: Path, mixed_problem: Path) -> None:
    run(mixed_problem, tmp_path / "s", 1)
    before = room_beside(load_results(tmp_path / "s"))
    correct(tmp_path / "s", About("π⁰", "π⁰" * 100, ("tests",), ("Ada Example",)))
    results = load_results(tmp_path / "s")
    text = io.StringIO()
    export(results, "json", text, None)
    assert room_beside(results) == LARGEST - len(text.getvalue().encode()) - 2**10 < before


def test_a_study_reads_back_from_its_json_form_as_it_is(
    tmp_path: Path, mixed_problem: Path
) -> None:
    run(mixed_problem, tmp_path / "s", 8)
    study = load_results(tmp_path / "s")
    assert {t.outcome for t in study.trials} >= {"feasible", "infeasible", "invalid", "failed"}
    back = StudyResults.from_dict(json.loads(study.to_json()))
    assert (back.name, back.id, back.created) == (study.name, study.id, study.created)
    assert (back.problem, back.trials, back.pareto) == (study.problem, study.trials, study.pareto)
    assert back.outcomes == study.outcomes
    assert (back.directory, back.warnings, back.study_path) == (None, (), None)
    assert back.record_path(back.trials[0]) is None
    assert back.to_json() == study.to_json()  # the same form again
    for ours, theirs in zip(study.trials, back.trials, strict=True):
        assert (theirs.tasks, theirs.measurements) == (ours.tasks, ours.measurements)


def test_diagnostics_that_differ_between_trials_read_back(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    source = """
        from k4opt.evaluation import Evaluator, Result, Value

        class Probe(Evaluator):
            name, version = "test.trade_off", "1"
            settings = {"x": float}
            metrics = {"a": "mm", "b": "1/mm"}

            def evaluate(self, request):
                x = request.settings["x"]
                name, unit = ("low", "GeV") if x < 500 else ("high", "MeV")
                return Result({"a": x, "b": 1 / x}, diagnostics={name: Value(x, 1, unit=unit)})
    """
    probe = evaluator_from(tmp_path / "e", "diagnosing", source)
    optimize_problem(write_problem(), [probe], tmp_path / "s", trials=8, seed=1)
    study = load_results(tmp_path / "s")  # from each summary.json, checked
    found = {
        (m.metric, m.unit)
        for trial in study.trials
        for m in trial.tasks["test.trade_off"].measurements[2:]
    }
    assert found == {("low", "GeV"), ("high", "MeV")}
    again = StudyResults.from_dict(json.loads(study.to_json()))
    assert [t.tasks for t in again.trials] == [t.tasks for t in study.trials]


def test_the_tasks_of_a_trial_read_back_in_plan_order_whatever_the_order_of_their_keys(
    tmp_path: Path, mixed_problem: Path
) -> None:
    run(mixed_problem, tmp_path / "s", 4)
    study = load_results(tmp_path / "s")
    data = json.loads(study.to_json())
    for trial in data["trials"]:  # JSON gives the keys of an object no order
        tasks = reversed(list(trial["tasks"].items()))
        trial["tasks"] = {label: dict(reversed(list(task.items()))) for label, task in tasks}
    back = StudyResults.from_dict(data)
    assert [list(t.tasks) for t in back.trials] == [list(t.tasks) for t in study.trials]
    assert back.to_json() == study.to_json()


def test_the_programs_of_the_stack_leave_by_content_and_read_back(
    tmp_path: Path, mixed_problem: Path
) -> None:
    run(mixed_problem, tmp_path / "s", 2)
    document = json.loads((tmp_path / "s" / "study.json").read_text())
    python = {"path": "/opt/stack/venv/bin/python3", "bytes": 20, "sha256": "b" * 64}
    document["programs"] = {
        "ddsim": {
            "path": "/opt/stack/bin/ddsim",
            "bytes": 10,
            "sha256": "a" * 64,
            "interpreter": python,
        },
        "k4run": None,  # not found when the session opened
    }
    kept = portable(document)["programs"]
    # where the program and its interpreter are is left out, what they are is kept
    assert kept == {
        "ddsim": {
            "bytes": 10,
            "sha256": "a" * 64,
            "interpreter": {"bytes": 20, "sha256": "b" * 64},
        },
        "k4run": None,
    }
    data = load_results(tmp_path / "s").to_dict()
    data["study"]["programs"] = kept
    back = StudyResults.from_dict(copy.deepcopy(data))
    assert back.to_dict() == data
    data["study"]["programs"]["ddsim"]["path"] = "/opt/stack/bin/ddsim"
    with pytest.raises(OptimizationError, match=r"holds more of study\.json"):
        StudyResults.from_dict(data)


def test_an_active_study_reads_back_with_what_its_running_trials_hold(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    run(problem, output, 2)
    left_running(output, problem)  # with the candidate proposed
    study = load_results(output)
    data = json.loads(study.to_json())
    data["trials"][-1]["candidate"] = {}  # nothing proposed yet: a session killed in between
    back = StudyResults.from_dict(data)
    assert [t.status for t in back.trials] == ["valid", "valid", "running"]
    assert back.trials[-1].candidate == {}
    assert back.outcomes["running"] == 1


def _valid(data: dict[str, Any]) -> dict[str, Any]:
    return next(t for t in data["trials"] if t["status"] == "valid")


def _failed(data: dict[str, Any]) -> dict[str, Any]:
    return next(t for t in data["trials"] if t["status"] == "failed")


REFUSED: dict[str, tuple[Callable[[dict[str, Any]], object], str]] = {
    "another format": (lambda d: d.update(format="k4opt.study-results/0"), "its format"),
    "a key more": (lambda d: d.update(directory="/somewhere"), "lacks"),
    "an edited definition": (
        lambda d: d["study"]["problem"]["definition"]["parameters"]["radius"].update(
            choices=[1, 2]
        ),
        "identity digest",
    ),
    "a location in study.json": (
        lambda d: d["study"]["problem"].update(path="/home/me/problem.yaml"),
        "holds more of study.json",
    ),
    "an unknown status": (lambda d: _valid(d).update(status="done"), "not a status"),
    "trials out of order": (lambda d: d["trials"].reverse(), "after trial"),
    "a missing trial key": (lambda d: _valid(d).pop("outcome"), "lacks"),
    "another outcome": (lambda d: _valid(d).update(outcome="invalid"), "its status gives"),
    "a valid trial without a record": (lambda d: _valid(d).update(record=None), "without a record"),
    "a record of another form": (
        lambda d: _valid(d)["record"].update(sha256="abc"),
        "not a SHA-256",
    ),
    "a partial candidate with a record": (
        lambda d: _valid(d).update(candidate={}),
        "not the parameters",
    ),
    "another objective": (
        lambda d: _valid(d)["assessment"]["objectives"][0].update(direction="maximize"),
        "measurements judge it",
    ),
    "an objective value of a failed trial": (
        lambda d: _failed(d)["assessment"].update(objectives=_valid(d)["assessment"]["objectives"]),
        "measurements judge it",
    ),
    "a limit less": (lambda d: _valid(d)["assessment"]["limits"].clear(), "measurements judge it"),
    "another limit": (
        lambda d: _valid(d)["assessment"]["limits"][0].update(limit=1),
        "measurements judge it",
    ),
    "a verdict its limits do not give": (
        lambda d: _valid(d)["assessment"].update(feasible=not _valid(d)["assessment"]["feasible"]),
        "measurements judge it",
    ),
    "a text where a number is": (
        lambda d: _valid(d)["assessment"]["objectives"][0].update(value="1"),
        "measurements judge it",
    ),
    "another front": (lambda d: d.update(pareto=[]), "the front of its trials"),
    "a flag off the front": (
        lambda d: _valid(d).update(pareto=not _valid(d)["pareto"]),
        "other than its front",
    ),
    "other counts": (lambda d: d["outcomes"].update(feasible=99), "outcomes"),
    "a negative time": (lambda d: _valid(d).update(elapsed_seconds=-1), "not a time"),
    "a value outside the range": (
        lambda d: _valid(d)["candidate"].update(radius=99999),
        "is not one of",
    ),
    "a text for a number": (
        lambda d: _valid(d)["candidate"].update(radius="banana"),
        "expected a number, got 'banana'",
    ),
    "a boolean for a number": (
        lambda d: _valid(d)["candidate"].update(radius=True),
        "expected a number, got True",
    ),
    "a verdict its value does not give": (
        lambda d: _limits(_valid(d)).update(satisfied=not _limits(_valid(d))["satisfied"]),
        "measurements judge it",
    ),
    "a margin its value does not give": (
        lambda d: _limits(_valid(d)).update(margin=-_limits(_valid(d))["margin"] - 1),
        "measurements judge it",
    ),
    "a value beyond the limit called satisfied": (
        lambda d: _limits(_valid(d)).update(value=1500.0),
        "measurements judge it",
    ),
    "a judged value of a failed trial": (
        lambda d: _limits(_failed(d)).update(value=1.0, satisfied=True),
        "measurements judge it",
    ),
    # what the trial's tasks hold, checked as a record's are
    "a measurement an objective reads, changed": (
        lambda d: _measured(_valid(d)).update(value=_measured(_valid(d))["value"] + 1),
        "measurements judge it",
    ),
    "a task less": (lambda d: _valid(d)["tasks"].pop("geometry"), "not the tasks of its plan"),
    "a task more": (
        lambda d: _valid(d)["tasks"].update(extra=_valid(d)["tasks"]["geometry"]),
        "not the tasks of its plan",
    ),
    "a diagnostic called required": (
        lambda d: _evaluation(_valid(d)).update(required=False),
        "its plan says True",
    ),
    "an evaluation that ran though the geometry failed": (
        lambda d: _valid(d)["tasks"]["geometry"].update(status="failed", message="no"),
        "makes it blocked by",
    ),
    "a blocked evaluation that measured": (
        lambda d: _evaluation(_valid(d)).update(status="blocked", message="not run"),
        "yet it measured",
    ),
    "a measurement on the geometry": (
        lambda d: _valid(d)["tasks"]["geometry"].update(measurements=[_measured(_valid(d))]),
        "geometry that is done, yet it measured",
    ),
    "a metric measured twice": (
        lambda d: _evaluation(_valid(d))["measurements"].append(_measured(_valid(d))),
        "it measured a twice",
    ),
    "a unit its evaluator does not declare": (
        lambda d: _measured(_valid(d)).update(unit="m"),
        "declares 'mm'",
    ),
    "a valid evaluation without its objective's metric": (
        lambda d: _evaluation(_valid(d))["measurements"].pop(0),
        "without its declared metric",
    ),
    "an evaluation the status of which its trial does not take": (
        lambda d: _evaluation(_valid(d)).update(status="invalid", message="no"),
        "its required tasks make it invalid",
    ),
    "a message its tasks do not give": (
        lambda d: _failed(d).update(message="something else"),
        "its required tasks make it failed",
    ),
    "an evaluation that reused an output": (
        lambda d: _evaluation(_valid(d)).update(reused=True),
        "it reused another stage's output, but it is a evaluator",
    ),
    "a memory of another form": (
        lambda d: _evaluation(_valid(d)).update(peak_memory_bytes={"process": -1, "program": 1}),
        "no number of bytes",
    ),
    "a task without a status a task has": (
        lambda d: _evaluation(_valid(d)).update(status="done"),
        "not how a evaluator ends",
    ),
    "a blocked evaluation with the time of one that ran": (
        lambda d: (
            _valid(d)["tasks"]["geometry"].update(status="failed", message="no"),
            _evaluation(_valid(d)).update(
                status="blocked", message="not run: geometry failed", measurements=[]
            ),
        ),
        "it is blocked, so it never ran, yet it records a time or a peak memory",
    ),
    "a measurement that is none": (
        lambda d: _measured(_valid(d)).update(uncertainty=-1.0),
        "is no measurement",
    ),
    "tasks without a record": (
        lambda d: _valid(d).update(
            status="rejected",
            outcome="rejected",
            record=None,
            assessment=None,
            elapsed_seconds=None,
            pareto=False,
        ),
        "are given, but the trial is rejected",
    ),
}


def _evaluation(trial: dict[str, Any]) -> dict[str, Any]:
    task: dict[str, Any] = trial["tasks"]["test.trade_off"]
    return task


def _measured(trial: dict[str, Any]) -> dict[str, Any]:
    """The measurement of ``a``, the metric the objective and the constraint read."""
    return next(m for m in _evaluation(trial)["measurements"] if m["metric"] == "a")


def _limits(trial: dict[str, Any]) -> dict[str, Any]:
    limit: dict[str, Any] = trial["assessment"]["limits"][0]
    return limit


@pytest.mark.parametrize("case", list(REFUSED))
def test_a_json_form_that_does_not_hold_up_is_refused(
    tmp_path: Path, mixed_problem: Path, case: str
) -> None:
    run(mixed_problem, tmp_path / "s", 8)
    data = json.loads(load_results(tmp_path / "s").to_json())
    StudyResults.from_dict(copy.deepcopy(data))  # as it is, it holds up
    change, message = REFUSED[case]
    change(data)
    with pytest.raises(OptimizationError, match=message):
        StudyResults.from_dict(data)


@pytest.mark.parametrize("value", [float("nan"), float("inf")])
def test_a_number_json_does_not_hold_is_refused(
    tmp_path: Path, mixed_problem: Path, value: float
) -> None:
    run(mixed_problem, tmp_path / "s", 4)
    data = json.loads(load_results(tmp_path / "s").to_json())
    _valid(data)["assessment"]["objectives"][0]["value"] = value
    with pytest.raises(OptimizationError, match="finite"):
        StudyResults.from_dict(data)
