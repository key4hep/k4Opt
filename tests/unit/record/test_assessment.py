"""The assessment of a candidate: objectives, limits judged on the central value, feasibility;
and a run record checked against its own measurements (``Assessment.from_summary``)."""

from __future__ import annotations

import copy
import dataclasses
import json
import math
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

import pytest
import yaml

from k4opt.evaluation import EvaluationRequest, EvaluationResult, Measurement, Quantity
from k4opt.execution import EvaluationSession
from k4opt.problem import Criteria, ProblemSpec, parse_problem
from k4opt.problem.config import constraints_of, objectives_of
from k4opt.problem.plan import Judging
from k4opt.record import Assessment, CheckedRecord, ObjectiveValue, RecordError
from k4opt.record.assess import assess
from tests.support.evaluate import evaluate_candidate
from tests.support.evaluators import implementations
from tests.support.geometry import MINI_COMPACT, MINI_GEO
from tests.support.problems import statistics

CELL = "ecal_cell_size"


def document(evaluators: list[str]) -> dict[str, Any]:
    """A problem document, measured by ``evaluators`` (bindings named as their classes) that read
    no stage."""
    return {
        "schema_version": "k4opt.problem/v1alpha1",
        "name": "judged",
        "geometry": "FCCee/CLD/compact/CLD_o2_v09/CLD_o2_v09.xml",
        "parameters": {
            CELL: {"targets": {"geometry": "ECal_cell_size"}, "type": "continuous", "unit": "mm"}
        },
        "evaluators": {name: {} for name in evaluators},
    }


def criteria(
    spec: ProblemSpec, constraints: list[dict[str, Any]], objectives: list[tuple[str, ...]]
) -> Criteria:
    """What a study of ``spec`` judges by: an objective is ``(stage, metric)``, or ``(evaluator,
    stage, metric)`` when the problem has several evaluators, each minimized; a constraint is of
    an ``analysis`` metric, in ``mrad`` unless it says otherwise."""
    raw = [
        dict(zip(("evaluator", "stage", "metric")[-len(o) :], o, strict=True))
        | {"direction": "minimize"}
        for o in objectives
    ]
    limits = [{"stage": "analysis", "unit": "mrad"} | c for c in constraints]
    return Criteria(objectives_of(spec, raw), constraints_of(spec, limits) if limits else ())


class Judged(NamedTuple):
    """A problem, and the criteria a study judges its candidates by."""

    spec: ProblemSpec
    criteria: Criteria


def problem(
    *constraints: dict[str, Any],
    objectives: tuple[tuple[str, ...], ...] = (("analysis", "a"),),
    evaluators: tuple[str, ...] = ("test.fixed",),
) -> Judged:
    """A problem measured by evaluators that read no stage, judged with these constraints on
    ``analysis`` metrics (in ``mrad`` unless they say otherwise) and ``objectives``."""
    spec = parse_problem(document(list(evaluators)))
    return Judged(spec, criteria(spec, list(constraints), list(objectives)))


class Fixed:
    """Returns the result it was made with."""

    name = "test.fixed"
    version = "1"

    def __init__(self, result: EvaluationResult) -> None:
        self.result = result

    def evaluate(self, request: EvaluationRequest) -> EvaluationResult:
        return self.result


def a(value: float, uncertainty: float | None = None) -> Measurement:
    return Measurement("analysis", "a", value, "mrad", uncertainty)


def objective(m: Measurement, evaluator: str = "test.fixed") -> ObjectiveValue:
    """The value of an objective to minimize that ``m`` measures."""
    return ObjectiveValue(evaluator, m.stage, m.metric, "minimize", m.value, m.unit, m.uncertainty)


def evaluated(case: Judged, *evaluators: Any) -> Any:
    """The record of a candidate of ``case`` evaluated, as a study judges it, by ``evaluators``."""
    judging = Judging(case.criteria)
    return evaluate_candidate(case.spec, {CELL: 5.0}, implementations(*evaluators), judging=judging)


def judged(
    case: Judged, *measurements: Measurement, status: str = "valid", represents: bool = True
) -> Assessment:
    """The assessment of a candidate whose only evaluator returned these measurements."""
    message = None if status == "valid" else f"the evaluator says {status}"
    result = EvaluationResult(status, measurements, message=message)  # type: ignore[arg-type]
    record = evaluated(case, Fixed(result))
    if not represents:  # as for a stage supplied with --input
        record = dataclasses.replace(record, represents_candidate=False)
    return assess(case.criteria, record)


