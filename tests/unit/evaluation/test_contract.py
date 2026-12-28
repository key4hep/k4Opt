"""The evaluation contract: models, validation and stage-independent evaluators."""

from __future__ import annotations

import math
import re
from dataclasses import FrozenInstanceError, dataclass
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any, cast

import pytest

from k4opt.errors import K4OptError
from k4opt.evaluation import (
    Artifact,
    EvaluationContractError,
    EvaluationRequest,
    EvaluationResult,
    EvaluatorProtocol,
    Measurement,
    Result,
    Returned,
    RoleInput,
    Status,
    Value,
    conclude,
)

M = Measurement("m", 1, "1")  # any measurement, for results that only need to be valid

# --- two evaluators behind the same protocol, run by hand, no Key4hep, no problem.yaml ---


class FakeSimulation:
    """Reads a prepared input and writes an artifact; it has no metric to report."""

    name = "fake.simulation"
    version = "1"

    def evaluate(self, request: EvaluationRequest) -> Returned:
        if request.workdir is None or "geometry" not in request.inputs:
            raise ValueError("needs a workdir and a 'geometry' input")
        out = request.workdir / "events.txt"
        geometry = request.inputs["geometry"].read_text()
        out.write_text(f"{request.events} events, seed {request.seed}, {geometry}")
        return Result(artifacts={"events": out})


@dataclass(frozen=True)
class FakeAnalysis:
    """Reads an artifact and reports a measurement with unit and uncertainty."""

    name: str = "fake.analysis"
    version: str = "2"

    def evaluate(self, request: EvaluationRequest) -> Returned:
        text = request.inputs["events"].read_text()
        n = int(text.split()[0])
        return {"n_events": Value(n, math.sqrt(n))}


def run(evaluator: EvaluatorProtocol, request: EvaluationRequest) -> EvaluationResult:
    """Typed usage: mypy checks that the fakes, plain classes, satisfy the protocol."""
    return conclude(evaluator.evaluate(request), {"n_events": "1"})


def test_artifacts_pass_between_stages_by_hand(tmp_path: Path) -> None:
    geometry = tmp_path / "geometry.xml"
    geometry.write_text("<lccdd/>")
    work = tmp_path / "work"
    work.mkdir()

    produced = run(
        FakeSimulation(),
        EvaluationRequest(
            inputs={"geometry": geometry},
            workdir=work,
            events=25,
            seed=7,
        ),
    )
    assert produced.status is Status.VALID
    assert produced.measurements == ()
    assert produced.artifacts["events"] == work / "events.txt"

    measured = run(FakeAnalysis(), EvaluationRequest(inputs=dict(produced.artifacts)))
    (m,) = measured.measurements
    assert (m.metric, m.value, m.unit, m.uncertainty) == ("n_events", 25, "1", 5.0)
    assert not measured.artifacts


def test_evaluator_identity_is_plain_attributes() -> None:
    assert (FakeSimulation().name, FakeSimulation().version) == ("fake.simulation", "1")
    assert (FakeAnalysis().name, FakeAnalysis().version) == ("fake.analysis", "2")


# --- Measurement ---


def test_measurement_minimal_and_optional_fields() -> None:
    m = Measurement("ecal.rms", 1.5, "mm")
    assert m.uncertainty is None  # not provided, which is not zero
    assert Measurement("m", 3, "1", uncertainty=0).uncertainty == 0
    assert Measurement("m", 10**400, "1").value == 10**400  # huge but finite


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf, True, False, "1", None, 1j])
def test_measurement_rejects_non_finite_and_non_numbers(value: Any) -> None:
    with pytest.raises(EvaluationContractError, match="value"):
        Measurement("m", value, "1")


@pytest.mark.parametrize("uncertainty", [-0.1, -1, math.nan, math.inf, True, "0.1"])
def test_measurement_rejects_bad_uncertainty(uncertainty: Any) -> None:
    with pytest.raises(EvaluationContractError, match="uncertainty"):
        Measurement("m", 1.0, "1", uncertainty=uncertainty)


