"""A run record read back as a whole (``CheckedRecord.from_summary``): each of its tasks as it
ended, with its time, memory and an evaluation's own measurements, whatever its status; the
measurements of the valid evaluations by the reference of their metric; checked as the record is,
nothing made up for what it does not hold, and refused where it disagrees with itself or its
problem."""

from __future__ import annotations

import copy
import dataclasses
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.evaluation import (
    EvaluationInvalid,
    Evaluator,
    Measurement,
    Returned,
    Setting,
    Value,
)
from k4opt.execution import EvaluationSession
from k4opt.problem import Criteria, MetricRef, parse_problem
from k4opt.problem.plan import Judging, Kind, evaluator_task, stage_task
from k4opt.record import CheckedRecord, PeakMemory, RecordedTask, RecordError
from k4opt.record.results import check_recorded
from tests.support.alone import evaluate_in
from tests.support.geometry import MINI_COMPACT, MINI_GEO
from tests.support.problems import statistics

RADIUS = "radius"
ECHO = "candidate.first_value"
ECHOED = "evaluations/test.echo"  # where the record holds the work of the test.echo binding
COST = "readout.cost"


class Echo(Evaluator):
    """The candidate's radius, which the problem sets in its setting ``radius``, as a metric;
    ``invalid`` from 590 mm on."""

    name = "test.echo"
    radius: float = Setting(unit="mm")
    metrics = {ECHO: "1"}

    def evaluate(self) -> Returned:
        value = self.radius
        if value >= 590:
            raise EvaluationInvalid("too far out", {ECHO: value})
        return {ECHO: value}


class Cost(Evaluator):
    """A constant readout cost, a second evaluator that reads no stage."""

    name = "test.cost"
    metrics = {COST: "1"}

    def evaluate(self) -> Returned:
        return {COST: 7.0}


def document(evaluators: list[str]) -> dict[str, Any]:
    """A problem document, measured by ``evaluators`` (bindings named as their classes) that read
    no stage."""
    return {
        "schema_version": "k4opt.problem/v1alpha1",
        "name": "judged",
        "geometry": MINI_COMPACT,
        "parameters": {},
        "evaluators": {name: {} for name in evaluators},
    }


def open_problem(
    tmp_path: Path, data: dict[str, Any], required: tuple[str, ...] | None, *evaluators: Any
) -> EvaluationSession:
    """A session of the problem ``data`` on the mini geometry, judged by the evaluators
    ``required``, or standalone; each binding is evaluated by the evaluator of its name, or
    Echo's."""
    classes = {e.name: e for e in evaluators}
    echoes = [b for b in data["evaluators"] if b not in classes or b == Echo.name]
    data["parameters"][RADIUS] = {
        "targets": {
            "geometry": "InnerTracker_Barrel_radius_1",
            "evaluators": dict.fromkeys(echoes, RADIUS),
        },
        "type": "continuous",
        "unit": "mm",
    }
    path = tmp_path / "problem.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    judgings = () if required is None else (Judging(Criteria(required)),)
    given = {
        binding: classes.get(binding, classes.get(Echo.name)) for binding in data["evaluators"]
    }
    return EvaluationSession.open(path, given, judgings=judgings)


def open_session(tmp_path: Path, *evaluators: Any, judged: bool = True) -> EvaluationSession:
    """A session on the mini geometry whose evaluators read no stage, so nothing simulates; as a
    study judges it (the first evaluator required), or, not ``judged``, standalone."""
    names = [evaluator.name for evaluator in evaluators]
    return open_problem(tmp_path, document(names), (names[0],) if judged else None, *evaluators)


@pytest.fixture(autouse=True)
def mini_k4geo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("K4GEO", str(MINI_GEO))


@pytest.fixture
def session(tmp_path: Path) -> EvaluationSession:
    return open_session(tmp_path, Echo)


EXACT = "exact.count"
SUM = "exact.sum"
BIG = 2**60 + 1  # no float holds it


class Exact(Evaluator):
    """Values a float would not keep: an integer beyond 2**53 and the sum ``0.1 + 0.2``, the
    second without an uncertainty."""

    name = "test.exact"
    metrics = {EXACT: "1", SUM: "1"}

    def evaluate(self) -> Returned:
        return {EXACT: Value(BIG, 3), SUM: 0.1 + 0.2}