# --- limits ----------------------------------------------------------------------------------


def test_a_satisfied_maximum_has_a_margin_of_zero_or_below() -> None:
    assessment = judged(problem({"metric": "a", "max": 1.0}), a(0.9))
    (limit,) = assessment.limits
    assert (limit.name, limit.bound, limit.limit, limit.unit) == (
        "test.fixed/analysis/a:max",
        "max",
        1.0,
        "mrad",
    )
    assert (limit.value, limit.margin, limit.satisfied) == (0.9, 0.9 - 1.0, True)
    assert assessment.feasible is True


def test_a_violated_minimum_makes_the_candidate_infeasible() -> None:
    assessment = judged(problem({"metric": "a", "min": 7}), a(5))
    (limit,) = assessment.limits
    assert (limit.name, limit.margin, limit.satisfied) == ("test.fixed/analysis/a:min", 2.0, False)
    assert assessment.feasible is False
    assert assessment.objectives == (objective(a(5)),)  # an infeasible one keeps its objectives


def test_both_bounds_of_a_constraint_are_two_limits_minimum_first() -> None:
    assessment = judged(problem({"metric": "a", "min": 0, "max": 2}), a(3))
    assert [(limit.name, limit.margin, limit.satisfied) for limit in assessment.limits] == [
        ("test.fixed/analysis/a:min", -3.0, True),
        ("test.fixed/analysis/a:max", 1.0, False),
    ]
    assert assessment.feasible is False


@pytest.mark.parametrize("bound", ["min", "max"])
def test_equality_satisfies_a_limit_with_margin_zero(bound: str) -> None:
    (limit,) = judged(problem({"metric": "a", bound: 1.5}), a(1.5)).limits
    assert (limit.margin, limit.satisfied) == (0.0, True)
    assert limit.margin is not None and math.copysign(1.0, limit.margin) == 1.0  # not -0.0


def test_the_margin_has_the_sign_of_the_exact_comparison() -> None:
    big = 2**53  # float(big + 1) == float(big): a difference in floats would be 0, satisfied
    (upper,) = judged(problem({"metric": "a", "max": big + 1}), a(float(big))).limits
    assert (upper.margin, upper.satisfied) == (-1.0, True)
    (lower,) = judged(problem({"metric": "a", "min": big + 1}), a(float(big))).limits
    assert (lower.margin, lower.satisfied) == (1.0, False)
    smallest = 5e-324  # the smallest positive float still counts as above a limit of 0
    (limit,) = judged(problem({"metric": "a", "max": 0.0}), a(smallest)).limits
    assert (limit.margin, limit.satisfied) == (smallest, False)


@pytest.mark.parametrize(
    ("constraint", "value"),
    [({"max": 10**400}, 1.0), ({"min": -1.5e308}, 1.5e308)],
)
def test_a_margin_beyond_a_float_is_none_and_the_verdict_stays_exact(
    constraint: dict[str, Any], value: float
) -> None:
    (limit,) = judged(problem({"metric": "a", **constraint}), a(value)).limits
    assert (limit.margin, limit.satisfied) == (None, True)


def test_the_uncertainty_is_recorded_but_does_not_decide() -> None:
    (limit,) = judged(problem({"metric": "a", "max": 1.0}), a(1.01, uncertainty=0.5)).limits
    assert (limit.value, limit.uncertainty, limit.satisfied) == (1.01, 0.5, False)


# --- what is assessed ------------------------------------------------------------------------


def test_without_constraints_a_valid_evaluation_is_feasible() -> None:
    assessment = judged(problem(), a(2.0))
    assert (assessment.objectives, assessment.limits, assessment.feasible) == (
        (objective(a(2.0)),),
        (),
        True,
    )


def test_the_objectives_are_in_the_order_of_the_problem() -> None:
    case = problem(objectives=(("analysis", "b"), ("analysis", "a")))
    assessment = judged(case, a(1.0), Measurement("analysis", "b", 2.0))
    assert assessment.objectives is not None
    assert [o.label for o in assessment.objectives] == [
        "test.fixed/analysis/b",
        "test.fixed/analysis/a",
    ]


