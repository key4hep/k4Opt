"""One candidate -> measurement -> EvaluationRecord, with a measurement that reads no stage and no
Key4hep; and the key of a candidate, which its record holds."""

from __future__ import annotations

import copy
import json
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Any

import pytest

from k4opt.errors import EvaluationContractError, K4OptError
from k4opt.execution import RESULT
from k4opt.execution.candidate import validate_candidate
from k4opt.execution.errors import CandidateError
from k4opt.execution.results import CandidateKey, EvaluationRecord, EvaluationResult
from k4opt.execution.spec import ProblemSpec
from tests.support.evaluate import evaluate_candidate
from tests.support.measurements import beside, entry
from tests.support.problems import judging
from tests.support.specs import spec_of

CELL = "ecal_cell_size"


@pytest.fixture(autouse=True)
def measurements(tmp_path: Path) -> None:
    """The measurement classes beside the problems of the tests."""
    beside(tmp_path)


BINDING = "calo.single_particle_shower"


def make(doc: dict[str, Any], *parameters: tuple[str, dict[str, Any]]) -> ProblemSpec:
    """``doc`` with ``parameters``, measured by a measurement that reads no stage (``a = x`` of
    its ``x``, 2), so it has none."""
    doc = copy.deepcopy(doc)
    if parameters:
        doc["parameters"] = dict(parameters)
    del doc["samples"]
    doc["evaluators"] = {BINDING: entry("TradeOff", given={"x": 2.0})}
    return spec_of(doc)


def param(name: str, kind: str, **extra: Any) -> tuple[str, dict[str, Any]]:
    """The parameter ``name``, setting the constant of that name."""
    return name, {"targets": {"geometry": name}, "type": kind, **extra}


@pytest.fixture
def spec(doc: dict[str, Any]) -> ProblemSpec:
    return make(doc)


def evaluate_one(spec: ProblemSpec, candidate: Any, **kwargs: Any) -> EvaluationRecord:
    """The record of the problem's only evaluation, as a study that requires it judges it."""
    found = evaluate_candidate(spec, candidate, judging=judging(*spec.bindings), **kwargs)
    (record,) = found.records
    return record


def key(spec: ProblemSpec, candidate: Any) -> CandidateKey:
    return validate_candidate(spec, candidate)[1]


def test_success_builds_request_and_record(spec: ProblemSpec, tmp_path: Path) -> None:
    geometry = tmp_path / "compact.xml"
    geometry.write_text("<lccdd/>")  # what it is given to read is there
    record = evaluate_one(
        spec, {CELL: 6}, inputs={"geometry": geometry}, workdir=tmp_path, directory=tmp_path
    )
    request = record.request
    # it reads no stage, so it has no events or seed of one
    assert request.events is None and request.seed is None
    assert dict(request.settings) == dict(spec.evaluators[0].settings)
    assert request.inputs["geometry"] == geometry
    # its own directory: that of the attempt it ran as, in its binding's
    assert request.workdir is not None
    assert request.workdir.parent == tmp_path / "evaluators" / BINDING / "attempts"
    result = request.workdir / "result.json"
    assert record.result == EvaluationResult.valid(artifacts={RESULT: result})
    assert json.loads(result.read_text())["metrics"]["a"][0]["value"] == 2.0
    assert record.elapsed_seconds is not None and record.elapsed_seconds >= 0
    assert record.candidate_key == ((CELL, "continuous", "num", "6e0"),)
    with pytest.raises(FrozenInstanceError):
        record.elapsed_seconds = 1.0  # type: ignore[misc]


@pytest.mark.parametrize(
    ("candidate", "match"),
    [
        ({}, CELL),
        ({CELL: 5.0, "other": 1}, "other"),
        ({CELL: 5.0, 3: 1}, "keys must be strings"),
        ([(CELL, 5.0)], "mapping"),
        ({CELL: "5"}, CELL),
        ({CELL: True}, CELL),
        ({CELL: float("nan")}, "finite"),
        ({CELL: float("inf")}, "finite"),
    ],
)
def test_bad_candidates_never_reach_the_measurement(
    spec: ProblemSpec, candidate: Any, match: str, tmp_path: Path
) -> None:
    with pytest.raises(CandidateError, match=match):
        evaluate_one(spec, candidate, workdir=tmp_path / "w")
    assert not (tmp_path / "w").exists()


def test_candidate_error_is_k4opt_error() -> None:
    assert issubclass(CandidateError, K4OptError)


def test_numeric_equivalence(spec: ProblemSpec) -> None:
    assert len({key(spec, {CELL: v}) for v in (4, 4.0, 4.00)}) == 1
    assert key(spec, {CELL: 8.0})[0][3] == "8e0"