def diagnosed(tmp_path: Path, *extra: Any) -> EvaluationSession:
    """``test.echo``, required, and ``extra`` evaluators that are not: diagnostics."""
    data = document([Echo.name, *(e.name for e in extra)])
    return open_problem(tmp_path, data, (Echo.name,), Echo, *extra)


def read(session: EvaluationSession, value: float, output: Path) -> CheckedRecord:
    outcome = evaluate_in(session, {RADIUS: value}, output, statistics(session.spec))
    summary = json.loads(outcome.summary_path.read_text())
    checked = CheckedRecord.from_summary(session.spec, summary)
    assert checked.status == outcome.candidate.status
    return checked


def summary_of(session: EvaluationSession, value: float, output: Path) -> dict[str, Any]:
    outcome = evaluate_in(session, {RADIUS: value}, output, statistics(session.spec))
    data: dict[str, Any] = json.loads(outcome.summary_path.read_text())
    return data


def test_every_task_reads_back_in_plan_order_with_its_status_time_and_memory(
    tmp_path: Path,
) -> None:
    checked = read(diagnosed(tmp_path, Cost), 450.0, tmp_path / "run")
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
    assert checked.elapsed_seconds is not None
    assert checked.diagnostics == ()  # every diagnostic succeeded


def test_a_measurement_of_a_diagnostic_is_read_back(
    tmp_path: Path,
) -> None:
    checked = read(diagnosed(tmp_path, Cost), 450.0, tmp_path / "run")
    echo, cost = MetricRef(Echo.name, ECHO), MetricRef(Cost.name, COST)
    assert list(checked.measurements) == [echo, cost]
    assert checked.measurements[cost] == Measurement(COST, 7.0, "1")
    assert checked.measurements[echo].value == 450.0
    assert [ref.label for ref in checked.measurements] == [
        "test.echo/candidate.first_value",
        "test.cost/readout.cost",
    ]


def test_an_invalid_evaluation_keeps_its_values_in_its_task_and_out_of_the_measurements(
    tmp_path: Path,
) -> None:
    checked = read(diagnosed(tmp_path, Cost), 595.0, tmp_path / "run")  # echo: too far out
    assert (checked.status, checked.message) == ("invalid", "test.echo invalid: too far out")
    echo = checked.tasks[Echo.name]
    assert echo.status == "invalid" and echo.message == "too far out"
    assert echo.measurements == (Measurement(ECHO, 595.0, "1"),)  # as returned, recorded
    # what the valid diagnostic measured is a measurement; the invalid evaluation's values are not
    assert list(checked.measurements) == [MetricRef(Cost.name, COST)]


def test_the_same_metric_of_two_bindings_is_two_measurements(tmp_path: Path) -> None:
    data = document([Echo.name, "echo2"])
    checked = read(open_problem(tmp_path, data, (Echo.name,), Echo), 450.0, tmp_path / "run")
    assert list(checked.measurements) == [
        MetricRef(Echo.name, ECHO),
        MetricRef("echo2", ECHO),
    ]
    assert [t.required for t in checked.tasks.values()] == [True, True, False]


def test_values_units_and_uncertainties_keep_their_type_and_every_digit(tmp_path: Path) -> None:
    checked = read(diagnosed(tmp_path, Exact), 450.0, tmp_path / "run")
    count = checked.measurements[MetricRef(Exact.name, EXACT)]
    total = checked.measurements[MetricRef(Exact.name, SUM)]
    assert type(count.value) is int and count.value == BIG
    assert (count.unit, count.uncertainty) == ("1", 3)
    assert total.value == 0.1 + 0.2 and total.uncertainty is None  # none given, not zero


def test_what_is_read_back_cannot_be_changed(tmp_path: Path) -> None:
    checked = read(diagnosed(tmp_path, Cost), 450.0, tmp_path / "run")
    task = checked.tasks[Cost.name]
    with pytest.raises(dataclasses.FrozenInstanceError):
        task.status = "failed"  # type: ignore[misc]
    with pytest.raises(TypeError):
        checked.tasks["test.cost"] = task  # type: ignore[index]
    with pytest.raises(TypeError):
        checked.measurements[MetricRef(Cost.name, COST)] = task  # type: ignore[index]
    assert isinstance(task.measurements, tuple)


