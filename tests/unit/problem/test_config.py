"""Loading and validating problem documents."""

from __future__ import annotations

import copy
import datetime
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt import ConfigError, K4OptError
from k4opt.problem import (
    Constraint,
    GeometryDestination,
    MetricRef,
    Objective,
    ProblemConfigError,
    load_problem,
    parse_problem,
)
from k4opt.problem.config import constraints_of, objectives_of
from k4opt.problem.models import essential
from tests.support.problems import optimization

Write = Callable[..., Path]
EXAMPLE = (
    Path(__file__).resolve().parents[3]
    / "examples"
    / "workspace"
    / "problems"
    / "cld-ecal-granularity.yaml"
)


@pytest.fixture
def write(tmp_path: Path) -> Write:
    """Write text/bytes to a file under ``tmp_path`` and return its path."""

    def _write(content: bytes | str, name: str = "problem.yaml") -> Path:
        path = tmp_path / name
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
        return path

    return _write


def reject(data: object, message: str) -> None:
    """Assert that ``data`` is refused with ``message`` (a literal fragment)."""
    with pytest.raises(ProblemConfigError, match=re.escape(message)):
        parse_problem(data)


def objectives(doc: dict[str, Any], raw: object = None) -> tuple[Objective, ...]:
    """The objectives ``raw`` (a study's; :func:`optimization`'s by default) of the problem
    ``doc``."""
    return objectives_of(parse_problem(doc), optimization()["objectives"] if raw is None else raw)


def constraints(doc: dict[str, Any], raw: object = None) -> tuple[Constraint, ...]:
    """The constraints ``raw`` (a study's; :func:`optimization`'s by default) of the problem
    ``doc``."""
    return constraints_of(parse_problem(doc), optimization()["constraints"] if raw is None else raw)


def refuse(call: Callable[[], object], message: str) -> None:
    """Assert that ``call()`` is refused with ``message`` (a literal fragment)."""
    with pytest.raises(ProblemConfigError, match=re.escape(message)):
        call()


# --- happy paths -----------------------------------------------------------------------


def test_loads_the_checked_in_example() -> None:
    # the CLD geometry is not part of the repository, so only the parse is checked
    problem = parse_problem(yaml.safe_load(EXAMPLE.read_text()), source=EXAMPLE)
    assert problem.name == "cld-ecal-granularity"
    assert problem.geometry == "FCCee/CLD/compact/CLD_o2_v09/CLD_o2_v09.xml"
    (parameter,) = problem.parameters
    (destination,) = parameter.targets
    assert isinstance(destination, GeometryDestination)
    assert destination.reference == "ECal_cell_size"
    assert destination.canonical_target == "constants.ECal_cell_size"
    assert parameter.name == "ecal_cell_size"
    assert (parameter.kind, parameter.unit, parameter.default) == ("continuous", "mm", None)
    assert parameter.geometry_default  # CLD's own value, read when loaded with its geometry
    assert [(e.binding, e.implementation, e.version, e.stage) for e in problem.evaluators] == [
        ("calo.photon", "evaluators/calo_photon.py:CaloPhoton", None, "simulation")
    ]
    assert problem.evaluators[0].collections == {"hits": "ECalBarrelCollection"}
    assert problem.evaluators[0].settings == {"threshold": {"value": 70, "unit": "keV"}}
    assert problem.evaluators[0].samples == ("gamma_10gev",)  # the problem's only sample
    (sample,) = problem.samples.values()
    assert sample.name == "gamma_10gev"
    generation, simulation = sample.stages.values()
    assert (generation.type, generation.executor) == ("generation", "gun")  # the default
    generator: Any = generation.options
    assert generator["particle"] == "gamma"
    assert generator["direction"]["theta"] == (80, 100)
    # how many events, from which seed: its studies'
    assert (simulation.executor, simulation.events, simulation.seed) == ("ddsim", None, None)
    assert simulation.options == {"physics.list": "FTFP_BERT"}
    assert parse_problem(problem.to_dict()) == problem
    # what to optimize of it is its study's: the problem holds no domains and no criteria
    study = yaml.safe_load((EXAMPLE.parents[1] / "studies" / EXAMPLE.name).read_text())
    found = objectives_of(problem, study["optimization"]["objectives"])
    assert [(o.sample, o.evaluator, o.stage, o.metric, o.direction) for o in found] == [
        ("gamma_10gev", "calo.photon", "simulation", "ecal_barrel.angular_residual", "minimize"),
        ("gamma_10gev", "calo.photon", "simulation", "ecal_barrel.fired_cells", "minimize"),
    ]


def test_a_problem_holds_no_domains_and_no_criteria(doc: dict[str, Any]) -> None:
    spec = parse_problem(doc)
    assert not any(key in spec.to_dict() for key in ("objectives", "constraints", "optimization"))
    assert "range" not in spec.to_dict()["parameters"]["ecal_cell_size"]  # type: ignore[index]
    for key, value in optimization().items():
        if key == "parameters":
            continue
        reject(doc | {key: value}, f"top level: unknown key(s) ['{key}']")
    doc["parameters"]["ecal_cell_size"]["range"] = [4.0, 8.0]
    reject(doc, "parameters.ecal_cell_size: unknown key(s) ['range']")


def test_parses_in_memory_data_without_a_file(doc: dict[str, Any]) -> None:
    assert parse_problem(doc).name == "demo"


def test_name_defaults_to_the_file_stem(doc: dict[str, Any], tmp_path: Path) -> None:
    del doc["name"]
    assert parse_problem(doc).name is None
    assert parse_problem(doc, source=tmp_path / "my-study.yaml").name == "my-study"


