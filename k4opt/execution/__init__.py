"""Execution component: the candidates of a study, evaluated end to end.

An :class:`EvaluationSession` opens the engine's model of a study
(:class:`~k4opt.execution.spec.ProblemSpec`, which :mod:`k4opt.run` builds of a checked study)
once and binds the measurement classes it names to it, of which
every measurement of a candidate gets a new instance. It evaluates candidates (:meth:
`~EvaluationSession.evaluate_each`, each a :class:`RunRequest`), each into a new run directory: the
candidate's geometry is materialized, each pipeline stage of each sample runs once (ddsim) and each
measurement measures what its inputs read, into its artifact :data:`RESULT`. The tasks of candidates
run in this process or in worker processes, as the scheduler gives them slots; what each candidate's
evaluation found is published as its ``summary.json`` (:mod:`k4opt.record`, :class:`RunOutcome`).
It knows no optimizer: whatever proposes candidates calls it the same way, and gives each
candidate the statistics it is evaluated with (:class:`~k4opt.execution.statistics.Statistics`: how
many events of each sample, from which seed), which the session never holds itself. See
https://key4hep.github.io/k4Opt/guides/large-studies/.

Typical use::

    from k4opt.execution import EvaluationSession, RunRequest
    from k4opt.execution.statistics import Statistics

    statistics = Statistics(seed=42, events={"gamma_10gev": 1000})
    with EvaluationSession.open(spec, root=".") as session:
        request = RunRequest({"ecal_cell_size": 7.0}, "runs/7mm", statistics)
        with session.evaluate_each([request]) as evaluations:
            for request, outcome in evaluations:
                print(outcome)

The engine's model (:mod:`~k4opt.execution.spec`, :mod:`~k4opt.execution.stages`,
:mod:`~k4opt.execution.statistics`, :mod:`~k4opt.execution.tasks`,
:mod:`~k4opt.execution.results`, :mod:`~k4opt.execution.candidate`,
:mod:`~k4opt.execution.contract`, :mod:`~k4opt.execution.resolve`,
:mod:`~k4opt.execution.errors`) imports nothing of the engine, and neither does importing this
package: the names below are loaded when first asked for, so that what reads records may use the
model.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from k4opt.execution._drive import WAIT, Activity, StageCount, Wait
    from k4opt.execution._measure import RESULT
    from k4opt.execution._preflight import Rejected
    from k4opt.execution._publish import RunOutcome
    from k4opt.execution._session import EvaluationSession, RunRequest
    from k4opt.execution._where import Workers, launched_with
    from k4opt.execution.errors import ProvenanceError, RunError

_WHERE = {
    "WAIT": "_drive",
    "Activity": "_drive",
    "StageCount": "_drive",
    "Wait": "_drive",
    "RESULT": "_measure",
    "Rejected": "_preflight",
    "RunOutcome": "_publish",
    "EvaluationSession": "_session",
    "RunRequest": "_session",
    "Workers": "_where",
    "launched_with": "_where",
    "ProvenanceError": "errors",
    "RunError": "errors",
}


def __getattr__(name: str) -> object:
    if name not in _WHERE:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(importlib.import_module(f"{__name__}.{_WHERE[name]}"), name)


def __dir__() -> list[str]:
    return sorted({*globals(), *_WHERE})


__all__ = [
    "RESULT",
    "WAIT",
    "Activity",
    "EvaluationSession",
    "ProvenanceError",
    "Rejected",
    "RunError",
    "RunOutcome",
    "RunRequest",
    "StageCount",
    "Wait",
    "Workers",
    "launched_with",
]
