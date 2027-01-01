"""What the engine asks of the measurements that measure (:mod:`k4opt.execution.contract`)."""

from __future__ import annotations

import dataclasses
import re
from typing import Any

import pytest

from k4opt.errors import EvaluationContractError
from k4opt.execution._measure import declaration_of
from k4opt.execution.contract import check_entries
from k4opt.execution.spec import EvaluatorSpec, Reference
from k4opt.measurement import Events, Measurement, Results
from tests.support.specs import spec_of


class Reads(Measurement):
    events = Events("simulation")
    sizes = Results(follows=True)


class ReadsNothing(Measurement):
    pass


@pytest.mark.parametrize(
    ("cls", "given", "message"),
    [
        (
            ReadsNothing,
            {"roles": {"a": (Reference(evaluator="b"),)}},
            "remove inputs: from its entry",
        ),
        (Reads, {}, "has the inputs events, sizes; say what each reads under inputs: in its entry"),
    ],
)
def test_inputs_the_problem_names_otherwise_than_the_class_reads_them(
    doc: dict[str, Any], cls: type[Measurement], given: dict[str, Any], message: str
) -> None:
    declared = {"it": declaration_of(cls)}
    spec = dataclasses.replace(spec_of(doc), evaluators=(EvaluatorSpec("it", **given),))
    with pytest.raises(EvaluationContractError, match=re.escape(message)):
        check_entries(spec, declared, EvaluationContractError)
