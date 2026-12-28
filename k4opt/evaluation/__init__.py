"""Evaluation component: the contract between k4opt and whatever measures a candidate.

An evaluator, a subclass of :class:`Evaluator`, has its inputs and settings as attributes and
returns ``{metric: value}``, or a :class:`Result` with diagnostics and artifacts as well. The
contract does not depend on a problem file, a geometry or the Key4hep stack. Running evaluators and
persisting results are not part of it; :func:`load_evaluator` only turns ``FILE.py:Class`` into an
evaluator class, of which k4opt creates an instance for each evaluation, with its inputs and
settings. An :class:`EvaluationRecord` pairs one request and result with what the framework
observed. See https://key4hep.github.io/k4Opt/reference/evaluator-api/.

Typical use::

    from k4opt.evaluation import Evaluator

    class Constant(Evaluator):
        metrics = {"answer": "1"}

        def evaluate(self):
            return {"answer": 42}  # no inputs: nothing runs first
"""

from k4opt.evaluation._measure import measure
from k4opt.evaluation.base import Evaluator
from k4opt.evaluation.declaration import (
    Declaration,
    check_class,
    collection_names,
    declared_artifacts,
    declared_collections,
    declared_inputs,
    declared_roles,
    declared_stage,
    metric_units,
)
from k4opt.evaluation.definition import define
from k4opt.evaluation.description import (
    Description,
    DescriptionError,
    description_of,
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
from k4opt.evaluation.inputs import (
    Collection,
    Evaluation,
    Events,
    Geometry,
    Given,
    Results,
    Role,
    Sample,
    give,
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
    "Description",
    "DescriptionError",
    "Efficiency",
    "Evaluation",
    "EvaluationContractError",
    "EvaluationFailed",
    "EvaluationInvalid",
    "EvaluationRecord",
    "EvaluationRequest",
    "EvaluationResult",
    "Evaluator",
    "EvaluatorLoadError",
    "Event",
    "Events",
    "FileUnread",
    "Geometry",
    "Given",
    "Mean",
    "Measurement",
    "ReaderUnavailable",
    "Result",
    "Results",
    "Returned",
    "Role",
    "RoleInput",
    "Sample",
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
    "conclude",
    "count_events",
    "declared_artifacts",
    "declared_collections",
    "declared_inputs",
    "declared_roles",
    "declared_settings",
    "declared_stage",
    "define",
    "description_of",
    "ends_empty",
    "give",
    "given_settings",
    "load_evaluator",
    "measure",
    "metric_units",
    "read_collection",
    "read_events",
]
