"""One candidate -> evaluator -> EvaluationRecord, with toy evaluators and no Key4hep.

The problem here has one evaluator; several are tested in ``test_evaluators.py``.
"""

from __future__ import annotations

import copy
import subprocess
import sys
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Any, ClassVar

import pytest

from k4opt.errors import K4OptError
from k4opt.evaluation import (
    EvaluationContractError,
    EvaluationRecord,
    EvaluationRequest,
    EvaluationResult,
    Measurement,
)
from k4opt.problem import CandidateError, ProblemSpec, parse_problem
from tests.support.evaluate import evaluate_candidate
from tests.support.evaluators import implementations
from tests.support.problems import judging, optimization

CELL = "ecal_cell_size"


class Toy:
    name = "calo.single_particle_shower"
    version = "1"
    metrics: ClassVar[Any] = {("simulation", "a.rms"): "mm", ("simulation", "a.cells"): "1"}
    # the setting a parameter sets in tests of large numbers, which no geometry takes
    settings = {"collection": str, "value": 0.0}

    def __init__(self, result: EvaluationResult | None = None) -> None:
        self.calls: list[EvaluationRequest] = []
        self.result = result or EvaluationResult(
            "valid",
            (
                Measurement("simulation", "a.rms", 1.5, unit="mm", uncertainty=0.1),
                Measurement("simulation", "a.cells", 50, unit="1"),
                Measurement("analysis", "extra", 3),
            ),
            provenance={"who": "toy"},
        )

    def evaluate(self, request: EvaluationRequest) -> EvaluationResult:
        self.calls.append(request)
        return self.result


def evaluate_one(
    spec: ProblemSpec,
    candidate: Any,
    evaluator: Any,
    constraints: list[dict[str, Any]] | None = None,
    **kwargs: Any,
) -> EvaluationRecord:
    """The record of ``evaluator``, the instance of the problem's only evaluator, judged as the
    study :func:`~tests.support.problems.optimization` says (``a.rms`` minimized, ``a.cells`` at
    most 100), or with ``constraints`` of its own."""
    study = optimization()
    judged = judging(
        spec, study["objectives"], study["constraints"] if constraints is None else constraints
    )
    found = evaluate_candidate(
        spec, candidate, implementations(evaluator), judging=judged, **kwargs
    )
    (record,) = found.records
    return record


def make(doc: dict[str, Any], *parameters: tuple[str, dict[str, Any]]) -> ProblemSpec:
    """``doc`` with ``parameters``, measured by a toy that reads no stage, so it has none."""
    doc = copy.deepcopy(doc)
    if parameters:
        doc["parameters"] = dict(parameters)
    del doc["samples"], doc["evaluators"]["calo.single_particle_shower"]["stage"]
    return parse_problem(doc)


def param(name: str, kind: str, **extra: Any) -> tuple[str, dict[str, Any]]:
    """The parameter ``name``, setting the constant of that name."""
    return name, {"targets": {"geometry": name}, "type": kind, **extra}


VALUE = {"evaluators": {Toy.name: "value"}}
"""A setting of the toy, which takes any number; a geometry takes those a double holds."""


@pytest.fixture
def spec(doc: dict[str, Any]) -> ProblemSpec:
    return make(doc)


def test_success_builds_request_and_record(spec: ProblemSpec, tmp_path: Path) -> None:
    toy = Toy()
    geometry = tmp_path / "compact.xml"
    geometry.write_text("<lccdd/>")  # what it is given to read is there
    record = evaluate_one(spec, {CELL: 6}, toy, inputs={"geometry": geometry}, workdir=tmp_path)
    assert len(toy.calls) == 1
    request = toy.calls[0]
    assert record.request == request  # what it was asked, as plain data
    # it reads no stage, so it has no events or seed of one
    assert request.events is None and request.seed is None
    assert dict(request.settings) == dict(spec.evaluators[0].settings) | {"value": 0.0}
    assert request.inputs["geometry"] == geometry
    # each evaluator writes in a directory of its own, created for the call
    # its own directory: that of the attempt it ran as, in its binding's
    assert request.workdir.parent == tmp_path / "evaluators" / Toy.name / "attempts"
    assert request.workdir.is_dir()
    assert record.result == toy.result
    assert (record.evaluator_name, record.evaluator_version) == (Toy.name, Toy.version)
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
def test_bad_candidates_never_reach_the_evaluator(
    spec: ProblemSpec, candidate: Any, match: str, tmp_path: Path
) -> None:
    toy = Toy()
    with pytest.raises(CandidateError, match=match):
        evaluate_one(spec, candidate, toy, workdir=tmp_path / "w")
    assert toy.calls == []
    assert not (tmp_path / "w").exists()


