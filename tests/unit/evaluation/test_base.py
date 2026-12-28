"""The Evaluator base class: settings schema, collections, metric shorthand and returning plain
values."""

from __future__ import annotations

import decimal
import re
from pathlib import Path
from typing import Any

import pytest

from k4opt.evaluation import (
    Collection,
    EvaluationContractError,
    EvaluationFailed,
    EvaluationInvalid,
    EvaluationRequest,
    Evaluator,
    Mean,
    Quantity,
    Role,
    RoleInput,
    Setting,
    check_settings,
    collection_names,
    declared_artifacts,
    declared_collections,
    declared_roles,
    metric_units,
    units,
    with_defaults,
)
from tests.support import simulation
from tests.support.simulation import (
    COLLECTION,
    HIT_TYPE,
    Event,
    Hits,
    Particle,
    Particles,
    events_with,
)


class Counter(Evaluator):
    name = "demo.counter"
    version = "1"
    stage = "simulation"
    settings = {"collection": str, "n": int, "scale": float, "flag": bool}
    metrics = {"cells": "1", "rms": "mm"}

    def evaluate(self, request: EvaluationRequest) -> Any:
        return {"cells": Mean([1, 2, 3]), "rms": 0.5}


GOOD: dict[str, Any] = {"collection": "C", "n": 3, "scale": 2, "flag": False}


def check(**settings: Any) -> None:
    Counter().check(EvaluationRequest(settings=settings))


def test_matching_settings_pass_and_an_int_is_a_float() -> None:
    check(**GOOD)
    check(**{**GOOD, "scale": 2.5})


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({}, "missing"),
        ({**GOOD, "extra": 1}, r"unknown \['extra'\]"),
        ({k: v for k, v in GOOD.items() if k != "n"}, r"missing \['n'\]"),
        ({**GOOD, "collection": 3}, "settings.collection: expected str"),
        ({**GOOD, "n": True}, "settings.n: expected int"),  # a bool is not an int
        ({**GOOD, "n": 1.5}, "settings.n: expected int"),
        ({**GOOD, "scale": True}, "settings.scale: expected float"),
        ({**GOOD, "flag": 0}, "settings.flag: expected bool"),
    ],
)
def test_mismatching_settings_are_rejected(settings: dict[str, Any], message: str) -> None:
    with pytest.raises(EvaluationContractError, match=message):
        check(**settings)


class Nested(Evaluator):
    name, version = "demo.nested", "1"
    settings = {"selection": dict, "thresholds": list, "rings": [1, 2], "cuts": {"pt": 1.0}}


def test_dict_and_list_settings_accept_the_frozen_form_the_request_holds() -> None:
    request = EvaluationRequest(settings={"selection": {"x": 1}, "thresholds": [1, 2]})
    Nested().check(request)  # the request froze them into a read-only mapping and a tuple
    Nested().check(EvaluationRequest(settings=with_defaults(Nested(), request.settings)))


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"selection": [1]}, r"settings\.selection: expected dict"),
        ({"thresholds": {"a": 1}}, r"settings\.thresholds: expected list"),
        ({"rings": "1, 2"}, r"settings\.rings: expected list"),
        ({"cuts": 1.0}, r"settings\.cuts: expected dict"),
    ],
)
def test_dict_and_list_settings_reject_other_values(changes: dict[str, Any], message: str) -> None:
    settings = {"selection": {}, "thresholds": [], **changes}
    with pytest.raises(EvaluationContractError, match=message):
        Nested().check(EvaluationRequest(settings=settings))


@pytest.mark.parametrize("declared", [Path, tuple, None])
def test_a_setting_of_an_unsupported_type_cannot_be_declared(declared: Any) -> None:
    class Odd(Evaluator):
        name, version = "demo.odd", "1"
        settings = {"x": declared}

    with pytest.raises(EvaluationContractError, match=r"settings\.x: cannot declare"):
        Odd().check(EvaluationRequest())


def test_without_a_settings_declaration_nothing_is_checked() -> None:
    class Free(Evaluator):
        name, version = "demo.free", "1"

    Free().check(EvaluationRequest(settings={"anything": [1, 2]}))


