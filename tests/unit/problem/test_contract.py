"""What a problem asks of the measurements that measure it, refused with the same words live and
from a record (:mod:`k4opt.problem.contract`)."""

from __future__ import annotations

import dataclasses
import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.errors import EvaluationContractError
from k4opt.execution import RESULT, EvaluationSession
from k4opt.execution._measure import declaration_of
from k4opt.execution.tasks import Judging
from k4opt.measurement import Events, Measurement, Results
from k4opt.problem import Criteria, EvaluatorSpec, Reference, parse_problem
from k4opt.problem.contract import check_entries
from k4opt.record import CheckedRecord, RecordError
from tests.support.alone import evaluate_in
from tests.support.geometry import MINI_COMPACT, MINI_GEO
from tests.support.measurements import beside, entry
from tests.support.problems import statistics

RADIUS = "radius"
JUDGING = Judging(Criteria(("test.echo",)))  # the echo, required
ECHOED = "evaluations/test.echo"  # the work of the test.echo binding in a record


@pytest.fixture(autouse=True)
def mini_k4geo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("K4GEO", str(MINI_GEO))


def problem(tmp_path: Path, echo: dict[str, Any]) -> Path:
    """The radius as the parameter, ``echo`` the entry of ``test.echo``, its only evaluation."""
    data = {
        "schema_version": "k4opt.problem/v1alpha1",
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


def test_a_valid_record_without_the_result_of_a_measurement_is_refused(tmp_path: Path) -> None:
    path = problem(tmp_path, entry("Echo"))
    with EvaluationSession.open(path, judgings=[JUDGING]) as session:
        outcome = evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    summary = json.loads(outcome.summary_path.read_text())
    CheckedRecord.from_summary(session.spec, summary)  # as it was made, it holds up
    summary["evaluations"]["test.echo"]["artifacts"] = {}
    with pytest.raises(RecordError, match=f"without its declared artifact.*{RESULT}"):
        CheckedRecord.from_summary(session.spec, summary)


def test_a_record_is_read_back_without_its_measurement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the record holds what the class declared: reading it needs neither its file nor its module
    monkeypatch.setattr(sys, "path", list(sys.path))  # loading puts tmp_path first
    source = tmp_path / "echo_gone.py"
    source.write_text(
        "from k4opt.measurement import Measurement, Metric\n"
        "class Echo(Measurement):\n"
        "    x = Metric('1')\n"
        "    def measure(self):\n"
        "        return {'x': 1.0}\n"
    )
    path = problem(tmp_path, {**entry("Echo"), "implementation": "echo_gone.py:Echo"})
    with EvaluationSession.open(path, judgings=[JUDGING]) as session:
        outcome = evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
        spec = session.spec
    for name in [name for name in sys.modules if name.startswith("k4opt_user_echo_gone")]:
        del sys.modules[name]
    del session
    source.unlink()
    summary = json.loads(outcome.summary_path.read_text())
    assert summary["implementations"]["test.echo"]["source"]["path"] == str(source)
    assert CheckedRecord.from_summary(spec, summary).status == "valid"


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
    spec = dataclasses.replace(parse_problem(doc), evaluators=(EvaluatorSpec("it", **given),))
    with pytest.raises(EvaluationContractError, match=re.escape(message)):
        check_entries(spec, declared, EvaluationContractError)