@pytest.mark.parametrize("bad", ["", "  ", None, 3, "a/b", "a:b", "50%", ".a", "a\n", ("s", "m")])
def test_a_metric_name_is_letters_digits_and_a_few_signs(bad: Any) -> None:
    with pytest.raises(EvaluationContractError, match="must start with a letter or digit"):
        Measurement(bad, 1, "1")
    assert Measurement("Ecal_barrel.rms-90", 1, "1").metric == "Ecal_barrel.rms-90"


@pytest.mark.parametrize("bad", ["", "  ", 3])
def test_a_unit_is_not_blank(bad: Any) -> None:
    with pytest.raises(EvaluationContractError, match="unit"):
        Measurement("m", 1, unit=bad)


def test_other_real_numbers_are_stored_as_python_numbers() -> None:
    # Fraction is a numbers.Real like numpy.float32, so this needs no numpy
    m = Measurement("m", Fraction(1, 4), "1", uncertainty=Fraction(1, 8))
    assert (m.value, m.uncertainty) == (0.25, 0.125)
    assert type(m.value) is float and type(m.uncertainty) is float
    with pytest.raises(EvaluationContractError, match="value"):
        Measurement("m", Decimal("1.5"), "1")  # not a numbers.Real


def test_numpy_numbers_are_stored_as_python_numbers() -> None:
    np = pytest.importorskip("numpy")
    m = Measurement("m", np.int64(3), "1", uncertainty=np.float32(0.5))
    assert (m.value, m.uncertainty) == (3, 0.5)
    assert type(m.value) is int and type(m.uncertainty) is float
    with pytest.raises(EvaluationContractError, match="value"):
        Measurement("m", np.bool_(True), "1")  # a boolean is not a number
    with pytest.raises(EvaluationContractError, match="finite"):
        Measurement("m", np.float32("nan"), "1")


def test_measurement_is_frozen() -> None:
    with pytest.raises(FrozenInstanceError):
        Measurement("m", 1, "1").value = 2  # type: ignore[misc]


# --- EvaluationResult ---


def test_result_defaults_and_statuses() -> None:
    valid = EvaluationResult.valid([Measurement("m", 1, "1")])
    assert valid.status is Status.VALID and valid.status == "valid"
    assert not valid.artifacts and valid.message is None
    for result, status in (
        (EvaluationResult.invalid("too leaky"), Status.INVALID),
        (EvaluationResult.failed("ddsim exited with 1"), Status.FAILED),
    ):
        assert result.status is status
        assert result.measurements == () and not result.artifacts
    with pytest.raises(EvaluationContractError, match="status"):
        EvaluationResult("ok")  # type: ignore[arg-type]
    assert EvaluationResult("valid", (Measurement("m", 1, "1"),)).status is Status.VALID


def test_a_valid_result_may_only_produce_artifacts() -> None:
    result = EvaluationResult.valid(artifacts={"events": Path("events.root")})
    assert result.status is Status.VALID and result.measurements == ()


@pytest.mark.parametrize("make", [EvaluationResult.invalid, EvaluationResult.failed])
def test_invalid_and_failed_results_need_a_message(make: Any) -> None:
    for message in ("", "  ", None):
        with pytest.raises(EvaluationContractError, match="needs a message"):
            make(message)


def test_failed_result_carries_no_invented_numbers() -> None:
    result = EvaluationResult.failed("ddsim exited with 1")
    assert result.measurements == ()
    assert result.message == "ddsim exited with 1"


@pytest.mark.parametrize("make", [EvaluationResult.invalid, EvaluationResult.failed])
def test_invalid_and_failed_results_may_keep_diagnostic_measurements(make: Any) -> None:
    result = make("too leaky", [Measurement("containment", 0.4, "1")])
    assert result.measurements == (Measurement("containment", 0.4, "1"),)
    assert result.message == "too leaky"