def test_candidate_error_is_k4opt_error() -> None:
    assert issubclass(CandidateError, K4OptError)


def test_numeric_equivalence(spec: ProblemSpec) -> None:
    keys = {evaluate_one(spec, {CELL: v}, Toy()).candidate_key for v in (4, 4.0, 4.00)}
    assert len(keys) == 1
    assert evaluate_one(spec, {CELL: 8.0}, Toy()).candidate_key[0][3] == "8e0"


def test_negative_zero_and_zero(doc: dict[str, Any]) -> None:
    s = make(doc, param("x", "continuous"))
    keys = {evaluate_one(s, {"x": v}, Toy()).candidate_key for v in (0, 0.0, -0.0)}
    assert keys == {(("x", "continuous", "num", "0"),)}


def test_integer_parameter(doc: dict[str, Any]) -> None:
    s = make(doc, param("n", "integer", targets=VALUE))
    ref = "n"
    for good in (1, 10, 10**400):
        record = evaluate_one(s, {ref: good}, Toy())
        assert record.request.settings["value"] == good  # no float conversion, no overflow
    assert evaluate_one(s, {ref: 10**400}, Toy()).candidate_key[0][3] == "1e400"
    for bad in (True, 1.0, 2.5, "1"):
        with pytest.raises(CandidateError, match=ref):
            evaluate_one(s, {ref: bad}, Toy())


def test_huge_continuous_int_stays_exact(doc: dict[str, Any]) -> None:
    s = make(doc, param("x", "continuous", targets=VALUE))
    a = evaluate_one(s, {"x": 10**399 + 1}, Toy()).candidate_key
    b = evaluate_one(s, {"x": 10**399}, Toy()).candidate_key
    assert a != b


def test_categorical_kinds(doc: dict[str, Any]) -> None:
    s = make(
        doc,
        param("s", "categorical", choices=["1", "a"]),
        param("b", "categorical", choices=[True, False]),
        param("n", "categorical", choices=[1, 2.5]),
    )
    base = {"s": "1", "b": True, "n": 1}
    record = evaluate_one(s, base, Toy())
    assert [part[2:] for part in record.candidate_key] == [
        ("str", "1"),
        ("bool", "true"),
        ("num", "1e0"),
    ]
    same = evaluate_one(s, {**base, "n": 1.0}, Toy())
    assert same.candidate_key == record.candidate_key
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
            evaluate_one(s, {**base, **bad}, Toy())


def test_bool_choice_not_confused_with_numeric_one(doc: dict[str, Any]) -> None:
    sb = make(doc, param("p", "categorical", choices=[True, False]))
    sn = make(doc, param("p", "categorical", choices=[0, 1]))
    assert evaluate_one(sb, {"p": True}, Toy()).candidate_key != (
        evaluate_one(sn, {"p": 1}, Toy()).candidate_key
    )
    with pytest.raises(CandidateError):
        evaluate_one(sn, {"p": True}, Toy())


def test_the_key_follows_problem_order(doc: dict[str, Any]) -> None:
    s = make(doc, param("b", "integer"), param("a", "integer"))
    record = evaluate_one(s, {"a": 1, "b": 2}, Toy())
    assert [part[0] for part in record.candidate_key] == ["b", "a"]


def test_kind_is_part_of_the_key(doc: dict[str, Any]) -> None:
    c = make(doc, param("p", "continuous"))
    i = make(doc, param("p", "integer"))
    assert evaluate_one(c, {"p": 1}, Toy()).candidate_key != (
        evaluate_one(i, {"p": 1}, Toy()).candidate_key
    )


@pytest.mark.parametrize(("attr", "value"), [("name", "other"), ("version", "2")])
def test_evaluator_mismatch_fails_before_evaluation(
    doc: dict[str, Any], attr: str, value: str
) -> None:
    doc["evaluators"][Toy.name]["version"] = "1"  # the version the problem expects
    spec = make(doc)
    toy = type("Other", (Toy,), {attr: value})()  # what the class declares decides
    with pytest.raises(EvaluationContractError, match=value):
        evaluate_one(spec, {CELL: 5.0}, toy)
    assert toy.calls == []