def test_minimal_document(doc: dict[str, Any]) -> None:
    # an evaluator that reads no stage measures the candidate, and needs no samples; a parameter
    # needs no default: a candidate then gives its value
    for key in ("name", "samples"):
        del doc[key]
    del doc["parameters"]["ecal_cell_size"]["default"]
    doc["evaluators"] = {"calo.single_particle_shower": {}}
    problem = parse_problem(doc)
    assert problem.samples == {} and problem.parameters[0].default is None
    (entry,) = problem.evaluators
    assert not entry.settings and entry.stage is None and entry.implementation is None
    assert entry.samples == () and objectives(doc)[0].sample is None
    assert "samples" not in problem.to_dict()
    assert problem.to_dict()["evaluators"] == {"calo.single_particle_shower": {}}


def test_integer_and_categorical_parameters(doc: dict[str, Any]) -> None:
    doc["parameters"] |= {
        "n": {
            "targets": {"geometry": "T.layer[id=1].n"},
            "type": "integer",
        },
        "mode": {
            "targets": {"geometry": "Mode"},
            "type": "categorical",
            "choices": ["a", "b"],
        },
        "flag": {
            "targets": {"geometry": "Flag"},
            "type": "categorical",
            "choices": [True, False],
        },
        "num": {
            "targets": {"geometry": "Num"},
            "type": "categorical",
            "choices": [1, 2.5],
        },
    }
    kinds = [(p.kind, p.choices) for p in parse_problem(doc).parameters[1:]]
    assert kinds == [
        ("integer", None),
        ("categorical", ("a", "b")),
        ("categorical", (True, False)),
        ("categorical", (1, 2.5)),
    ]


def test_constraints_with_min_max_or_both(doc: dict[str, Any]) -> None:
    raw = [
        {"stage": "s", "metric": "a", "min": 1, "scale": 1},
        {"stage": "s", "metric": "b", "max": 2.5, "unit": "mm", "scale": 0.5},
        {"stage": "s", "metric": "c", "min": 1, "max": 1, "scale": 3},
    ]
    assert [(c.min, c.max, c.scale) for c in constraints(doc, raw)] == [
        (1, None, 1),
        (None, 2.5, 0.5),
        (1, 1, 3),
    ]


def test_a_constraint_on_one_metric_needs_no_scale(doc: dict[str, Any]) -> None:
    (constraint,) = constraints(doc, [{"stage": "s", "metric": "a", "min": 1, "max": 3}])
    assert constraint.scale is None and "scale" not in constraint.to_dict()


def test_constraints_on_several_metrics_each_need_a_scale(doc: dict[str, Any]) -> None:
    # the optimizer adds how far a candidate is beyond each limit: only meaningful in units of
    # each metric's characteristic size, never in whichever unit happens to be largest
    raw = [
        {"stage": "s", "metric": "a", "min": 1, "scale": 1},
        {"stage": "s", "metric": "b", "max": 2.5, "unit": "mm"},
        {"stage": "s", "metric": "c", "max": 7},
    ]
    with pytest.raises(
        ProblemConfigError, match=r"constraints\[1\], constraints\[2\]: needs a scale"
    ):
        constraints(doc, raw)


@pytest.mark.parametrize("scale", [0, -1.5, float("inf"), float("nan"), True, "1"])
def test_a_scale_is_a_positive_finite_number(doc: dict[str, Any], scale: object) -> None:
    with pytest.raises(ProblemConfigError, match=r"constraints\[0\]\.scale: must be"):
        constraints(doc, [{"stage": "s", "metric": "a", "max": 1, "scale": scale}])


def test_objective_and_constraint_may_share_a_metric(doc: dict[str, Any]) -> None:
    limit = constraints(doc, [{"stage": "simulation", "metric": "a.rms", "max": 2}])
    assert limit[0].ref == objectives(doc)[0].ref


def titled(doc: dict[str, Any]) -> dict[str, Any]:
    """``doc`` with a title on its parameter and its sample."""
    doc["parameters"]["ecal_cell_size"]["title"] = "ECAL cell size"
    doc["samples"]["gamma"]["title"] = "10 GeV γ"
    return doc


def test_titles_are_kept_and_change_nothing_but_what_a_reader_is_shown(
    doc: dict[str, Any],
) -> None:
    plain = parse_problem(copy.deepcopy(doc))
    spec = parse_problem(titled(doc))
    assert spec.parameters[0].title == "ECAL cell size"
    assert spec.samples["gamma"].title == "10 GeV γ"
    assert plain.parameters[0].title is None and plain.samples["gamma"].title is None
    study = optimization()
    study["objectives"][0]["title"] = "σ(E)/E"
    study["constraints"][0]["title"] = "Fired cells"
    (objective,) = objectives_of(spec, study["objectives"])
    (constraint,) = constraints_of(spec, study["constraints"])
    assert (objective.title, constraint.title) == ("σ(E)/E", "Fired cells")
    assert objective.ref == objectives(doc)[0].ref and constraint.ref == constraints(doc)[0].ref
    assert parse_problem(spec.to_dict()) == spec
    assert spec != plain
    assert essential(spec.to_dict()) == essential(plain.to_dict())


@pytest.mark.parametrize(
    ("title", "message"),
    [
        ("two\nlines", "must be one line"),
        ("ends in a line break\n", "must be one line"),  # as a YAML | block does
        ("  ", "must be a non-empty string"),
        (3, "must be a non-empty string"),
    ],
)
def test_a_title_is_one_line_of_text(doc: dict[str, Any], title: object, message: str) -> None:
    doc["parameters"]["ecal_cell_size"]["title"] = title
    reject(doc, f"parameters.ecal_cell_size.title: {message}")
    del doc["parameters"]["ecal_cell_size"]["title"]
    raw = optimization()["objectives"]
    raw[0]["title"] = title
    refuse(lambda: objectives(doc, raw), f"objectives[0].title: {message}")