def test_metrics_are_declared_by_name_with_their_unit() -> None:
    assert metric_units(Counter()) == {"cells": "1", "rms": "mm"}


def test_no_declared_metrics_is_not_an_empty_declaration() -> None:
    class Free(Evaluator):
        name, version = "demo.free", "1"

    assert metric_units(Free()) is None


@pytest.mark.parametrize("unit", [None, "", "  ", 123])
def test_a_declared_unit_must_be_a_nonblank_string(unit: Any) -> None:
    class Unitless(Evaluator):
        name, version, stage = "demo.unitless", "1", "simulation"
        metrics = {"energy": unit}

    with pytest.raises(EvaluationContractError, match="metric energy: unit must be"):
        metric_units(Unitless())


@pytest.mark.parametrize("key", ["", "a/b", ("simulation", "a"), 5])
def test_a_metric_has_a_plain_name(key: Any) -> None:
    class Odd(Evaluator):
        name, version, stage = "demo.odd", "1", "simulation"
        metrics = {key: "1"}

    with pytest.raises(EvaluationContractError, match="must start with a letter or digit"):
        metric_units(Odd())


def test_invalid_and_fail_end_the_evaluation_whatever_the_evaluator_catches() -> None:
    def fitted(end: Any) -> str:
        try:
            end("why")
        except Exception:  # of a fit, say
            return "went on"
        return "never"

    with pytest.raises(EvaluationInvalid, match="why"):
        fitted(Counter().invalid)
    with pytest.raises(EvaluationFailed, match="why"):
        fitted(Counter().fail)


def test_evaluate_must_be_implemented() -> None:
    class Empty(Evaluator):
        name, version = "demo.empty", "1"

    with pytest.raises(NotImplementedError):
        Empty().evaluate(EvaluationRequest())


def test_request_read_reads_the_file_of_a_stage(monkeypatch: pytest.MonkeyPatch) -> None:
    simulation.install_events(monkeypatch, events_with([1, 2], [3]))
    request = EvaluationRequest(inputs={"simulation": Path("events.root")})
    assert [len(hits) for hits in request.read("simulation", COLLECTION, HIT_TYPE)] == [2, 1]


def test_request_read_of_a_stage_without_a_file_is_a_contract_error() -> None:
    with pytest.raises(EvaluationContractError, match=r"inputs\['simulation'\]"):
        EvaluationRequest().read("simulation", COLLECTION, HIT_TYPE)


class Tuned(Evaluator):
    name = "demo.tuned"
    version = "1"
    stage = "simulation"
    settings = {"collection": str, "threshold": 0.5, "rings": 3, "strict": False}

    def evaluate(self, request: EvaluationRequest) -> Any:
        return {"n": 1}


def tuned(**settings: Any) -> EvaluationRequest:
    return EvaluationRequest(settings=settings)


def test_a_default_makes_a_setting_optional() -> None:
    Tuned().check(tuned(collection="C"))
    Tuned().check(tuned(collection="C", threshold=2, rings=4, strict=True))  # an int is a float


@pytest.mark.parametrize("blank", ["", "   "])
def test_a_required_text_cannot_be_blank_but_an_optional_one_can(blank: str) -> None:
    class Named(Evaluator):
        name, version = "demo.named", "1"
        settings = {"collection": str, "label": "x"}

    with pytest.raises(EvaluationContractError, match=r"settings\.collection: must not be blank"):
        Named().check(EvaluationRequest(settings={"collection": blank}))
    Named().check(EvaluationRequest(settings={"collection": "C", "label": blank}))


def test_a_default_still_fixes_the_type_and_a_required_key_stays_required() -> None:
    with pytest.raises(EvaluationContractError, match=r"settings\.rings: expected int"):
        Tuned().check(tuned(collection="C", rings=2.5))
    with pytest.raises(EvaluationContractError, match=r"settings\.strict: expected bool"):
        Tuned().check(tuned(collection="C", strict=1))
    with pytest.raises(EvaluationContractError, match=r"missing \['collection'\]"):
        Tuned().check(tuned(threshold=1.0))
    with pytest.raises(EvaluationContractError, match=r"unknown \['extra'\]"):
        Tuned().check(tuned(collection="C", extra=1))


