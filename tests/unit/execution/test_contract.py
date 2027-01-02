"""What a problem asks of the measurements that measure it, refused with the same words live and
from a record (:mod:`k4opt.execution.contract`)."""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.errors import EvaluationContractError
from k4opt.execution._measure import declaration_of
from k4opt.execution.contract import check_entries
from k4opt.execution.spec import Criteria, EvaluatorSpec, Reference
from k4opt.execution.tasks import Judging
from k4opt.measurement import Events, Measurement, Results
from tests.support.geometry import MINI_COMPACT, MINI_GEO
from tests.support.measurements import beside
from tests.support.specs import spec_of

RADIUS = "radius"
JUDGING = Judging(Criteria(("test.echo",)))  # the echo, required
ECHOED = "evaluations/test.echo"  # the work of the test.echo binding in a record


@pytest.fixture(autouse=True)
def mini_k4geo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("K4GEO", str(MINI_GEO))


def problem(tmp_path: Path, echo: dict[str, Any]) -> Path:
    """The radius as the parameter, ``echo`` the entry of ``test.echo``, its only evaluation."""
    data = {
        "name": "contract",
        "geometry": MINI_COMPACT,
        "parameters": {
            RADIUS: {
                "targets": {"geometry": "InnerTracker_Barrel_radius_1"},
                "type": "continuous",
                "unit": "mm",
            }
        },
        "evaluators": {"test.echo": echo},
    }
    path = tmp_path / "problem.yaml"
    path.write_text(yaml.safe_dump(data))
    beside(tmp_path)
    return path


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
        (
            Reads,
            {"stage": "simulation", "samples": ("gamma",)},
            "say what each reads under inputs: in its entry, instead of stage: and samples:",
        ),
        (ReadsNothing, {"stage": "simulation"}, "it reads no stage; remove stage: simulation"),
    ],
)
def test_inputs_the_problem_names_otherwise_than_the_class_reads_them(
    doc: dict[str, Any], cls: type[Measurement], given: dict[str, Any], message: str
) -> None:
    declared = {"it": declaration_of(cls)}
    spec = dataclasses.replace(spec_of(doc), evaluators=(EvaluatorSpec("it", **given),))
    with pytest.raises(EvaluationContractError, match=re.escape(message)):
        check_entries(spec, declared, EvaluationContractError)
