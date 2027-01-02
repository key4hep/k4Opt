"""The problem's spec (k4opt.execution.spec) and its frozen values: serialization and aliasing."""

from __future__ import annotations

import copy
import pickle
from collections.abc import Mapping
from dataclasses import replace
from typing import Any, cast

import pytest

from k4opt import frozen as frozen_module
from k4opt.execution.errors import ProblemConfigError
from k4opt.execution.spec import (
    GeometryDestination,
    MeasurementSpec,
    ProblemSpec,
    Reference,
    Sample,
    Stage,
    freeze,
    thaw,
)
from tests.support.specs import spec_of


def test_to_dict_is_plain_json_data(doc: dict[str, Any]) -> None:
    data = spec_of(doc).to_dict()
    # left out where the problem has one sample, always in the normalized form
    entry = doc["measurements"]["calo.single_particle_shower"]
    doc["measurements"]["calo.single_particle_shower"] = {
        "inputs": {"events": [{"sample": "gamma", "stage": "simulation"}]},
        "settings": entry["settings"],
    }
    assert data == doc  # same content, same shape
    measurements: Any = data["measurements"]
    assert list(measurements["calo.single_particle_shower"]) == ["inputs", "settings"]
    assert list(data) == list(doc)  # schema order

    def check(value: object) -> None:
        assert type(value) in {dict, list, str, int, float, bool, type(None)}
        if isinstance(value, dict):
            for key, item in value.items():
                assert isinstance(key, str)
                check(item)
        elif isinstance(value, list):
            for item in value:
                check(item)

    check(data)


def test_round_trip(doc: dict[str, Any]) -> None:
    problem = spec_of(doc)
    assert spec_of(problem.to_dict()) == problem
    assert problem.to_dict() == problem.to_dict()


def test_mutating_the_input_does_not_change_the_spec(doc: dict[str, Any]) -> None:
    problem = spec_of(doc)
    before = problem.to_dict()
    doc["samples"]["gamma"]["generation"]["particle"] = "e-"
    doc["samples"]["gamma"]["generation"]["direction"]["theta"].append(1)
    doc["measurements"]["calo.single_particle_shower"]["settings"]["collection"] = "Other"
    doc["parameters"]["ecal_cell_size"]["targets"]["geometry"] = "Other"
    doc["measurements"].clear()
    assert problem.to_dict() == before


def test_mutating_to_dict_does_not_change_the_spec(doc: dict[str, Any]) -> None:
    problem = spec_of(doc)
    before = problem.to_dict()
    data = cast(dict[str, Any], problem.to_dict())
    data["samples"]["gamma"]["generation"]["particle"] = "e-"
    data["samples"]["gamma"]["simulation"]["physics.list"] = "QGSP_BERT"
    data["parameters"].clear()
    assert problem.to_dict() == before


def test_stored_values_are_read_only(doc: dict[str, Any]) -> None:
    problem = spec_of(doc)
    stages = problem.samples["gamma"].stages
    generation = stages["generation"]
    with pytest.raises(TypeError):
        generation.options["particle"] = 1  # type: ignore[index]
    with pytest.raises(TypeError):
        stages["other"] = generation  # type: ignore[index]
    with pytest.raises(TypeError):
        problem.samples["other"] = problem.samples["gamma"]  # type: ignore[index]
    with pytest.raises(AttributeError):
        stages["simulation"].events = 1  # type: ignore[misc]
    with pytest.raises(AttributeError):
        problem.measurements[0].roles = {}  # type: ignore[misc]
    assert isinstance(generation.options["direction"]["theta"], tuple)  # type: ignore[index]


def test_directly_constructed_models_copy_their_input(doc: dict[str, Any]) -> None:
    settings: dict[str, Any] = {"a": {"b": [1, 2]}}
    options: dict[str, Any] = {"action.run": ["A"]}
    measured = [Reference("gamma", stage="simulation")]
    measurements = [
        MeasurementSpec(
            "e",
            settings=settings,
            roles={"events": measured},  # type: ignore[dict-item]
        )
    ]
    stages = {"simulation": Stage("simulation", executor="ddsim", options=options)}
    samples = {"gamma": Sample("gamma", stages)}
    problem = spec_of(doc)
    spec = ProblemSpec(
        problem.geometry,
        problem.parameters,
        measurements,  # type: ignore[arg-type]
        samples=samples,
    )
    settings["a"]["b"].append(3)
    options["action.run"].append("B")
    measurements.append(MeasurementSpec("f"))
    measured.append(Reference("pion", stage="simulation"))
    stages.clear()
    samples.clear()
    data: Any = spec.to_dict()
    assert data["measurements"] == {
        "e": {
            "inputs": {"events": [{"sample": "gamma", "stage": "simulation"}]},
            "settings": {"a": {"b": [1, 2]}},
        }
    }
    assert data["samples"] == {"gamma": {"simulation": {"executor": "ddsim", "action.run": ["A"]}}}
    assert isinstance(spec.measurements, tuple)