def test_with_defaults_adds_only_the_missing_optional_settings() -> None:
    merged = with_defaults(Tuned(), {"collection": "C", "rings": 5})
    assert merged == {"collection": "C", "rings": 5, "threshold": 0.5, "strict": False}


def test_with_defaults_leaves_other_evaluators_alone() -> None:
    class Plain:
        name, version = "demo.plain", "1"

    assert with_defaults(Plain(), {"a": 1}) == {"a": 1}
    assert with_defaults(Counter(), {"collection": "C"}) == {"collection": "C"}  # no defaults


# --- quantities: a setting with a unit ---


class Gated(Evaluator):
    name, version = "demo.gated", "1"
    settings = {
        "threshold": Quantity("GeV", about="Energy of a hit"),
        "radius": Quantity("mm", default=1800.0),
    }


def test_a_quantity_arrives_in_its_declared_unit_and_its_default_is_used() -> None:
    received = with_defaults(Gated(), {"threshold": {"value": 70, "unit": "keV"}})
    assert received == {"threshold": 70e-6, "radius": 1800.0}
    Gated().check(EvaluationRequest(settings=received))
    radius = {"value": 1.9, "unit": "m"}
    assert with_defaults(Gated(), {"threshold": {"value": 1, "unit": "GeV"}, "radius": radius}) == {
        "threshold": 1.0,
        "radius": 1900.0,
    }


@pytest.mark.parametrize(
    ("threshold", "message"),
    [
        (70, r"settings\.threshold \(Energy of a hit\): needs value and unit"),
        ({"value": 70, "unit": "keV", "extra": 1}, "needs value and unit"),
        (
            {"value": True, "unit": "keV"},
            r"threshold\.value \(Energy of a hit\): must be a finite number",
        ),
        ({"value": float("inf"), "unit": "keV"}, "finite number"),
        ({"value": 10**320, "unit": "keV"}, r"threshold\.value \(Energy of a hit\): too large"),
        ({"value": 1e308, "unit": "TeV"}, "too large to express in GeV"),
        (
            {"value": 70, "unit": "mm"},
            r"threshold\.unit \(Energy of a hit\): must be a unit of energy",
        ),
        ({"value": 70, "unit": "kev"}, "must be a unit of energy"),
    ],
)
def test_a_quantity_needs_a_value_and_a_unit_of_its_dimension(
    threshold: object, message: str
) -> None:
    with pytest.raises(EvaluationContractError, match=message):
        with_defaults(Gated(), {"threshold": threshold})


def test_a_conversion_is_exact_whatever_the_decimal_context() -> None:
    # an evaluator or a library it imports may narrow the context of the process
    with decimal.localcontext(prec=5):
        received = with_defaults(Gated(), {"threshold": {"value": 123.456789, "unit": "GeV"}})
        assert received["threshold"] == 123.456789
        assert units.convert(123.456789, "GeV", "MeV") == 123456.789


def test_an_int_beyond_a_float_is_converted_when_its_result_fits() -> None:
    received = with_defaults(Gated(), {"threshold": {"value": 10**310, "unit": "eV"}})
    assert received["threshold"] == 1e301


@pytest.mark.parametrize(
    "value",
    [
        {"value": 1e-300, "unit": "eV"},
        {"value": 5e-324, "unit": "GeV"},
        {"value": -1e-310, "unit": "GeV"},
    ],
)
def test_a_quantity_too_small_to_express_is_refused(value: object) -> None:
    # it would arrive as zero, or as a subnormal float that has lost its precision
    with pytest.raises(EvaluationContractError, match="too small to express in GeV"):
        with_defaults(Gated(), {"threshold": value})
    assert with_defaults(Gated(), {"threshold": {"value": 0, "unit": "keV"}})["threshold"] == 0.0


@pytest.mark.parametrize("value", [1e308, 1e-320])
def test_a_quantity_out_of_range_says_what_it_is(value: float) -> None:
    energy = Quantity("eV" if value > 1 else "TeV", about="Least energy")
    given = {"value": value, "unit": "TeV" if value > 1 else "eV"}
    with pytest.raises(EvaluationContractError, match=r"e\.value \(Least energy\): .*to express"):
        energy.convert(given, "e")


