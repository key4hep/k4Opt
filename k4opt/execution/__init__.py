"""Execution component: candidates of a problem, evaluated end to end.

An :class:`EvaluationSession` loads a problem file once and binds the evaluator implementations
to it, given as classes of which every candidate gets new instances. It evaluates each candidate
(:meth:`~EvaluationSession.evaluate`, or several at once with
:meth:`~EvaluationSession.evaluate_each` and :class:`RunRequest`) into a new run directory: the
candidate's geometry is materialized, each pipeline stage of each sample runs once (ddsim) and
each evaluation measures its sample, or the candidate. The tasks of candidates run in this
process or in worker processes, as the scheduler gives them slots; what each candidate's
evaluation found is published as its ``summary.json`` (:mod:`k4opt.record`), judged against the
objectives and constraints (:class:`RunOutcome`). It knows no optimizer: whatever proposes
candidates, a person, a study or an optimization library, calls it the same way, and gives each
candidate the statistics it is evaluated with (:class:`~k4opt.problem.Statistics`: how many events
of each sample, from which seed), which the session never holds itself. See
https://key4hep.github.io/k4Opt/guides/large-studies/.

Typical use::

    from k4opt.execution import EvaluationSession
    from k4opt.problem import Statistics

    session = EvaluationSession.open("problem.yaml", [MyEvaluator])  # the class
    statistics = Statistics(seed=42, events={"gamma_10gev": 1000})
    outcome = session.evaluate({"ecal_cell_size": 7.0}, "runs/7mm", statistics)
    outcome.assessment.feasible  # True, False or None (not assessed)
"""

from k4opt.execution._binding import (
    Implementations,
    check_evaluators,
    implementations_of,
    named_by_settings,
    named_files,
)
from k4opt.execution._drive import WAIT, Activity, StageCount, Wait
from k4opt.execution._preflight import Rejected
from k4opt.execution._publish import RunOutcome
from k4opt.execution._session import Evaluations, EvaluationSession, RunRequest, check_ready
from k4opt.execution._stages import Resolved
from k4opt.execution._where import Workers, launched_with
from k4opt.execution.errors import ProvenanceError, RunError

__all__ = [
    "WAIT",
    "Activity",
    "EvaluationSession",
    "Evaluations",
    "Implementations",
    "ProvenanceError",
    "Rejected",
    "Resolved",
    "RunError",
    "RunOutcome",
    "RunRequest",
    "StageCount",
    "Wait",
    "Workers",
    "check_evaluators",
    "check_ready",
    "implementations_of",
    "launched_with",
    "named_by_settings",
    "named_files",
]