def test_measurements_given_as_a_list_are_stored_as_a_tuple() -> None:
    given: list[Measurement] = [Measurement("m", 1, "1")]
    result = EvaluationResult.valid(given)
    given.append(Measurement("other", 2, "1"))
    assert result.measurements == (Measurement("m", 1, "1"),)


def test_a_metric_measured_twice_is_rejected() -> None:
    with pytest.raises(EvaluationContractError, match="metric 'a' is measured twice"):
        EvaluationResult.valid([Measurement("a", 1, "1"), Measurement("a", 2, "1")])


def test_measurements_must_be_measurements() -> None:
    with pytest.raises(EvaluationContractError, match=r"measurements\[0\]"):
        EvaluationResult("valid", [("s", "m", 1)])  # type: ignore[arg-type]
    with pytest.raises(EvaluationContractError, match="list or tuple"):
        EvaluationResult("valid", Measurement("m", 1, "1"))  # type: ignore[arg-type]


def test_artifact_paths_are_preserved_and_not_checked(tmp_path: Path) -> None:
    missing = tmp_path / "does" / "not" / "exist.root"
    result = EvaluationResult.valid([M], artifacts={"events": missing, "rel": Path("a/../b")})
    assert result.artifacts["events"] is missing
    assert result.artifacts["rel"] == Path("a/../b")
    assert not missing.exists()
    with pytest.raises(EvaluationContractError, match=r"pathlib\.Path"):
        EvaluationResult.valid([M], artifacts={"events": "a.root"})  # type: ignore[dict-item]
    with pytest.raises(EvaluationContractError, match="name"):
        EvaluationResult.valid([M], artifacts={" ": Path("a")})


@pytest.mark.parametrize("name", ["histogram", "ddsim.json", "plot_2", "1D-shape"])
def test_an_artifact_name_is_part_of_a_reference(name: str) -> None:
    assert list(EvaluationResult.valid([M], artifacts={name: Path("a")}).artifacts) == [name]


@pytest.mark.parametrize("name", ["a#b", "a/b", ".hidden", "-x", "two words"])
def test_an_artifact_name_that_would_break_its_reference_is_refused(name: str) -> None:
    with pytest.raises(EvaluationContractError, match=f"name {name!r} must start with a letter"):
        EvaluationResult.valid([M], artifacts={name: Path("a")})


def test_an_artifact_is_a_reference_a_path_a_size_and_a_hash_if_computed() -> None:
    sha256 = "0" * 64
    artifact = Artifact("gamma/plot#histogram", Path("/run/h.json"), 12, sha256)
    assert (artifact.ref, artifact.bytes, artifact.sha256) == ("gamma/plot#histogram", 12, sha256)
    assert Artifact("gamma/simulation#events", Path("e.root"), 0).sha256 is None  # not hashed


@pytest.mark.parametrize(
    ("ref", "path", "size", "sha256", "message"),
    [
        ("gamma/plot", Path("a"), 1, None, "must be <task>#<name>"),
        ("#histogram", Path("a"), 1, None, "must be <task>#<name>"),
        ("gamma/plot#a/b", Path("a"), 1, None, "must be <task>#<name>"),
        ("t#a", "a", 1, None, "path must be a pathlib.Path"),
        ("t#a", Path("a"), -1, None, "bytes must be a size, got -1"),
        ("t#a", Path("a"), True, None, "bytes must be a size"),
        ("t#a", Path("a"), 1, "abc", "sha256 must be 64 lowercase hex digits"),
        ("t#a", Path("a"), 1, "F" * 64, "sha256 must be 64 lowercase hex digits"),
    ],
)
def test_an_artifact_that_claims_what_it_cannot_be_is_refused(
    ref: str, path: Any, size: Any, sha256: Any, message: str
) -> None:
    with pytest.raises(EvaluationContractError, match=re.escape(message)):
        Artifact(ref, path, size, sha256)