def test_a_required_quantity_must_be_given_and_is_a_float() -> None:
    with pytest.raises(EvaluationContractError, match=r"missing \['threshold'\]"):
        Gated().check(EvaluationRequest(settings={"radius": 1800.0}))
    with pytest.raises(
        EvaluationContractError, match=r"settings\.threshold \(Energy of a hit\): expected float"
    ):
        Gated().check(EvaluationRequest(settings={"threshold": "70 keV"}))


class Said(Evaluator):
    """Says what each of its settings and collections is."""

    name, version, stage = "demo.said", "1", "simulation"
    title = "Energy of each layer"
    labels = {"Detector": ["ECAL"]}
    settings = {
        "layers": Setting(int, about="Number of layers"),
        "field": Setting("layer", about="The field of the layer"),
        "threshold": Quantity("GeV", about="Energy above which a cell fires"),
    }
    collections = {"hits": Collection("SimCalorimeterHit", about="Hits of the calorimeter")}

    def evaluate(self, request: EvaluationRequest) -> Any:
        return {}


def test_a_setting_that_says_what_it_is_is_received_as_any_other() -> None:
    given = {"layers": 11, "threshold": {"value": 70, "unit": "keV"}}
    received = with_defaults(Said, given)
    assert received == {"layers": 11, "field": "layer", "threshold": 70e-6}
    check_settings(Said, received)


def test_an_error_says_what_a_missing_or_wrong_setting_is() -> None:
    with pytest.raises(
        EvaluationContractError, match=r"missing \['layers'\] \(layers: Number of layers\)"
    ):
        check_settings(Said, {"threshold": 0.1})
    with pytest.raises(
        EvaluationContractError, match=r"settings\.layers \(Number of layers\): expected int"
    ):
        check_settings(Said, {"layers": "many", "threshold": 0.1})
    with pytest.raises(EvaluationContractError, match=r"\(hits: Hits of the calorimeter\)"):
        collection_names(Said, {})


@pytest.mark.parametrize(
    "declare",
    [
        lambda: Setting(int, about=" "),
        lambda: Quantity("GeV", about=3),  # type: ignore[arg-type]
        lambda: Collection("MCParticle", about=""),
        lambda: Role(about=""),
    ],
)
def test_what_something_is_is_a_text(declare: Any) -> None:
    with pytest.raises(EvaluationContractError, match="about must be a text"):
        declare()


def test_a_quantity_says_itself_what_it_is() -> None:
    with pytest.raises(EvaluationContractError, match=r"Quantity\(unit, about=\.\.\.\) itself"):
        Setting(Quantity("GeV"), about="Threshold")


def test_a_quantity_needs_a_known_unit() -> None:
    with pytest.raises(EvaluationContractError, match="Quantity: unit must be one of"):
        Quantity("furlong")


@pytest.mark.parametrize("default", ["oops", True, float("nan"), float("inf"), [1.0], 10**400])
def test_a_quantity_default_must_be_a_finite_number(default: Any) -> None:
    with pytest.raises(EvaluationContractError, match="Quantity: default must be a finite number"):
        Quantity("GeV", default=default)
    assert Quantity("GeV", default=1).default == 1


# --- collections and events ---


class Pairing(Evaluator):
    name, version, stage = "demo.pairing", "1", "simulation"
    collections = {
        "hits": Collection("SimCalorimeterHit"),
        "particles": Collection("MCParticle", default="MCParticles"),
    }


def pairing(**collections: str) -> EvaluationRequest:
    return EvaluationRequest(
        collections=collections or {"hits": COLLECTION},
        inputs={"simulation": Path("events.root")},
    )


def test_events_hold_each_declared_collection_of_one_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    photon = Particle(momentum=(1.0, 0.0, 0.0))
    simulation.install_events(
        monkeypatch,
        [
            Event(**{COLLECTION: Hits([1, 2]), "MCParticles": Particles([photon])}),
            Event(**{COLLECTION: Hits([3]), "MCParticles": Particles([photon, photon])}),
        ],
    )
    events = list(Pairing().events(pairing()))
    assert [(len(e.hits), len(e.particles)) for e in events] == [(2, 1), (1, 2)]
    with pytest.raises(AttributeError, match="has no collection 'hit'; it has hits, particles"):
        events[0].hit  # noqa: B018