@pytest.mark.parametrize("status", ["invalid", "failed"])
def test_an_evaluation_that_is_not_valid_is_not_assessed(status: str) -> None:
    # the value of an invalid result is a diagnostic: never an objective, never judged
    assessment = judged(problem({"metric": "a", "max": 1.0}), a(0.5), status=status)
    assert (assessment.objectives, assessment.feasible) == (None, None)
    (limit,) = assessment.limits  # still listed, with what the problem declares
    assert (limit.name, limit.limit, limit.unit) == ("test.fixed/analysis/a:max", 1.0, "mrad")
    assert (limit.value, limit.uncertainty, limit.margin, limit.satisfied) == (None,) * 4


def test_a_record_that_does_not_represent_the_candidate_is_measured_but_not_judged() -> None:
    assessment = judged(problem({"metric": "a", "max": 1.0}), a(1.5), represents=False)
    assert assessment.objectives == (objective(a(1.5)),)
    (limit,) = assessment.limits
    assert (limit.margin, limit.satisfied) == (0.5, False)
    assert assessment.feasible is None  # whatever its limits say


class _Owner(Fixed):
    name = "test.owner"
    metrics = {("analysis", "a"): "mrad"}


class _Check(Fixed):
    name = "test.check"
    metrics = {("analysis", "check.ok"): "1"}


def _checked(*, required: bool) -> Judged:
    """A problem whose objective and constraint ``test.owner`` measures, and which binds the
    validity check ``test.check`` too, ``required`` or as a diagnostic."""
    data = document(["test.owner", "test.check"])
    if required:
        data["evaluators"]["test.check"]["required"] = True
    spec = parse_problem(data)
    limits = [{"evaluator": "test.owner", "metric": "a", "max": 1.0}]
    return Judged(spec, criteria(spec, limits, [("test.owner", "analysis", "a")]))


def test_a_valid_owner_does_not_make_a_candidate_a_required_check_finds_invalid_assessable() -> (
    None
):
    case = _checked(required=True)
    owner = _Owner(EvaluationResult.valid([a(0.5)]))
    check = _Check(EvaluationResult.invalid("the candidate fails a validity check"))
    record = evaluated(case, owner, check)
    assert record.status == "invalid"
    assert record.message == "test.check invalid: the candidate fails a validity check"
    assert record.diagnostics == ()
    assessment = assess(case.criteria, record)
    assert (assessment.objectives, assessment.feasible) == (None, None)
    assert assessment.limits[0].value is None


@pytest.mark.parametrize("check", ["invalid", "failed"])
def test_a_diagnostic_that_does_not_succeed_leaves_the_candidate_valid_and_assessed(
    check: str,
) -> None:
    case = _checked(required=False)
    owner = _Owner(EvaluationResult.valid([a(0.5)]))
    result = EvaluationResult(check, message="the check says no")  # type: ignore[arg-type]
    record = evaluated(case, owner, _Check(result))
    assert (record.status, record.message) == ("valid", None)
    assert [(d.id.label, d.status, d.message) for d in record.diagnostics] == [
        ("test.check", check, "the check says no")
    ]
    assessment = assess(case.criteria, record)
    assert assessment.feasible is True
    assert assessment.objectives == (objective(a(0.5), "test.owner"),)


def test_a_standalone_evaluation_requires_every_evaluation_and_is_not_assessed() -> None:
    # without criteria the check is no diagnostic: the candidate is judged by its workflow
    spec = _checked(required=False).spec
    owner = _Owner(EvaluationResult.valid([a(0.5)]))
    check = _Check(EvaluationResult.invalid("the candidate fails a validity check"))
    record = evaluate_candidate(spec, {CELL: 5.0}, implementations(owner, check))
    assert (record.status, record.diagnostics) == ("invalid", ())
    assert record.message == "test.check invalid: the candidate fails a validity check"


def test_the_assessment_is_plain_json() -> None:
    assessment = judged(problem({"metric": "a", "min": 0, "max": 2}), a(1.0, uncertainty=0.1))
    data = assessment.to_dict()
    assert json.loads(json.dumps(data, allow_nan=False)) == data
    measured = {"value": 1.0, "unit": "mrad", "uncertainty": 0.1}
    metric = {"evaluator": "test.fixed", "sample": None, "stage": "analysis", "metric": "a"}
    assert data == {
        "feasible": True,
        "objectives": [metric | {"direction": "minimize"} | measured],
        "limits": [
            metric
            | {"bound": "min", "limit": 0}
            | measured
            | {"margin": -1.0, "scale": 1, "normalized": -1.0, "satisfied": True},
            metric
            | {"bound": "max", "limit": 2}
            | measured
            | {"margin": -1.0, "scale": 1, "normalized": -1.0, "satisfied": True},
        ],
    }
    assert judged(problem(), a(1.0), status="failed").to_dict() == {
        "feasible": None,
        "objectives": None,
        "limits": [],
    }


