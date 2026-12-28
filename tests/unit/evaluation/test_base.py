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
    Events,
    Mean,
    collection_names,
    declared_artifacts,
    metric_units,
)
from tests.support import simulation
from tests.support.given import given
from tests.support.simulation import (
    COLLECTION,
    Event,
    Hits,
    Particle,
    Particles,
)


class Counter(Evaluator):
    name = "demo.counter"
    version = "1"
    events = Events("simulation")
    metrics = {"cells": "1", "rms": "mm"}

    def evaluate(self) -> Any:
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
        name, version = "demo.unitless", "1"
        events = Events("simulation")
        metrics = {"energy": unit}

    with pytest.raises(EvaluationContractError, match="metric energy: unit must be"):
        metric_units(Unitless)


@pytest.mark.parametrize("key", ["", "a/b", ("simulation", "a"), 5])
def test_a_metric_has_a_plain_name(key: Any) -> None:
    class Odd(Evaluator):
        name, version = "demo.odd", "1"
        events = Events("simulation")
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
        Empty().evaluate()


class Said(Evaluator):
    """Says what its collection is."""

    name, version = "demo.said", "1"
    events = Events(
        "simulation", hits=Collection("SimCalorimeterHit", about="Hits of the calorimeter")
    )
    title = "Energy of each layer"
    labels = {"Detector": ["ECAL"]}

    def evaluate(self) -> Any:
        return {}


def test_an_error_says_what_a_missing_collection_is() -> None:
    with pytest.raises(EvaluationContractError, match=r"\(hits: Hits of the calorimeter\)"):
        collection_names(Said, {})


# --- collections and events ---


class Pairing(Evaluator):
    name, version = "demo.pairing", "1"
    events = Events(
        "simulation",
        hits="SimCalorimeterHit",
        particles=Collection("MCParticle", default="MCParticles"),
    )


def pairing(**collections: str) -> EvaluationRequest:
    return EvaluationRequest(
        collections=collection_names(Pairing, collections or {"hits": COLLECTION}),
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
    events = list(given(Pairing(), pairing()).events)
    assert [(len(e.hits), len(e.particles)) for e in events] == [(2, 1), (1, 2)]
    with pytest.raises(AttributeError, match="has no collection 'hit'; it has hits, particles"):
        events[0].hit  # noqa: B018


def test_the_problem_may_name_another_collection_for_a_role(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    simulation.install_events(
        monkeypatch, [Event(Other=Hits([1, 2, 3]), Truth=Particles([Particle((1.0, 0, 0))]))]
    )
    (event,) = given(Pairing(), pairing(hits="Other", particles="Truth")).events
    assert (len(event.hits), len(event.particles)) == (3, 1)


def test_a_missing_or_mistyped_collection_of_an_event_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    simulation.install_events(monkeypatch, [Event(**{COLLECTION: Hits([1])})])
    with pytest.raises(EvaluationFailed, match="'MCParticles' is missing in event 0"):
        list(given(Pairing(), pairing()).events)
    simulation.install_events(
        monkeypatch,
        [Event(**{COLLECTION: Hits([1]), "MCParticles": Hits([1])})],
    )
    with pytest.raises(EvaluationFailed, match="'MCParticles' holds 'edm4hep::SimCalorimeterHit'"):
        list(given(Pairing(), pairing()).events)


def test_roles_are_resolved_from_the_problem_and_the_defaults() -> None:
    assert collection_names(Pairing, {"hits": "H"}) == {"hits": "H", "particles": "MCParticles"}
    for named, message in [
        ({}, r"expected \['hits', 'particles'\], missing \['hits'\]"),
        ({"hits": "H", "jets": "J"}, r"unknown \['jets'\]"),
        ({"hits": " "}, r"collections\.hits: must be the name of a collection"),
        ({"hits": 3}, r"collections\.hits: must be the name of a collection"),
    ]:
        with pytest.raises(EvaluationContractError, match=message):
            collection_names(Pairing, named)


def test_an_evaluator_without_collections_takes_none() -> None:
    assert collection_names(Counter, {}) == {}
    with pytest.raises(EvaluationContractError, match=r"unknown \['hits'\]"):
        collection_names(Counter, {"hits": COLLECTION})


@pytest.mark.parametrize("name", ["_hits", "class", "2hits"])
def test_a_collection_has_a_name_an_event_can_have_it_under(name: str) -> None:
    with pytest.raises(EvaluationContractError, match="cannot be the name of a collection"):
        Events("simulation", **{name: "SimCalorimeterHit"})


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