def test_the_problem_may_name_another_collection_for_a_role(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    simulation.install_events(
        monkeypatch, [Event(Other=Hits([1, 2, 3]), Truth=Particles([Particle((1.0, 0, 0))]))]
    )
    (event,) = Pairing().events(pairing(hits="Other", particles="Truth"))
    assert (len(event.hits), len(event.particles)) == (3, 1)


def test_a_missing_or_mistyped_collection_of_an_event_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    simulation.install_events(monkeypatch, [Event(**{COLLECTION: Hits([1])})])
    with pytest.raises(EvaluationFailed, match="'MCParticles' is missing in event 0"):
        list(Pairing().events(pairing()))
    simulation.install_events(
        monkeypatch,
        [Event(**{COLLECTION: Hits([1]), "MCParticles": Hits([1])})],
    )
    with pytest.raises(EvaluationFailed, match="'MCParticles' holds 'edm4hep::SimCalorimeterHit'"):
        list(Pairing().events(pairing()))


def test_roles_are_resolved_from_the_problem_and_the_defaults() -> None:
    assert collection_names(Pairing(), {"hits": "H"}) == {"hits": "H", "particles": "MCParticles"}
    for given, message in [
        ({}, r"expected the roles \['hits', 'particles'\], missing \['hits'\]"),
        ({"hits": "H", "jets": "J"}, r"unknown \['jets'\]"),
        ({"hits": " "}, r"collections\.hits: must be the name of a collection"),
        ({"hits": 3}, r"collections\.hits: must be the name of a collection"),
    ]:
        with pytest.raises(EvaluationContractError, match=message):
            collection_names(Pairing(), given)


def test_an_evaluator_without_collections_takes_none() -> None:
    assert collection_names(Counter(), {}) == {}
    with pytest.raises(EvaluationContractError, match=r"unknown \['hits'\]"):
        collection_names(Counter(), {"hits": COLLECTION})


@pytest.mark.parametrize(
    ("attributes", "message"),
    [
        ({"stage": None}, "read from the file of a stage; set stage"),
        ({"collections": {"2hits": Collection("SimCalorimeterHit")}}, "Python identifier"),
        ({"collections": {"_hits": Collection("SimCalorimeterHit")}}, "Python identifier"),
        ({"collections": {"class": Collection("SimCalorimeterHit")}}, "Python identifier"),
        ({"collections": {"hits": "SimCalorimeterHit"}}, r"declare it as Collection\(type\)"),
        ({"collections": "hits"}, "declare a mapping of role to Collection"),
        ({"collections": []}, "declare a mapping of role to Collection"),
    ],
)
def test_collection_declarations_that_cannot_be_read_are_refused(
    attributes: dict[str, Any], message: str
) -> None:
    evaluator = type("Broken", (Pairing,), attributes)()
    with pytest.raises(EvaluationContractError, match=message):
        declared_collections(evaluator)


@pytest.mark.parametrize(
    ("type_", "default"),
    [("Sim Hit", None), ("", None), ("edm4hep::", None), ("MCParticle", "")],
)
def test_a_collection_needs_a_type_name_and_a_nonblank_default(
    type_: str, default: str | None
) -> None:
    with pytest.raises(EvaluationContractError, match="Collection: "):
        Collection(type_, default)


def test_a_collection_type_is_qualified_as_podio_names_it() -> None:
    assert Collection("SimCalorimeterHit").podio_type == "edm4hep::SimCalorimeterHit"
    assert Collection("edm4hep::MCParticle").podio_type == "edm4hep::MCParticle"


class Together(Evaluator):
    name, version = "demo.together", "1"
    roles = {"samples": Role(many=True, stage="simulation")}
    collections = {"hits": Collection("SimCalorimeterHit")}


def test_events_need_a_stage_collections_and_the_stage_file() -> None:
    with pytest.raises(EvaluationContractError, match=r"events\(\) needs stage"):
        Counter().events(EvaluationRequest())
    with pytest.raises(EvaluationContractError, match=r"inputs\['simulation'\] is missing"):
        Pairing().events(EvaluationRequest(collections={"hits": COLLECTION}))


@pytest.mark.parametrize(
    ("evaluator", "item", "message"),
    [
        (Together, None, "needs an item of a role that reads a stage"),
        (Together, RoleInput("zz", "other"), "needs an item of a role that reads"),
        (Together, RoleInput("zz", stage="simulation"), "simulation file is missing"),
        (Pairing, RoleInput("zz", stage="simulation"), "only a combined"),
    ],
    ids=["no item", "an evaluation", "without its file", "not combined"],
)
def test_events_of_an_item_are_those_a_role_reads_from_a_stage(
    evaluator: type[Evaluator], item: RoleInput | None, message: str
) -> None:
    request = EvaluationRequest(collections={"hits": COLLECTION})
    with pytest.raises(EvaluationContractError, match=message):
        evaluator().events(request, item)


# --- artifacts: the files a valid result returns, each with what it holds ---


def test_artifacts_are_declared_by_name_with_what_each_holds() -> None:
    class Plotting(Evaluator):
        name, version = "plot", "1"
        artifacts = {"histogram": "shower widths, JSON {edges, counts}"}

    assert declared_artifacts(Plotting()) == {"histogram": "shower widths, JSON {edges, counts}"}
    assert declared_artifacts(Plotting) is not Plotting.artifacts  # a copy
    assert declared_artifacts(object()) is None  # none declared: anything goes
    assert Evaluator.artifacts is None


@pytest.mark.parametrize(
    ("declared", "message"),
    [
        (["histogram"], "declare a mapping of name to what the file holds"),
        ({"a#b": "x"}, "name 'a#b' must start with a letter or digit"),
        ({1: "x"}, "name 1 must start with a letter or digit"),
        ({"histogram": ""}, "artifacts.histogram: say what the file holds"),
        ({"histogram": None}, "artifacts.histogram: say what the file holds"),
    ],
)
def test_an_unreadable_artifact_declaration_is_a_contract_error(
    declared: Any, message: str
) -> None:
    class Plotting:
        artifacts = declared

    with pytest.raises(EvaluationContractError, match=re.escape(message)):
        declared_artifacts(Plotting())


# --- roles: what a combined evaluator reads ---------------------------------------------------

YIELD = "selected.sum_weights"


def test_a_combined_evaluator_declares_its_roles() -> None:
    class Separation(Evaluator):
        name, version = "calo.separation", "1"
        roles = {
            "signal": Role(metrics=[YIELD], artifacts=["histogram"]),
            "backgrounds": Role(many=True, metrics=[YIELD]),
            "events": Role(stage="simulation"),
        }

    declared = declared_roles(Separation())
    assert declared == Separation.roles
    assert declared is not Separation.roles  # a copy
    signal = declared["signal"]
    assert (signal.many, signal.metrics, signal.artifacts, signal.stage) == (
        False,
        (YIELD,),  # lists become tuples
        ("histogram",),
        None,
    )
    assert declared_roles(object()) is None  # no combined evaluator
    assert Evaluator.roles is None


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"many": 1}, "Role: many must be True or False, got 1"),
        ({"metrics": "selected"}, "Role: metrics must be a list of names, got 'selected'"),
        ({"metrics": ["a/b"]}, "Role: metrics: 'a/b' must start with a letter or digit"),
        ({"metrics": [YIELD, YIELD]}, "name one twice"),
        ({"artifacts": ["a#b"]}, "Role: artifacts: 'a#b' must start with a letter or digit"),
        ({"artifacts": "histogram"}, "Role: artifacts must be a list of names"),
        ({"artifacts": ["h", "h"]}, "Role: artifacts ['h', 'h'] name one twice"),
        ({"stage": ""}, "Role: stage must name a pipeline stage"),
        (
            {"stage": "simulation", "metrics": [YIELD]},
            "Role: a role that reads a stage's file reads no metrics or artifacts",
        ),
    ],
)
def test_a_role_that_cannot_be_read_is_a_contract_error(
    arguments: dict[str, Any], message: str
) -> None:
    with pytest.raises(EvaluationContractError, match=re.escape(message)):
        Role(**arguments)