def test_valid_result_missing_metric_is_a_contract_error(spec: ProblemSpec) -> None:
    toy = Toy(EvaluationResult("valid", (Measurement("simulation", "a.rms", 1.0, "mm"),)))
    with pytest.raises(EvaluationContractError, match=r"simulation/a\.cells"):
        evaluate_one(spec, {CELL: 5.0}, toy)
    # same metric name in another stage does not satisfy the requirement
    toy = Toy(
        EvaluationResult(
            "valid",
            (Measurement("simulation", "a.rms", 1.0, "mm"), Measurement("analysis", "a.cells", 1)),
        )
    )
    with pytest.raises(EvaluationContractError, match=r"simulation/a\.cells"):
        evaluate_one(spec, {CELL: 5.0}, toy)


def test_a_limited_metric_is_in_the_unit_its_evaluator_declares(doc: dict[str, Any]) -> None:
    constraints = [{"stage": "simulation", "metric": "a.cells", "max": 100, "unit": "1"}]
    s = make(doc)
    for unit in ("mm", None):
        toy = Toy(
            EvaluationResult(
                "valid",
                (
                    Measurement("simulation", "a.rms", 1.0, "mm"),
                    Measurement("simulation", "a.cells", 5, unit=unit),
                ),
            )
        )
        with pytest.raises(EvaluationContractError, match="unit"):
            evaluate_one(s, {CELL: 5.0}, toy, constraints)
    evaluate_one(s, {CELL: 5.0}, Toy(), constraints)


def test_constraint_value_is_not_judged(spec: ProblemSpec) -> None:
    result = EvaluationResult(
        "valid",
        (
            Measurement("simulation", "a.rms", 1.0, "mm"),
            Measurement("simulation", "a.cells", 1e9, "1"),
        ),
    )
    assert evaluate_one(spec, {CELL: 5.0}, Toy(result)).result == result


@pytest.mark.parametrize("status", ["invalid", "failed"])
def test_non_valid_results_are_preserved(spec: ProblemSpec, status: Any) -> None:
    result = EvaluationResult(status, message="boom", provenance={"k": 1})
    record = evaluate_one(spec, {CELL: 5.0}, Toy(result))
    assert record.result == result
    assert record.result.status == status and record.result.measurements == ()


def test_an_exception_of_the_evaluator_is_the_cause_of_what_is_raised(spec: ProblemSpec) -> None:
    class Broken(Toy):
        def evaluate(self, request: EvaluationRequest) -> EvaluationResult:
            raise RuntimeError("bug")

    with pytest.raises(EvaluationContractError, match="failed: RuntimeError: bug") as info:
        evaluate_one(spec, {CELL: 5.0}, Broken())
    assert isinstance(info.value.__cause__, RuntimeError)


def test_non_result_return_is_rejected(spec: ProblemSpec) -> None:
    class Wrong(Toy):
        def evaluate(self, request: EvaluationRequest) -> EvaluationResult:
            return None  # type: ignore[return-value]

    with pytest.raises(EvaluationContractError, match="EvaluationResult"):
        evaluate_one(spec, {CELL: 5.0}, Wrong())


def test_record_validates_fields(spec: ProblemSpec) -> None:
    record = evaluate_one(spec, {CELL: 5.0}, Toy())

    def build(**changes: Any) -> EvaluationRecord:
        fields: dict[str, Any] = {
            "request": record.request,
            "result": record.result,
            "evaluator_name": "n",
            "evaluator_version": "1",
            "candidate_key": record.candidate_key,
            "elapsed_seconds": 0.0,
        }
        return EvaluationRecord(**{**fields, **changes})

    build()
    assert build(elapsed_seconds=None).elapsed_seconds is None  # the evaluator was not called
    for bad in (
        {"elapsed_seconds": -1.0},
        {"elapsed_seconds": float("nan")},
        {"elapsed_seconds": True},
        {"candidate_key": [("a", "b", "c", "d")]},
        {"candidate_key": (("a",),)},
        {"evaluator_name": " "},
        {"result": None},
        {"request": None},
    ):
        with pytest.raises(EvaluationContractError):
            build(**bad)


def test_evaluation_package_stays_independent_of_problem() -> None:
    code = (
        "import sys, k4opt.evaluation;"
        "banned = ('k4opt.problem', 'k4opt.geometry', 'lxml');"
        "sys.exit(1 if [m for m in sys.modules if m.startswith(banned)] else 0)"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], check=False, cwd=Path(__file__).parents[3]
    )
    assert result.returncode == 0