def test_several_objectives_keep_their_order(doc: dict[str, Any]) -> None:
    raw = optimization()["objectives"]
    raw.append({"stage": "analysis", "metric": "x", "direction": "maximize"})
    assert [o.metric for o in objectives(doc, raw)] == ["a.rms", "x"]


# --- schema errors ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("version", "message"),
    [
        ("k4opt.problem/v2", "unsupported version 'k4opt.problem/v2'"),
        ("v1alpha1", "is not a k4opt problem schema"),
        (1, "schema_version: must be a string"),
        (None, "schema_version: must be a string"),
    ],
)
def test_schema_version_is_enforced(doc: dict[str, Any], version: object, message: str) -> None:
    doc["schema_version"] = version
    reject(doc, message)


def test_missing_schema_version(doc: dict[str, Any]) -> None:
    del doc["schema_version"]
    reject(doc, "missing required key(s) ['schema_version']")


def test_wrong_version_is_reported_before_unknown_keys(doc: dict[str, Any]) -> None:
    doc["schema_version"] = "k4opt.problem/v9"
    doc["new_in_v9"] = {}
    reject(doc, "unsupported version")


@pytest.mark.parametrize("key", ["geometry", "parameters", "evaluators"])
def test_missing_top_level_sections(doc: dict[str, Any], key: str) -> None:
    del doc[key]
    reject(doc, f"missing required key(s) ['{key}']")


@pytest.mark.parametrize(
    ("path", "message"),
    [
        ((), "top level: unknown key(s) ['extra']"),
        (("parameters", "ecal_cell_size"), "parameters.ecal_cell_size: unknown key(s) ['extra']"),
        (
            ("parameters", "ecal_cell_size", "targets"),
            "parameters.ecal_cell_size.targets: unknown key(s) ['extra']",
        ),
        (("samples", "gamma"), "samples.gamma: unknown key(s) ['extra']"),
        (("samples", "gamma", "generation"), "samples.gamma.generation: unknown key(s) ['extra']"),
        (
            ("evaluators", "calo.single_particle_shower"),
            "evaluators.calo.single_particle_shower: unknown key(s) ['extra']",
        ),
    ],
)
def test_unknown_keys_are_rejected_with_a_location(
    doc: dict[str, Any], path: tuple[str | int, ...], message: str
) -> None:
    node: Any = doc
    for step in path:
        node = node[step]
    node["extra"] = 1
    reject(doc, message)


@pytest.mark.parametrize("section", ["objectives", "constraints"])
def test_unknown_keys_of_criteria_are_rejected_with_a_location(
    doc: dict[str, Any], section: str
) -> None:
    raw = optimization()[section]
    raw[0]["extra"] = 1
    read = objectives if section == "objectives" else constraints
    refuse(lambda: read(doc, raw), f"{section}[0]: unknown key(s) ['extra']")


def test_the_collections_of_an_evaluator_are_kept_by_role(doc: dict[str, Any]) -> None:
    doc["evaluators"]["calo.single_particle_shower"]["collections"] = {
        "hits": "ECalBarrelCollection",
        "particles": "Truth",
    }
    problem = parse_problem(doc)
    assert problem.evaluators[0].collections == {
        "hits": "ECalBarrelCollection",
        "particles": "Truth",
    }
    data: Any = problem.to_dict()
    assert data["evaluators"]["calo.single_particle_shower"]["collections"] == {
        "hits": "ECalBarrelCollection",
        "particles": "Truth",
    }
    assert parse_problem(problem.to_dict()) == problem


@pytest.mark.parametrize(
    ("collections", "message"),
    [
        (["ECalBarrelCollection"], "collections: must be a mapping, got list"),
        ({"hits": ""}, "collections.hits: must be a non-empty string"),
        ({"hits": 3}, "collections.hits: must be a non-empty string"),
        ({1: "C"}, "collections: keys must be strings"),
    ],
)
def test_collection_errors(doc: dict[str, Any], collections: object, message: str) -> None:
    doc["evaluators"]["calo.single_particle_shower"]["collections"] = collections
    reject(doc, f"evaluators.calo.single_particle_shower.{message}")


def test_collections_need_the_stage_they_are_read_from(doc: dict[str, Any]) -> None:
    del doc["samples"], doc["evaluators"]["calo.single_particle_shower"]["stage"]
    doc["evaluators"]["calo.single_particle_shower"]["collections"] = {
        "hits": "ECalBarrelCollection"
    }
    reject(
        doc,
        "evaluators.calo.single_particle_shower.collections: collections are read from the file "
        "of the stage",
    )


def test_unknown_keys_inside_settings_are_allowed(doc: dict[str, Any]) -> None:
    doc["evaluators"]["calo.single_particle_shower"]["settings"] = {
        "anything": {"goes": [1, "x", None, True]}
    }
    assert parse_problem(doc).evaluators[0].to_dict()["settings"] == {
        "anything": {"goes": [1, "x", None, True]}
    }


def test_several_evaluators_keep_their_order_and_own_settings(doc: dict[str, Any]) -> None:
    doc["evaluators"]["detector.cost"] = {"version": "2"}
    problem = parse_problem(doc)
    first, second = problem.evaluators
    assert (first.binding, first.version, second.binding, second.version) == (
        "calo.single_particle_shower",
        None,  # whichever version its class declares
        "detector.cost",
        "2",  # the version its class must declare
    )
    assert first.settings == {"collection": "ECalBarrelCollection"} and second.settings == {}
    assert problem.bindings == ("calo.single_particle_shower", "detector.cost")
    assert parse_problem(problem.to_dict()) == problem


