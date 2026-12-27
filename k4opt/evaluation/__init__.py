"""Evaluation component: the contract between k4opt and whatever measures a candidate.

An evaluator (a subclass of :class:`Evaluator`, or anything with ``name``, ``version`` and
``evaluate``) receives an :class:`EvaluationRequest` (candidate values, settings, the
collections it reads, prepared input files) and returns an :class:`EvaluationResult` (a
status, zero or more :class:`Measurement` objects, named artifacts), or just
``{metric: value}``. The contract does
not depend on a problem file, a geometry or the Key4hep stack, and does not prescribe stages.
Running evaluators, looking them up by the name in ``problem.yaml`` and persisting results are
not part of it;
:func:`load_evaluator` only turns ``FILE.py:Class`` into an evaluator class, of which k4opt
creates an instance for each candidate.
An :class:`EvaluationRecord` pairs one request and result with what the framework observed.
See https://key4hep.github.io/k4Opt/reference/evaluator-api/.

Typical use::

    from k4opt.evaluation import Evaluator

    class Constant(Evaluator):
        name = "demo.constant"
        version = "1"

        def evaluate(self, request):
            # no `stage`: nothing runs first, so the metric names its stage itself
            return {("analysis", "answer"): 42}
"""

from k4opt.evaluation.base import Evaluator, result_from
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
)
from k4opt.evaluation.loader import load_evaluator
from k4opt.evaluation.models import (
    ARTIFACT_NAME,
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
from k4opt.evaluation.protocol import EvaluatorProtocol
from k4opt.evaluation.settings import (
    Quantity,
    Setting,
    check_bound,
    check_settings,
    declared_settings,
    with_defaults,
)

__all__ = [
    "ARTIFACT_NAME",
    "Artifact",
    "CandidateKey",
    "CandidateRejected",
    "Collection",
    "Declaration",
    "EvaluationContractError",
    "EvaluationFailed",
    "EvaluationInvalid",
    "EvaluationRecord",
    "EvaluationRequest",
    "EvaluationResult",
    "Evaluator",
    "EvaluatorLoadError",
    "EvaluatorProtocol",
    "Event",
    "FileUnread",
    "Measurement",
    "Metric",
    "Quantity",
    "ReaderUnavailable",
    "Role",
    "RoleInput",
    "Scalar",
    "Setting",
    "Status",
    "available_collections",
    "check_bound",
    "check_class",
    "check_settings",
    "collection_names",
    "collection_types",
    "collections_stage",
    "count_events",
    "declared_artifacts",
    "declared_collections",
    "declared_labels",
    "declared_roles",
    "declared_settings",
    "ends_empty",
    "load_evaluator",
    "metric_units",
    "read_collection",
    "read_events",
    "result_from",
    "with_defaults",
]
