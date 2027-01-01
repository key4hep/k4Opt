"""One candidate of a problem file evaluated by a session of its own, for tests of what an
:class:`~k4opt.execution.EvaluationSession` does with one candidate."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from k4opt.evaluation import CandidateRejected
from k4opt.execution import EvaluationSession, RunOutcome
from k4opt.problem.candidate import parse_candidate, validate_candidate, with_defaults
from tests.support.problems import statistics


def evaluate_alone(
    problem: Path,
    assignments: Sequence[str],
    output: Path,
    *,
    implementations: Mapping[str, Any],
    events: int | Mapping[str, int] | None = None,
    inputs: Sequence[str] = (),
    reuse: Sequence[Path] = (),
    replicate: int = 0,
    warn: Callable[[str], None] | None = None,
    **changes: Any,
) -> RunOutcome:
    """The candidate of the ``NAME=VALUE`` strings ``assignments``, with the problem's defaults for
    the rest, evaluated into ``output`` on ``events`` of each sample. ``inputs`` are
    ``SAMPLE/STAGE=FILE`` strings, ``warn`` is told the warnings and the notice of the session, and
    ``changes`` are options of :meth:`EvaluationSession.open <k4opt.execution.EvaluationSession>`.
    """
    given = dict(each.split("=", 1) for each in inputs) or None
    with EvaluationSession.open(problem, implementations, inputs=given, **changes) as session:
        session.reuse(reuse)
        values = parse_candidate(session.spec, assignments)
        complete = with_defaults(session.spec, values, session.defaults, session.unsettled)
        checked, _ = validate_candidate(session.spec, complete)
        for message in filter(None, (*session.warnings, session.notice())):
            if warn is not None:
                warn(message)
        outcome = session.evaluate(
            checked, output, statistics(session.spec, events), replicate=replicate
        )
        if not isinstance(outcome, RunOutcome):
            raise CandidateRejected(str(outcome))
        return outcome