# --- records ---------------------------------------------------------------------------------

RADIUS = "radius"
ECHO = ("analysis", "candidate.first_value")
ECHOED = "evaluations/test.echo"  # where the record holds the work of the test.echo binding
COST = ("analysis", "readout.cost")


class Echo:
    """The candidate's radius, which the problem sets in its setting ``radius``, as a metric;
    ``invalid`` from 590 mm on."""

    name = "test.echo"
    version = "1"
    settings = {RADIUS: Quantity("mm")}
    metrics = {ECHO: "1"}

    def evaluate(self, request: EvaluationRequest) -> EvaluationResult:
        value = request.settings[RADIUS]
        measured = [Measurement(*ECHO, value, "1")]
        if value >= 590:
            return EvaluationResult.invalid("too far out", measured)
        return EvaluationResult.valid(measured)


class Cost:
    """A constant readout cost, a second evaluator that reads no stage."""

    name = "test.cost"
    version = "1"
    metrics = {COST: "1"}

    def evaluate(self, request: EvaluationRequest) -> EvaluationResult:
        return EvaluationResult.valid([Measurement(*COST, 7.0, "1")])


def open_session(tmp_path: Path, *evaluators: Any, judged: bool = True) -> EvaluationSession:
    """A session on the mini geometry whose evaluators read no stage, so nothing simulates; as a
    study judges it (each evaluator's metric an objective, the first one's constrained), or,
    not ``judged``, standalone."""
    objectives = [(e.name, *next(iter(e.metrics))) for e in evaluators]
    names = [evaluator.name for evaluator in evaluators]
    limit = {"evaluator": names[0], "metric": ECHO[1], "max": 500, "unit": "1"}
    by = ([limit], objectives) if judged else None
    return open_problem(tmp_path, document(names), by, *evaluators)


def open_problem(
    tmp_path: Path,
    data: dict[str, Any],
    by: tuple[list[dict[str, Any]], list[tuple[str, ...]]] | None,
    *evaluators: Any,
) -> EvaluationSession:
    """A session of the problem ``data`` on the mini geometry, judged ``by`` these constraints
    and objectives (:func:`criteria`), or standalone; the bindings of :class:`Echo` expect its
    version, ``1``, and each binding is evaluated by the evaluator of its name, or Echo's."""
    data["geometry"] = MINI_COMPACT
    data["parameters"] = {}
    classes = {type(e).name: e for e in evaluators}
    echoes = [b for b in data["evaluators"] if b not in classes or b == Echo.name]
    for binding in echoes:
        data["evaluators"][binding]["version"] = Echo.version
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
    judgings = () if by is None else (Judging(criteria(parse_problem(data), *by)),)
    given = {
        binding: implementations(classes.get(binding, classes.get(Echo.name)))[0]
        for binding in data["evaluators"]
    }
    return EvaluationSession.open(path, given, judgings=judgings)


@pytest.fixture(autouse=True)
def mini_k4geo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("K4GEO", str(MINI_GEO))


@pytest.fixture
def session(tmp_path: Path) -> EvaluationSession:
    return open_session(tmp_path, Echo())


def summary_of(session: EvaluationSession, value: float, output: Path) -> dict[str, Any]:
    outcome = session.evaluate({RADIUS: value}, output, statistics(session.spec))
    data: dict[str, Any] = json.loads(outcome.summary_path.read_text())
    assert CheckedRecord.from_summary(session.spec, data).assessment == outcome.assessment
    return data


@pytest.mark.parametrize(
    ("value", "feasible", "assessed"),
    [(450.0, True, True), (550.0, False, True), (595.0, None, False)],
)
def test_a_record_read_back_gives_the_assessment_it_holds(
    session: EvaluationSession, tmp_path: Path, value: float, feasible: bool | None, assessed: bool
) -> None:
    data = summary_of(session, value, tmp_path / "run")
    assessment = CheckedRecord.from_summary(session.spec, data).assessment
    assert assessment is not None and assessment.feasible is feasible
    assert (assessment.objectives is not None) is assessed


