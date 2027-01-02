"""A candidate's record read back and checked: :class:`CheckedRecord`.

:meth:`CheckedRecord.from_summary` reads a ``summary.json`` back once the record itself is checked
(:mod:`k4opt.record.read`), so any reader can check a record before trusting it, and reads back
each of its tasks with it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from k4opt.execution.results import Measurement, Status
from k4opt.execution.spec import MetricRef, ProblemSpec
from k4opt.frozen import FrozenMap
from k4opt.record.read import check_summary
from k4opt.record.results import RecordedTask, recorded_diagnostics, valid_measurements


@dataclass(frozen=True, slots=True)
class CheckedRecord:
    """A run record (``summary.json``) read back and checked against its problem, and what it
    holds: the one reading of a record (:meth:`from_summary`).

    ``status`` and ``message`` are the candidate's, and ``elapsed_seconds`` the wall time of the
    whole evaluation. ``tasks`` holds each task of its plan as it is read back
    (:class:`~k4opt.record.RecordedTask`), by label, in plan order: how it ended, its time and
    memory, and an evaluation's own measurements, whatever its status. :attr:`measurements` are
    those of the valid evaluations alone, and :attr:`diagnostics` the tasks that are not required
    and did not succeed. Nothing in it is mutable.
    """

    status: Status
    message: str | None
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
        """Read back a run record (``summary.json`` as read back), checked against ``spec``.

        The record's ``implementations`` must be those the problem binds, with its stages, and
        roles that fit what the problem gives each combined evaluator (every role and no
        other, one item unless it reads many, of evaluators that declare what it reads); its
        ``samples`` the problem's, each with the evaluations of the bindings that measure it, and
        its ``evaluations`` those of the bindings that measure the candidate, each of the
        implementation the problem binds it to, with the settings (``declared``) and collections the
        problem gives it, and for a combined evaluator the items each of its roles reads; a
        ``valid`` evaluation a role reads carries the metrics that role reads. The candidate's tasks
        are planned again from the problem: each must read what the plan says, be ``blocked``
        exactly when a task it reads did not succeed (by the tasks the plan makes it blocked by,
        with their message) and otherwise have run. Each file a task made is named by its reference
        (``gamma/simulation#events``) and by a path relative to the run directory, in the task's
        own directory: the output of a stage that ran and is ``done``, never hashed, and the
        artifacts of an evaluation, each hashed, those its implementation declares and, for a
        ``valid`` one, every one of them. Which tasks are ``required`` is recomputed from the
        evaluators the criteria of the record require (every evaluation without criteria); the
        candidate's status and message from its required tasks' (``failed`` before ``invalid``
        before ``valid``), and its ``diagnostics`` from the other tasks that did not succeed. The
        rules a live evaluation enforces are checked again: each value of the candidate is valid for
        its parameter and ``candidate_key`` is its key, an ``invalid`` or ``failed`` task has a
        message, a blocked evaluator measured nothing, and a measurement of a metric its
        implementation declares carries the declared unit. Every time it records is a number of
        seconds, and every peak memory a number of bytes. Raises
        :class:`~k4opt.record.RecordError` if the record is malformed or breaks one of those rules,
        was made for another problem (its definition differs other than in ``name``), or if its
        ``status``, ``message``, ``required`` or ``diagnostics`` disagree with the recomputation.
        """
        recorded = check_summary(spec, summary)
        return cls(recorded.status, recorded.message, recorded.tasks, recorded.elapsed_seconds)
