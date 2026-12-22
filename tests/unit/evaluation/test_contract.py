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
    RoleInput,
    Status,
    result_from,
)
from k4opt.evaluation.models import _efficiency

M = Measurement("s", "m", 1)  # any measurement, for results that only need to be valid

# --- two evaluators behind the same protocol, run by hand, no Key4hep, no problem.yaml ---


class FakeSimulation:
    """Reads a prepared input and writes an artifact; it has no metric to report."""

    name = "fake.simulation"
    version = "1"

    def evaluate(self, request: EvaluationRequest) -> EvaluationResult:
        if request.workdir is None or "geometry" not in request.inputs:
            raise ValueError("needs a workdir and a 'geometry' input")
        out = request.workdir / "events.txt"
        geometry = request.inputs["geometry"].read_text()
        out.write_text(f"{request.events} events, seed {request.seed}, {geometry}")
        return EvaluationResult.valid(artifacts={"events": out})


@dataclass(frozen=True)
class FakeAnalysis:
    """Reads an artifact and reports a measurement with unit and uncertainty."""

    name: str = "fake.analysis"
    version: str = "2"

    def evaluate(self, request: EvaluationRequest) -> EvaluationResult:
        text = request.inputs["events"].read_text()
        n = int(text.split()[0])
        return EvaluationResult.valid(
            [Measurement("analysis", "n_events", n, unit="1", uncertainty=math.sqrt(n))],
            provenance={"counted": n},
        )


def run(evaluator: EvaluatorProtocol, request: EvaluationRequest) -> EvaluationResult:
    """Typed usage: mypy checks that the fakes, plain classes, satisfy the protocol."""
    return result_from(evaluator, evaluator.evaluate(request))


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
    assert (m.stage, m.metric, m.value, m.unit, m.uncertainty) == (
        "analysis",
        "n_events",
        25,
        "1",
        5.0,
    )
    assert measured.provenance == {"counted": 25}
    assert not measured.artifacts


def test_evaluator_identity_is_plain_attributes() -> None:
    assert (FakeSimulation().name, FakeSimulation().version) == ("fake.simulation", "1")
    assert (FakeAnalysis().name, FakeAnalysis().version) == ("fake.analysis", "2")


# --- Measurement ---


def test_measurement_minimal_and_optional_fields() -> None:
    m = Measurement("simulation", "ecal.rms", 1.5)
    assert m.unit is None and m.uncertainty is None  # not provided, which is not zero
    assert Measurement("s", "m", 3, uncertainty=0).uncertainty == 0
    assert Measurement("s", "m", 10**400).value == 10**400  # huge but finite


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf, True, False, "1", None, 1j])
def test_measurement_rejects_non_finite_and_non_numbers(value: Any) -> None:
    with pytest.raises(EvaluationContractError, match="value"):
        Measurement("s", "m", value)


@pytest.mark.parametrize("uncertainty", [-0.1, -1, math.nan, math.inf, True, "0.1"])
def test_measurement_rejects_bad_uncertainty(uncertainty: Any) -> None:
    with pytest.raises(EvaluationContractError, match="uncertainty"):
        Measurement("s", "m", 1.0, uncertainty=uncertainty)


@pytest.mark.parametrize("bad", ["", "  ", None, 3])
def test_measurement_rejects_blank_identifiers(bad: Any) -> None:
    with pytest.raises(EvaluationContractError, match="stage"):
        Measurement(bad, "m", 1)
    with pytest.raises(EvaluationContractError, match="metric"):
        Measurement("s", bad, 1)
    if bad is not None:
        with pytest.raises(EvaluationContractError, match="unit"):
            Measurement("s", "m", 1, unit=bad)


def test_identifiers_are_kept_exactly() -> None:
    m = Measurement(" odd stage ", "a.b", 1)
    assert m.stage == " odd stage "


def test_from_values_gives_the_mean_and_its_standard_error() -> None:
    m = Measurement.from_values("s", "m", [2, 4, 4, 4, 5, 5, 7, 9], unit="1")
    assert (m.stage, m.metric, m.unit, m.value) == ("s", "m", "1", 5)
    assert m.uncertainty == pytest.approx(math.sqrt(32 / 7) / math.sqrt(8))  # s with ddof=1


def test_from_values_of_one_value_has_no_uncertainty_not_a_zero_one() -> None:
    m = Measurement.from_values("s", "m", [12])
    assert (m.value, m.uncertainty) == (12, None)


def test_from_values_of_identical_values_has_a_zero_uncertainty() -> None:
    assert Measurement.from_values("s", "m", [5, 5, 5]).uncertainty == 0


