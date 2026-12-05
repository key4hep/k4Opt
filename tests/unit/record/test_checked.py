"""A run record read back as a whole (``CheckedRecord.from_summary``): each of its tasks as it
ended, with its time, memory and an evaluation's own measurements, whatever its status; the
measurements of the valid evaluations by the reference of their metric; checked as the record is,
nothing made up for what it does not hold."""

from __future__ import annotations

import dataclasses
import json
import re
from pathlib import Path
from typing import Any

import pytest

from k4opt.evaluation import EvaluationRequest, EvaluationResult, Measurement
from k4opt.execution import EvaluationSession
from k4opt.problem import MetricRef
from k4opt.problem.plan import Kind, evaluator_task, stage_task
from k4opt.record import CheckedRecord, PeakMemory, RecordedTask, RecordError
from k4opt.record.results import check_recorded
from tests.support.problems import statistics
from tests.unit.record.test_assessment import (
    COST,
    ECHO,
    RADIUS,
    Cost,
    Echo,
    document,
    mini_k4geo,  # noqa: F401  # its geometry, for every test here
    open_problem,
)

EXACT = ("analysis", "exact.count")
SUM = ("analysis", "exact.sum")
BIG = 2**60 + 1  # no float holds it


class Exact:
    """Values a float would not keep: an integer beyond 2**53 and the sum ``0.1 + 0.2``, the
    second without an uncertainty."""

    name = "test.exact"
    version = "1"
    metrics = {EXACT: "1", SUM: "1"}

    def evaluate(self, request: EvaluationRequest) -> EvaluationResult:
        return EvaluationResult.valid(
            [Measurement(*EXACT, BIG, "1", 3), Measurement(*SUM, 0.1 + 0.2, "1")]
        )


def diagnosed(tmp_path: Path, *extra: Any) -> EvaluationSession:
    """``test.echo``, the objective (at most 500), and ``extra`` evaluators that no objective or
    constraint names: diagnostics, whose measurements are neither."""
    data = document([Echo.name, *(e.name for e in extra)])
    by = (
        [{"evaluator": Echo.name, "metric": ECHO[1], "max": 500, "unit": "1"}],
        [(Echo.name, *ECHO)],
    )
    return open_problem(tmp_path, data, by, Echo(), *extra)


def read(session: EvaluationSession, value: float, output: Path) -> CheckedRecord:
    outcome = session.evaluate({RADIUS: value}, output, statistics(session.spec))
    summary = json.loads(outcome.summary_path.read_text())
    checked = CheckedRecord.from_summary(session.spec, summary)
    assert checked.assessment == outcome.assessment
    return checked


def summary_of(session: EvaluationSession, value: float, output: Path) -> dict[str, Any]:
    outcome = session.evaluate({RADIUS: value}, output, statistics(session.spec))
    data: dict[str, Any] = json.loads(outcome.summary_path.read_text())
    return data


def test_every_task_reads_back_in_plan_order_with_its_status_time_and_memory(
    tmp_path: Path,
) -> None:
    checked = read(diagnosed(tmp_path, Cost()), 450.0, tmp_path / "run")
    assert list(checked.tasks) == ["geometry", "test.echo", "test.cost"]
    geometry, echo, cost = checked.tasks.values()
    assert (geometry.id.kind, geometry.status, geometry.required) == (Kind.GEOMETRY, "done", True)
    assert (echo.status, echo.required, cost.status, cost.required) == (
        "valid",
        True,
        "valid",
        False,
    )
    assert all(t.elapsed_seconds is not None and t.elapsed_seconds >= 0 for t in (echo, cost))
    assert all(isinstance(t.memory, PeakMemory) for t in checked.tasks.values())
    assert checked.elapsed_seconds is not None and checked.represents_candidate
    assert checked.diagnostics == ()  # every diagnostic succeeded


def test_a_measurement_that_is_neither_objective_nor_constraint_is_read_back(
    tmp_path: Path,
) -> None:
    checked = read(diagnosed(tmp_path, Cost()), 450.0, tmp_path / "run")
    echo, cost = MetricRef(Echo.name, *ECHO), MetricRef(Cost.name, *COST)
    assert list(checked.measurements) == [echo, cost]
    assert checked.measurements[cost] == Measurement(*COST, 7.0, "1")
    assert checked.measurements[echo].value == 450.0
    assert [ref.label for ref in checked.measurements] == [
        "test.echo/analysis/candidate.first_value",
        "test.cost/analysis/readout.cost",
    ]