def test_an_evaluator_binding_needs_no_name_version_or_implementation(doc: dict[str, Any]) -> None:
    # the binding is its name everywhere; its class (given by the caller here) declares the rest
    (entry,) = parse_problem(doc).evaluators
    assert (entry.binding, entry.implementation, entry.version) == (
        "calo.single_particle_shower",
        None,
        None,
    )
    for key in ("name", "as"):
        doc["evaluators"]["calo.single_particle_shower"][key] = "x"
        reject(doc, f"evaluators.calo.single_particle_shower: unknown key(s) ['{key}']")
        del doc["evaluators"]["calo.single_particle_shower"][key]


@pytest.mark.parametrize(
    ("reference", "message"),
    [
        ("evaluators/shower.py:Shower", None),
        ("k4opt_showers.calo:Shower", None),
        ("evaluators/shower.py", "expected FILE.py:Class or package.module:Class"),
        ("my-showers:Shower", "is neither a .py file nor a module name"),
        (3, "must be a non-empty string"),
    ],
)
def test_an_implementation_is_a_file_or_module_and_a_class(
    doc: dict[str, Any], reference: object, message: str | None
) -> None:
    doc["evaluators"]["calo.single_particle_shower"]["implementation"] = reference
    if message is None:
        problem = parse_problem(doc)  # nothing is imported: the file need not exist
        assert problem.evaluators[0].implementation == reference
        assert parse_problem(problem.to_dict()) == problem
    else:
        reject(doc, "evaluators.calo.single_particle_shower.implementation: ")
        reject(doc, message)


@pytest.mark.parametrize(
    ("evaluators", "message"),
    [
        ({}, "evaluators: must bind at least one evaluator"),
        ([{"name": "x"}], "evaluators: must be a mapping, got list"),
        ({"x": "calo.photon"}, "evaluators.x: must be a mapping, got str"),
        ({"x": {"extra": 1}}, "evaluators.x: unknown key(s) ['extra']"),
        ({"x": {"version": 1}}, "evaluators.x.version: must be a non-empty string"),
        ({"x": {"version": ""}}, "evaluators.x.version: must be a non-empty string"),
        ({"a/b": {}}, "evaluators: 'a/b' must start"),
        ({"..": {}}, "evaluators: '..' must start"),
        ({"-x": {}}, "must start with a letter or digit"),
        # records name the geometry and the stages by name, beside the evaluators
        ({"geometry": {}}, "evaluators.geometry: 'geometry' names a step"),
        ({"simulation": {}}, "reserved: geometry, generation, simulation"),
        # a run directory per binding: a file system that folds case would hold one for both
        (
            {"x": {}, "X": {}},
            "evaluators.X: 'X' differs only in case from 'x', which run directories may not "
            "tell apart",
        ),
    ],
)
def test_evaluator_mapping_errors(doc: dict[str, Any], evaluators: object, message: str) -> None:
    doc["evaluators"] = evaluators
    reject(doc, message)


def test_one_implementation_can_be_bound_twice_under_two_names(doc: dict[str, Any]) -> None:
    first = doc["evaluators"]["calo.single_particle_shower"]
    first["implementation"] = "evaluators/shower.py:Shower"
    doc["evaluators"]["shower_tight"] = first | {"settings": {"collection": "Other"}}
    problem = parse_problem(doc)
    assert [(e.binding, e.implementation) for e in problem.evaluators] == [
        ("calo.single_particle_shower", "evaluators/shower.py:Shower"),
        ("shower_tight", "evaluators/shower.py:Shower"),
    ]
    # the same metric of two bindings: two objectives, not a duplicate
    raw = optimization()["objectives"]
    raw[0]["evaluator"] = "calo.single_particle_shower"
    raw.append(raw[0] | {"evaluator": "shower_tight"})
    assert [o.label for o in objectives(doc, raw)] == [
        "gamma/calo.single_particle_shower/simulation/a.rms",
        "gamma/shower_tight/simulation/a.rms",
    ]
    limits = optimization()["constraints"]
    limits[0]["evaluator"] = "shower_tight"
    ref = MetricRef("shower_tight", "simulation", "a.cells", "gamma")
    assert constraints(doc, limits)[0].ref == ref
    data: Any = problem.to_dict()
    assert list(data["evaluators"]) == ["calo.single_particle_shower", "shower_tight"]
    assert parse_problem(data) == problem


def test_an_objective_of_the_one_evaluator_may_leave_it_out(doc: dict[str, Any]) -> None:
    problem = parse_problem(doc)
    (objective,) = objectives(doc)
    (constraint,) = constraints(doc)
    ref = MetricRef("calo.single_particle_shower", "simulation", "a.rms", "gamma")
    assert objective.ref == ref
    assert objective.label == "gamma/calo.single_particle_shower/simulation/a.rms"
    assert (constraint.sample, constraint.evaluator) == ("gamma", "calo.single_particle_shower")
    # the normalized forms, as records and studies hold them, name them always
    data: Any = problem.to_dict()
    assert data["evaluators"]["calo.single_particle_shower"]["samples"] == ["gamma"]
    for item in (objective, constraint):
        assert item.to_dict()["sample"] == "gamma"
        assert item.to_dict()["evaluator"] == "calo.single_particle_shower"
    assert objectives(doc, [objective.to_dict()]) == (objective,)
    assert constraints(doc, [constraint.to_dict()]) == (constraint,)
    assert parse_problem(data) == problem
    named = copy.deepcopy(doc)
    named["evaluators"]["calo.single_particle_shower"]["samples"] = ["gamma"]
    assert parse_problem(named) == problem


