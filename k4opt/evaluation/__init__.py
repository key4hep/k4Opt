"""Evaluation component: the contract between k4opt and whatever measures a candidate.

An evaluator, a subclass of :class:`Evaluator`, has its settings as attributes, receives an
:class:`EvaluationRequest` (the collections it reads, prepared input files) and returns
``{metric: value}``, or a :class:`Result` with diagnostics and artifacts as well. The contract
does not depend on a problem file, a geometry or the Key4hep stack, and does not prescribe stages.
Running evaluators and persisting results are not part of it;
:func:`load_evaluator` only turns ``FILE.py:Class`` into an evaluator class, of which k4opt
creates an instance for each candidate.
An :class:`EvaluationRecord` pairs one request and result with what the framework observed.
See https://key4hep.github.io/k4Opt/reference/evaluator-api/.

Typical use::

    from k4opt.evaluation import Evaluator

    class Constant(Evaluator):
        name = "demo.constant"
        version = "1"
        metrics = {"answer": "1"}

        def evaluate(self, request):
            return {"answer": 42}  # no `stage`: nothing runs first
"""

from k4opt.evaluation.base import Evaluator
from k4opt.evaluation.declaration import (
    Collection,
    Declaration,
    Metric,
    Role,
    check_class,
    collection_names,
    collections_stage,
    declared_artifacts,
    declared_collections,
    declared_labels,
    declared_roles,
    metric_units,
)
from k4opt.evaluation.edm4hep import (
    Event,
    available_collections,
    collection_types,
    count_events,
    ends_empty,
    read_collection,
    read_events,
)
from k4opt.evaluation.errors import (
    CandidateRejected,
    EvaluationContractError,
    EvaluationFailed,
    EvaluationInvalid,
    EvaluatorLoadError,
    FileUnread,
    ReaderUnavailable,
    Verdict,
)
from k4opt.evaluation.loader import load_evaluator
from k4opt.evaluation.models import (
    OUTPUT_NAME,
    Artifact,
    CandidateKey,
    EvaluationRecord,
    EvaluationRequest,
    EvaluationResult,
    Measurement,
    RoleInput,
    Scalar,
    Status,
)
from k4opt.evaluation.results import (
    Efficiency,
    Mean,
    Result,
    Returned,
    Value,
    conclude,
)
from k4opt.evaluation.settings import (
    Setting,
    SettingSpec,
    check_bound,
    declared_settings,
    given_settings,
)

__all__ = [
    "OUTPUT_NAME",
    "Artifact",
    "CandidateKey",
    "CandidateRejected",
    "Collection",
    "Declaration",
    "Efficiency",
    "EvaluationContractError",
    "EvaluationFailed",
    "EvaluationInvalid",
    "EvaluationRecord",
    "EvaluationRequest",
    "EvaluationResult",
    "Evaluator",
    "EvaluatorLoadError",
    "Event",
    "FileUnread",
    "Mean",
    "Measurement",
    "Metric",
    "ReaderUnavailable",
    "Result",
    "Returned",
    "Role",
    "RoleInput",
    "Scalar",
    "Setting",
    "SettingSpec",
    "Status",
    "Value",
    "Verdict",
    "available_collections",
    "check_bound",
    "check_class",
    "collection_names",
    "collection_types",
    "collections_stage",
    "conclude",
    "count_events",
    "declared_artifacts",
    "declared_collections",
    "declared_labels",
    "declared_roles",
    "declared_settings",
    "ends_empty",
    "given_settings",
    "load_evaluator",
    "metric_units",
    "read_collection",
    "read_events",
]