@pytest.mark.parametrize(
    "fields", [{}, {"executor": "gun", "file": "events.hepmc"}], ids=["neither", "both"]
)
def test_a_stage_is_run_or_given_as_a_file(fields: dict[str, Any]) -> None:
    with pytest.raises(ProblemConfigError, match="needs exactly one of 'executor' and 'file'"):
        Stage("generation", **fields)


@pytest.mark.parametrize(
    "given",
    [{}, {"measurement": "e", "stage": "simulation"}, {"sample": "gamma", "measurement": "e"}],
)
def test_a_reference_reads_a_measurement_or_the_stage_of_a_sample(given: dict[str, Any]) -> None:
    with pytest.raises(ProblemConfigError, match="a reference names"):
        Reference(**given)
    assert Reference(measurement="e").label == "e"
    assert Reference("gamma", stage="simulation").label == "gamma/simulation"


def test_spec_is_hashable_and_picklable(doc: dict[str, Any]) -> None:
    problem = spec_of(doc)
    assert hash(problem) == hash(spec_of(doc))
    assert pickle.loads(pickle.dumps(problem)) == problem


def test_optional_parts_are_omitted_from_to_dict(doc: dict[str, Any]) -> None:
    for key in ("name", "samples"):
        del doc[key]
    doc["measurements"]["calo.single_particle_shower"] = {}
    data: Any = spec_of(doc).to_dict()
    assert "name" not in data and "samples" not in data
    assert data["measurements"] == {"calo.single_particle_shower": {}}


def test_a_stage_without_events_omits_them() -> None:
    reconstruction = Stage("reconstruction", executor="k4run", options={"options": "reco.py"})
    assert reconstruction.to_dict() == {"executor": "k4run", "options": "reco.py"}


def test_canonical_target(doc: dict[str, Any]) -> None:
    doc["parameters"]["field"] = {
        "targets": {"geometry": "GlobalSolenoid.inner_field"},
    }
    first, second = spec_of(doc).parameters
    assert first.targets == (GeometryDestination("ECal_cell_size"),)
    assert second.targets == (GeometryDestination("GlobalSolenoid.inner_field"),)
    assert first.targets[0].canonical_target == "constants.ECal_cell_size"  # a constant, by name
    assert second.targets[0].canonical_target == "GlobalSolenoid.inner_field"


@pytest.mark.parametrize(
    ("value", "match"),
    [
        (float("nan"), "non-finite"),
        (float("inf"), "non-finite"),
        ({1: "x"}, "keys must be strings"),
        ({"a": {"b": {1, 2}}}, r"p\.a\.b: unsupported value of type set"),
        (b"bytes", "unsupported value of type bytes"),
    ],
)
def test_freeze_rejects_unrepresentable_values(value: object, match: str) -> None:
    with pytest.raises(ProblemConfigError, match=match):
        freeze({"a": {"b": value}} if not isinstance(value, dict) else value, "p")


def test_freeze_rejects_cycles_and_excessive_depth() -> None:
    cycle: list[object] = []
    cycle.append(cycle)
    with pytest.raises(ProblemConfigError, match="contains itself"):
        freeze({"a": cycle}, "p")
    deep: object = []
    for _ in range(200):
        deep = [deep]
    with pytest.raises(ProblemConfigError, match="nested deeper"):
        freeze(deep, "p")


def test_shared_but_acyclic_values_are_fine() -> None:
    shared = {"x": 1}
    assert thaw(freeze({"a": shared, "b": shared}, "p")) == {"a": {"x": 1}, "b": {"x": 1}}


def _alias_tower(depth: int) -> list[object]:
    """A list whose two items are the same list, nested ``depth`` times (like YAML aliases)."""
    node: list[object] = ["x", "x"]
    for _ in range(depth):
        node = [node, node]
    return node