@pytest.mark.parametrize("section", ["objectives", "constraints"])
def test_an_objective_or_constraint_of_several_evaluators_must_name_one(
    doc: dict[str, Any], section: str
) -> None:
    doc["evaluators"]["detector.cost"] = {}
    read = objectives if section == "objectives" else constraints
    refuse(
        lambda: read(doc),
        f"{section}[0]: the problem has the evaluations gamma/calo.single_particle_shower, "
        "detector.cost; add evaluator: (and sample:) to say which one measures this metric",
    )


@pytest.mark.parametrize(
    ("evaluator", "message"),
    [
        ("detector.cost", "the problem has no evaluator 'detector.cost'; its evaluators are calo."),
        ("", "objectives[0].evaluator: must be a non-empty string"),
    ],
)
def test_an_objective_must_name_an_evaluator_of_the_problem(
    doc: dict[str, Any], evaluator: str, message: str
) -> None:
    raw = optimization()["objectives"]
    raw[0]["evaluator"] = evaluator
    refuse(lambda: objectives(doc, raw), message)


def test_an_evaluator_may_be_marked_required_and_keeps_it_through_the_normalized_form(
    doc: dict[str, Any],
) -> None:
    data: Any = parse_problem(doc).to_dict()
    assert parse_problem(doc).evaluators[0].required is False
    assert "required" not in data["evaluators"]["calo.single_particle_shower"]
    doc["evaluators"]["calo.single_particle_shower"]["required"] = True
    problem = parse_problem(doc)
    assert problem.evaluators[0].required is True
    data = problem.to_dict()
    # so in the problem's identity
    assert data["evaluators"]["calo.single_particle_shower"]["required"] is True
    assert parse_problem(problem.to_dict()) == problem


@pytest.mark.parametrize("value", [False, "yes", 1, None])
def test_required_takes_true_alone(doc: dict[str, Any], value: object) -> None:
    doc["evaluators"]["calo.single_particle_shower"]["required"] = value
    reject(
        doc,
        f"evaluators.calo.single_particle_shower.required: must be true, got {value!r}; an "
        "evaluator that no objective, constraint or required evaluator reads is a diagnostic "
        "without it",
    )


def test_an_objective_names_a_binding_not_an_implementation(doc: dict[str, Any]) -> None:
    doc["evaluators"] = {
        "shower": doc["evaluators"]["calo.single_particle_shower"]
        | {"implementation": "calo.single_particle_shower:Shower"}
    }
    raw = optimization()["objectives"]
    raw[0]["evaluator"] = "calo.single_particle_shower"
    refuse(
        lambda: objectives(doc, raw),
        "objectives[0].evaluator: the problem has no evaluator 'calo.single_particle",
    )


@pytest.mark.parametrize(
    ("section", "value", "message"),
    [
        (
            "geometry",
            {"entry": "a.xml"},
            "geometry: unknown key(s) ['entry']; allowed: ['changes', 'description', 'file', "
            "'set']",
        ),
        ("parameters", [], "parameters: must be a mapping, got list"),
        ("parameters", {}, "parameters: must name at least one parameter"),
        ("parameters", {"x": "y"}, "parameters.x: must be a mapping, got str"),
        ("parameters", {"X": {}}, "parameter name 'X' must start with a lowercase letter"),
        ("parameters", {"a.b": {}}, "parameter name 'a.b' must start with a lowercase letter"),
        ("samples", "ddsim", "samples: must be a mapping"),
        ("samples", ["gamma"], "samples: must be a mapping"),
        ("samples", {}, "samples: must name at least one sample"),
    ],
)
def test_section_shapes(doc: dict[str, Any], section: str, value: object, message: str) -> None:
    doc[section] = value
    reject(doc, message)


@pytest.mark.parametrize(
    ("section", "value", "message"),
    [
        ("objectives", "min", "objectives: must be a list"),
        ("objectives", [], "objectives: must list at least one objective"),
        ("constraints", {}, "constraints: must be a list"),
        ("constraints", None, "constraints: must be a list"),
    ],
)
def test_criteria_shapes(doc: dict[str, Any], section: str, value: object, message: str) -> None:
    spec = parse_problem(doc)
    read = objectives_of if section == "objectives" else constraints_of
    refuse(lambda: read(spec, value), message)


@pytest.mark.parametrize("data", [None, [], "text", 3])
def test_document_must_be_a_mapping(data: object) -> None:
    reject(data, "top level: must be a mapping")


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda d: d.update(geometry="  "), "geometry: must be a non-empty string"),
        (lambda d: d.update(geometry=2026), "got int 2026; quote it"),
        (lambda d: d.update(geometry=datetime.date(2026, 10, 20)), "got date"),
        (lambda d: d.update(name=""), "name: must be a non-empty string"),
        (
            lambda d: shower(d).update(settings=[1]),
            "evaluators.calo.single_particle_shower.settings: must be a mapping, got list",
        ),
        (
            lambda d: shower(d).update(settings={"a": {1, 2}}),
            "evaluators.calo.single_particle_shower.settings.a: unsupported value",
        ),
        (lambda d: shower(d).update(settings={"a": float("nan")}), "non-finite"),
        (
            lambda d: shower(d).update(settings={"a": datetime.date(2026, 1, 1)}),
            "settings.a: unsupported",
        ),
        (
            lambda d: shower(d).update(settings={1: "x"}),
            "settings: mapping keys must be strings",
        ),
    ],
)
def test_field_errors(
    doc: dict[str, Any], edit: Callable[[dict[str, Any]], object], message: str
) -> None:
    edit(doc)
    reject(doc, message)