@pytest.mark.parametrize(
    ("declared", "stage", "message"),
    [
        (["signal"], None, "roles: declare a mapping of name to Role(...)"),
        ({"class": Role()}, None, "roles: 'class' must be a Python identifier"),
        ({"_x": Role()}, None, "roles: '_x' must be a Python identifier"),
        ({"signal": {"many": True}}, None, "roles.signal: declare it as Role(...)"),
        (
            {"signal": Role()},
            "simulation",
            "roles: an evaluator that reads a stage measures each sample on its own",
        ),
    ],
)
def test_an_unreadable_role_declaration_is_a_contract_error(
    declared: Any, stage: str | None, message: str
) -> None:
    class Combined:
        roles = declared

    Combined.stage = stage  # type: ignore[attr-defined]
    with pytest.raises(EvaluationContractError, match=re.escape(message)):
        declared_roles(Combined())


# --- settings that parameters set ----------------------------------------------------------


class Bound(Evaluator):
    name, version = "demo.bound", "1"
    settings = {
        "threshold": Quantity("GeV"),
        "scale": float,
        "layers": int,
        "mode": str,
        "flag": bool,
        "bins": {"low": 0},
        "names": ["a"],
    }

    def evaluate(self, request: EvaluationRequest) -> Any:
        return {}