def test_a_task_reads_back_as_the_json_form_names_it(tmp_path: Path) -> None:
    checked = read(diagnosed(tmp_path, Cost), 450.0, tmp_path / "run")
    assert checked.tasks[Cost.name].to_dict() == {
        "status": "valid",
        "required": False,
        "message": None,
        "elapsed_seconds": checked.tasks[Cost.name].elapsed_seconds,
        "peak_memory_bytes": checked.tasks[Cost.name].memory.to_dict(),  # type: ignore[union-attr]
        "reused": False,
        "measurements": [
            {"metric": "readout.cost", "value": 7.0} | {"unit": "1", "uncertainty": None}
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
    session = diagnosed(tmp_path, Cost)
    data = summary_of(session, 450.0, tmp_path / "run")
    entry = data
    for key in path[:-1]:
        entry = entry[key]
    entry[path[-1]] = value
    with pytest.raises(RecordError, match=message.replace(".", r"\.")):
        CheckedRecord.from_summary(session.spec, data)


def test_a_measurement_recorded_twice_is_refused(tmp_path: Path) -> None:
    session = diagnosed(tmp_path, Cost)
    data = summary_of(session, 450.0, tmp_path / "run")
    measured = data["evaluations"]["test.cost"]["measurements"]
    measured.append(dict(measured[0]))
    with pytest.raises(RecordError, match=r"readout\.cost is measured twice"):
        CheckedRecord.from_summary(session.spec, data)


def test_an_evaluation_that_says_it_was_blocked_though_nothing_kept_it_is_refused(
    tmp_path: Path,
) -> None:
    session = diagnosed(tmp_path, Cost)
    data = summary_of(session, 450.0, tmp_path / "run")
    entry = data["evaluations"]["test.cost"]
    blocked = {"status": "blocked", "message": "not run: geometry failed", "measurements": []}
    entry |= blocked | {"workdir": None, "artifacts": {}, "log": None}
    with pytest.raises(RecordError, match=r"'test\.cost' is blocked, but every task it reads"):
        CheckedRecord.from_summary(session.spec, data)


def test_a_recorded_task_holds_no_mutable_measurements() -> None:
    given = [Measurement(COST, 1, "1")]
    task = RecordedTask(evaluator_task(Cost.name), "valid", True, measurements=given)  # type: ignore[arg-type]
    given.clear()
    assert task.measurements == (Measurement(COST, 1, "1"),) and task.succeeded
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
                stage_task("simulation", "g"),
                "done",
                True,
                measurements=(Measurement(COST, 1, "1"),),
            ),
            "it is a stage that is done, yet it measured",
        ),
        (
            RecordedTask(
                evaluator_task("e"), "blocked", True, "x", measurements=(Measurement(COST, 1, "1"),)
            ),
            "it is a evaluator that is blocked, yet it measured",
        ),
        (
            RecordedTask(
                evaluator_task("e"), "valid", True, measurements=(Measurement(COST, 1, "1"),) * 2
            ),
            "it measured readout.cost twice",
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
            evaluator_task("e"), "invalid", False, "x", measurements=(Measurement(COST, 1, "1"),)
        ),
        RecordedTask(evaluator_task("e"), "blocked", True, "not run: g/simulation failed"),
    ):
        check_recorded(task, RecordError)


# --- a record that disagrees with itself or its problem ---------------------------------------


def test_a_record_of_a_problem_that_differs_only_in_its_name_or_titles_is_accepted(
    session: EvaluationSession, tmp_path: Path
) -> None:
    data = summary_of(session, 450.0, tmp_path / "run")
    data["problem"]["definition"]["name"] = "renamed"  # a label, as the file name is
    definition = data["problem"]["definition"]
    next(iter(definition["parameters"].values()))["title"] = "Radius"  # what a reader is shown
    assert CheckedRecord.from_summary(session.spec, data).status == "valid"


def test_a_standalone_record_validates_without_criteria(tmp_path: Path) -> None:
    session = open_session(tmp_path, Echo, Cost, judged=False)
    data = summary_of(session, 450.0, tmp_path / "run")
    # judged by its workflow alone: every evaluation required, nothing diagnosed
    assert (data["criteria"], data["diagnostics"]) == (None, [])
    assert data["required"] == ["geometry", "test.echo", "test.cost"]
    assert CheckedRecord.from_summary(session.spec, data).status == "valid"
    del data["criteria"]
    with pytest.raises(RecordError, match=re.escape("records no criteria (null for a standalone")):
        CheckedRecord.from_summary(session.spec, data)


