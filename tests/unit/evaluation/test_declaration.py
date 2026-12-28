"""What an implementation declares, as plain data: read from an instance, written as a record
holds it and read back the same, with or without metrics, artifacts and roles."""

from __future__ import annotations

import json
from typing import Any

import pytest

from k4opt.errors import K4OptError
from k4opt.evaluation import (
    Collection,
    Declaration,
    EvaluationContractError,
    Evaluator,
    Metric,
    Quantity,
    Role,
    check_class,
    collections_stage,
    declared_collections,
    declared_labels,
    metric_units,
    with_defaults,
)
from k4opt.frozen import thaw

SELECTED = "selected.sum_weights"
GENERATED = "generated.sum_weights"


class Plain(Evaluator):
    """Declares nothing but its name and version."""

    name = "test.plain"
    version = "1"

    def evaluate(self, request: Any) -> Any:
        return {}


class Reader(Evaluator):
    """Reads the simulation, with metrics, artifacts, settings and collections."""

    name = "test.reader"
    version = "3"
    stage = "simulation"
    metrics = {"ecal.rms": "mm", "cells": "1"}
    artifacts = {"histogram": "the widths, JSON", "plot": "a PNG"}
    settings = {"threshold": Quantity("GeV", default=0.1)}
    collections = {"hits": Collection("SimCalorimeterHit")}

    def evaluate(self, request: Any) -> Any:
        return {}


class Combined(Evaluator):
    """A role of each kind: one item, many, one with artifacts, and a stage's file."""

    name = "test.combined"
    version = "2"
    metrics = {"significance": "1"}
    roles = {
        "signal": Role(metrics=[SELECTED, GENERATED]),
        "backgrounds": Role(many=True, metrics=[SELECTED]),
        "plots": Role(artifacts=["histogram"]),
        "events": Role(stage="simulation"),
    }

    def evaluate(self, request: Any) -> Any:
        return {}


class Empty(Evaluator):
    """Declares empty metrics, artifacts and roles, which are not the same as none."""

    name = "test.empty"
    version = "1"
    metrics: dict[str, str] = {}
    artifacts: dict[str, str] = {}
    roles: dict[str, Role] = {}

    def evaluate(self, request: Any) -> Any:
        return {}


@pytest.mark.parametrize("cls", [Plain, Reader, Combined, Empty])
def test_a_declaration_reads_back_as_it_was_written(cls: type[Evaluator]) -> None:
    declared = Declaration.of(cls)
    assert Declaration.from_dict(declared.name, declared.to_dict(), K4OptError) == declared
    # and as JSON gives it back from a summary
    data = json.loads(json.dumps(thaw(declared.to_dict())))
    assert Declaration.from_dict(declared.name, data, K4OptError) == declared


def test_a_declaration_holds_what_the_record_needs_and_nothing_python() -> None:
    declared = Declaration.of(Reader)
    assert declared == Declaration(
        "test.reader",
        "3",
        "simulation",
        {"ecal.rms": "mm", "cells": "1"},
        ("histogram", "plot"),
        None,
    )
    assert thaw(declared.to_dict()) == {
        "version": "3",
        "title": None,
        "about": None,
        "stage": "simulation",
        "metrics": [
            {"metric": "ecal.rms", "unit": "mm"},
            {"metric": "cells", "unit": "1"},
        ],
        "artifacts": ["histogram", "plot"],
        "roles": None,
    }  # no settings, collections or what each artifact holds: those stay with the instance


class Told(Reader):
    """Says of itself and of one metric what they are."""

    title = "ECAL shower width"
    about = "Leaves out photons that convert in the tracker."
    metrics = {
        "ecal.rms": Metric("mm", about="Mean distance of the cells from the shower axis"),
        "cells": "1",
    }


def test_what_an_evaluator_says_is_recorded_and_changes_nothing_else() -> None:
    told, plain = Declaration.of(Told), Declaration.of(Reader)
    assert told == plain  # the same contract
    assert metric_units(Told) == metric_units(Reader)
    held = thaw(told.to_dict())
    assert (held["title"], held["about"]) == (Told.title, Told.about)
    assert held["metrics"] == [
        {
            "metric": "ecal.rms",
            "unit": "mm",
            "about": "Mean distance of the cells from the shower axis",
        },
        {"metric": "cells", "unit": "1"},
    ]
    restored = Declaration.from_dict(told.name, held, K4OptError)
    assert restored == plain
    assert thaw(restored.to_dict()) == held  # the words too, which == leaves out


@pytest.mark.parametrize("part", ["title", "about", "metric"])
def test_a_recorded_description_that_is_no_text_is_refused(part: str) -> None:
    held: Any = thaw(Declaration.of(Told).to_dict())
    if part == "metric":
        held["metrics"][0]["about"] = 3
    else:
        held[part] = 3
    with pytest.raises(K4OptError, match="must be a nonblank string, got 3"):
        Declaration.from_dict("test.reader", held, K4OptError)


