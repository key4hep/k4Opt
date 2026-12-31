"""One candidate evaluated by a session, for tests of what an
:class:`~k4opt.execution.EvaluationSession` does with one candidate."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from k4opt.evaluation import CandidateRejected, Scalar
from k4opt.execution import Activity, EvaluationSession, Rejected, RunOutcome, RunRequest
from k4opt.frozen import Json
from k4opt.problem import Statistics
from k4opt.problem.candidate import parse_candidate, validate_candidate, with_defaults
from k4opt.problem.plan import Judging
from tests.support.problems import statistics


def evaluate_in(
    session: EvaluationSession,
    candidate: Mapping[str, Scalar],
    output: str | Path,
    statistics: Statistics,
    *,
    run: Mapping[str, Json] | None = None,
    judging: Judging | None = None,
    activity: Callable[[Activity], None] | None = None,
) -> RunOutcome | Rejected:
    """``candidate`` evaluated by ``session`` into ``output`` with ``statistics``, alone
    (:meth:`~k4opt.execution.EvaluationSession.evaluate_each` of one request): its outcome, or
    what stopped it, raised."""
    request = RunRequest(candidate, output, statistics, run, judging)
    with session.evaluate_each([request], activity=activity) as evaluations:
        for _, result in evaluations:
            if isinstance(result, Exception):
                raise result
            return result
    raise AssertionError("the candidate was never evaluated")


def evaluate_alone(
    problem: Path,
    assignments: Sequence[str],
    output: Path,
    *,
    implementations: Mapping[str, Any],
    events: int | Mapping[str, int] | None = None,
    reuse: Sequence[Path] = (),
    warn: Callable[[str], None] | None = None,
    **changes: Any,
) -> RunOutcome:
    """The candidate of the ``NAME=VALUE`` strings ``assignments``, with the problem's defaults for
    the rest, evaluated into ``output`` on ``events`` of each sample. ``warn`` is told the warnings
    of the session, and ``changes`` are options of
    :meth:`EvaluationSession.open <k4opt.execution.EvaluationSession>`."""
    with EvaluationSession.open(problem, implementations, **changes) as session:
        session.reuse(reuse)
        values = parse_candidate(session.spec, assignments)
        complete = with_defaults(session.spec, values, session.defaults, session.unsettled)
        checked, _ = validate_candidate(session.spec, complete)
        for message in session.warnings:
            if warn is not None:
                warn(message)
        outcome = evaluate_in(session, checked, output, statistics(session.spec, events))
        if not isinstance(outcome, RunOutcome):
            raise CandidateRejected(str(outcome))
        return outcome