def _set(path: str, value: Any) -> Callable[[dict[str, Any]], None]:
    """Set the item at a ``path`` of a summary, its keys separated by ``/`` (list indices as
    numbers): ``evaluations/test.echo/status``."""

    def change(data: dict[str, Any]) -> None:
        *parents, last = path.split("/")
        node: Any = data
        for key in parents:
            node = node[int(key)] if isinstance(node, list) else node[key]
        if isinstance(node, list):
            node[int(last)] = value
        else:
            node[last] = value

    return change


def _other_unit(data: dict[str, Any]) -> None:
    """The unit of a measurement changed, but not where its evaluator declares the metric."""
    data["evaluations"]["test.echo"]["measurements"][0]["unit"] = "mm"


def _failed_with_reason(data: dict[str, Any]) -> None:
    data["evaluations"]["test.echo"]["status"] = "failed"
    data["evaluations"]["test.echo"]["message"] = "ddsim crashed"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (_set("schema", "k4opt.run/0"), "schema is 'k4opt.run/0'"),
        (_set("candidate", []), "candidate must be a mapping"),
        (_set("candidate", {RADIUS: "far"}), "its candidate is not one of the problem's"),
        (_set("candidate", {RADIUS: 460.0}), "but its candidate is [['radius'"),
        (_set("candidate_key/0/3", "1e0"), "candidate_key is [['radius'"),
        (_set("status", "invalid"), "status is 'invalid', but its tasks make it 'valid'"),
        (
            _set(f"{ECHOED}/status", "failed"),
            "a task that is failed needs a message saying why",
        ),
        (_failed_with_reason, "status is 'valid', but its tasks make it 'failed'"),
        (_set(f"{ECHOED}/message", 3), "message must be a string, got 3"),
        (_set("message", "test.echo valid: fine"), "message is 'test.echo valid: fine', but"),
        # which tasks decide the status, and what it leaves out, follow from the problem
        (_set("required", []), "required is [], but its required evaluators make it"),
        (_set("required", None), "required is None, but its required evaluators"),
        (
            _set("diagnostics", [{"task": "test.echo", "status": "failed", "message": "no"}]),
            "diagnostics are [{'task': 'test.echo'",
        ),
        (_set("diagnostics", None), "diagnostics are None, but its tasks make them []"),
        (_set(f"{ECHOED}/status", "great"), "status 'great' is none of"),
        (
            _set("implementations/test.echo/class", ""),
            "implementation of 'test.echo' names no class",
        ),
        (_set("evaluations", []), "evaluations must be a mapping"),
        (_set("evaluations", {"echo": {}}), "its evaluations are ['echo'], but its plan's"),
        (_set("implementations", {}), "its implementations are of [], but the problem binds"),
        # what the record says of a binding's code and inputs is the problem's, too
        (
            _set("implementations/test.echo/stage", "simulation"),
            "evaluator 'test.echo' does not read the stage the problem says: add stage: simulation "
            "to its entry in the problem",
        ),
        (
            _set(f"{ECHOED}/settings/declared", {"invalid_below": 999}),
            "evaluator 'test.echo': settings.declared {'invalid_below': 999}, but the problem",
        ),
        (_set(f"{ECHOED}/settings", None), "evaluator 'test.echo': settings must be a mapping"),
        (
            _set(f"{ECHOED}/measurements", []),
            "evaluator 'test.echo' returned a valid result without its declared metric(s)",
        ),
        (_set(f"{ECHOED}/measurements/0/value", "450"), "must be a number"),
        (
            _other_unit,
            "measurement candidate.first_value has unit 'mm' but evaluator 'test.echo' "
            "declares '1'",
        ),
        (
            _set("implementations/test.echo/metrics/0/unit", ""),
            "metrics[0].unit must be a nonblank string",
        ),
        (_set("elapsed_seconds", -1.0), "elapsed_seconds is -1.0, not a time in seconds"),
        (
            _set("geometry/elapsed_seconds", True),
            "geometry.elapsed_seconds is True, not a time in seconds",
        ),
        (
            _set(f"{ECHOED}/elapsed_seconds", float("nan")),
            "evaluations.test.echo.elapsed_seconds is nan, not a time in seconds",
        ),
        (_set("samples", {"gamma": {}}), "its samples are ['gamma'], but the problem's are []"),
        (_set("samples", []), "samples must be a mapping"),
        (_set("problem/definition/parameters/radius/default", 450.0), "parameters differ"),
        (_set("problem/definition/evaluators/test.echo/required", True), "its evaluators differ"),
        (_set("criteria/required", ["nobody"]), "the problem has no evaluator 'nobody'"),
        (_set("criteria", {}), "criteria: missing required key(s) ['required']"),
        (_set("diagnosed", "yes"), "diagnosed is 'yes', not true or false"),
    ],
)
def test_a_record_that_disagrees_with_itself_or_the_problem_is_refused(
    session: EvaluationSession,
    tmp_path: Path,
    change: Callable[[dict[str, Any]], None],
    message: str,
) -> None:
    data = summary_of(session, 450.0, tmp_path / "run")
    changed = copy.deepcopy(data)
    change(changed)
    with pytest.raises(RecordError, match=re.escape(message)):
        CheckedRecord.from_summary(session.spec, changed)


