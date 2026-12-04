"""The assessment of a candidate: its objective values, its constraints judged, its feasibility.

It depends on no optimizer: an optimizer, a dashboard and a person read the same judgment. It is
written into ``summary.json``, and :meth:`CheckedRecord.from_summary` recomputes it from the
record's raw measurements once the record itself is checked (:mod:`k4opt.record.read`), so
any reader can check a record before trusting it, and reads back each of its tasks with it.

A constraint is judged on the central value of its metric: ``max`` is satisfied when the value is
at most the limit, ``min`` when it is at least the limit, both inclusive. The uncertainty is
recorded next to the value but not used. Only a ``valid`` evaluation is judged, and only one
that represents its candidate is called feasible or not.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction
from typing import Literal

from k4opt.evaluation import Measurement, Status
from k4opt.frozen import FrozenMap
from k4opt.problem.models import (
    Constraint,
    Criteria,
    Direction,
    MetricRef,
    Objective,
    ProblemSpec,
)
from k4opt.record.errors import RecordError
from k4opt.record.read import _Lookup, _plain, check_summary
from k4opt.record.results import (
    CandidateRecord,
    RecordedTask,
    measured,
    recorded_diagnostics,
    valid_measurements,
)

type Bound = Literal["min", "max"]

_BOUNDS: tuple[Bound, ...] = ("min", "max")


@dataclass(frozen=True, slots=True)
class ObjectiveValue:
    """The value of one objective for a candidate: its metric, its direction and the measurement
    of that metric by the evaluator the objective names, on its ``sample`` (``None`` for an
    evaluator that measures the candidate), with its unit and uncertainty."""

    evaluator: str
    stage: str
    metric: str
    direction: Direction
    value: int | float
    unit: str | None = None
    uncertainty: int | float | None = None
    sample: str | None = None

    @property
    def ref(self) -> MetricRef:
        return MetricRef(self.evaluator, self.stage, self.metric, self.sample)

    @property
    def label(self) -> str:
        """``[sample/]evaluator/stage/metric``, as the optimizer and the exports name the
        objective."""
        return self.ref.label

    def to_dict(self) -> dict[str, object]:
        return {
            "evaluator": self.evaluator,
            "sample": self.sample,
            "stage": self.stage,
            "metric": self.metric,
            "direction": self.direction,
            "value": self.value,
            "unit": self.unit,
            "uncertainty": self.uncertainty,
        }


@dataclass(frozen=True, slots=True)
class Limit:
    """One bound of a constraint, and how the candidate's measurement compares with it.

    ``evaluator``, ``stage`` and ``metric`` name the metric the constraint limits, and ``sample``
    the sample it is measured on (``None`` for an evaluator that measures the candidate).
    ``limit`` is
    the bound as the problem declares it, and ``unit`` the unit of the measurement (the
    constraint's own when there is no measurement). ``margin`` is ``value - max`` or
    ``min - value`` in that unit, zero or below when the limit is ``satisfied``: equality
    satisfies it, with margin 0. ``scale`` is the constraint's characteristic size of the metric
    (1 where it gives none), and ``normalized`` the margin in units of it, ``margin / scale``:
    dimensionless, what an optimizer is told, so that limits on metrics of different units add up
    meaningfully. Both are computed exactly and rounded once to the nearest float, so their sign
    is always that of the exact comparison: a value nearer zero than any float is the smallest
    float of its sign, never zero. Each is ``None`` if it does not fit in a float, while
    ``satisfied`` stays exact. ``value``, its ``uncertainty`` (recorded, not used), ``margin``,
    ``normalized`` and ``satisfied`` are ``None`` when the evaluation is not ``valid``.
    """

    evaluator: str
    stage: str
    metric: str
    bound: Bound
    limit: int | float
    unit: str | None = None
    value: int | float | None = None
    uncertainty: int | float | None = None
    margin: float | None = None
    satisfied: bool | None = None
    sample: str | None = None
    scale: int | float = 1
    normalized: float | None = None

    @property
    def ref(self) -> MetricRef:
        return MetricRef(self.evaluator, self.stage, self.metric, self.sample)

    @property
    def label(self) -> str:
        """``[sample/]evaluator/stage/metric`` of the metric it limits."""
        return self.ref.label

    @property
    def name(self) -> str:
        """``[sample/]evaluator/stage/metric:bound``, such as
        ``gamma/calo.photon/simulation/ecal_barrel.angular_residual:max``; unique within a
        problem."""
        return f"{self.label}:{self.bound}"

    def to_dict(self) -> dict[str, object]:
        return {
            "evaluator": self.evaluator,
            "sample": self.sample,
            "stage": self.stage,
            "metric": self.metric,
            "bound": self.bound,
            "limit": self.limit,
            "unit": self.unit,
            "value": self.value,
            "uncertainty": self.uncertainty,
            "margin": self.margin,
            "scale": self.scale,
            "normalized": self.normalized,
            "satisfied": self.satisfied,
        }


@dataclass(frozen=True, slots=True)
class Assessment:
    """An evaluation judged against the problem's objectives and constraints.

    ``objectives`` holds the value of each objective (:class:`ObjectiveValue`), in the problem's
    order, and is ``None`` unless the evaluation is ``valid``: there is never a partial vector.
    ``limits`` holds a :class:`Limit` for each bound of each constraint, in the problem's order
    (``min`` before ``max``). ``feasible`` is ``True`` when every limit is satisfied (so also
    without constraints), ``False`` when one is not, and ``None`` when the candidate is not
    assessed: its evaluation is ``invalid`` or ``failed``, or a supplied stage was not made from it
    (``represents_candidate`` is false), in which case the objectives and limits are still given as
    measured.
    """

    objectives: tuple[ObjectiveValue, ...] | None
    limits: tuple[Limit, ...] = ()
    feasible: bool | None = None

    def to_dict(self) -> dict[str, object]:
        """Plain JSON-compatible data, as ``summary.json`` holds it under ``assessment``."""
        objectives = self.objectives
        return {
            "feasible": self.feasible,
            "objectives": None if objectives is None else [o.to_dict() for o in objectives],
            "limits": [limit.to_dict() for limit in self.limits],
        }


@dataclass(frozen=True, slots=True)
class CheckedRecord:
    """A run record (``summary.json``) read back and checked against its problem, and what it
    holds: the one reading of a record (:meth:`from_summary`).

    ``status`` and ``message`` are the candidate's, ``represents_candidate`` whether the record
    may count as an evaluation of its candidate (``False`` when a required stage was supplied as a
    file, which was not made from it: its ``assessment`` then has ``feasible`` ``None``, whatever
    its status), ``assessment`` its judgment against the objectives and constraints of the level it
    was made for, recomputed from its measurements, and ``elapsed_seconds`` the wall time of the
    whole evaluation. ``tasks`` holds each task of its plan as it is read back
    (:class:`~k4opt.record.RecordedTask`), by label, in plan order: how it ended, its time and
    memory, and an evaluation's own measurements, whatever its status. :attr:`measurements` are
    those of the valid evaluations alone, and :attr:`diagnostics` the tasks that are not required
    and did not succeed. Nothing in it is mutable.
    """

    status: Status
    message: str | None
    represents_candidate: bool
    assessment: Assessment | None  # none for a standalone evaluation: no criteria judge it
    tasks: Mapping[str, RecordedTask]
    elapsed_seconds: float | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "tasks", FrozenMap(self.tasks))

    @property
    def measurements(self) -> Mapping[MetricRef, Measurement]:
        """Every measurement of each ``valid`` evaluation, by the reference of its metric
        (:func:`~k4opt.record.results.valid_measurements`)."""
        return valid_measurements(self.tasks)

    @property
    def diagnostics(self) -> tuple[RecordedTask, ...]:
        """Each task that is not required and did not succeed, in plan order."""
        return recorded_diagnostics(self.tasks)

    @classmethod
    def from_summary(cls, spec: ProblemSpec, summary: Mapping[str, object]) -> CheckedRecord:
        """Read back a run record (``summary.json`` as read back), checked against ``spec``, with
        its assessment recomputed from its measurements by the criteria it records (none for a
        standalone evaluation, whose record has no ``criteria``).

        The record's ``implementations`` must be those the problem binds, with its versions and
        stages, and roles that fit what the problem gives each combined evaluator (every role and no
        other, one item unless it reads many, of evaluators that declare what it reads); its
        ``samples`` the problem's, each with the evaluations of the bindings that measure it, and
        its ``evaluations`` those of the bindings that measure the candidate, each of the
        implementation the problem binds it to, with the settings (``declared``) and collections the
        problem gives it, and for a combined evaluator the items each of its roles reads; a
        ``valid`` evaluation a role reads carries the metrics that role reads. The candidate's tasks
        are planned again from the problem and the stages the record says were ``supplied``: each
        must read what the plan says, be ``blocked`` exactly when a task it reads did not succeed
        (by the tasks the plan makes it blocked by, with their message) and otherwise have run. Each
        file a task made is named by its reference (``gamma/simulation#events``) and by a path
        relative to the run directory, in the task's own directory: the output of a stage that ran
        and is ``done``, never hashed, and the artifacts of an evaluation, each hashed, those its
        implementation declares and, for a ``valid`` one, every one of them. Which tasks are
        ``required`` is recomputed from the criteria the record was judged by (every evaluation
        without criteria) and the problem's required evaluators; the candidate's status and message
        from its required tasks' (``failed`` before ``invalid`` before ``valid``), its
        ``diagnostics`` from the other tasks that did not succeed, and whether it represents its
        candidate from the required stages supplied. Each objective and constraint value is taken
        from the own measurements of the evaluation it names, if that evaluation is ``valid``. The
        rules a live evaluation enforces are checked again: each value of the candidate is valid for
        its parameter and ``candidate_key`` is its key, an ``invalid`` or ``failed`` task has a
        message, a blocked evaluator measured nothing, a measurement of a metric its implementation
        declares carries the declared unit, a binding whose implementation declares metrics declares
        those named of it, and a constraint's unit is that of its metric. Every time it records is a
        number of seconds, and every peak memory a
        number of bytes. Raises :class:`~k4opt.record.RecordError` if the record is malformed or
        breaks one of those rules, was made for another problem (its definition differs other than
        in ``name``), or if its ``status``, ``message``, ``required``, ``diagnostics``,
        ``represents_candidate``, ``metrics`` or ``assessment`` disagree with the recomputation.
        """
        recorded = check_summary(spec, summary)
        tasks = recorded.tasks
        assessment = (
            None
            if recorded.criteria is None
            else judge_tasks(recorded.criteria, recorded.status, recorded.represents, tasks)
        )
        expected = None if assessment is None else _plain(assessment.to_dict())
        if summary.get("assessment") != expected:
            raise RecordError(
                "its assessment is not the one its measurements give: "
                f"recorded {summary.get('assessment')!r}, recomputed {expected!r}"
            )
        return cls(
            recorded.status,
            recorded.message,
            recorded.represents,
            assessment,
            tasks,
            recorded.elapsed_seconds,
        )


def assess(criteria: Criteria, candidate: CandidateRecord) -> Assessment:
    """The assessment of a candidate just evaluated, with the ``criteria`` of the level it was
    evaluated for (:meth:`~k4opt.problem.ProblemSpec.criteria`)."""
    return _judge(criteria, candidate.status, candidate.represents_candidate, candidate.value)


def judge_tasks(
    criteria: Criteria, status: Status, represents: bool, tasks: Mapping[str, RecordedTask]
) -> Assessment:
    """The assessment of a candidate whose tasks read back as ``tasks`` (by label), with the
    ``criteria`` of the level it was evaluated for: each objective and constraint value taken from
    the evaluation it names, if that is valid (:func:`~k4opt.record.results.measured`). The one
    judgment of a record (:meth:`CheckedRecord.from_summary`) and of a study's JSON form; raises
    :class:`~k4opt.record.RecordError` for a ``valid`` candidate whose evaluation lacks one."""
    return _judge(criteria, status, represents, lambda ref: measured(tasks, ref))


def _judge(criteria: Criteria, status: Status, represents: bool, value: _Lookup) -> Assessment:
    """The one way an assessment is made, live or from a record: ``value(ref)`` is the
    measurement of an objective or constraint metric of ``criteria`` by the binding that ``ref``
    names."""
    bounds = [
        (constraint, bound)
        for constraint in criteria.constraints
        for bound in _BOUNDS
        if getattr(constraint, bound) is not None
    ]
    if status is not Status.VALID:
        return Assessment(None, tuple(judge_limit(c, bound, None) for c, bound in bounds), None)
    objectives = tuple(_objective(o, _required(value, o.ref)) for o in criteria.objectives)
    limits = tuple(judge_limit(c, b, _required(value, c.ref)) for c, b in bounds)
    feasible = all(limit.satisfied for limit in limits) if represents else None
    return Assessment(objectives, limits, feasible)


def _required(value: _Lookup, ref: MetricRef) -> Measurement:
    measurement = value(ref)
    if measurement is None:  # a valid result carries every metric named of it (_check_result)
        raise RecordError(f"a valid evaluation has no value of {ref.label}")
    return measurement


def _objective(objective: Objective, m: Measurement) -> ObjectiveValue:
    return ObjectiveValue(
        objective.evaluator,
        objective.stage,
        objective.metric,
        objective.direction,
        m.value,
        m.unit,
        m.uncertainty,
        objective.sample,
    )


def judge_limit(constraint: Constraint, bound: Bound, measurement: Measurement | None) -> Limit:
    """The ``bound`` of ``constraint`` judged on ``measurement`` (``None``: not judged, as for an
    evaluation that is not ``valid``): the one way a limit is judged, live, from a record, and
    from the JSON form of a study (:meth:`k4opt.optimization.StudyResults.from_dict`)."""
    limit = constraint.min if bound == "min" else constraint.max
    assert limit is not None
    ref = (constraint.evaluator, constraint.stage, constraint.metric)
    scale = 1 if constraint.scale is None else constraint.scale
    if measurement is None:
        return Limit(*ref, bound, limit, constraint.unit, sample=constraint.sample, scale=scale)
    # exact: Fraction holds every float and int, and float() rounds each quotient once
    excess = Fraction(measurement.value) - Fraction(limit)
    if bound == "min":
        excess = -excess
    return Limit(
        *ref,
        bound,
        limit,
        measurement.unit,
        measurement.value,
        measurement.uncertainty,
        _float(excess),
        excess <= 0,
        constraint.sample,
        scale,
        _float(excess / Fraction(scale)),
    )


def _float(exact: Fraction) -> float | None:
    """``exact`` rounded once to the nearest float, keeping its sign: a nonzero value nearer zero
    than any float is the smallest float of its sign, never zero (a violation told as 0 would read
    as satisfied); ``None`` beyond the range of a float."""
    try:
        rounded = float(exact)
    except OverflowError:
        return None
    if rounded == 0 and exact != 0:
        return math.copysign(math.ulp(0.0), exact)
    return rounded
