"""An evaluator with what k4opt would give it, for a test that calls it itself."""

from __future__ import annotations

from typing import Any

from k4opt.evaluation import EvaluationRequest
from k4opt.evaluation.inputs import Given, give


def given(evaluator: Any, request: EvaluationRequest | None = None, running: bool = True) -> Any:
    """``evaluator`` with the inputs of ``request``, as in ``evaluate()``, or without ``running``
    as in ``check()``."""
    give(evaluator, Given(request or EvaluationRequest(), running=running))
    return evaluator


def request_of(evaluator: Any) -> EvaluationRequest:
    """The request k4opt made the instance ``evaluator`` for: more than an evaluator sees."""
    found: Given = vars(evaluator)["_k4opt_given"]
    return found.request