def test_a_record_is_checked_against_the_problem_it_is_read_for(
    session: EvaluationSession, tmp_path: Path
) -> None:
    data = summary_of(session, 450.0, tmp_path / "run")
    other = parse_problem({**data["problem"]["definition"], "timeout": 60})
    with pytest.raises(RecordError, match="another problem: its timeout differ"):
        CheckedRecord.from_summary(other, data)
    with pytest.raises(RecordError, match="record must be a mapping"):
        CheckedRecord.from_summary(session.spec, [])  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (_set(f"{ECHOED}/message", None), "a task that is invalid needs a message saying why"),
        (_set(f"{ECHOED}/message", "  "), "a task that is invalid needs a message saying why"),
        (_set("message", "test.echo invalid: fine after all"), "but its tasks make it"),
        (_set("message", None), "message is None, but its tasks make it"),
    ],
)
def test_an_unusable_record_must_say_why(
    session: EvaluationSession,
    tmp_path: Path,
    change: Callable[[dict[str, Any]], None],
    message: str,
) -> None:
    data = summary_of(session, 595.0, tmp_path / "run")  # invalid: too far out
    assert data["message"] == "test.echo invalid: too far out"
    change(data)
    with pytest.raises(RecordError, match=re.escape(message)):
        CheckedRecord.from_summary(session.spec, data)


def test_a_value_moved_to_another_evaluator_that_declares_it_is_refused(tmp_path: Path) -> None:
    pair = open_session(tmp_path, Echo, Cost)
    data = summary_of(pair, 450.0, tmp_path / "run")
    assert {name: e["metrics"] for name, e in data["implementations"].items()} == {
        "test.echo": [{"metric": ECHO, "unit": "1"}],
        "test.cost": [{"metric": COST, "unit": "1"}],
    }
    moved = data["evaluations"]["test.echo"]["measurements"].pop()
    data["evaluations"]["test.cost"]["measurements"].append(moved)
    data["implementations"]["test.cost"]["metrics"].append({"metric": ECHO, "unit": "1"})
    message = "evaluator 'test.echo' returned a valid result without its declared metric(s)"
    with pytest.raises(RecordError, match=re.escape(message)):
        CheckedRecord.from_summary(pair.spec, data)


def test_two_bindings_of_one_implementation_are_two_owners_in_a_record(tmp_path: Path) -> None:
    session = open_problem(tmp_path, document(["test.echo", "again"]), ("again",), Echo)
    data = summary_of(session, 450.0, tmp_path / "run")
    # by binding: each says what its implementation declares, its class and source
    assert list(data["implementations"]) == ["test.echo", "again"]
    assert data["implementations"]["again"] == data["implementations"]["test.echo"]
    assert list(data["evaluations"]) == ["test.echo", "again"]
    data["implementations"]["again"] = {}
    with pytest.raises(RecordError, match="implementation of 'again' names no class"):
        CheckedRecord.from_summary(session.spec, data)