def test_result_equality() -> None:
    a = EvaluationResult.valid([Measurement("m", 1.0, "1")])
    b = EvaluationResult.valid([Measurement("m", 1.0, "1")])
    assert a == b
    assert a != EvaluationResult.failed("boom")


# --- EvaluationRequest ---


def test_empty_request_needs_nothing() -> None:
    request = EvaluationRequest()
    assert not request.settings and not request.inputs
    assert request.workdir is None and request.events is None and request.seed is None


def test_request_does_not_touch_the_file_system(tmp_path: Path) -> None:
    workdir = tmp_path / "new"
    EvaluationRequest(workdir=workdir, inputs={"x": tmp_path / "absent.xml"})
    assert not workdir.exists()


def test_settings_are_copied_and_read_only() -> None:
    settings: dict[str, Any] = {"generator": {"particle": "gamma", "theta": [60, 120]}}
    request = EvaluationRequest(settings=settings)
    settings["generator"]["particle"] = "e-"
    settings["generator"]["theta"].append(1)
    assert request.settings == {"generator": {"particle": "gamma", "theta": (60, 120)}}
    with pytest.raises(TypeError):
        request.settings["x"] = 1  # type: ignore[index]
    with pytest.raises(EvaluationContractError, match=r"settings\.bad"):
        EvaluationRequest(settings={"bad": cast(Any, {1, 2})})


def test_collections_are_copied_and_must_name_collections() -> None:
    roles = {"hits": "ECalBarrelCollection"}
    request = EvaluationRequest(collections=roles)
    roles["hits"] = "Other"
    assert request.collections == {"hits": "ECalBarrelCollection"}
    with pytest.raises(TypeError):
        request.collections["hits"] = "Other"  # type: ignore[index]
    for bad in ({"hits": ""}, {"": "C"}, {"hits": 3}):
        with pytest.raises(EvaluationContractError, match="collections"):
            EvaluationRequest(collections=bad)  # type: ignore[arg-type]


def test_path_inputs_are_preserved(tmp_path: Path) -> None:
    rel = Path("../data/x.root")
    request = EvaluationRequest(inputs={"edm4hep": rel}, workdir=Path("w"))
    assert request.inputs["edm4hep"] is rel
    assert request.workdir == Path("w")
    with pytest.raises(EvaluationContractError, match=r"pathlib\.Path"):
        EvaluationRequest(inputs={"edm4hep": "x.root"})  # type: ignore[dict-item]
    with pytest.raises(EvaluationContractError, match="workdir"):
        EvaluationRequest(workdir="w")  # type: ignore[arg-type]


@pytest.mark.parametrize("events", [0, -1, True, 1.5, "10"])
def test_events_must_be_a_positive_integer(events: Any) -> None:
    with pytest.raises(EvaluationContractError, match="events"):
        EvaluationRequest(events=events)


@pytest.mark.parametrize("seed", [True, 1.5, "7"])
def test_seed_must_be_an_integer(seed: Any) -> None:
    with pytest.raises(EvaluationContractError, match="seed"):
        EvaluationRequest(seed=seed)
    assert EvaluationRequest(seed=0).seed == 0
    assert EvaluationRequest(seed=-3).seed == -3


def test_errors_are_k4opt_errors() -> None:
    assert issubclass(EvaluationContractError, K4OptError)


def test_package_does_not_pull_in_problem_or_geometry() -> None:
    import subprocess
    import sys

    code = (
        "import sys, k4opt.evaluation;"
        "banned = ('k4opt.problem', 'k4opt.geometry', 'lxml');"
        "bad = [m for m in sys.modules if m.startswith(banned)];"
        "sys.exit(1 if bad else 0)"
    )
    assert (
        subprocess.run(
            [sys.executable, "-c", code], check=False, cwd=Path(__file__).parents[3]
        ).returncode
        == 0
    )