def shower(doc: dict[str, Any]) -> dict[str, Any]:
    """The entry of ``doc``'s one evaluator binding."""
    entry: dict[str, Any] = doc["evaluators"]["calo.single_particle_shower"]
    return entry


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda o: o.update(stage=""), "objectives[0].stage: must be a non-empty"),
        (lambda o: o.update(metric=" "), "objectives[0].metric: must be a non-empty"),
        (lambda o: o.update(direction="min"), "direction: must be one of"),
        (lambda o: o.pop("direction"), "missing required key(s) ['direction']"),
    ],
)
def test_objective_field_errors(
    doc: dict[str, Any], edit: Callable[[dict[str, Any]], object], message: str
) -> None:
    raw = optimization()["objectives"]
    edit(raw[0])
    refuse(lambda: objectives(doc, raw), message)


def test_identifiers_are_not_altered(doc: dict[str, Any]) -> None:
    doc["geometry"] = " padded/Entry.xml "
    raw = optimization()["objectives"]
    raw[0]["metric"] = " odd Metric "
    problem = parse_problem(doc)
    assert problem.geometry == " padded/Entry.xml "
    assert objectives(doc, raw)[0].metric == " odd Metric "


def test_non_string_keys_in_schema_objects(doc: dict[str, Any]) -> None:
    doc[1] = "x"
    reject(doc, "top level: keys must be strings, got 1")
    del doc[1]
    doc["parameters"]["ecal_cell_size"][True] = "x"  # YAML 1.1 `yes:` / `on:`
    reject(doc, "parameters.ecal_cell_size: keys must be strings, got True")


# --- parameters ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("param", "message"),
    [
        ({"targets": {"geometry": "X"}, "type": "categorical"}, "needs 'choices'"),
        ({"targets": {"geometry": "X"}, "type": "real"}, "type: must be one of"),
        ({"type": "continuous"}, "missing required key(s) ['targets']"),
        ({"targets": {}, "type": "continuous"}, "parameters.added.targets: must name at least one"),
        (
            {"targets": {"geometry": "X", "target": "Y"}, "type": "continuous"},
            "parameters.added.targets: unknown key(s) ['target']",
        ),
        (
            {"targets": {"geometry": ""}, "type": "continuous"},
            "targets.geometry: must be a non-empty",
        ),
        (
            {"targets": {"geometry": 5}, "type": "continuous"},
            "targets.geometry: must be a non-empty",
        ),
        (
            {"targets": "ECal_cell_size", "type": "continuous"},
            "parameters.added.targets: must be a mapping",
        ),
        # what a study searches is the study's: a number takes any value of its kind
        (
            {"targets": {"geometry": "X"}, "type": "continuous", "choices": [1]},
            "'choices' are the values a categorical parameter takes; a continuous parameter "
            "takes any number; what a study searches of it is the study's",
        ),
        (
            {"targets": {"geometry": "X"}, "type": "integer", "range": [1, 2]},
            "parameters.added: unknown key(s) ['range']",
        ),
        (
            {"targets": {"geometry": "X"}, "type": "categorical", "choices": ["a"], "unit": "mm"},
            "'unit' is not allowed",
        ),
        # units
        (
            {"targets": {"geometry": "X"}, "type": "continuous", "unit": ""},
            "unit: must be a non-empty",
        ),
        (
            {"targets": {"geometry": "X"}, "type": "continuous", "unit": 5},
            "unit: must be a non-empty",
        ),
        # choices
        (
            {"targets": {"geometry": "X"}, "type": "categorical", "choices": []},
            "must list at least one value",
        ),
        (
            {"targets": {"geometry": "X"}, "type": "categorical", "choices": "ab"},
            "choices: must be a list",
        ),
        (
            {"targets": {"geometry": "X"}, "type": "categorical", "choices": ["a", "a"]},
            "choices[1]: duplicate value 'a'",
        ),
        (
            {"targets": {"geometry": "X"}, "type": "categorical", "choices": [1, 1.0]},
            "duplicate value 1.0",
        ),
        (
            {"targets": {"geometry": "X"}, "type": "categorical", "choices": ["a", 1]},
            "values must all be of one kind",
        ),
        (
            {"targets": {"geometry": "X"}, "type": "categorical", "choices": [1, True]},
            "values must all be of one kind",
        ),
        (
            {"targets": {"geometry": "X"}, "type": "categorical", "choices": [None]},
            "choices[0]: values must be strings",
        ),
        (
            {"targets": {"geometry": "X"}, "type": "categorical", "choices": [[1]]},
            "choices[0]: values must be strings",
        ),
        (
            {
                "targets": {"geometry": "X"},
                "type": "categorical",
                "choices": [float("nan")],
            },
            "choices[0]: must be finite",
        ),
        (
            {"targets": {"geometry": "X"}, "type": "categorical", "choices": [""]},
            "choices[0]: must be a non-empty string",
        ),
    ],
)
def test_parameter_errors(doc: dict[str, Any], param: dict[str, Any], message: str) -> None:
    doc["parameters"]["added"] = param
    reject(doc, message)


def test_parameters_that_set_one_target_are_rejected(doc: dict[str, Any]) -> None:
    doc["parameters"]["again"] = {
        "targets": {"geometry": "ECal_cell_size"},
        "type": "continuous",
    }
    reject(
        doc,
        "parameters.again.targets.geometry: the geometry's constants.ECal_cell_size is set by "
        "parameters.ecal_cell_size already",
    )


def test_constant_and_target_spellings_are_one_target(doc: dict[str, Any]) -> None:
    doc["parameters"]["again"] = {
        "targets": {"geometry": "constants.ECal_cell_size"},
        "type": "continuous",
    }
    reject(doc, "constants.ECal_cell_size is set by parameters.ecal_cell_size already")


# --- objectives and constraints --------------------------------------------------------


# A study's, each a metric of an evaluation of the problem, read against it
# (k4opt.problem.config.objectives_of, constraints_of).