def test_from_values_of_true_and_false_is_an_efficiency_with_an_uncertainty() -> None:
    half = Measurement.from_values("s", "m", [True, False] * 500, unit="1")
    assert (half.value, half.unit) == (0.5, "1")
    assert half.uncertainty == pytest.approx(math.sqrt(0.25 / 1000), rel=0.01)
    for passed in (True, False):  # every event or none: never known for certain
        m = Measurement.from_values("s", "m", [passed] * 50)
        assert (m.value, m.uncertainty) == (float(passed), pytest.approx(0.0189, abs=1e-4))
    assert Measurement.from_values("s", "m", [True]).uncertainty == pytest.approx(math.sqrt(1 / 18))
    with pytest.raises(EvaluationContractError, match="must be a number, got True"):
        Measurement.from_values("s", "m", [True, 0.5])  # one or the other


@pytest.mark.parametrize("total", [10**3, 10**8, 10**9, 10**15])
def test_the_uncertainty_of_an_efficiency_holds_for_any_number_of_entries(total: int) -> None:
    for passed in (0, 1, total - 1, total):  # 1 / total and sqrt(2) / total
        _, uncertainty = _efficiency(passed, total)
        expected = math.sqrt(2 if passed in (1, total - 1) else 1) / total
        assert uncertainty == pytest.approx(expected, rel=0.01)


@pytest.mark.parametrize("true", [0.003, 0.01, 0.5, 0.95, 0.997])
def test_the_uncertainty_of_an_efficiency_covers_the_truth_as_often_as_it_says(
    true: float,
) -> None:
    covered = 0.0
    for passed in range(143):
        m = Measurement.from_values("s", "m", [True] * passed + [False] * (142 - passed))
        assert m.uncertainty is not None
        if abs(m.value - true) <= m.uncertainty:
            covered += math.comb(142, passed) * true**passed * (1 - true) ** (142 - passed)
    assert covered > 0.63  # of 0.68; s / sqrt(N) covers 0.28 of the outermost two


def test_from_values_needs_values_and_finite_ones() -> None:
    with pytest.raises(EvaluationContractError, match="no values"):
        Measurement.from_values("s", "m", [])
    with pytest.raises(EvaluationContractError, match="finite"):
        Measurement.from_values("s", "m", [1.0, math.inf])


def test_from_values_too_large_to_average_is_a_contract_error() -> None:
    with pytest.raises(EvaluationContractError, match="too large to average"):
        Measurement.from_values("s", "m", [10**400, 1])


def test_other_real_numbers_are_stored_as_python_numbers() -> None:
    # Fraction is a numbers.Real like numpy.float32, so this needs no numpy
    m = Measurement("s", "m", Fraction(1, 4), uncertainty=Fraction(1, 8))
    assert (m.value, m.uncertainty) == (0.25, 0.125)
    assert type(m.value) is float and type(m.uncertainty) is float
    assert Measurement.from_values("s", "m", [Fraction(1), Fraction(3)]).value == 2
    result = EvaluationResult.valid(provenance={"x": Fraction(1, 2)})
    assert result.provenance["x"] == 0.5 and type(result.provenance["x"]) is float
    with pytest.raises(EvaluationContractError, match="value"):
        Measurement("s", "m", Decimal("1.5"))  # not a numbers.Real


def test_numpy_numbers_are_stored_as_python_numbers() -> None:
    np = pytest.importorskip("numpy")
    m = Measurement("s", "m", np.int64(3), uncertainty=np.float32(0.5))
    assert (m.value, m.uncertainty) == (3, 0.5)
    assert type(m.value) is int and type(m.uncertainty) is float
    with pytest.raises(EvaluationContractError, match="value"):
        Measurement("s", "m", np.bool_(True))  # a boolean is not a number
    with pytest.raises(EvaluationContractError, match="finite"):
        Measurement("s", "m", np.float32("nan"))
    result = EvaluationResult.valid(provenance={"n": np.int64(7), "x": np.float32(0.5)})
    assert result.provenance == {"n": 7, "x": 0.5}
    assert type(result.provenance["n"]) is int and type(result.provenance["x"]) is float


def test_measurement_is_frozen() -> None:
    with pytest.raises(FrozenInstanceError):
        Measurement("s", "m", 1).value = 2  # type: ignore[misc]


# --- EvaluationResult ---