def test_float_and_int_with_different_values_have_different_keys(doc: dict[str, Any]) -> None:
    s = make(doc, param("x", "continuous", targets=VALUE))
    ref = "x"
    exact = evaluate_one(s, {ref: 10**23}, Toy()).candidate_key
    rounded = evaluate_one(s, {ref: 1e23}, Toy()).candidate_key
    assert 10**23 != 1e23
    assert exact != rounded
    assert evaluate_one(s, {ref: 2**60}, Toy()).candidate_key == (
        evaluate_one(s, {ref: float(2**60)}, Toy()).candidate_key
    )
    assert evaluate_one(s, {ref: 0.1}, Toy()).candidate_key == (
        evaluate_one(s, {ref: 0.1}, Toy()).candidate_key
    )


def test_record_keeps_the_identity_that_was_validated(spec: ProblemSpec) -> None:
    class Shifty(Toy):
        def evaluate(self, request: EvaluationRequest) -> EvaluationResult:
            self.name, self.version = "changed", "9"
            return super().evaluate(request)

    record = evaluate_one(spec, {CELL: 5.0}, Shifty())
    assert (record.evaluator_name, record.evaluator_version) == (Toy.name, Toy.version)


# --- units are those the evaluator declares for its metrics (review) ---


def returning(*measurements: Measurement, status: str = "valid") -> Toy:
    if status == "valid":
        return Toy(EvaluationResult.valid(measurements))
    return Toy(EvaluationResult.invalid("checks failed", measurements))


RMS_MM = Measurement("simulation", "a.rms", 1.5, unit="mm")
CELLS = Measurement("simulation", "a.cells", 50, unit="1")


def test_a_unit_that_matches_the_declared_one_is_accepted(spec: ProblemSpec) -> None:
    record = evaluate_one(spec, {CELL: 6}, returning(RMS_MM, CELLS))
    assert record.result.status == "valid"


@pytest.mark.parametrize("unit", ["cm", None])
def test_an_objective_in_another_unit_than_declared_is_rejected(
    spec: ProblemSpec, unit: str | None
) -> None:
    # a.rms is only an objective here: no constraint carries a unit to compare it with
    wrong = Measurement("simulation", "a.rms", 0.15, unit=unit)
    with pytest.raises(EvaluationContractError, match=r"simulation/a\.rms.*declares 'mm'"):
        evaluate_one(spec, {CELL: 6}, returning(wrong, CELLS))


def test_diagnostic_measurements_of_an_invalid_result_are_checked_too(spec: ProblemSpec) -> None:
    wrong = Measurement("simulation", "a.cells", 50, unit="mm")
    with pytest.raises(EvaluationContractError, match=r"simulation/a\.cells.*declares '1'"):
        evaluate_one(spec, {CELL: 6}, returning(wrong, status="invalid"))


def test_a_metric_the_evaluator_does_not_declare_is_not_unit_checked(spec: ProblemSpec) -> None:
    extra = Measurement("analysis", "extra", 3, unit="whatever")
    record = evaluate_one(spec, {CELL: 6}, returning(RMS_MM, CELLS, extra))
    assert len(record.result.measurements) == 3


def test_an_evaluator_without_declared_metrics_is_not_unit_checked(spec: ProblemSpec) -> None:
    class Free(Toy):
        metrics = None

    result = EvaluationResult.valid([Measurement("simulation", "a.rms", 1.0, unit="parsec"), CELLS])
    found = evaluate_candidate(spec, {CELL: 6}, implementations(Free(result)))  # judged by nothing
    assert [record.result.status for record in found.records] == ["valid"]


@pytest.mark.parametrize("workdir", [None, "run"])
def test_a_relative_supplied_geometry_is_the_file_it_names_where_it_was_given(
    spec: ProblemSpec, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, workdir: str | None
) -> None:
    (tmp_path / "compact.xml").write_text("<lccdd/>\n")
    monkeypatch.chdir(tmp_path)
    toy = Toy()
    run = None if workdir is None else tmp_path / workdir
    evaluate_one(spec, {CELL: 6}, toy, inputs={"geometry": Path("compact.xml")}, workdir=run)
    # not a file of the candidate's workspace, wherever that is
    assert toy.calls[0].inputs["geometry"] == tmp_path / "compact.xml"
