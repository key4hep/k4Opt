"""The Evaluator base class: collections, metric shorthand and returning plain
values."""

from __future__ import annotations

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
    Role,
    RoleInput,
    collection_names,
    declared_artifacts,
    declared_collections,
    declared_roles,
    metric_units,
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
    metrics = {"cells": "1", "rms": "mm"}

    def evaluate(self, request: EvaluationRequest) -> Any:
        return {"cells": Mean([1, 2, 3]), "rms": 0.5}


def test_metrics_are_declared_by_name_with_their_unit() -> None:
    assert metric_units(Counter) == {"cells": "1", "rms": "mm"}


def test_no_declared_metrics_is_not_an_empty_declaration() -> None:
    class Free(Evaluator):
        name, version = "demo.free", "1"

    assert metric_units(Free) is None


@pytest.mark.parametrize("unit", [None, "", "  ", 123])
def test_a_declared_unit_must_be_a_nonblank_string(unit: Any) -> None:
    class Unitless(Evaluator):
        name, version, stage = "demo.unitless", "1", "simulation"
        metrics = {"energy": unit}

    with pytest.raises(EvaluationContractError, match="metric energy: unit must be"):
        metric_units(Unitless)


@pytest.mark.parametrize("key", ["", "a/b", ("simulation", "a"), 5])
def test_a_metric_has_a_plain_name(key: Any) -> None:
    class Odd(Evaluator):
        name, version, stage = "demo.odd", "1", "simulation"
        metrics = {key: "1"}

    with pytest.raises(EvaluationContractError, match="must start with a letter or digit"):
        metric_units(Odd)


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


class Said(Evaluator):
    """Says what its collection is."""

    name, version, stage = "demo.said", "1", "simulation"
    title = "Energy of each layer"
    labels = {"Detector": ["ECAL"]}
    collections = {"hits": Collection("SimCalorimeterHit", about="Hits of the calorimeter")}

    def evaluate(self, request: EvaluationRequest) -> Any:
        return {}


def test_an_error_says_what_a_missing_collection_is() -> None:
    with pytest.raises(EvaluationContractError, match=r"\(hits: Hits of the calorimeter\)"):
        collection_names(Said, {})


@pytest.mark.parametrize(
    "declare",
    [
        lambda: Collection("MCParticle", about=""),
        lambda: Role(about=""),
    ],
)
def test_what_something_is_is_a_text(declare: Any) -> None:
    with pytest.raises(EvaluationContractError, match="about must be a text"):
        declare()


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
    assert collection_names(Pairing, {"hits": "H"}) == {"hits": "H", "particles": "MCParticles"}
    for given, message in [
        ({}, r"expected the roles \['hits', 'particles'\], missing \['hits'\]"),
        ({"hits": "H", "jets": "J"}, r"unknown \['jets'\]"),
        ({"hits": " "}, r"collections\.hits: must be the name of a collection"),
        ({"hits": 3}, r"collections\.hits: must be the name of a collection"),
    ]:
        with pytest.raises(EvaluationContractError, match=message):
            collection_names(Pairing, given)


def test_an_evaluator_without_collections_takes_none() -> None:
    assert collection_names(Counter, {}) == {}
    with pytest.raises(EvaluationContractError, match=r"unknown \['hits'\]"):
        collection_names(Counter, {"hits": COLLECTION})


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

    assert declared_artifacts(Plotting) == {"histogram": "shower widths, JSON {edges, counts}"}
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
    class Plotting(Evaluator):
        artifacts = declared

    with pytest.raises(EvaluationContractError, match=re.escape(message)):
        declared_artifacts(Plotting)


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

    declared = declared_roles(Separation)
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