def test_result_defaults_and_statuses() -> None:
    valid = EvaluationResult.valid([Measurement("s", "m", 1)])
    assert valid.status is Status.VALID and valid.status == "valid"
    assert not valid.artifacts and not valid.provenance and valid.message is None
    for result, status in (
        (EvaluationResult.invalid("too leaky"), Status.INVALID),
        (EvaluationResult.failed("ddsim exited with 1"), Status.FAILED),
    ):
        assert result.status is status
        assert result.measurements == () and not result.artifacts and not result.provenance
    with pytest.raises(EvaluationContractError, match="status"):
        EvaluationResult("ok")  # type: ignore[arg-type]
    assert EvaluationResult("valid", (Measurement("s", "m", 1),)).status is Status.VALID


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
    result = make("too leaky", [Measurement("simulation", "containment", 0.4)])
    assert result.measurements == (Measurement("simulation", "containment", 0.4),)
    assert result.message == "too leaky"


def test_measurements_given_as_a_list_are_stored_as_a_tuple() -> None:
    given: list[Measurement] = [Measurement("s", "m", 1)]
    result = EvaluationResult.valid(given)
    given.append(Measurement("s", "other", 2))
    assert result.measurements == (Measurement("s", "m", 1),)


def test_one_result_may_mix_stages() -> None:
    result = EvaluationResult.valid(
        [
            Measurement("simulation", "ecal.rms", 1.0),
            Measurement("reconstruction", "ecal.rms", 2.0),  # same metric name, other stage
            Measurement("analysis", "mass", 91.2, unit="GeV", uncertainty=0.1),
        ]
    )
    assert [m.stage for m in result.measurements] == ["simulation", "reconstruction", "analysis"]


def test_duplicate_stage_metric_is_rejected() -> None:
    with pytest.raises(EvaluationContractError, match=r"duplicate measurement.*'a'.*'s'"):
        EvaluationResult.valid([Measurement("s", "a", 1), Measurement("s", "a", 2)])


def test_measurements_must_be_measurements() -> None:
    with pytest.raises(EvaluationContractError, match=r"measurements\[0\]"):
        EvaluationResult("valid", [("s", "m", 1)])  # type: ignore[arg-type]
    with pytest.raises(EvaluationContractError, match="list or tuple"):
        EvaluationResult("valid", Measurement("s", "m", 1))  # type: ignore[arg-type]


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


def test_provenance_is_copied_and_read_only() -> None:
    nested: dict[str, Any] = {"versions": {"dd4hep": "1.30"}, "argv": ["ddsim", "-N", "1"]}
    result = EvaluationResult.valid([M], provenance=nested)
    nested["versions"]["dd4hep"] = "changed"
    nested["argv"].append("x")
    assert result.provenance == {"versions": {"dd4hep": "1.30"}, "argv": ("ddsim", "-N", "1")}
    with pytest.raises(TypeError):
        result.provenance["new"] = 1  # type: ignore[index]
    with pytest.raises(EvaluationContractError, match=r"provenance\.when"):
        EvaluationResult.valid([M], provenance={"when": cast(Any, object())})
    with pytest.raises(EvaluationContractError, match="non-finite"):
        EvaluationResult.valid([M], provenance={"x": math.nan})


def test_result_equality() -> None:
    a = EvaluationResult.valid([Measurement("s", "m", 1.0)], provenance={"k": (1,)})
    b = EvaluationResult.valid([Measurement("s", "m", 1.0)], provenance={"k": (1,)})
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


@pytest.mark.parametrize("field", ["artifacts", "provenance"])
def test_result_mappings_must_be_mappings(field: str) -> None:
    with pytest.raises(EvaluationContractError, match=field):
        EvaluationResult.valid([M], **{field: [("a", 1)]})  # type: ignore[arg-type]


def test_message_must_be_text() -> None:
    with pytest.raises(EvaluationContractError, match="message"):
        EvaluationResult.failed(cast(Any, ValueError("boom")))


@pytest.mark.parametrize("measurements", [{Measurement("s", "m", 1)}, iter([]), {"a": 1}])
def test_measurements_must_be_ordered_sequences(measurements: Any) -> None:
    with pytest.raises(EvaluationContractError, match="list or tuple"):
        EvaluationResult("valid", measurements)


# --- what a combined evaluator reads: role inputs ---------------------------------------------


def test_a_role_input_is_an_evaluation_or_a_stage_of_a_sample() -> None:
    histogram = Artifact("zz/sel#histogram", Path("/run/h.json"), 3, "0" * 64)
    selected = Measurement("analysis", "selected", -2.5, "1")  # signed weights: any sum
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
    assert item.measurement("analysis", "selected") is selected
    assert item.measurements == (selected,)
    assert item.properties == {"cross_section": {"value": 1360, "unit": "fb"}}
    assert item.settings == {"cut": (1, 2)}  # read-only copies
    with pytest.raises(EvaluationContractError, match=re.escape("zz/sel has no measurement a/b")):
        item.measurement("a", "b")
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
