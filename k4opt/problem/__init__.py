"""Problem component: what is executed for the candidates of a study, as one plain document.

People write studies (:mod:`k4opt.study`); :mod:`k4opt.run.problem` makes this document of one, and
:class:`k4opt.execution.EvaluationSession` runs its candidates.

Reads and strictly validates a ``k4opt.problem/v1alpha1`` document into immutable,
typed models: the parameters (each of a kind, with an optional reference value, ``default``, and
the destinations its value is written into: an attribute of the geometry, an option of a stage, a
value in a file of a stage, a setting of an evaluator), the named ``samples`` a candidate is
measured on (each with its pipeline stages, each stage run by an executor, or a generation file),
and the ``evaluators`` (bindings of evaluator implementations, keyed by binding, each measuring
its samples or the candidate, or combining the evaluations of several samples by role,
:class:`Reference`). What to optimize of a problem is no part of it: the
search domains (:class:`Domain`, :mod:`k4opt.problem.domains`) and the objectives and constraints,
each on a metric of one evaluation (:class:`MetricRef`), read against a problem by
:func:`k4opt.problem.config.objectives_of` and :func:`~k4opt.problem.config.constraints_of`.
Every relative path it names is relative to its workspace root (:mod:`k4opt.workspace`).
``load_problem`` also resolves the geometry and every geometry destination in the active k4geo
tree (``$K4GEO``); ``read_problem`` and ``parse_problem`` (of a decoded document) only validate,
and need no geometry. Evaluators and
metrics are not checked.

Typical use::

    from k4opt.problem import load_problem

    problem = load_problem("problem.yaml")
    print(problem.parameters[0].default, problem.parameters[0].targets, problem.bindings)
    data = problem.to_dict()  # plain JSON-compatible data

Candidates of a problem are evaluated by :class:`k4opt.execution.EvaluationSession`, and what
their records say is read back by :mod:`k4opt.record`.
"""

from k4opt.problem._scans import scanned, settings_of
from k4opt.problem.config import load_problem, parse_problem, read_problem, resolve_problem
from k4opt.problem.errors import CandidateError, ProblemConfigError
from k4opt.problem.models import (
    SCHEMA_VERSION,
    Constraint,
    Criteria,
    Destination,
    Domain,
    EvaluatorSpec,
    FileDestination,
    GeometryChange,
    GeometryDestination,
    MetricRef,
    Objective,
    Parameter,
    ProblemSpec,
    Reference,
    Sample,
    SettingDestination,
    Stage,
    StageDestination,
)
from k4opt.problem.stages import default_executor
from k4opt.problem.statistics import Statistics, events_of

__all__ = [
    "SCHEMA_VERSION",
    "CandidateError",
    "Constraint",
    "Criteria",
    "Destination",
    "Domain",
    "EvaluatorSpec",
    "FileDestination",
    "GeometryChange",
    "GeometryDestination",
    "MetricRef",
    "Objective",
    "Parameter",
    "ProblemConfigError",
    "ProblemSpec",
    "Reference",
    "Sample",
    "SettingDestination",
    "Stage",
    "StageDestination",
    "Statistics",
    "default_executor",
    "events_of",
    "load_problem",
    "parse_problem",
    "read_problem",
    "resolve_problem",
    "scanned",
    "settings_of",
]
