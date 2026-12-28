"""What a problem asks of its implementations, refused with the same words live and from a record.

Each case is a declaration or a result a live session refuses (:mod:`k4opt.problem.contract`),
and the record of an accepted candidate edited to say the same: reading it back refuses it as
the session refused the evaluator, so a record holds up only where a live evaluation would have.
"""

from __future__ import annotations

import dataclasses
import json
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, ClassVar

import pytest
import yaml

from k4opt.evaluation import (
    Declaration,
    EvaluationContractError,
    Evaluator,
    Events,
    Result,
    Results,
    Returned,
    Setting,
    load_evaluator,
)
from k4opt.execution import EvaluationSession
from k4opt.problem import (
    Constraint,
    Criteria,
    EvaluatorSpec,
    Objective,
    Reference,
    parse_problem,
)
from k4opt.problem.contract import check_entries
from k4opt.problem.plan import Judging
from k4opt.record import CheckedRecord, RecordError
from tests.support.geometry import MINI_COMPACT, MINI_GEO
from tests.support.problems import statistics

RADIUS = "radius"
ECHO = "candidate.first_value"
# what a study judges a candidate by: the echoed value as its objective, limited in ``1``
JUDGING = Judging(
    Criteria(
        (Objective("test.echo", ECHO, "minimize"),),
        (Constraint("test.echo", ECHO, max=500, unit="1"),),
    )
)
LIMITED = Judging(Criteria((), JUDGING.criteria.constraints))  # by its limit alone
ECHOED = "evaluations/test.echo"  # the work of the test.echo binding in a record
DECLARED = "implementations/test.echo"  # what its implementation declares, in a record


class Echo(Evaluator):
    """The candidate's radius as its metric, with a note as its artifact; reads no stage."""

    name = "test.echo"
    version = "1"
    x: float = Setting(unit="mm")
    metrics: ClassVar[Any] = {ECHO: "1"}
    artifacts: ClassVar[Any] = {"note": "what it measured"}
    returned = ("note",)  # the artifacts it returns

    def evaluate(self) -> Returned:
        value = self.x
        assert self.workdir is not None
        files = {}
        for name in self.returned:
            files[name] = self.workdir / f"{name}.txt"
            files[name].write_text(str(value))
        return Result({ECHO: value}, artifacts=files)


class Silent(Echo):
    def evaluate(self) -> Returned:
        return {}


@pytest.fixture(autouse=True)
def mini_k4geo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("K4GEO", str(MINI_GEO))


@pytest.fixture
def problem_file(tmp_path: Path) -> Path:
    """The radius as the parameter, ``test.echo`` its only evaluator, of version 1
    (:data:`JUDGING` judges it)."""
    data = {
        "schema_version": "k4opt.problem/v1alpha1",
        "name": "contract",
        "geometry": MINI_COMPACT,
        "parameters": {
            RADIUS: {
                "targets": {
                    "geometry": "InnerTracker_Barrel_radius_1",
                    "evaluators": {"test.echo": "x"},
                },
                "type": "continuous",
                "unit": "mm",
            }
        },
        "evaluators": {"test.echo": {"version": "1"}},  # the version it expects of the class
    }
    path = tmp_path / "problem.yaml"
    path.write_text(yaml.safe_dump(data))
    return path


def _set(path: str, value: Any) -> Callable[[dict[str, Any]], None]:
    def change(data: dict[str, Any]) -> None:
        *parents, last = path.split("/")
        node: Any = data
        for key in parents:
            node = node[int(key)] if isinstance(node, list) else node[key]
        node[last] = value

    return change


# (what the live implementation declares or does, how the record is edited to say the same)
CASES: dict[str, tuple[dict[str, Any], Callable[[dict[str, Any]], None]]] = {
    "another version": ({"version": "2"}, _set(f"{DECLARED}/version", "2")),
    "another stage": ({"events": Events("simulation")}, _set(f"{DECLARED}/stage", "simulation")),
    "an objective metric it does not declare": (
        {"metrics": {"other": "1"}},
        _set(f"{DECLARED}/metrics", [{"metric": "other", "unit": "1"}]),
    ),
    "a constraint unit it does not declare": (
        {"metrics": {ECHO: "mm"}},
        _set(f"{DECLARED}/metrics/0/unit", "mm"),
    ),
    "an objective metric without a unit": ({"metrics": None}, _set(f"{DECLARED}/metrics", None)),
    "a valid result without the metric the problem names": (
        {"evaluate": Silent.evaluate},
        _set(f"{ECHOED}/measurements", []),
    ),
    "an artifact it does not declare": (
        {"artifacts": {"plot": "a plot"}, "returned": ("note",)},
        _set(f"{DECLARED}/artifacts", ["plot"]),
    ),
    "a valid result without an artifact it declares": (
        {"artifacts": {"note": "what it measured", "plot": "a plot"}},
        _set(f"{DECLARED}/artifacts", ["note", "plot"]),
    ),
}