def test_a_record_of_a_problem_that_differs_only_in_its_name_is_accepted(
    session: EvaluationSession, tmp_path: Path
) -> None:
    data = summary_of(session, 450.0, tmp_path / "run")
    data["problem"]["definition"]["name"] = "renamed"  # a label, as the file name is
    assessment = CheckedRecord.from_summary(session.spec, data).assessment
    assert assessment is not None and assessment.feasible is True


def test_a_record_of_a_problem_that_differs_only_in_its_titles_is_accepted(
    session: EvaluationSession, tmp_path: Path
) -> None:
    data = summary_of(session, 450.0, tmp_path / "run")
    definition = data["problem"]["definition"]
    next(iter(definition["parameters"].values()))["title"] = "Radius"  # what a reader is shown
    data["criteria"]["objectives"][0]["title"] = "Echo"
    assessment = CheckedRecord.from_summary(session.spec, data).assessment
    assert assessment is not None and assessment.feasible is True


def test_a_standalone_record_validates_without_criteria(tmp_path: Path) -> None:
    session = open_session(tmp_path, Echo(), Cost(), judged=False)
    outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "run", statistics(session.spec))
    data: dict[str, Any] = json.loads(outcome.summary_path.read_text())
    # judged by its workflow alone: every evaluation required, nothing assessed or diagnosed
    assert (data["criteria"], data["assessment"], data["diagnostics"]) == (None, None, [])
    assert data["required"] == ["geometry", "test.echo", "test.cost"]
    assert [m["label"] for m in data["metrics"]] == []  # no criteria name a metric
    checked = CheckedRecord.from_summary(session.spec, data)
    assert (checked.status, checked.assessment) == ("valid", None)
    assert outcome.assessment is None
    forged = copy.deepcopy(data)
    forged["assessment"] = {"feasible": True, "objectives": [], "limits": []}
    with pytest.raises(RecordError, match="its assessment is not the one"):
        CheckedRecord.from_summary(session.spec, forged)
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


def _consistent_lie(data: dict[str, Any]) -> None:
    """A measurement and its metric changed together: only the assessment still disagrees."""
    data["evaluations"]["test.echo"]["measurements"][0]["value"] = 400.0
    data["metrics"][0]["value"] = 400.0


def _other_unit(data: dict[str, Any]) -> None:
    """The unit of a measurement changed everywhere the record judges it, but not where its
    evaluator declares the metric."""
    data["evaluations"]["test.echo"]["measurements"][0]["unit"] = "mm"
    data["metrics"][0]["unit"] = "mm"
    data["assessment"]["objectives"][0]["unit"] = "mm"
    data["assessment"]["limits"][0]["unit"] = "mm"


def _other_declared_unit(data: dict[str, Any]) -> None:
    """The unit changed everywhere the record holds it, so the record agrees with itself, but
    not with the unit the constraint declares."""
    _other_unit(data)
    data["implementations"]["test.echo"]["metrics"][0]["unit"] = "mm"