@pytest.mark.parametrize(
    ("key", "values", "unit"),
    [
        ("threshold", float, "keV"),
        ("threshold", int, "TeV"),
        ("scale", float, None),
        ("scale", int, None),
        ("layers", int, None),
        ("mode", str, None),
        ("flag", bool, None),
    ],
)
def test_a_parameter_sets_a_declared_setting_its_values_fit(
    key: str, values: type, unit: str | None
) -> None:
    given: dict[str, Any] = {"threshold": {"value": 1, "unit": "GeV"}, "scale": 1.0}
    given |= {"layers": 1, "mode": "m", "flag": True}
    given.pop(key)  # the parameter gives it, so it is not missing
    check_settings(Bound(), with_defaults(Bound(), given), {key: (values, unit)})


@pytest.mark.parametrize(
    ("key", "values", "unit", "message"),
    [
        ("other", float, None, r"settings\.other: is not a setting the evaluator declares"),
        (
            "threshold",
            float,
            None,
            r"expects a quantity in GeV, a unit of energy \(eV, keV, MeV, GeV, TeV\), but the "
            "parameter's values are numbers without a unit",
        ),
        ("threshold", float, "mm", "but the parameter's values are numbers in mm"),
        ("threshold", str, None, "but the parameter's values are strings"),
        ("scale", float, "mm", "expects a number without a unit, but the parameter has unit mm"),
        ("scale", bool, None, "expects a number, but the parameter's values are booleans"),
        ("scale", str, None, "expects a number, but the parameter's values are strings"),
        ("layers", float, None, "expects an integer, but the parameter's values are numbers"),
        ("layers", bool, None, "but the parameter's values are booleans"),
        ("mode", int, None, "expects a string"),
        ("flag", int, None, "expects a boolean"),
        ("bins", float, None, "is a dict, which no parameter can set"),
        ("names", str, None, "is a list, which no parameter can set"),
    ],
)
def test_a_parameter_cannot_set_a_setting_its_values_do_not_fit(
    key: str, values: type, unit: str | None, message: str
) -> None:
    given = {"threshold": {"value": 1, "unit": "GeV"}, "scale": 1.0, "layers": 1, "mode": "m"}
    given = {k: v for k, v in (given | {"flag": True}).items() if k != key}
    with pytest.raises(EvaluationContractError, match=message):
        check_settings(Bound(), with_defaults(Bound(), given), {key: (values, unit)})


def test_an_evaluator_that_declares_no_settings_takes_none_from_a_parameter() -> None:
    class Free(Evaluator):
        name, version = "demo.free", "1"

        def evaluate(self, request: EvaluationRequest) -> Any:
            return {}

    check_settings(Free(), {"anything": 1})  # its settings are its own business
    with pytest.raises(
        EvaluationContractError, match="cannot be set: the evaluator declares no settings"
    ):
        check_settings(Free(), {}, {"anything": (float, None)})