@pytest.mark.parametrize("case", list(CASES))
def test_a_record_is_refused_with_the_words_a_live_session_refuses_it_with(
    tmp_path: Path, problem_file: Path, case: str
) -> None:
    declared, edit = CASES[case]
    variant = type("Echo", (Echo,), declared)
    with (
        pytest.raises(EvaluationContractError) as live,
        EvaluationSession.open(problem_file, [variant], judgings=[JUDGING]) as session,
    ):
        session.evaluate({RADIUS: 450.0}, tmp_path / "live", statistics(session.spec))
    with EvaluationSession.open(problem_file, [Echo], judgings=[JUDGING]) as session:
        outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "recorded", statistics(session.spec))
        spec = session.spec
    summary = json.loads(outcome.summary_path.read_text())
    assert CheckedRecord.from_summary(spec, summary).assessment.feasible is True  # as it was made
    edit(summary)
    with pytest.raises(RecordError) as recorded:
        CheckedRecord.from_summary(spec, summary)
    assert str(recorded.value) == str(live.value)


def test_a_record_of_a_measurement_in_another_unit_than_declared_is_refused(
    tmp_path: Path, problem_file: Path
) -> None:
    with EvaluationSession.open(problem_file, [Echo], judgings=[JUDGING]) as session:
        outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    summary = json.loads(outcome.summary_path.read_text())
    _set(f"{ECHOED}/measurements/0/unit", "mm")(summary)
    with pytest.raises(RecordError, match=r"has unit 'mm' but evaluator .* declares '1'"):
        CheckedRecord.from_summary(session.spec, summary)


def test_a_record_is_read_back_without_its_implementation(
    tmp_path: Path, problem_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the record holds what the implementation declared: reading it needs neither its file nor
    # its module, which are gone here
    monkeypatch.setattr(sys, "path", list(sys.path))  # load_evaluator puts tmp_path first
    source = tmp_path / "echo_gone.py"
    source.write_text(
        "from k4opt.evaluation import Evaluator, Setting\n"
        "class Echo(Evaluator):\n"
        "    name = 'test.echo'\n"
        "    version = '1'\n"
        "    x: float = Setting(unit='mm')\n"
        f"    metrics = {{{ECHO!r}: '1'}}\n"
        "    def evaluate(self):\n"
        "        value = self.x\n"
        f"        return {{{ECHO!r}: value}}\n"
    )
    loaded = load_evaluator(f"{source}:Echo")
    with EvaluationSession.open(problem_file, [loaded], judgings=[JUDGING]) as session:
        outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
        spec = session.spec
    for name in [name for name, m in sys.modules.items() if m is sys.modules[loaded.__module__]]:
        del sys.modules[name]
    del loaded, session
    source.unlink()
    summary = json.loads(outcome.summary_path.read_text())
    assert summary["implementations"]["test.echo"]["source"]["path"] == str(source)
    assessment = CheckedRecord.from_summary(spec, summary).assessment
    assert assessment.to_dict() == summary["assessment"] and assessment.feasible is True


@pytest.mark.parametrize("judging", [JUDGING, LIMITED])
def test_a_metric_without_a_unit_is_refused_when_a_study_opens_and_the_message_says_what_to_add(
    problem_file: Path, judging: Judging
) -> None:
    """Or one candidate could be measured in mm, the next in cm, and 40 cm count as less than
    100 mm. Evaluated alone, a candidate is compared with none."""

    class Free(Echo):
        metrics = None

    with pytest.raises(EvaluationContractError) as refused:
        EvaluationSession.open(problem_file, [Free], judgings=[judging])
    assert f"add metrics = {{{ECHO!r}: '<unit>'}} to its class" in str(refused.value)
    EvaluationSession.open(problem_file, [Free]).close()


@pytest.mark.parametrize(
    ("inputs", "entry", "message"),
    [
        (
            {"events": Events("simulation")},
            {"roles": {"events": (Reference("gamma", stage="simulation"),)}},
            "it measures each sample on its own: replace inputs: by stage: simulation and samples:",
        ),
        ({}, {"roles": {"a": (Reference(evaluator="b"),)}}, "remove inputs: from its entry"),
        (
            {"events": Events("simulation"), "size": Results()},
            {"stage": "simulation", "samples": ("gamma",)},
            "say what each reads under inputs: in its entry, instead of stage: and samples:",
        ),
    ],
)
def test_inputs_the_problem_names_otherwise_than_the_class_reads_them(
    doc: dict[str, Any], inputs: dict[str, Any], entry: dict[str, Any], message: str
) -> None:
    its = {"name": "demo.it", "version": "1", "evaluate": lambda self: {}} | inputs
    declared = {"it": Declaration.of(type("It", (Evaluator,), its))}
    spec = dataclasses.replace(parse_problem(doc), evaluators=(EvaluatorSpec("it", **entry),))
    with pytest.raises(EvaluationContractError, match=re.escape(message)):
        check_entries(spec, declared, EvaluationContractError)