def _undeclared_unit(data: dict[str, Any]) -> None:
    """As :func:`_other_declared_unit`, for an evaluator that declares no metrics."""
    _other_unit(data)
    data["implementations"]["test.echo"]["metrics"] = None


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
        (_set("required", []), "required is [], but its objectives, constraints and required"),
        (_set("required", None), "required is None, but its objectives"),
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
        (_set("implementations/test.echo/name", None), "implementation of 'test.echo' names no"),
        (_set("evaluations", []), "evaluations must be a mapping"),
        (_set("evaluations", {"echo": {}}), "its evaluations are ['echo'], but its plan's"),
        (_set("implementations", {}), "its implementations are of [], but the problem binds"),
        (
            _set("implementations/test.echo/version", "2"),
            "evaluator 'test.echo': the problem expects version '1' of test.echo, but its class "
            "declares '2'",
        ),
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
            "evaluator 'test.echo' returned a valid result without required metric(s)",
        ),
        (_set(f"{ECHOED}/measurements/0/value", "450"), "must be a number"),
        (_set(f"{ECHOED}/measurements/0/value", 400.0), "recorded"),
        (_set("metrics/0/value", 1.0), f"metric test.echo/{ECHO[0]}/{ECHO[1]}: recorded"),
        (_set("metrics/0/evaluator", "nobody"), "its metrics are [['nobody'"),
        (_set("metrics/0/label", "analysis/candidate.first_value"), "its metrics are"),
        (_set("metrics", []), "its metrics are"),
        (_consistent_lie, "its assessment is not the one its measurements give"),
        (
            _other_unit,
            "measurement analysis/candidate.first_value has unit 'mm' but evaluator 'test.echo' "
            "declares '1'",
        ),
        (
            _other_declared_unit,
            "declares unit '1' but evaluator 'test.echo' measures it in 'mm'",
        ),
        (_undeclared_unit, "declares unit '1' but the measurement has unit 'mm'"),
        (
            _set("implementations/test.echo/metrics", []),
            "evaluator 'test.echo' does not measure analysis/candidate.first_value",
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
        (_set("assessment/feasible", False), "its assessment is not the one"),
        (_set("assessment/limits/0/margin", -1.0), "its assessment is not the one"),
        (_set("assessment", None), "its assessment is not the one"),
        (
            _set("represents_candidate", "yes"),
            "represents_candidate is 'yes', but its required supplied",
        ),
        (
            _set("supplied", ["simulation"]),
            "supplied ['simulation'] must list stages of the problem's samples, as SAMPLE/STAGE",
        ),
        (_set("supplied", ["gamma/simulation"]), "must list stages of the problem's samples"),
        (_set("samples", {"gamma": {}}), "its samples are ['gamma'], but the problem's are []"),
        (_set("samples", []), "samples must be a mapping"),
        (
            _set("represents_candidate", False),
            "represents_candidate is False, but its required supplied",
        ),
        (_set("problem/definition/parameters/radius/default", 450.0), "parameters differ"),
        (_set("problem/definition/evaluators/test.echo/required", True), "its evaluators differ"),
        # the criteria it was judged by are its own: its assessment is that of its measurements
        (_set("criteria/constraints/0/max", 600), "its assessment is not the one"),
        (
            _set("criteria/objectives/0/metric", "other"),
            "'test.echo' does not measure analysis/other",
        ),
        (_set("criteria", None), "but its criteria name []"),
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


def _moved(data: dict[str, Any]) -> None:
    """The first evaluator's value moved to the second, which declares it too."""
    moved = data["evaluations"]["test.echo"]["measurements"].pop()
    data["evaluations"]["test.cost"]["measurements"].append(moved)
    data["implementations"]["test.cost"]["metrics"].append(
        {"stage": ECHO[0], "metric": ECHO[1], "unit": "1"}
    )


def _owner_changed(data: dict[str, Any]) -> None:
    """The first metric said to be the second evaluator's, everywhere the record names it."""
    entry = data["metrics"][0]
    entry["evaluator"] = "test.cost"
    entry["label"] = f"test.cost/{ECHO[0]}/{ECHO[1]}"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            _moved,
            "evaluator 'test.echo' returned a valid result without required metric(s): "
            "analysis/candidate.first",
        ),
        (
            _owner_changed,
            "its metrics are [['test.cost', None, 'analysis', 'candidate.first_value'",
        ),
        (
            _set("implementations/test.cost/metrics", []),
            "evaluator 'test.cost' does not measure analysis/readout.cost",
        ),
    ],
)
def test_each_value_of_a_record_is_that_of_the_evaluator_its_metric_names(
    tmp_path: Path, change: Callable[[dict[str, Any]], None], message: str
) -> None:
    pair = open_session(tmp_path, Echo(), Cost())
    data = summary_of(pair, 450.0, tmp_path / "run")
    assert [m["label"] for m in data["metrics"]] == [
        "test.echo/analysis/candidate.first_value",
        "test.cost/analysis/readout.cost",
    ]
    assert {name: e["metrics"] for name, e in data["implementations"].items()} == {
        "test.echo": [{"stage": ECHO[0], "metric": ECHO[1], "unit": "1"}],
        "test.cost": [{"stage": COST[0], "metric": COST[1], "unit": "1"}],
    }
    change(data)
    with pytest.raises(RecordError, match=re.escape(message)):
        CheckedRecord.from_summary(pair.spec, data)


def _twice(tmp_path: Path) -> EvaluationSession:
    """A session that binds test.echo twice, the second time as ``again``, with an objective on
    each binding's value and a limit on the second's."""
    by = (
        [{"evaluator": "again", "metric": ECHO[1], "max": 500, "unit": "1"}],
        [("test.echo", *ECHO), ("again", *ECHO)],
    )
    return open_problem(tmp_path, document(["test.echo", "again"]), by, Echo())