class Above(Reader):
    """Its metrics, and what they are, depend on the settings."""

    metrics = {"cells": Metric("1", about="Cells per event")}

    @classmethod
    def metrics_for(cls, settings: Any) -> dict[str, Metric]:
        cut = settings["cut"]
        return {
            "efficiency": Metric("1", about=f"Share above {cut} GeV"),
            f"rms_{cut}": Metric("mm", about=f"Width above {cut} GeV"),
        }


@pytest.mark.parametrize("cuts", [(1, 5), (5, 1), (1, 5, 5), (5, 1, 1)])
def test_a_metric_that_is_another_for_each_entry_is_not_said_to_be_one(
    cuts: tuple[int, ...],
) -> None:
    declared = Declaration.of(Above, [{"cut": cut} for cut in cuts])
    assert declared.said == {
        "cells": "Cells per event",
        "rms_1": "Width above 1 GeV",
        "rms_5": "Width above 5 GeV",
    }
    alike = Declaration.of(Above, [{"cut": 5}, {"cut": 5}])
    assert alike.said["efficiency"] == "Share above 5 GeV"


@pytest.mark.parametrize("key", ["metrics", "artifacts"])
@pytest.mark.parametrize("is_left_out", [True, False])
def test_a_recorded_role_says_what_it_reads(key: str, is_left_out: bool) -> None:
    held: Any = thaw(Declaration.of(Combined).to_dict())
    if is_left_out:
        del held["roles"]["signal"][key]
    else:
        held["roles"]["signal"][key] = None
    with pytest.raises(K4OptError, match=f"roles.signal: Role: {key} must be a list of names"):
        Declaration.from_dict("test.combined", held, K4OptError)


@pytest.mark.parametrize("about", ["", "  ", 3])
def test_a_description_is_a_text(about: Any) -> None:
    said_of_itself = type("Bad", (Reader,), {"about": about})
    said_of_a_metric = type("Bad", (Reader,), {"metrics": {"rms": Metric("mm", about=about)}})
    for cls in (said_of_itself, said_of_a_metric):
        with pytest.raises(EvaluationContractError, match="about"):
            Declaration.of(cls)


def test_none_and_empty_declarations_stay_apart() -> None:
    plain, empty = Declaration.of(Plain), Declaration.of(Empty)
    assert (plain.metrics, plain.artifacts, plain.roles) == (None, None, None)
    assert (empty.metrics, empty.artifacts, empty.roles) == ({}, (), {})
    assert plain.to_dict()["metrics"] is None and empty.to_dict()["metrics"] == ()


def test_the_roles_of_a_declaration_keep_each_kind() -> None:
    roles = Declaration.of(Combined).roles
    assert roles is not None
    assert roles["signal"] == Role(metrics=[SELECTED, GENERATED])
    assert roles["backgrounds"].many and roles["plots"].artifacts == ("histogram",)
    assert roles["events"].stage == "simulation"


@pytest.mark.parametrize(
    ("declared", "message"),
    [
        ({"title": " "}, "title must be a text"),
        ({"title": 3}, "title must be a text"),
        ({"required": "yes"}, "required must be True or False"),
        ({"required": None}, "required must be True or False"),
        ({"labels": ["ECAL"]}, "declare a list for each group"),
        ({"labels": {"Detector": "ECAL"}}, "declare a list for each group"),
        ({"labels": {"Detector": [3]}}, "declare a list for each group"),
        ({"labels": {" ": ["ECAL"]}}, "declare a list for each group"),
    ],
)
def test_a_title_and_labels_that_cannot_be_read_are_refused(
    declared: dict[str, Any], message: str
) -> None:
    with pytest.raises(EvaluationContractError, match=message):
        check_class(type("Titled", (Plain,), declared))


def test_a_title_and_labels_are_not_of_the_recorded_contract() -> None:
    titled = type("Titled", (Plain,), {"title": "Plain", "labels": {"Detector": ["ECAL"]}})
    assert Declaration.of(titled) == Declaration.of(Plain)
    assert declared_labels(titled) == {"Detector": ("ECAL",)}


def test_the_collections_of_a_combined_evaluator_are_of_the_one_stage_its_roles_read() -> None:
    hits = {"hits": Collection("SimCalorimeterHit")}
    one = type("One", (Plain,), {"roles": {"a": Role(stage="simulation")}, "collections": hits})
    assert collections_stage(one) == "simulation" and list(declared_collections(one)) == ["hits"]
    results = type("Results", (Plain,), {"roles": {"a": Role()}, "collections": hits})
    with pytest.raises(EvaluationContractError, match="read from the file of a stage"):
        declared_collections(results)
    roles = {"a": Role(stage="simulation"), "b": Role(stage="reconstruction")}
    both = type("Both", (Plain,), {"roles": roles, "collections": hits})
    with pytest.raises(EvaluationContractError, match="have the roles read one stage"):
        declared_collections(both)