def test_shared_values_are_frozen_once(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0
    original = frozen_module._freeze

    def counting(*args: Any) -> Any:
        nonlocal calls
        calls += 1
        return original(*args)

    monkeypatch.setattr(frozen_module, "_freeze", counting)
    freeze({"tower": _alias_tower(17)}, "p")
    assert calls < 100  # one visit per distinct container, not 2**17


def test_aliases_that_expand_too_far_are_refused() -> None:
    with pytest.raises(ProblemConfigError, match="aliases expand to more than"):
        freeze({"tower": _alias_tower(40)}, "p")


def test_only_what_aliases_repeat_is_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(frozen_module, "_MAX_VALUES", 10)
    long = freeze({"values": list(range(100))}, "p")
    assert isinstance(long, Mapping) and len(long["values"]) == 100  # type: ignore[arg-type]
    shared = list(range(4))
    freeze([shared, shared, shared], "p")
    with pytest.raises(ProblemConfigError, match="aliases expand to more than 10 values"):
        freeze([shared, shared, shared, shared], "p")


def test_aliases_below_the_limit_are_kept_and_shared_results_are_equal() -> None:
    frozen = freeze({"tower": _alias_tower(10)}, "p")
    assert isinstance(frozen, Mapping)
    tower = frozen["tower"]
    assert isinstance(tower, tuple)
    assert tower[0] == tower[1]
    assert len(thaw(frozen)["tower"]) == 2  # type: ignore[index]


def test_alias_tower_in_a_document_parses_quickly(doc: dict[str, Any]) -> None:
    doc["measurements"]["calo.single_particle_shower"]["settings"] = {"tower": _alias_tower(17)}
    problem = spec_of(doc)
    assert spec_of(doc) == problem


def test_equal_specs_hash_equally_whatever_the_key_order(doc: dict[str, Any]) -> None:
    entry = doc["measurements"]["calo.single_particle_shower"]
    entry["settings"] = {"x": 1, "y": {"a": 1, "b": 2}}
    first = spec_of(doc)
    entry["settings"] = {"y": {"b": 2, "a": 1}, "x": 1}
    second = spec_of(doc)
    assert first == second
    assert hash(first) == hash(second)
    assert len({first, second}) == 1
    # insertion order is still what iteration and serialization show
    assert list(second.measurements[0].settings) == ["y", "x"]
    measurements: Any = second.to_dict()["measurements"]
    assert list(measurements["calo.single_particle_shower"]["settings"]) == ["y", "x"]


def test_the_order_of_what_the_geometry_sets_means_nothing(doc: dict[str, Any]) -> None:
    written = {"ECal_cell_size": "5*mm", "HCal_cell_size": "30*mm", "Solenoid_field": "2*tesla"}
    made = []
    for order in (list(written), list(reversed(written))):
        doc["geometry"] = {"file": doc["geometry"], "set": {key: written[key] for key in order}}
        made.append(spec_of(doc))
        doc["geometry"] = doc["geometry"]["file"]
    first, second = made
    assert first == second and hash(first) == hash(second)
    assert first.to_dict() == second.to_dict()
    assert list(first.to_dict()["geometry"]["set"]) == list(second.to_dict()["geometry"]["set"])


def test_different_specs_are_still_different(doc: dict[str, Any]) -> None:
    other = copy.deepcopy(doc)
    other["samples"]["gamma"]["simulation"]["physics.list"] = "QGSP_BERT"
    assert spec_of(doc) != spec_of(other)
    renamed = copy.deepcopy(doc)  # a name is a label, but studies and records refer to it
    renamed["samples"] = {"photon": renamed["samples"]["gamma"]}
    assert spec_of(doc) != spec_of(renamed)


def _nested(levels: int, leaf: object) -> object:
    node = leaf
    for _ in range(levels):
        node = [node]
    return node


@pytest.mark.parametrize("shallow_first", [True, False])
def test_depth_of_a_shared_value_is_checked_at_every_use(shallow_first: bool) -> None:
    shared = _nested(40, "x")  # 40 levels deep on its own
    near, far = ("near", "far") if shallow_first else ("far", "near")
    document: dict[str, object] = {}
    for name in (near, far):
        document[name] = shared if name == "near" else _nested(30, shared)  # 71 levels
    with pytest.raises(ProblemConfigError, match="nested deeper"):
        freeze(document, "p")


def test_shared_value_within_the_depth_limit_is_fine_in_any_order() -> None:
    shared = _nested(20, "x")
    for order in (("a", "b"), ("b", "a")):
        document = {name: shared if name == "a" else _nested(20, shared) for name in order}
        assert thaw(freeze(document, "p")) == {"a": shared, "b": _nested(20, shared)}


@pytest.mark.parametrize("other", ["photon", "Photon"])
def test_a_problem_binds_a_name_once(doc: dict[str, Any], other: str) -> None:
    low, high = (MeasurementSpec(name, {"cut": cut}) for name, cut in (("photon", 1), (other, 5)))
    with pytest.raises(
        ProblemConfigError, match=f"measurements.{other}: must differ from 'photon'"
    ):
        replace(spec_of(doc), measurements=(low, high))