def test_duplicate_objectives(doc: dict[str, Any]) -> None:
    raw = optimization()["objectives"]
    raw.append({"stage": "simulation", "metric": "a.rms", "direction": "maximize"})
    refuse(
        lambda: objectives(doc, raw),
        "objectives[1]: duplicates objectives[0] (gamma/calo.single_particle_shower/simulation",
    )


def test_an_objective_written_with_and_without_its_evaluator_is_a_duplicate(
    doc: dict[str, Any],
) -> None:
    raw = optimization()["objectives"]
    raw.append(raw[0] | {"evaluator": "calo.single_particle_shower"})
    refuse(lambda: objectives(doc, raw), "objectives[1]: duplicates objectives[0]")


def test_same_metric_in_another_stage_is_not_a_duplicate(doc: dict[str, Any]) -> None:
    raw = optimization()["objectives"]
    raw.append({"stage": "analysis", "metric": "a.rms", "direction": "maximize"})
    assert len(objectives(doc, raw)) == 2


def test_duplicate_constraints(doc: dict[str, Any]) -> None:
    raw = optimization()["constraints"]
    raw.append({"stage": "simulation", "metric": "a.cells", "min": 1})
    refuse(lambda: constraints(doc, raw), "constraints[1]: duplicates constraints[0]")


@pytest.mark.parametrize(
    ("constraint", "message"),
    [
        ({"stage": "s", "metric": "m"}, "needs 'min' and/or 'max'"),
        (
            {"stage": "s", "metric": "m", "min": 3, "max": 2},
            "min must not exceed max, got min=3, max=2",
        ),
        ({"stage": "s", "metric": "m", "max": float("inf")}, "max: must be finite"),
        ({"stage": "s", "metric": "m", "min": float("nan")}, "min: must be finite"),
        ({"stage": "s", "metric": "m", "max": True}, "max: must be a number, got bool"),
        ({"stage": "s", "metric": "m", "max": "2"}, "max: must be a number, got str"),
        ({"stage": "s", "metric": "m", "max": None}, "max: must be a number"),
        ({"stage": "", "metric": "m", "max": 1}, "stage: must be a non-empty"),
        ({"stage": "s", "metric": 3, "max": 1}, "metric: must be a non-empty"),
        ({"stage": "s", "max": 1}, "missing required key(s) ['metric']"),
        ({"stage": "s", "metric": "m", "max": 1, "unit": ""}, "unit: must be a non-empty"),
    ],
)
def test_constraint_errors(doc: dict[str, Any], constraint: dict[str, Any], message: str) -> None:
    refuse(lambda: constraints(doc, [constraint]), message)


# --- YAML and file handling ------------------------------------------------------------


def good_yaml() -> str:
    return EXAMPLE.read_text(encoding="utf-8")


def test_errors_belong_to_the_k4opt_hierarchy() -> None:
    assert issubclass(ProblemConfigError, ConfigError)
    assert issubclass(ProblemConfigError, K4OptError)


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ProblemConfigError, match="problem file not found"):
        load_problem(tmp_path / "nope.yaml")


def test_directory_instead_of_file(tmp_path: Path) -> None:
    with pytest.raises(ProblemConfigError, match="not found"):
        load_problem(tmp_path)


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read any file")
def test_unreadable_file(write: Write) -> None:
    path = write(good_yaml())
    path.chmod(0)
    try:
        with pytest.raises(ProblemConfigError, match="cannot read"):
            load_problem(path)
    finally:
        path.chmod(0o644)


def test_invalid_utf8(write: Write) -> None:
    with pytest.raises(ProblemConfigError, match="not valid UTF-8"):
        load_problem(write(b"name: \xff\xfe\n"))


def test_error_names_the_file_and_location(write: Write) -> None:
    path = write(good_yaml().replace("type: continuous", "type: real"))
    with pytest.raises(ProblemConfigError) as info:
        load_problem(path)
    assert str(info.value).startswith(f"{path}: parameters.ecal_cell_size.type: must be one of")


@pytest.mark.parametrize(
    "text",
    [
        "a: [1, 2\n",  # syntax error
        "a: 1\na: 2\n",  # duplicate key
        "a: 1\n---\nb: 2\n",  # several documents
        "a: !!python/object/apply:os.system ['true']\n",  # code-executing tag
        "a: !!python/name:os.system\n",
        "? [1, 2]\n: x\n",  # unhashable key
        "a: 2026-02-30\n",  # a date PyYAML recognizes but cannot construct
        "a: 2026-13-01 10:00:00\n",
        "a: !!timestamp nonsense\n",
        "a: !!int abc\n",
        "a: !!float abc\n",
    ],
)
def test_yaml_level_errors(write: Write, text: str) -> None:
    with pytest.raises(ProblemConfigError, match="invalid YAML"):
        load_problem(write(text))


def test_an_unconstructible_value_names_its_position(write: Write) -> None:
    with pytest.raises(ProblemConfigError, match=r"(?s)invalid timestamp '2026-02-30'.*line 2"):
        load_problem(write("name: x\ngeometry: {when: 2026-02-30}\n"))


def test_duplicate_key_message_has_the_line(write: Write) -> None:
    with pytest.raises(ProblemConfigError, match=r"duplicate key 'geometry' \(line 3\)"):
        load_problem(write("name: x\ngeometry: a.xml\ngeometry: b.xml\n"))


def test_nested_duplicate_keys(write: Write) -> None:
    text = good_yaml().replace(
        "      physics.list: FTFP_BERT",
        "      physics.list: FTFP_BERT\n      physics.list: QGSP_BERT",
    )
    with pytest.raises(ProblemConfigError, match=r"duplicate key 'physics\.list'"):
        load_problem(write(text))