class RefusedError(K4OptError):
    """The error a reader of declarations asks for."""


def _written() -> dict[str, Any]:
    data = thaw(Declaration.of(Combined).to_dict())
    assert isinstance(data, dict)
    return data


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d.update(version=""), "version must be a nonblank string"),
        (lambda d: d.update(stage=3), "stage must be null or a nonblank string"),
        (lambda d: d.update(metrics={}), "metrics must be a list"),
        (lambda d: d["metrics"].append(dict(d["metrics"][0])), "is declared twice"),
        (lambda d: d["metrics"][0].update(unit=" "), "metrics[0].unit must be a nonblank"),
        (lambda d: d.update(artifacts=["a#b"]), "artifacts: 'a#b' must start with"),
        (lambda d: d["roles"]["signal"].update(many="no"), "many must be True or False"),
        (lambda d: d["roles"]["signal"].update(metrics=["a/b"]), "metrics: 'a/b' must start with"),
        (lambda d: d["roles"]["events"].update(metrics=[SELECTED]), "reads no metrics"),
        (lambda d: d.update(roles=[]), "roles must be a mapping"),
        # the names a live evaluator may give its roles, no other
        (lambda d: d["roles"].update({"bad-role": d["roles"]["signal"]}), "'bad-role' must be"),
        (lambda d: d["roles"].update({"class": d["roles"]["signal"]}), "'class' must be"),
        (lambda d: d["roles"].update({"_own": d["roles"]["signal"]}), "'_own' must be"),
    ],
)
def test_data_that_is_no_declaration_raises_the_error_asked_for(change: Any, message: str) -> None:
    data = _written()
    change(data)
    with pytest.raises(RefusedError, match=r"^implementation 'test.combined'") as raised:
        Declaration.from_dict("test.combined", data, RefusedError)
    assert message in str(raised.value)


# --- what a class must declare, refused before anything runs ---------------------------------


def test_a_class_that_inherits_evaluate_without_implementing_it_is_no_evaluator() -> None:
    from k4opt.evaluation import EvaluationContractError, check_class

    class Unfinished(Evaluator):
        name, version = "test.unfinished", "1"

    with pytest.raises(EvaluationContractError, match="Unfinished does not implement evaluate"):
        check_class(Unfinished)


@pytest.mark.parametrize(("attribute", "value"), [("version", 1), ("version", " "), ("name", 5)])
def test_a_name_and_a_version_are_texts(attribute: str, value: object) -> None:
    from k4opt.evaluation import EvaluationContractError, check_class

    cls = type("Odd", (Plain,), {attribute: value})
    with pytest.raises(EvaluationContractError, match=rf"Odd\.{attribute} must be a text"):
        check_class(cls)


@pytest.mark.parametrize(
    ("attribute", "value", "message"),
    [
        ("metrics", ["energy"], r"metrics: declare a mapping of metric to its unit"),
        ("settings", ["cut"], r"settings: declare a mapping of key to a type"),
    ],
)
def test_a_declaration_that_is_no_mapping_breaks_the_contract(
    attribute: str, value: object, message: str
) -> None:
    from k4opt.evaluation import EvaluationContractError, check_bound, check_settings

    cls = type("Listed", (Plain,), {attribute: value})
    if attribute == "metrics":
        with pytest.raises(EvaluationContractError, match=message):
            Declaration.of(cls)
        return
    for call in (
        lambda: check_settings(cls, {}),
        lambda: with_defaults(cls, {}),
        lambda: check_bound(cls, "cut", float, None),
    ):
        with pytest.raises(EvaluationContractError, match=message):
            call()


@pytest.mark.parametrize(
    ("declared", "podio"),
    [
        ("SimCalorimeterHit", "edm4hep::SimCalorimeterHit"),
        ("edm4hep::MCParticle", "edm4hep::MCParticle"),
        (
            "Link<ReconstructedParticle,MCParticle>",
            "podio::Link<edm4hep::ReconstructedParticle,edm4hep::MCParticle>",
        ),
        (
            "podio::Link<edm4hep::CalorimeterHit, edm4hep::MCParticle>",
            "podio::Link<edm4hep::CalorimeterHit,edm4hep::MCParticle>",
        ),
    ],
)
def test_a_collection_of_elements_or_of_links_between_them_is_named_as_podio_names_it(
    declared: str, podio: str
) -> None:
    assert Collection(declared).podio_type == podio


@pytest.mark.parametrize("declared", ["Link<MCParticle>", "Link<A,B,C>", "std::vector<int>", ""])
def test_another_type_is_refused(declared: str) -> None:
    with pytest.raises(K4OptError, match="or a link such as"):
        Collection(declared)
