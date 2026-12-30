"""What a measurement receives and returns, and the example classes on toys with known answers."""

from __future__ import annotations

import math
import sys
from importlib import util
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import numpy as np
import pytest

from k4opt import Collection, Events, Interval, Measurement, Metric, Sample, Setting, Value
from k4opt.measurement import InconclusiveError, InvalidError

CLASSES = Path(__file__).parents[1] / "study" / "workspace" / "measurements"
Event = SimpleNamespace


def example(name: str) -> ModuleType:
    spec = util.spec_from_file_location(f"example_{name}", CLASSES / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# --- samples and values ------------------------------------------------------------------------


def test_a_sample_knows_its_point() -> None:
    sample = Sample(
        [1, 2], energy="10 GeV", particle="pi-", theta={"min": "85 deg", "max": "95 deg"}
    )
    assert len(sample) == 2 and list(sample) == [1, 2]
    assert sample.at("energy", "MeV") == 10_000 and sample.at("particle") == "pi-"
    assert sample.at("momentum", "GeV") == pytest.approx(math.sqrt(100 - 0.13957039**2))
    assert sample.interval("theta", "deg") == Interval(85.0, 95.0)
    assert sample.interval("energy", "GeV") == Interval(10.0, 10.0)
    assert Sample(momentum="1 GeV", particle="proton").at("energy", "GeV") == pytest.approx(
        1.3713, abs=1e-4
    )
    for axis, unit, error, words in [
        ("theta", "deg", TypeError, "use interval"),
        ("energy", "mm", TypeError, "energy takes a value in mm, got 10 GeV"),
        ("energy", "gev", TypeError, "unknown unit gev"),
        ("phi", "deg", KeyError, "no phi; there is energy, particle, theta"),
    ]:
        with pytest.raises(error, match=words):
            sample.at(axis, unit)
    with pytest.raises(ValueError, match="write 10 GeV"):
        Sample(energy="10GeV")


def test_a_value_is_a_number_with_an_uncertainty() -> None:
    assert Value.mean([1, 3]) == Value(2, 1, 2)
    assert Value.mean([5]) == Value(5, None, 1)
    assert Value.mean([]).why == "nothing to average"
    half = Value.fraction([True, False] * 50)
    assert half.value == 0.5 and half.uncertainty == pytest.approx(0.05, rel=0.02)
    everything = Value.fraction([True] * 100)
    assert everything.value == 1 and 0 < (everything.uncertainty or 0) < 0.02
    assert Value.fraction([]).value is None
    for wrong in ((math.nan, None), (math.inf, None), (1, math.nan), (1, -1), (None, None)):
        with pytest.raises(ValueError, match=r"Value\.missing|below 0"):
            Value(*wrong)


class Returns(Measurement):
    numbers = Collection("Any")
    points = Events("simulation", numbers, along="energy")
    edges: list[float] = Setting("mm", default=["1 mm", "2 mm"])
    one = Metric("1")
    curve = Metric("1", along="energy")
    listed = Metric("1", along="edges")

    def measure(self) -> Any:
        return RETURNED(self)


def RETURNED(self: Returns) -> Any:  # noqa: N802
    raise NotImplementedError


@pytest.mark.parametrize(
    ("change", "error", "words"),
    [
        ({"one": None}, TypeError, "Returns does not return one"),
        ({"two": 2}, TypeError, "returns two, which it does not declare"),
        ({"one": float("nan")}, ValueError, r"Returns\.one: the value is nan"),
        ({"one": "x"}, ValueError, r"Returns\.one"),
        ({"curve": 5}, TypeError, "a curve along energy"),
        ({"curve": {}}, TypeError, "one value for each entry of points"),
        ({"listed": {1.0: 1, 3.0: 1}}, TypeError, "one value for each entry of edges"),
    ],
)
def test_what_a_class_returns_is_what_it_declares(
    monkeypatch: pytest.MonkeyPatch, change: dict[str, Any], error: type[Exception], words: str
) -> None:
    def returned(self: Returns) -> Any:
        good = {
            "one": 1,
            "curve": dict.fromkeys(self.points, Value.missing("no events")),
            "listed": {1.0: 1, 2.0: Value(2, 0.5)},
        }
        return {key: value for key, value in {**good, **changes}.items() if value is not None}

    monkeypatch.setitem(globals(), "RETURNED", returned)
    points = [Sample(energy="1 GeV"), Sample(energy="2 GeV")]
    changes: dict[str, Any] = {}
    result = Returns(points=points, numbers="N")()
    assert result.one == Value(1) and result.listed == {1.0: Value(1), 2.0: Value(2, 0.5)}
    assert list(result.curve) == points
    changes = change
    with pytest.raises(error, match=words):
        Returns(points=points, numbers="N")()


def test_the_random_numbers_are_the_same_each_time() -> None:
    class Draw(Measurement):
        x = Metric("1")

        def measure(self) -> Any:
            return {"x": self.rng.random()}

    assert Draw()().x == Draw()().x


# --- the example classes -----------------------------------------------------------------------


def shower(rng: np.random.Generator, energy: float, count: int) -> Sample:
    """Photons in a calorimeter with 10 % / sqrt(E) and 0.7 %."""
    width = energy * math.hypot(0.10 / math.sqrt(energy), 0.007)
    sums = rng.normal(energy, width, count)
    return Sample([Event(hits=[Event(energy=x)]) for x in sums], energy=f"{energy} GeV")


def test_the_energy_resolution_is_found_and_its_uncertainty_is_right() -> None:
    fit = example("calorimeter").EnergyResolution
    rng = np.random.default_rng(3)
    pulls = []
    for _ in range(100):
        result = fit(showers=[shower(rng, e, 300) for e in (1, 5, 20, 100)], hits="x")()
        a = result.stochastic_term
        pulls.append((a.value - 10) / a.uncertainty)
    assert abs(np.mean(pulls)) < 0.6 and 0.8 < np.std(pulls) < 1.25
    assert [sample.at("energy", "GeV") for sample in result.resolution] == [1, 5, 20, 100]


def test_no_energy_is_inconclusive_and_touching_layers_are_invalid() -> None:
    empty = [Sample([Event(hits=[])] * 5, f"photons {e}", energy=f"{e} GeV") for e in (1, 5, 20)]
    with pytest.raises(InconclusiveError, match="photons 1: no energy in Barrel"):
        example("calorimeter").EnergyResolution(showers=empty, hits="Barrel")()
    radii = example("geometry").RisingRadii
    radii(radii=["12 mm", "20 mm"], gap="5 mm")()
    with pytest.raises(InvalidError, match="closer than 5 mm"):
        radii(radii=["12 mm", "13 mm"], gap="5 mm")()


def test_an_efficiency_in_bins_keeps_the_empty_one() -> None:
    curve = example("tracking").EfficiencyCurve
    rng = np.random.default_rng(3)
    muons = [
        Event(
            particles=[Event(momentum=(p, 0, 0))],
            tracks=[1] * (rng.random() < (0.8 if p < 5 else 0.99)),
        )
        for p in rng.uniform(1, 20, 4000)
    ]
    edges = ["1 GeV", "5 GeV", "20 GeV", "50 GeV"]
    low, high, none = curve(
        muons=Sample(muons), tracks="T", true_momentum=edges
    )().efficiency.values()
    assert low.value == pytest.approx(0.8, abs=0.05) and high.value == pytest.approx(0.99, abs=0.01)
    assert none.value is None and none.why == "nothing to count"


def pions(rng: np.random.Generator, count: int, ecal: float = 2.0, particle: str = "pi-") -> Sample:
    """50 GeV hadrons in two calorimeters whose true weights are ``ecal`` and 5."""
    share = rng.beta(2, 2, count) * 50
    first = rng.normal(share, 0.1 * np.sqrt(share)) / ecal
    second = rng.normal(50 - share, 0.5 * np.sqrt(50 - share)) / 5
    events = [
        Event(ecal=[Event(energy=x)], hcal=[Event(energy=y)])
        for x, y in zip(first, second, strict=True)
    ]
    return Sample(events, energy="50 GeV", particle=particle)


def test_hadrons_need_the_calibration_of_their_own_calorimeter() -> None:
    measure = example("hadrons").HadronResolution
    rng = np.random.default_rng(5)
    hadrons, names = pions(rng, 2000), {"ecal": "E", "hcal": "H"}
    right = measure(hadrons=hadrons, calibration=pions(rng, 5000), **names)()
    wrong = measure(hadrons=hadrons, calibration=pions(rng, 5000, ecal=1.0), **names)()
    assert right.ecal_weight.value == pytest.approx(2, abs=0.05)
    assert right.hcal_weight.value == pytest.approx(5, abs=0.15)
    assert wrong.resolution.value > 2 * right.resolution.value
    with pytest.raises(TypeError, match="needs hadrons"):
        measure(hadrons=hadrons, calibration=pions(rng, 9, particle="gamma"), **names)


@pytest.mark.parametrize("negative", [0.0, 0.2])
def test_the_uncertainty_of_a_significance_holds_with_negative_weights(negative: float) -> None:
    measure = example("selection").Significance
    rng = np.random.default_rng(5)

    def events(efficiency: float, count: int, cross_section: float) -> Sample:
        kept, below = rng.random(count) < efficiency, rng.random(count) < negative
        return Sample(
            [
                Event(
                    pfos=[Event(energy=200.0 if k else 10.0)],
                    header=[Event(weight=-1.0 if b else 1.0)],
                )
                for k, b in zip(kept, below, strict=True)
            ],
            cross_section=f"{cross_section} pb",
            luminosity="100 1/pb",
        )

    s, b = 0.2 * 100 * 0.6, 16.4 * 100 * 0.02 + 1.36 * 100 * 0.05
    pulls = []
    for _ in range(100):
        backgrounds = [events(0.02, 2000, 16.4), events(0.05, 2000, 1.36)]
        found = measure(
            signal=events(0.6, 400, 0.2),
            backgrounds=backgrounds,
            pfos="P",
            min_visible="100 GeV",
            min_kept=5,
        )().significance
        pulls.append((found.value - s / math.sqrt(s + b)) / found.uncertainty)
    assert abs(np.mean(pulls)) < 0.5 and 0.75 < np.std(pulls) < 1.3
