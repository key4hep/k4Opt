"""What a class declares, and what its constructor takes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, Literal

import numpy as np
import pytest

from k4opt import (
    Artifact,
    Bins,
    Collection,
    Events,
    Geometry,
    Interval,
    Measurement,
    Metric,
    Results,
    Sample,
    Setting,
    Value,
)
from k4opt.measurement import describe
from k4opt.measurement.declarations import MADE


class Hits(Measurement):
    """Hits above a threshold."""

    hits = Collection("SimCalorimeterHit")
    particles = Collection("MCParticle", default="MCParticles")
    events = Events("simulation", hits, particles)
    threshold: float = Setting("GeV", "smallest energy", default="70 keV", min=0, max="1 GeV")
    layers: int = 40
    label: str
    _cache: ClassVar[dict[str, int]] = {}
    size: ClassVar[int] = 2
    count = Metric("1", "hits per event")

    def measure(self):  # type: ignore[no-untyped-def]
        return {"count": 1}


class Shape(Measurement):
    edges: list[float] = Setting("mm", default=["1 mm", "2 cm"])
    window: Interval = Setting("GeV", default={"min": "80 GeV", "max": "0.1 TeV"})
    momentum: Bins = Setting("GeV", default=["1 GeV", "5 GeV", "20 GeV"])
    names: list[str] = ["a"]
    on: bool = True


def test_values_are_written_as_in_a_study_and_arrive_as_numbers() -> None:
    hits = Hits(events=Sample(), hits="ECal", threshold="0.5 MeV", label="x")
    assert (hits.threshold, hits.layers, hits.hits, hits.particles) == (
        0.0005,
        40,
        "ECal",
        "MCParticles",
    )
    assert Hits(events=Sample(), hits=["A", "B"], label="x").threshold == 70e-6
    shape = Shape()
    assert shape.edges == [1.0, 20.0] and shape.window == Interval(80.0, 100.0)
    assert shape.momentum == (Interval(1.0, 5.0), Interval(5.0, 20.0))
    assert shape.names == ["a"] and shape.on is True
    assert Shape(edges="3 mm").edges == [3.0]


@pytest.mark.parametrize(
    ("given", "words"),
    [
        ({"threshold": 70}, "threshold takes a value in GeV, got 70 without a unit; write 70 GeV"),
        ({"threshold": "70 mm"}, "threshold takes a value in GeV, got 70 mm"),
        ({"threshold": "2 GeV"}, "threshold must be at most 1 GeV, got 2 GeV"),
        ({"threshold": "-1 keV"}, "threshold must be at least 0, got -1 keV"),
        ({"threshold": {"min": "1 GeV", "max": "2 GeV"}}, "threshold takes one value"),
        ({"layers": 2.5}, "layers takes a whole number, got 2.5"),
        ({"layers": True}, "layers takes a number, got true"),
        ({"label": 5}, "label takes a text, got 5"),
        ({"hits": 5}, "hits: takes the name of a collection"),
        ({"events": [Sample()]}, "events: takes one Sample, got list"),
        ({"thresh": "1 keV"}, "takes no thresh; did you mean threshold?"),
        ({"threshold": "70keV"}, "threshold: '70keV' is not how a quantity is written"),
        ({"threshold": None}, "threshold: one value belongs here"),
        ({"count": 1}, "takes no count; it is what the class returns"),
        ({"size": 1}, "takes no size; it is a ClassVar"),
    ],
)
def test_what_does_not_fit_is_a_type_error(given: dict[str, object], words: str) -> None:
    with pytest.raises(TypeError) as caught:
        Hits(**{"events": Sample(), "hits": "ECal", "label": "x", **given})
    assert str(caught.value).startswith("Hits") and words in str(caught.value)


def test_what_is_needed_is_asked_for() -> None:
    with pytest.raises(TypeError, match="Hits needs events"):
        Hits(hits="ECal", label="x")
    with pytest.raises(TypeError, match="Hits needs label"):
        Hits(events=Sample(), hits="ECal")
    with pytest.raises(TypeError, match="momentum takes bin edges in rising order"):
        Shape(momentum=["5 GeV", "1 GeV"])


def test_a_setting_without_a_type_is_explained() -> None:
    class Untyped(Measurement):
        threshold = 0.07

    with pytest.raises(TypeError, match="it has no type: write threshold: float"):
        Untyped(threshold="70 keV")


def test_a_subclass_changes_a_default_and_keeps_unit_and_limits() -> None:
    class Higher(Hits):
        threshold = "100 keV"
        layers: int = 20

    class Typed(Hits):
        threshold: float = "200 keV"  # type: ignore[assignment]

    higher = Higher(events=Sample(), hits="ECal", label="x")
    assert (higher.threshold, higher.layers) == (100e-6, 20)
    assert Typed(events=Sample(), hits="ECal", label="x").threshold == 200e-6
    with pytest.raises(TypeError, match="at most 1 GeV"):
        Higher(events=Sample(), hits="ECal", label="x", threshold="2 GeV")
    with pytest.raises(TypeError, match="Bad: threshold must be at most 1 GeV"):

        class Bad(Hits):
            threshold = "2 GeV"


def test_a_subclass_names_only_what_it_changes() -> None:
    class Checked(Hits):
        threshold: float = Setting(default="1 MeV", min="1 keV")
        layers: int
        hits = "ECal"  # type: ignore[assignment]

    class Other(Hits):
        hits = Collection("SimCalorimeterHit", default="HCal")

    checked = Checked(events=Sample(), label="x")
    assert (checked.threshold, checked.layers, checked.hits) == (1e-3, 40, "ECal")
    settings = describe(Checked)["settings"]
    assert isinstance(settings, dict) and settings["threshold"] == {
        "type": "float",
        "unit": "GeV",
        "text": "smallest energy",
        "default": "1 MeV",
        "min": "1 keV",
        "max": "1 GeV",
    }
    assert Other(events=Sample(), label="x").hits == "HCal"
    assert Other.k4opt.inputs["events"].collections == ("hits", "particles")  # type: ignore[attr-defined]
    assert Hits.k4opt.collections["hits"].default is None

    class Without(Hits):
        def threshold(self) -> None: ...  # type: ignore[override]

    class Derived(Hits):
        @property
        def threshold(self) -> float:  # type: ignore[override]
            return 0.5

        layers: ClassVar[int] = 7  # type: ignore[misc]

    assert "threshold" not in Without.k4opt.settings
    assert Derived.k4opt.settings.keys() == {"label"}
    assert Derived(events=Sample(), hits="E", label="x").threshold == 0.5


def test_two_parents_are_joined_before_the_result_is_checked() -> None:
    class Lower(Hits):
        threshold: float = Setting(min="1 keV")

    class Default(Hits):
        threshold = "0.5 keV"

    class Both(Lower, Default):
        threshold = "5 keV"

    assert Both(events=Sample(), hits="E", label="x").threshold == 5e-6
    with pytest.raises(TypeError, match=r"Wrong: threshold must be at least 1 keV, got 0\.5 keV"):

        class Wrong(Lower, Default):
            pass


def test_one_declaration_can_serve_several_classes() -> None:
    hits, cut = Collection("SimCalorimeterHit"), Setting("GeV", default="1 GeV")

    class One(Measurement):
        ecal = hits
        events = Events("simulation", hits)
        low: float = cut
        high: float = cut

    class Two(Measurement):
        hcal = hits
        events = Events("simulation", hits)
        cuts: list[float] = cut

    assert describe(One)["inputs"] == {
        "events": {"leads": True, "reads": "simulation", "collections": ("ecal",)}
    }
    assert describe(Two)["inputs"] == {
        "events": {"leads": True, "reads": "simulation", "collections": ("hcal",)}
    }
    one, two = One(events=Sample(), ecal="E"), Two(events=Sample(), hcal="H")
    assert (one.low, one.high, two.cuts) == (1.0, 1.0, [1.0])
    with pytest.raises(TypeError, match="low takes a value in GeV"):
        One(events=Sample(), ecal="E", low=1)


def test_limits_hold_for_every_number_and_nan_is_none() -> None:
    class Limits(Measurement):
        window: Interval = Setting(
            "GeV", default={"min": "1 GeV", "max": "2 GeV"}, min=0, max="9 GeV"
        )
        number: float = Setting(default=0.5, min=0, max=1)
        bits: int = 0
        steps: list[float] = Setting(default=np.linspace(0, 1, 3))

    settings = describe(Limits)["settings"]
    assert isinstance(settings, dict) and settings["steps"]["default"] == (0.0, 0.5, 1.0)  # type: ignore[index,call-overload]
    with pytest.raises(TypeError, match="window must be at least 0, got -5 GeV"):
        Limits(window={"min": "-5 GeV", "max": "1 GeV"})
    with pytest.raises(TypeError, match="window must be at most 9 GeV, got 1 TeV"):
        Limits(window={"min": "5 GeV", "max": "1 TeV"})
    with pytest.raises(TypeError, match=r"window takes \{min: \.\.\., max: \.\.\.\}"):
        Limits(window={"min": "1 GeV", "max": "3 GeV", "step": "1 GeV"})
    for wrong in (float("nan"), float("inf"), np.float64("nan")):
        with pytest.raises(TypeError, match="is no value"):
            Limits(number=wrong)
    assert Limits(number=np.float64(0.25), bits=np.int64(3)).number == 0.25
    assert Limits(bits=2**60 + 1).bits == 2**60 + 1
    with pytest.raises(TypeError, match="momentum takes bin edges in rising order"):
        Shape(momentum=["1 GeV", "1 GeV"])


def test_a_dataclass_is_refused_when_it_is_measured() -> None:
    @dataclass
    class Data(Measurement):
        x: float = Setting("mm", default="1 mm")

        def measure(self) -> None: ...

    with pytest.raises(TypeError, match="it is no @dataclass"):
        Data()()


def test_a_setting_of_a_base_that_is_no_measurement_would_be_lost() -> None:
    class Plain:
        log: object = None  # its own affair

    class Lost:
        cut = Setting("GeV")

    class Fine(Plain, Measurement):
        pass

    class Hides:
        threshold = "100 keV"

    assert not Fine.k4opt.settings

    class Behind(Hits, Hides):
        pass

    with pytest.raises(TypeError, match="threshold hides what the class declares"):

        class Before(Hides, Hits):
            pass

    with pytest.raises(TypeError, match=r"Lost\.cut is only read if Lost is a Measurement"):

        class Wrong(Lost, Measurement):
            pass


H = Collection("SimCalorimeterHit")


@pytest.mark.parametrize(
    ("body", "words"),
    [
        (lambda: {"h": H, "a": Events("simulation", H), "b": Events("simulation", H)}, "a and b"),
        (lambda: {"h": H, "a": Events("simulation", H, follows=True)}, "all of them say"),
        (lambda: {"a": Events("simulation", Collection("Track"))}, "no attribute of the class"),
        (lambda: {"curve": Metric("%", along="energy")}, "no input is combined along energy"),
        (lambda: {"m": Metric(Results())}, "the unit of an input that is no attribute"),
        (lambda: {"rng": Metric("1")}, "rng is k4Opt's own name"),
        (lambda: {"cut": Setting("GeV")}, "cut needs a type"),
        (lambda: {"__annotations__": {"cut": dict}}, "a setting is float, int, str"),
        (lambda: {"__annotations__": {"cut": str}, "cut": Setting("GeV")}, "which has no unit"),
        (lambda: {"__annotations__": {"cut": float}, "cut": Setting("inch")}, "unknown unit"),
        (lambda: {"__annotations__": {"cut": float}, "cut": Setting("GeV", default=5)}, "write"),
        (
            lambda: {
                "__annotations__": {"energy": float},
                "energy": 1.0,
                "a": Events("simulation", along="energy"),
            },
            "energy is an axis of a",
        ),
        (lambda: {"a": Events("digitization")}, "'simulation' or 'reconstruction'"),  # type: ignore[call-overload]
        (lambda: {"a": Events("simulation", min_points=3)}, "needs along="),  # type: ignore[call-overload]
        (lambda: {"m": Metric("")}, "a metric needs a unit"),
        (lambda: {"h": H, "g": H, "a": Events("simulation", H)}, "h and g are one object"),
        (lambda: {"workdir": "/tmp"}, "workdir is k4Opt's own name"),
        (lambda: {"__annotations__": {"workdir": str}}, "workdir is k4Opt's own name"),
        (lambda: {"a": Events("simulation", min_events=0)}, "min_events is at least 1"),
        (
            lambda: {"__annotations__": {"cut": float}, "cut": Setting(min=2, max=1)},
            "min 2 is above max 1",
        ),
        (lambda: {"__annotations__": {"cut": str}, "cut": Setting(min=2)}, "which has no limits"),
    ],
)
def test_a_class_that_cannot_work_is_refused_when_python_reads_it(body, words: str) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(TypeError, match=words):
        type("Wrong", (Measurement,), {"__module__": __name__, **body()})


def test_the_description_says_what_a_class_takes_and_returns() -> None:
    assert describe(Hits) == {
        "name": "Hits",
        "text": "Hits above a threshold.",
        "inputs": {
            "events": {
                "leads": True,
                "reads": "simulation",
                "collections": ("hits", "particles"),
            }
        },
        "collections": {
            "hits": {"type": "SimCalorimeterHit"},
            "particles": {"type": "MCParticle", "default": "MCParticles"},
        },
        "settings": {
            "threshold": {
                "type": "float",
                "unit": "GeV",
                "text": "smallest energy",
                "default": "70 keV",
                "min": 0,
                "max": "1 GeV",
            },
            "layers": {"type": "int", "unit": "1", "default": 40},
            "label": {"type": "str", "unit": "1"},
        },
        "metrics": {"count": {"unit": "1", "text": "hits per event"}},
    }


def test_the_geometry_and_files_are_declared_too() -> None:
    class Full(Measurement):
        detector = Geometry()
        values = Results("mrad", along="theta", min_points=2)
        worst = Metric(values)
        plot = Artifact("what was fitted")

        def measure(self):  # type: ignore[no-untyped-def]
            (self.workdir / "a.txt").write_text(self.detector)
            return {
                "worst": max(self.values, key=lambda v: v.value),
                "plot": self.workdir / "a.txt",
            }

    found = describe(Full)
    assert found["reads_geometry"] is True
    assert found["metrics"] == {"worst": {"unit": "mrad"}}
    result = Full(detector="CLD", values=[Value(1), Value(3), Value(2)])()
    assert result.worst == Value(3) and result.plot.read_text() == "CLD"
    with pytest.raises(TypeError, match="needs at least 2 values of theta, got 1"):
        Full(detector="CLD", values=[Value(1)])


def test_a_class_can_give_its_own_methods_any_name_that_starts_with_an_underscore() -> None:
    class Lost(Measurement):
        events = Events("simulation")
        lost = Metric("1")

        def _missing(self):  # type: ignore[no-untyped-def]
            return [event < 0 for event in self.events]

        _no_value = _entries = _curve = _made = _missing

        def measure(self):  # type: ignore[no-untyped-def]
            return {"lost": sum(self._missing())}

    assert Lost(events=Sample([-1, 1, -2]))().lost == Value(2)


def test_numbers_of_numpy_are_described_as_numbers() -> None:
    class Binned(Measurement):
        edges: Bins = Setting(default=list(np.arange(3)))
        window: Interval = {"min": np.int64(1), "max": np.int64(4)}  # type: ignore[assignment]
        weights: list[float] = [np.float32(1), np.float32(4)]  # type: ignore[list-item]

    settings = describe(Binned)["settings"]
    assert [each["default"] for each in settings.values()] == [  # type: ignore
        (0, 1, 2),
        {"min": 1, "max": 4},
        (1.0, 4.0),
    ]


def test_a_plain_base_cannot_hide_what_k4opt_provides() -> None:
    class Output:
        workdir = "out"

    class Checks:
        def check(self) -> None:
            raise TypeError("checked")

    with pytest.raises(TypeError, match=r"Output.workdir is k4Opt's own name"):
        type("Wrong", (Output, Measurement), {"__module__": __name__})
    type("After", (Measurement, Output), {"__module__": __name__})
    checked = type("Checked", (Checks, Measurement), {"__module__": __name__})
    with pytest.raises(TypeError, match="checked"):
        checked()


def test_a_message_names_the_attribute_even_if_its_name_is_one_letter() -> None:
    with pytest.raises(TypeError, match=r"^Wrong: a: a setting is float"):
        type("Wrong", (Measurement,), {"__module__": __name__, "__annotations__": {"a": complex}})
    with pytest.raises(TypeError, match=r"^Hits: hits: takes the name of a collection"):
        Hits(events=Sample(), hits=3, label="x")


def test_a_setting_that_a_subclass_computes_is_not_taken() -> None:
    class Fixed(Hits):
        @property
        def threshold(self) -> float:  # type: ignore[override]
            return 1.0

    with pytest.raises(TypeError, match="the class computes it itself"):
        Fixed(events=Sample(), hits="ECal", label="x", threshold="1 GeV")


def test_a_sample_takes_one_file_and_no_text_as_events() -> None:
    assert [str(path) for path in Sample(files="toy.root").files] == ["toy.root"]
    with pytest.raises(TypeError, match=r"a file is files='toy.root'"):
        Sample("toy.root")


def test_a_setting_may_be_one_of_some_values_or_left_out() -> None:
    class Picked(Measurement):
        method: Literal["fit", "count"] = Setting(text="how the peak is found", default="fit")
        layers: Literal[20, 40] = 40
        window: float | None = Setting("ns")
        note: str | None = "none"
        value = Metric("1")

    made = Picked(method="count", window="2 us")
    assert (made.method, made.layers, made.window, made.note) == ("count", 40, 2000.0, "none")
    assert Picked().window is None
    assert Picked(window=None, note=None).note is None
    with pytest.raises(TypeError, match="method is one of 'fit', 'count', got fast"):
        Picked(method="fast")
    with pytest.raises(TypeError, match="layers is one of 20, 40, got 30"):
        Picked(layers=30)
    found = describe(Picked)["settings"]
    assert found["method"] == {  # type: ignore[index]
        "type": "str",
        "unit": "1",
        "text": "how the peak is found",
        "choices": ("fit", "count"),
        "default": "fit",
    }
    assert found["window"] == {"type": "float", "unit": "ns", "optional": True}  # type: ignore[index]
    described = described_text(Picked)
    assert "str, one of fit, count, default fit" in described
    assert "float in ns, may be left out" in described


def test_a_limit_may_leave_out_the_value_itself() -> None:
    class Positive(Measurement):
        width: float = Setting("mm", above=0, below="1 m")
        value = Metric("1")

    assert Positive(width="1 um").width == 0.001
    for given, words in (("0 mm", "width must be above 0, got 0 mm"), ("1 m", "below 1 m")):
        with pytest.raises(TypeError, match=words):
            Positive(width=given)
    assert describe(Positive)["settings"]["width"]["above"] == 0  # type: ignore[index]
    assert "above 0, below 1 m" in described_text(Positive)


def test_a_subclass_may_swap_a_limit_for_one_that_leaves_out_the_value() -> None:
    class Parent(Measurement):
        width: float = Setting("mm", min=0, max="1 m")
        value = Metric("1")

    class Child(Parent):
        width: float = Setting(above=0, below="2 m")

    width = Child.k4opt.settings["width"]
    assert (width.min, width.above, width.max, width.below) == (None, 0, None, "2 m")
    with pytest.raises(TypeError, match="give min or above, not both"):

        class Both(Parent):
            width: float = Setting(min=1, above=0)


def described_text(cls: type[Measurement]) -> str:
    from k4opt.run.describe import described

    return described(describe(cls))


@pytest.mark.parametrize(
    ("body", "words"),
    [
        (
            lambda: {"__annotations__": {"cut": float}, "cut": Setting(min=0, above=0)},
            "min or above",
        ),
        (lambda: {"__annotations__": {"cut": float}, "cut": Setting(above=1, below=1)}, "no value"),
        (lambda: {"__annotations__": {"cut": Literal["a", 1]}}, "of one type"),
        (lambda: {"__annotations__": {"cut": Literal[1, 2]}, "cut": Setting("mm")}, "no unit"),
        (lambda: {"__annotations__": {"cut": list[Literal[1, 2]]}}, r"\(not in a list\)"),
        (lambda: {"h": Collection("Link<Track MCParticle>")}, "an EDM4hep type such as"),
    ],
)
def test_settings_that_cannot_work_are_refused_when_python_reads_them(body, words: str) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(TypeError, match=words):
        type("Wrong", (Measurement,), {"__module__": __name__, **body()})


def test_a_metric_cannot_take_the_name_of_a_setting_of_a_parent() -> None:
    class Parent(Measurement):
        signal_efficiency: float = 0.5

    with pytest.raises(TypeError, match="signal_efficiency is a setting and a metric"):

        class Child(Parent):
            signal_efficiency = Metric("1")


def test_a_type_over_a_metric_or_a_collection_keeps_it() -> None:
    class Typed(Measurement):
        energy: Value = Metric("GeV")
        hits: str = Collection("SimCalorimeterHit")

    declared = Typed.k4opt
    assert (list(declared.metrics), list(declared.collections), declared.settings) == (
        ["energy"],
        ["hits"],
        {},
    )
    with pytest.raises(TypeError, match=r"hits is a collection: .* write hits = 'ECal' without a"):

        class Other(Typed):
            hits: str = "ECal"


def test_a_type_alone_over_an_inherited_part_keeps_it() -> None:
    class Parent(Measurement):
        hits = Collection("SimCalorimeterHit")
        events = Events("simulation", hits)
        energy = Metric("GeV")

    class Child(Parent):
        hits: str
        events: Sample
        energy: Value

    declared = Child.k4opt
    assert (list(declared.inputs), list(declared.collections), list(declared.metrics)) == (
        ["events"],
        ["hits"],
        ["energy"],
    )
    assert declared.settings == {}


def test_a_metric_that_is_no_attribute_of_its_class_is_refused() -> None:
    said = r"Cut: a metric made at line \d+ is no attribute of the class: give each part its own"
    with pytest.raises(TypeError, match=said):

        class Cut(Measurement):
            signal_efficiency = Metric("1")
            signal_efficiency: float = Setting(default=0.9)  # type: ignore[no-redef]

    with pytest.raises(TypeError, match="Count: a metric made at line"):

        class Count(Measurement):
            count = Metric("1")

            def count(self) -> int:  # type: ignore[no-redef]  # noqa: F811
                return 1

    with pytest.raises(TypeError, match="Listed: a metric made at line"):

        class Listed(Measurement):
            parts = [Metric("1"), Metric("2")]

    with pytest.raises(TypeError, match="Deleted: a metric made at line"):

        class Deleted(Measurement):
            x = Metric("1")
            del x

    class Shared(Measurement):  # a part made elsewhere, and one used again, are no mistake
        hits = H
        events = Events("simulation", hits)

    assert list(Shared.k4opt.collections) == ["hits"]


def test_a_class_keeps_nothing_of_the_parts_made_in_it() -> None:
    class Plain:
        hits = Collection("SimCalorimeterHit")

    assert MADE not in vars(Plain) and MADE not in vars(Hits)