def test_an_invalid_evaluation_keeps_its_values_in_its_task_and_out_of_the_measurements(
    tmp_path: Path,
) -> None:
    checked = read(diagnosed(tmp_path, Cost()), 595.0, tmp_path / "run")  # echo: too far out
    assert (checked.status, checked.message) == ("invalid", "test.echo invalid: too far out")
    echo = checked.tasks[Echo.name]
    assert echo.status == "invalid" and echo.message == "too far out"
    assert echo.measurements == (Measurement(*ECHO, 595.0, "1"),)  # as returned, recorded
    # what the valid diagnostic measured is a measurement; the invalid evaluation's values are not
    assert list(checked.measurements) == [MetricRef(Cost.name, *COST)]
    assert checked.assessment is not None
    assert checked.assessment.objectives is None and checked.assessment.feasible is None


def test_the_same_metric_of_two_bindings_is_two_measurements(tmp_path: Path) -> None:
    data = document([Echo.name, "echo2"])
    by: Any = ([], [(Echo.name, *ECHO)])
    checked = read(open_problem(tmp_path, data, by, Echo()), 450.0, tmp_path / "run")
    assert list(checked.measurements) == [
        MetricRef(Echo.name, *ECHO),
        MetricRef("echo2", *ECHO),
    ]
    assert [t.required for t in checked.tasks.values()] == [True, True, False]


def test_values_units_and_uncertainties_keep_their_type_and_every_digit(tmp_path: Path) -> None:
    checked = read(diagnosed(tmp_path, Exact()), 450.0, tmp_path / "run")
    count = checked.measurements[MetricRef(Exact.name, *EXACT)]
    total = checked.measurements[MetricRef(Exact.name, *SUM)]
    assert type(count.value) is int and count.value == BIG
    assert (count.unit, count.uncertainty) == ("1", 3)
    assert total.value == 0.1 + 0.2 and total.uncertainty is None  # none given, not zero


def test_what_is_read_back_cannot_be_changed(tmp_path: Path) -> None:
    checked = read(diagnosed(tmp_path, Cost()), 450.0, tmp_path / "run")
    task = checked.tasks[Cost.name]
    with pytest.raises(dataclasses.FrozenInstanceError):
        task.status = "failed"  # type: ignore[misc]
    with pytest.raises(TypeError):
        checked.tasks["test.cost"] = task  # type: ignore[index]
    with pytest.raises(TypeError):
        checked.measurements[MetricRef(Cost.name, *COST)] = task  # type: ignore[index]
    assert isinstance(task.measurements, tuple)


def test_a_task_reads_back_as_the_json_form_names_it(tmp_path: Path) -> None:
    checked = read(diagnosed(tmp_path, Cost()), 450.0, tmp_path / "run")
    assert checked.tasks[Cost.name].to_dict() == {
        "status": "valid",
        "required": False,
        "message": None,
        "elapsed_seconds": checked.tasks[Cost.name].elapsed_seconds,
        "peak_memory_bytes": checked.tasks[Cost.name].memory.to_dict(),  # type: ignore[union-attr]
        "reused": False,
        "measurements": [
            {"stage": "analysis", "metric": "readout.cost", "value": 7.0}
            | {"unit": "1", "uncertainty": None}
        ],
    }


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        (
            ("evaluations", "test.cost", "peak_memory_bytes"),
            {"process": -1, "program": None},
            "evaluations.test.cost.peak_memory_bytes.process is no number of bytes",
        ),
        (
            ("evaluations", "test.cost", "peak_memory_bytes"),
            {"process": 1},
            "evaluations.test.cost.peak_memory_bytes is no process and program",
        ),
        (
            ("geometry", "peak_memory_bytes"),
            7,
            "geometry.peak_memory_bytes is no process and program",
        ),
        (
            ("evaluations", "test.cost", "elapsed_seconds"),
            -2.0,
            "evaluations.test.cost.elapsed_seconds is -2.0, not a time in seconds",
        ),
    ],
)
def test_a_time_or_memory_that_is_none_is_refused(
    tmp_path: Path, path: tuple[str, ...], value: object, message: str
) -> None:
    session = diagnosed(tmp_path, Cost())
    data = summary_of(session, 450.0, tmp_path / "run")
    entry = data
    for key in path[:-1]:
        entry = entry[key]
    entry[path[-1]] = value
    with pytest.raises(RecordError, match=message.replace(".", r"\.")):
        CheckedRecord.from_summary(session.spec, data)


