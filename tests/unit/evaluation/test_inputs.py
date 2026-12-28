"""The inputs of an evaluator: attributes that say what it reads and, on an instance, are it."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from k4opt.evaluation import (
    Artifact,
    Collection,
    EvaluationContractError,
    EvaluationFailed,
    EvaluationRequest,
    Evaluator,
    Events,
    Geometry,
    Measurement,
    Results,
    RoleInput,
    check_class,
)
from k4opt.evaluation.declaration import declared_inputs, declared_roles, declared_stage
from tests.support import simulation
from tests.support.given import given
from tests.support.simulation import COLLECTION, Event, Hits

YIELD = "selected.sum_weights"


class Hit(Evaluator):
    name, version = "demo.hits", "1"
    events = Events("simulation", hits="SimCalorimeterHit")
    geometry = Geometry()


class Merit(Evaluator):
    name, version = "demo.merit", "1"
    signal = Results(metrics={YIELD: "1"}, artifacts=("histogram",))
    backgrounds = Results(many=True, metrics={YIELD: "1"})
    samples = Events("reconstruction", many=True, hits="CalorimeterHit")


def yields(sample: str, value: float) -> RoleInput:
    return RoleInput(
        sample,
        binding="yields",
        measurements=[Measurement(YIELD, value, "1"), Measurement("other", 1, "1")],
        artifacts={"histogram": Artifact(f"{sample}/yields#histogram", Path(f"{sample}.json"), 1)},
        events=10,
        seed=3,
        properties={"process": sample},
        settings={"cut": 5},
    )


def reconstructed(sample: str) -> RoleInput:
    file = Artifact(f"{sample}/reconstruction#events", Path(f"{sample}.root"), 1)
    return RoleInput(sample, stage="reconstruction", artifacts={"reconstruction": file}, events=10)


ROLES = {
    "signal": (yields("zh", 4),),
    "backgrounds": (yields("zz", 1), yields("ww", 2)),
    "samples": (reconstructed("zh"), reconstructed("zz")),
}


def of_a_sample(**changes: Any) -> EvaluationRequest:
    asked: dict[str, Any] = {
        "collections": {"hits": COLLECTION},
        "inputs": {"simulation": Path("events.root"), "geometry": Path("det.xml")},
        "events": 7,
        "seed": 5,
        "properties": {"angle": 45},
    }
    return EvaluationRequest(**asked | changes)


def test_the_events_of_a_sample_are_read_one_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    simulation.install_events(monkeypatch, simulation.events_with([1, 2], [3]))
    hit = given(Hit(), of_a_sample())
    assert [len(event.hits) for event in hit.events] == [2, 1]
    assert [len(event.hits) for event in hit.events] == [2, 1]  # again, from the first
    assert (hit.events.path, hit.geometry) == (Path("events.root"), Path("det.xml"))
    assert (hit.events.count, hit.events.seed, hit.seed) == (7, 5, 5)
    assert hit.events.properties == {"angle": 45} and hit.events.collections == {"hits": COLLECTION}


def test_results_and_several_samples_are_read_by_name(monkeypatch: pytest.MonkeyPatch) -> None:
    simulation.install_events(monkeypatch, [Event(Hits=Hits([1]))])
    merit = given(Merit(), EvaluationRequest(collections={"hits": "Hits"}, roles=ROLES))
    signal = merit.signal
    assert (signal[YIELD].value, signal[YIELD].unit) == (4, "1")
    assert signal.artifacts == {"histogram": Path("zh.json")}
    assert (signal.evaluator, signal.sample, signal.label) == ("yields", "zh", "zh/yields")
    assert (signal.count, signal.seed, signal.settings) == (10, 3, {"cut": 5})
    assert [each[YIELD].value for each in merit.backgrounds] == [1, 2]
    assert [(each.name, each.path) for each in merit.samples] == [
        ("zh", Path("zh.root")),
        ("zz", Path("zz.root")),
    ]
    assert merit.seed == 0  # it measures no sample of its own
    # what it did not declare is no accident of who measured it
    with pytest.raises(EvaluationContractError, match="'other' is not among the metrics"):
        signal["other"]


def test_an_error_of_reading_says_which_sample(monkeypatch: pytest.MonkeyPatch) -> None:
    simulation.install_events(monkeypatch, [Event(Other=Hits([1]))])
    merit = given(Merit(), EvaluationRequest(collections={"hits": "Hits"}, roles=ROLES))
    with pytest.raises(EvaluationFailed, match=r"^zh/reconstruction: .*'Hits' is missing"):
        list(merit.samples[0])


def test_events_without_collections_are_a_file_alone() -> None:
    class Size(Evaluator):
        name, version = "demo.size", "1"
        events = Events("simulation")

    size = given(Size(), of_a_sample())
    assert size.events.path == Path("events.root")
    with pytest.raises(EvaluationContractError, match="events declares no collections to read"):
        iter(size.events)


def test_check_has_what_is_known_before_anything_is_made() -> None:
    hit = given(Hit(), of_a_sample(), running=False)
    assert (hit.events.count, hit.events.properties, hit.seed) == (7, {"angle": 45}, 5)
    merit = given(Merit(), EvaluationRequest(roles=ROLES), running=False)
    assert [each.sample for each in merit.backgrounds] == ["zz", "ww"]
    for read, what in [
        (lambda: hit.workdir, "self.workdir"),
        (lambda: hit.geometry, "self.geometry"),
        (lambda: hit.events.path, "the file of"),
        (lambda: list(hit.events), "the file of"),
        (lambda: merit.signal[YIELD], "the metrics of zh/yields"),
        (lambda: merit.signal.artifacts, "the artifacts of zh/yields"),
        (lambda: merit.signal.settings, "the settings of zh/yields"),
    ]:
        with pytest.raises(EvaluationContractError, match=rf"{what}.* only in evaluate\(\)"):
            read()


def test_nothing_is_read_before_there_is_a_candidate() -> None:
    for name in ("events", "geometry", "seed", "workdir"):
        with pytest.raises(EvaluationContractError, match=rf"self\.{name} does not exist in extra"):
            getattr(Hit(), name)


def test_an_input_is_of_one_name() -> None:
    shared = Results(metrics={YIELD: "1"})
    type("First", (Evaluator,), {"signal": shared})
    type("Second", (Evaluator,), {"signal": shared})
    with pytest.raises(EvaluationContractError, match=r"background is the same object as the inp"):
        type("Third", (Evaluator,), {"background": shared})
    with pytest.raises(EvaluationContractError, match=r"_a: the name of an input cannot begin"):
        type("Hidden", (Evaluator,), {"_a": Results()})


def test_an_input_cannot_be_changed() -> None:
    with pytest.raises(AttributeError):
        Hit().events = 3  # type: ignore[assignment]


def test_what_an_evaluator_measures_follows_from_what_it_reads() -> None:
    assert (declared_stage(Hit), declared_roles(Hit)) == ("simulation", None)  # each sample
    assert declared_stage(Merit) is None
    roles = declared_roles(Merit)
    assert roles is not None and list(roles) == ["signal", "backgrounds", "samples"]
    assert roles["samples"].many and roles["samples"].stage == "reconstruction"
    several = type("Several", (Evaluator,), {"events": Events("simulation", many=True)})
    assert declared_stage(several) is None and declared_roles(several)
    nothing = type("Nothing", (Evaluator,), {"geometry": Geometry()})
    assert (declared_stage(nothing), declared_roles(nothing)) == (None, None)


def test_a_subclass_takes_over_the_inputs_and_may_replace_one() -> None:
    class Reconstructed(Hit):
        events = Events("reconstruction", hits="CalorimeterHit")

    assert list(declared_inputs(Reconstructed)) == ["events", "geometry"]
    assert declared_stage(Reconstructed) == "reconstruction"


@pytest.mark.parametrize(
    ("attributes", "message"),
    [
        ({"seed": Events("simulation")}, "self.seed is k4opt's own"),
        ({"workdir": 3}, "self.workdir is k4opt's own"),
        ({"metrics": Results()}, "metrics is k4opt's own; give the input another name"),
        ({"check": Results()}, "check is k4opt's own; give the input another name"),
        (
            {"events": Events("simulation"), "__annotations__": {"events": Any}},
            "events is an input and no setting: leave out its type",
        ),
        (
            {"a": Events("simulation", hits="A"), "b": Events("reconstruction", hits="B")},
            "the inputs a and b both read a collection 'hits'; rename one",
        ),
        ({"geometry": Geometry}, "geometry is the class Geometry; write geometry = Geometry(...)"),
    ],
)
def test_inputs_that_would_hide_something_are_refused(
    attributes: dict[str, Any], message: str
) -> None:
    with pytest.raises(EvaluationContractError, match=re.escape(message)):
        type("Broken", (Evaluator,), attributes)


@pytest.mark.parametrize(
    ("declare", "message"),
    [
        (lambda: Results(many=1), "many must be True or False, got 1"),  # type: ignore[call-overload]
        (lambda: Results(metrics=[YIELD]), "metrics must say the unit each is read in"),  # type: ignore[call-overload]
        (lambda: Results(metrics={"a/b": "1"}), "metrics: 'a/b' must start with a letter"),
        (lambda: Results(metrics={YIELD: ""}), f"metrics.{YIELD}: unit must be a text"),
        (lambda: Results(artifacts="table"), "artifacts must be a list of names"),  # type: ignore[call-overload]
        (lambda: Results(artifacts=("h", "h")), "artifacts ['h', 'h'] name one twice"),
        (lambda: Events(""), "stage must name a pipeline stage"),
        (lambda: Events("simulation", hits="Sim Hit"), "type must be an EDM4hep type"),
        (lambda: Collection("MCParticle", about=""), "about must be a text"),
        (lambda: Results(about=""), "about must be a text"),
        (lambda: Geometry(about=""), "about must be a text"),
    ],
)
def test_an_input_that_cannot_be_read_is_refused_where_it_is_written(
    declare: Any, message: str
) -> None:
    with pytest.raises(EvaluationContractError, match=re.escape(message)):
        declare()


@pytest.mark.parametrize("method", ["evaluate", "check", "extra_metrics"])
def test_a_method_that_takes_more_than_self_is_refused_when_loaded(method: str) -> None:
    def asks(self: Any, request: Any) -> Any:
        return {}

    its = {"name": "demo.old", "version": "1", "evaluate": lambda self: {}} | {method: asks}
    with pytest.raises(EvaluationContractError, match=rf"must be written as def {method}\(self\)"):
        check_class(type("Old", (Evaluator,), its))