def test_negative_zero_and_zero(doc: dict[str, Any]) -> None:
    s = make(doc, param("x", "continuous"))
    assert {key(s, {"x": v}) for v in (0, 0.0, -0.0)} == {(("x", "continuous", "num", "0"),)}


def test_integer_parameter(doc: dict[str, Any]) -> None:
    s = make(doc, param("n", "integer"))
    assert key(s, {"n": 10**400})[0][3] == "1e400"  # no float conversion, no overflow
    for bad in (True, 1.0, 2.5, "1"):
        with pytest.raises(CandidateError, match="n"):
            key(s, {"n": bad})


def test_a_large_continuous_int_stays_exact(doc: dict[str, Any]) -> None:
    s = make(doc, param("x", "continuous"))
    assert key(s, {"x": 10**22 + 1}) != key(s, {"x": 10**22})


def test_categorical_kinds(doc: dict[str, Any]) -> None:
    s = make(
        doc,
        param("s", "categorical", choices=["1", "a"]),
        param("b", "categorical", choices=[True, False]),
        param("n", "categorical", choices=[1, 2.5]),
    )
    base = {"s": "1", "b": True, "n": 1}
    assert [part[2:] for part in key(s, base)] == [("str", "1"), ("bool", "true"), ("num", "1e0")]
    assert key(s, {**base, "n": 1.0}) == key(s, base)
    for bad in (
        {"s": 1},
        {"s": "b"},
        {"b": 1},
        {"b": "true"},
        {"n": True},
        {"n": "1"},
        {"n": 3},
        {"n": float("nan")},
    ):
        with pytest.raises(CandidateError):
            key(s, {**base, **bad})


def test_bool_choice_not_confused_with_numeric_one(doc: dict[str, Any]) -> None:
    sb = make(doc, param("p", "categorical", choices=[True, False]))
    sn = make(doc, param("p", "categorical", choices=[0, 1]))
    assert key(sb, {"p": True}) != key(sn, {"p": 1})
    with pytest.raises(CandidateError):
        key(sn, {"p": True})


def test_the_key_follows_problem_order(doc: dict[str, Any]) -> None:
    s = make(doc, param("b", "integer"), param("a", "integer"))
    assert [part[0] for part in key(s, {"a": 1, "b": 2})] == ["b", "a"]


def test_kind_is_part_of_the_key(doc: dict[str, Any]) -> None:
    c = make(doc, param("p", "continuous"))
    i = make(doc, param("p", "integer"))
    assert key(c, {"p": 1}) != key(i, {"p": 1})


def test_float_and_int_with_different_values_have_different_keys(doc: dict[str, Any]) -> None:
    s = make(doc, param("x", "continuous"))
    assert 10**23 != 1e23
    assert key(s, {"x": 10**23}) != key(s, {"x": 1e23})
    assert key(s, {"x": 2**60}) == key(s, {"x": float(2**60)})
    assert key(s, {"x": 0.1}) == key(s, {"x": 0.1})


def test_record_validates_fields(spec: ProblemSpec, tmp_path: Path) -> None:
    record = evaluate_one(spec, {CELL: 5.0}, workdir=tmp_path, directory=tmp_path)

    def build(**changes: Any) -> EvaluationRecord:
        fields: dict[str, Any] = {
            "request": record.request,
            "result": record.result,
            "candidate_key": record.candidate_key,
            "elapsed_seconds": 0.0,
        }
        return EvaluationRecord(**{**fields, **changes})

    build()
    assert build(elapsed_seconds=None).elapsed_seconds is None  # it was not called
    for bad in (
        {"elapsed_seconds": -1.0},
        {"elapsed_seconds": float("nan")},
        {"elapsed_seconds": True},
        {"candidate_key": [("a", "b", "c", "d")]},
        {"candidate_key": (("a",),)},
        {"result": None},
        {"request": None},
    ):
        with pytest.raises(EvaluationContractError):
            build(**bad)


def test_a_measurement_needs_a_directory_of_its_own(spec: ProblemSpec, tmp_path: Path) -> None:
    with pytest.raises(K4OptError, match="an evaluation needs a directory of its own"):
        evaluate_one(spec, {CELL: 6}, directory=tmp_path)


@pytest.mark.parametrize("workdir", ["here", "run"])
def test_a_relative_supplied_geometry_is_the_file_it_names_where_it_was_given(
    spec: ProblemSpec, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, workdir: str
) -> None:
    (tmp_path / "compact.xml").write_text("<lccdd/>\n")
    monkeypatch.chdir(tmp_path)
    record = evaluate_one(
        spec, {CELL: 6}, inputs={"geometry": Path("compact.xml")}, workdir=tmp_path / workdir
    )
    # not a file of the candidate's workspace, wherever that is
    assert record.request.inputs["geometry"] == tmp_path / "compact.xml"