def _other_binding_changed(data: dict[str, Any]) -> None:
    """The second binding's value changed, the first's, of the same metric, left as it is."""
    data["evaluations"]["again"]["measurements"][0]["value"] = 1.0


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (_other_binding_changed, "metric again/analysis/candidate.first_value: recorded"),
        (_set("implementations/again/version", "2"), "the problem expects version '1' of"),
        (_set("implementations/again", {}), "implementation of 'again' names no evaluator"),
    ],
)
def test_two_bindings_of_one_implementation_are_two_owners_in_a_record(
    tmp_path: Path, change: Callable[[dict[str, Any]], None], message: str
) -> None:
    session = _twice(tmp_path)
    data = summary_of(session, 450.0, tmp_path / "run")
    # by binding: each says what its implementation declares, its class and source
    assert list(data["implementations"]) == ["test.echo", "again"]
    assert data["implementations"]["again"]["name"] == "test.echo"
    assert list(data["evaluations"]) == ["test.echo", "again"]
    assert [m["label"] for m in data["metrics"]] == [
        "test.echo/analysis/candidate.first_value",
        "again/analysis/candidate.first_value",
    ]
    assert [o["evaluator"] for o in data["assessment"]["objectives"]] == ["test.echo", "again"]
    assert data["assessment"]["limits"][0]["evaluator"] == "again"
    change(data)
    with pytest.raises(RecordError, match=re.escape(message)):
        CheckedRecord.from_summary(session.spec, data)


# --- normalized margins: what an optimizer is told of each limit ------------------------------


def limit_of(bound: str, value: float, unit: str = "mrad", **constraint: Any) -> Any:
    """The limit ``bound`` of a constraint on ``analysis/a`` judged on ``value``."""
    from k4opt.problem.models import Constraint
    from k4opt.record.assess import judge_limit

    measured = Measurement("analysis", "a", value, unit)
    spec = Constraint("test.fixed", "analysis", "a", unit=unit, **constraint)
    return judge_limit(spec, bound, measured)  # type: ignore[arg-type]


def test_a_limit_in_another_unit_with_its_scale_in_that_unit_is_told_alike() -> None:
    # 3 mrad against at most 2 mrad on a scale of 0.5 mrad, and the same in rad
    mrad = limit_of("max", 3.0, max=2.0, scale=0.5)
    rad = limit_of("max", 0.003, "rad", max=0.002, scale=0.0005)
    assert (mrad.margin, rad.margin) == (1.0, pytest.approx(0.001))  # physical: in its own unit
    assert mrad.normalized == 2.0 and rad.normalized == pytest.approx(2.0)  # dimensionless
    assert mrad.satisfied is rad.satisfied is False
    # and the verdict is the physical comparison's, whatever the scale
    for scale in (1e-6, 1.0, 1e6):
        assert limit_of("max", 3.0, max=2.0, scale=scale).satisfied is False
        assert limit_of("max", 2.0, max=2.0, scale=scale).normalized == 0.0


def test_a_limit_at_zero_and_both_bounds_of_one_constraint() -> None:
    assert (limit_of("max", 0.0, max=0).normalized, limit_of("max", 0.0, max=0).satisfied) == (
        0.0,
        True,
    )
    assert limit_of("min", -1.0, min=0, scale=0.25).normalized == 4.0
    below, above = (limit_of(b, 0.0, min=1, max=3, scale=2) for b in ("min", "max"))
    assert (below.normalized, below.satisfied, above.normalized, above.satisfied) == (
        0.5,
        False,
        -1.5,
        True,
    )


def test_a_normalized_margin_beyond_a_float_is_none_and_near_zero_keeps_its_sign() -> None:
    assert limit_of("max", 1e308, max=-1e308, scale=1e-10).normalized is None  # stops a study
    # a violation of one part in 2**52 on a scale of 1e308 is nearer zero than any float: it is
    # the smallest positive one, never 0.0, which would read as satisfied
    violated = limit_of("max", 1.0 + 2**-52, max=1.0, scale=1e308)
    assert violated.satisfied is False and violated.normalized == math.ulp(0.0) > 0
    kept = limit_of("max", 1.0 - 2**-53, max=1.0, scale=1e308)
    assert kept.satisfied is True and kept.normalized == -math.ulp(0.0) < 0