@pytest.mark.parametrize("text", ["", "# only a comment\n", "[]\n", "42\n"])
def test_non_mapping_documents(write: Write, text: str) -> None:
    with pytest.raises(ProblemConfigError, match="top level: must be a mapping"):
        load_problem(write(text))


def test_non_string_key_in_a_file(write: Write) -> None:
    with pytest.raises(ProblemConfigError, match="keys must be strings"):
        load_problem(write(good_yaml().replace("name:", "yes:", 1)))


def test_unquoted_date_is_flagged(write: Write) -> None:
    text = re.sub(r"^name: .*$", "name: 2026-10-20", good_yaml(), flags=re.MULTILINE)
    with pytest.raises(ProblemConfigError, match=r"name: must be a non-empty string, got date"):
        load_problem(write(text))


def test_disallowed_scalars_in_settings_from_yaml(write: Write) -> None:
    text = good_yaml().replace("      threshold:", "      when: 2026-10-20\n      threshold:")
    with pytest.raises(ProblemConfigError, match=r"settings\.when: unsupported value of type date"):
        load_problem(write(text))
    text = good_yaml().replace("      threshold:", "      blob: !!binary aGk=\n      threshold:")
    with pytest.raises(
        ProblemConfigError, match=r"settings\.blob: unsupported value of type bytes"
    ):
        load_problem(write(text))
    text = good_yaml().replace("      threshold:", "      s: !!set {a, b}\n      threshold:")
    with pytest.raises(ProblemConfigError, match=r"settings\.s: unsupported value of type set"):
        load_problem(write(text))
    text = good_yaml().replace("      threshold:", "      x: .nan\n      threshold:")
    with pytest.raises(ProblemConfigError, match="non-finite"):
        load_problem(write(text))


def test_recursive_aliases_are_rejected(write: Write) -> None:
    text = good_yaml().replace("      threshold:", "      loop: &a [*a]\n      threshold:")
    with pytest.raises(ProblemConfigError, match="contains itself"):
        load_problem(write(text))
    text = good_yaml().replace("      threshold:", "      loop: &a {x: *a}\n      threshold:")
    with pytest.raises(ProblemConfigError, match="contains itself"):
        load_problem(write(text))


def test_recursive_alias_in_a_schema_object_is_a_clean_error(write: Write) -> None:
    text = good_yaml().replace("type: continuous", "type: &a [*a, 1]")
    with pytest.raises(ProblemConfigError, match="type"):
        load_problem(write(text))


def test_very_deep_yaml_is_a_clean_error(write: Write) -> None:
    deep = "[" * 5000 + "]" * 5000
    with pytest.raises(ProblemConfigError):
        load_problem(write(f"name: x\ndeep: {deep}\n"))


def test_aliases_and_merge_keys_are_supported(write: Write) -> None:
    text = """
schema_version: k4opt.problem/v1alpha1
geometry: g.xml
parameters:
  x: &base {targets: {geometry: X}, type: integer, unit: mm, default: 2}
  y:
    <<: *base
    targets: {geometry: Y}
evaluators: {e: {}}
"""
    problem = parse_problem(yaml.safe_load(text))
    assert [(p.name, p.kind, p.unit, p.default) for p in problem.parameters] == [
        ("x", "integer", "mm", 2),
        ("y", "integer", "mm", 2),
    ]
    assert problem.parameters[1].targets == (GeometryDestination("Y"),)


# a destination that reads its value as a double refuses such values; an evaluator setting does not
SETTING = {"evaluators": {"calo.single_particle_shower": "size"}}


@pytest.mark.parametrize("huge", [10**400, -(10**400)], ids=["positive", "negative"])
def test_huge_integers_are_ordinary_numbers(doc: dict[str, Any], huge: int) -> None:
    doc["parameters"]["ecal_cell_size"]["targets"] = SETTING
    doc["parameters"]["ecal_cell_size"]["default"] = huge
    problem = parse_problem(doc)
    assert problem.parameters[0].default == huge
    assert parse_problem(problem.to_dict()) == problem
    (limit,) = constraints(doc, [{"stage": "s", "metric": "m", "max": 10**400}])
    assert limit.max == 10**400


def test_time_limits_are_part_of_the_problem(doc: dict[str, Any]) -> None:
    doc["timeout"] = 3600
    doc["samples"]["gamma"]["simulation"]["timeout"] = 7200.5
    shower(doc)["timeout"] = 60
    spec = parse_problem(doc)
    assert spec.timeout == 3600 and spec.evaluators[0].timeout == 60
    assert spec.samples["gamma"].stages["simulation"].timeout == 7200.5
    assert parse_problem(spec.to_dict()) == spec  # written back as given: the study's identity


@pytest.mark.parametrize("value", [0, -5.0, float("nan"), float("inf"), True, "60", 10**400])
@pytest.mark.parametrize(
    ("where", "path"),
    [((), "timeout"), (("samples", "gamma", "simulation"), r"samples\.gamma\.simulation\.timeout")],
)
def test_a_time_limit_is_a_positive_number_of_seconds(
    doc: dict[str, Any], value: object, where: tuple[str, ...], path: str
) -> None:
    target: Any = doc
    for key in where:
        target = target[key]
    target["timeout"] = value
    with pytest.raises(ProblemConfigError, match=path):
        parse_problem(doc)


def test_a_stage_given_as_a_file_takes_no_time_limit(doc: dict[str, Any]) -> None:
    doc["samples"]["gamma"]["generation"] = {"file": "events.hepmc", "timeout": 5}
    with pytest.raises(ProblemConfigError, match=r"is not run, so it takes no \['timeout'\]"):
        parse_problem(doc)