def test_a_measurement_recorded_twice_is_refused(tmp_path: Path) -> None:
    session = diagnosed(tmp_path, Cost())
    data = summary_of(session, 450.0, tmp_path / "run")
    measured = data["evaluations"]["test.cost"]["measurements"]
    measured.append(dict(measured[0]))
    with pytest.raises(RecordError, match=r"readout\.cost is measured twice"):
        CheckedRecord.from_summary(session.spec, data)


def test_an_evaluation_that_says_it_was_blocked_though_nothing_kept_it_is_refused(
    tmp_path: Path,
) -> None:
    session = diagnosed(tmp_path, Cost())
    data = summary_of(session, 450.0, tmp_path / "run")
    entry = data["evaluations"]["test.cost"]
    blocked = {"status": "blocked", "message": "not run: geometry failed", "measurements": []}
    entry |= blocked | {"workdir": None, "artifacts": {}, "provenance": {}, "log": None}
    with pytest.raises(RecordError, match=r"'test\.cost' is blocked, but every task it reads"):
        CheckedRecord.from_summary(session.spec, data)


def test_a_recorded_task_holds_no_mutable_measurements() -> None:
    given = [Measurement(*COST, 1)]
    task = RecordedTask(evaluator_task(Cost.name), "valid", True, measurements=given)  # type: ignore[arg-type]
    given.clear()
    assert task.measurements == (Measurement(*COST, 1),) and task.succeeded
    assert task.label == "test.cost"


@pytest.mark.parametrize(
    ("task", "message"),
    [
        (
            RecordedTask(evaluator_task("e"), "blocked", True, "not run", elapsed_seconds=1.0),
            "it is blocked, so it never ran, yet it records a time or a peak memory",
        ),
        (
            RecordedTask(stage_task("simulation", "g"), "blocked", True, "x", memory=PeakMemory(1)),
            "it is blocked, so it never ran",
        ),
        (
            RecordedTask(
                stage_task("simulation", "g"), "done", True, reused=True, memory=PeakMemory(1)
            ),
            "it reused another stage's output, so it ran nothing, yet it records a time or a peak",
        ),
        (
            RecordedTask(
                stage_task("simulation", "g"), "done", True, elapsed_seconds=1200.0, reused=True
            ),
            "it reused another stage's output, so it ran nothing, yet it records a time",
        ),
        (
            RecordedTask(evaluator_task("e"), "valid", True, reused=True),
            "it reused another stage's output, but it is a evaluator that is valid",
        ),
        (
            RecordedTask(
                stage_task("simulation", "g"), "done", True, measurements=(Measurement(*COST, 1),)
            ),
            "it is a stage that is done, yet it measured",
        ),
        (
            RecordedTask(
                evaluator_task("e"), "blocked", True, "x", measurements=(Measurement(*COST, 1),)
            ),
            "it is a evaluator that is blocked, yet it measured",
        ),
        (
            RecordedTask(
                evaluator_task("e"), "valid", True, measurements=(Measurement(*COST, 1),) * 2
            ),
            "it measured analysis/readout.cost twice",
        ),
    ],
)
def test_a_task_whose_parts_contradict_how_it_ended_is_refused(
    task: RecordedTask, message: str
) -> None:
    with pytest.raises(RecordError, match=re.escape(message)):
        check_recorded(task, RecordError)


def test_a_task_that_ran_or_reused_an_output_as_recorded_holds_up() -> None:
    for task in (
        RecordedTask(stage_task("simulation", "g"), "done", True, elapsed_seconds=0.0, reused=True),
        RecordedTask(stage_task("simulation", "g"), "failed", True, "x", 2.0, PeakMemory(1, 2)),
        RecordedTask(
            evaluator_task("e"), "invalid", False, "x", measurements=(Measurement(*COST, 1),)
        ),
        RecordedTask(evaluator_task("e"), "blocked", True, "not run: g/simulation failed"),
    ):
        check_recorded(task, RecordError)