@pytest.mark.parametrize("field", ["settings", "collections", "inputs"])
def test_request_mappings_must_be_mappings(field: str) -> None:
    with pytest.raises(EvaluationContractError, match=field):
        EvaluationRequest(**{field: [("a", 1)]})  # type: ignore[arg-type]


def test_result_artifacts_must_be_a_mapping() -> None:
    with pytest.raises(EvaluationContractError, match="artifacts"):
        EvaluationResult.valid([M], artifacts=[("a", 1)])  # type: ignore[arg-type]


def test_message_must_be_text() -> None:
    with pytest.raises(EvaluationContractError, match="message"):
        EvaluationResult.failed(cast(Any, ValueError("boom")))


@pytest.mark.parametrize("measurements", [{Measurement("m", 1, "1")}, iter([]), {"a": 1}])
def test_measurements_must_be_ordered_sequences(measurements: Any) -> None:
    with pytest.raises(EvaluationContractError, match="list or tuple"):
        EvaluationResult("valid", measurements)


# --- what a combined evaluator reads: role inputs ---------------------------------------------


def test_a_role_input_of_the_candidate_has_no_sample_and_a_stage_always_has_one() -> None:
    assert RoleInput(binding="sep").label == "sep"
    with pytest.raises(EvaluationContractError, match="sample"):
        RoleInput(stage="simulation")


def test_a_role_input_is_an_evaluation_or_a_stage_of_a_sample() -> None:
    histogram = Artifact("zz/sel#histogram", Path("/run/h.json"), 3, "0" * 64)
    selected = Measurement("selected", -2.5, "1")  # signed weights: any sum
    item = RoleInput(
        "zz",
        binding="sel",
        measurements=[selected],
        artifacts={"histogram": histogram},
        events=100,
        seed=2,
        properties={"cross_section": {"value": 1360, "unit": "fb"}},
        settings={"cut": [1, 2]},
    )
    assert item.label == "zz/sel"
    assert item.measurement("selected") is selected
    assert item.measurements == (selected,)
    assert item.properties == {"cross_section": {"value": 1360, "unit": "fb"}}
    assert item.settings == {"cut": (1, 2)}  # read-only copies
    with pytest.raises(EvaluationContractError, match="zz/sel has no measurement of other;"):
        item.measurement("other")
    events = Artifact("zz/simulation#events", Path("/run/e.root"), 9)
    stage = RoleInput("zz", stage="simulation", artifacts={"simulation": events})
    assert (stage.label, stage.artifacts["simulation"].sha256) == ("zz/simulation", None)


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({}, "a role input is an evaluation (binding) or a stage, exactly one of them"),
        ({"binding": "sel", "stage": "simulation"}, "exactly one of them"),
        ({"binding": ""}, "binding must not be blank"),
        ({"binding": "sel", "measurements": [1.0]}, "measurements must be a tuple of Measurement"),
        ({"binding": "sel", "artifacts": {"h": Path("h")}}, "mapping of name to Artifact"),
        ({"binding": "sel", "events": 0}, "events must be a positive integer"),
        ({"binding": "sel", "properties": {"x": float("inf")}}, "properties"),
    ],
)
def test_a_role_input_that_breaks_the_contract_is_refused(
    arguments: dict[str, Any], message: str
) -> None:
    with pytest.raises(EvaluationContractError, match=re.escape(message)):
        RoleInput("zz", **arguments)


def test_a_request_carries_the_properties_and_role_inputs_it_is_given() -> None:
    item = RoleInput("zz", binding="sel")
    request = EvaluationRequest(properties={"process": "ZZ"}, roles={"backgrounds": (item,)})
    assert request.properties == {"process": "ZZ"}
    assert request.roles["backgrounds"] == (item,)
    assert EvaluationRequest().roles == {} and EvaluationRequest().properties == {}
    with pytest.raises(EvaluationContractError, match="must be a tuple of RoleInput"):
        EvaluationRequest(roles={"backgrounds": [item]})  # type: ignore[dict-item]
