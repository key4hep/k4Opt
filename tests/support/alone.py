"""One candidate evaluated by a session, for tests of what an
:class:`~k4opt.execution.EvaluationSession` does with one candidate."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from k4opt.errors import CandidateRejected
from k4opt.execution import Activity, EvaluationSession, Rejected, RunOutcome, RunRequest
from k4opt.execution.results import Scalar
from k4opt.execution.statistics import Statistics
from k4opt.execution.tasks import Judging
from k4opt.frozen import Json
from tests.support.problems import statistics
from tests.support.specs import open_spec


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
    candidate: Mapping[str, Scalar],
    output: Path,
    *,
    events: int | Mapping[str, int] | None = None,
    reuse: Sequence[Path] = (),
    warn: Callable[[str], None] | None = None,
    **changes: Any,
) -> RunOutcome:
    """``candidate`` of the problem file ``problem`` evaluated into ``output`` on ``events`` of
    each sample. ``warn`` is told the warnings of the session, and ``changes`` are options of
    :func:`~tests.support.specs.open_spec`."""
    with open_spec(problem, **changes) as session:
        session.reuse(reuse)
        for message in session.warnings:
            if warn is not None:
                warn(message)
        outcome = evaluate_in(session, candidate, output, statistics(session.spec, events))
        if not isinstance(outcome, RunOutcome):
            raise CandidateRejected(str(outcome))
        return outcome


def written(outcome: RunOutcome) -> dict[str, Any]:
    """The record (``summary.json``) of ``outcome`` as it is on disk: what the session gave back,
    with the candidate's status and, unless it is valid, a message."""
    summary: dict[str, Any] = json.loads(outcome.summary_path.read_text(encoding="utf-8"))
    assert summary == json.loads(json.dumps(outcome.summary))
    assert summary["status"] == outcome.candidate.status
    assert (summary["message"] is None) == (summary["status"] == "valid")
    return summary
