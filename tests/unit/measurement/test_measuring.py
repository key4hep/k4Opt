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

from k4opt import (
    Artifact,
    Collection,
    Events,
    Interval,
    Measurement,
    Metric,
    Results,
    Sample,
    Setting,
    Value,
)
from k4opt.measurement import InconclusiveError, InvalidError

CLASSES = Path(__file__).parents[1] / "study" / "workspace" / "measurements"
Event = SimpleNamespace


def element(**values: float | tuple[float, float, float]) -> SimpleNamespace:
    """An element of a collection as EDM4hep has it: ``getEnergy()``, and vectors with x, y, z."""
    given = {
        name: SimpleNamespace(**dict(zip("xyz", value, strict=True)))
        if isinstance(value, tuple)
        else value
        for name, value in values.items()
    }
    return SimpleNamespace(**{f"get{k.capitalize()}": lambda v=v: v for k, v in given.items()})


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
        ("energy", "1", TypeError, r"say in which unit, at\('energy', 'GeV'\)"),
        ("particle", "GeV", TypeError, "particle is pi-, which has no unit"),
    ]:
        with pytest.raises(error, match=words):
            sample.at(axis, unit)
    with pytest.raises(ValueError, match="write 10 GeV"):
        Sample(energy="10GeV")
    with pytest.raises(TypeError, match="energy takes one value"):
        Sample(energy=["1 GeV", "2 GeV", "3 GeV"])
    with pytest.raises(ValueError, match="below the mass"):
        Sample(energy="1 MeV", particle="mu-").at("momentum", "GeV")
    with pytest.raises(KeyError, match="it follows from energy for a known particle"):
        Sample(energy="1 GeV").at("momentum", "GeV")


def test_an_interval_of_momentum_is_one_of_energy() -> None:
    muons = Sample(momentum={"min": "1 GeV", "max": "20 GeV"}, particle="mu-")
    energy = muons.interval("energy", "GeV")
    assert (energy.min, energy.max) == pytest.approx((1.005566, 20.000279), abs=1e-6)
    with pytest.raises(TypeError, match="use interval"):
        muons.at("energy", "GeV")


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
    for args, words in (((None, 1, None, "x"), "no uncertainty"), (("5",), "is the text '5'")):
        with pytest.raises((TypeError, ValueError), match=words):
            Value(*args)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="true and false"):
        Value.fraction([0.2, 0.0])
    assert Value(1, axes={"theta": "20 deg"}).at("theta", "rad") == pytest.approx(0.349, abs=1e-3)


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
        ({"one": (1.0, 0.1)}, TypeError, r"return Value\(1.0, 0.1\)"),
        ({"two": 2}, TypeError, "returns two, which it does not declare"),
        ({"one": float("nan")}, ValueError, r"Returns\.one: the value is nan"),
        ({"one": "x"}, TypeError, r"Returns\.one: the value is the text"),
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


def test_a_class_may_sort_its_lists(monkeypatch: pytest.MonkeyPatch) -> None:
    def returned(self: Returns) -> Any:
        self.points.sort(key=lambda sample: sample.at("energy", "GeV"))
        self.edges = sorted(self.edges)
        curve = {sample: sample.at("energy", "GeV") for sample in self.points}
        return {"one": 1, "curve": curve, "listed": {edge: edge for edge in self.edges}}

    monkeypatch.setitem(globals(), "RETURNED", returned)
    points = [Sample(energy="50 GeV"), Sample(energy="1 GeV")]
    result = Returns(points=points, numbers="N", edges=["2 mm", "1 mm"])()
    assert list(result.curve.items()) == [(points[0], Value(50)), (points[1], Value(1))]
    assert list(result.listed) == [2.0, 1.0]


def test_the_random_numbers_are_the_same_each_time() -> None:
    class Draw(Measurement):
        x = Metric("1")

        def measure(self) -> Any:
            return {"x": self.rng.random() + self.rng.random()}

    draw = Draw()
    assert draw().x == Draw()().x == draw().x


def test_a_result_that_is_missing_makes_what_reads_it_missing() -> None:
    values = [Value(1, axes={"theta": "20 deg"}), Value.missing("no hits")]
    result = example("tracking").Worst(values=values)()
    assert (result.worst.value, result.worst.why) == (None, "values: no hits")


def test_what_measure_returns_is_explained() -> None:
    class Wrong(Measurement):
        x = Metric("1")
        plot = Artifact()
        given: str

        def measure(self) -> Any:
            (self.workdir / "a.txt").write_text("x")
            return 5.0 if self.given == "number" else {"x": 1, "plot": self.given}

    assert Wrong(given="a.txt")().plot.read_text() == "x"
    for given, words in (
        ("number", r"returns \{name: value\}, got float"),
        ("b.txt", "was not written"),
        ("/etc/hostname", r"is not in self\.workdir"),
        ("../x", r"is not in self\.workdir"),
    ):
        with pytest.raises(TypeError, match=words):
            Wrong(given=given)()


def test_a_class_reads_the_files_written_with_a_value(tmp_path: Path) -> None:
    class Widest(Measurement):
        shower = Results()
        widest = Metric("mm")

        def measure(self) -> Any:
            widths = self.shower.files["widths"].read_text().split()
            return {"widest": max(map(float, widths))}

    (tmp_path / "w.txt").write_text("3 5 4")
    shower = Value(1.0, files={"widths": tmp_path / "w.txt"})
    assert Widest(shower=shower)().widest.value == 5.0
    assert shower.files["widths"] == tmp_path / "w.txt" and Value(1.0).files == {}
    assert shower == Value(1.0)  # the files do not make it another value


def test_a_measurement_fails_by_raising() -> None:
    class Failing(Measurement):
        x = Metric("1")

        def measure(self) -> Any:
            self.fail("no tracks")  # type: ignore[attr-defined]

    with pytest.raises(AttributeError, match=r"Failing has no fail\(\): raise an exception, such"):
        Failing()()


# --- the example classes -----------------------------------------------------------------------


def shower(rng: np.random.Generator, energy: float, count: int) -> Sample:
    """Photons in a calorimeter with 10 % / sqrt(E) and 0.7 %."""
    width = energy * math.hypot(0.10 / math.sqrt(energy), 0.007)
    sums = rng.normal(energy, width, count)
    return Sample([Event(hits=[element(energy=x)]) for x in sums], energy=f"{energy} GeV")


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
            particles=[element(momentum=(p, 0, 0))],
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


def test_the_classes_that_count_and_compare() -> None:
    hits = [element(energy=2.0, position=(100, 0, 0)), element(energy=0.001, position=(0, 100, 0))]
    photon = Event(hits=hits, particles=[element(momentum=(5, 0, 0))])
    calorimeter, tracking = example("calorimeter"), example("tracking")
    shower = calorimeter.PhotonShower(photons=Sample([photon] * 3), hits="E", threshold="1 MeV")()
    assert (shower.residual.value, shower.cells.value) == (0, 1)
    tilted = Event(hits=[element(energy=2.0, position=(100, 1, 0))], particles=photon.particles)
    shower = calorimeter.PhotonShower(photons=Sample([tilted]), hits="E", threshold="0 GeV")()
    assert shower.residual.value == pytest.approx(10, abs=0.01)
    electrons = Sample([Event(hits=[element(energy=x)]) for x in (1.0, 3.0)], energy="10 GeV")
    fraction = calorimeter.SamplingFraction(electrons=electrons, hits="E")().fraction
    assert fraction.value == pytest.approx(0.2) and fraction.uncertainty == pytest.approx(0.1)
    muons = Sample([Event(tracks=[1]), Event(tracks=[]), Event(tracks=[1, 1]), Event(tracks=[1])])
    assert tracking.TrackingEfficiency(muons=muons, tracks="T")().efficiency.value == 0.75
    values = [Value(x, 0.1, axes={"theta": f"{x * 10} deg"}) for x in (1, 3, 2)]
    worst = tracking.Worst(values=values)().worst
    assert worst.value == 3 and worst.at("theta", "deg") == 30
    for name in ("LowestOverMomentum", "LowestOverTheta"):
        assert getattr(example("muon_tracks"), name)(values=values)().lowest.value == 1


def test_the_classes_of_pairs_and_channels() -> None:
    pions = [Event(pfos=[element(energy=e) for e in found]) for found in ([5, 4], [9], [5, 4, 0.1])]
    pairs = example("particleflow").PhotonPairs
    assert pairs(pions=Sample(pions), pfos="P", min_energy="1 GeV")().resolved.value == 2 / 3
    channels = example("geometry").CylinderChannels
    found = channels(radius="1 m", length="2 m", cell="10 mm", layers=3)().channels
    assert found.value == pytest.approx(2 * math.pi * 1000 * 2000 * 3 / 100)


def pions(rng: np.random.Generator, count: int, ecal: float = 2.0, particle: str = "pi-") -> Sample:
    """50 GeV hadrons in two calorimeters whose true weights are ``ecal`` and 5."""
    share = rng.beta(2, 2, count) * 50
    first = rng.normal(share, 0.1 * np.sqrt(share)) / ecal
    second = rng.normal(50 - share, 0.5 * np.sqrt(50 - share)) / 5
    events = [
        Event(ecal=[element(energy=x)], hcal=[element(energy=y)])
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
                    pfos=[element(energy=200.0 if k else 10.0)],
                    header=[element(weight=-1.0 if b else 1.0)],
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


class Toy(Measurement):
    a = Results("mm", along="theta")
    b = Results("mm", along="theta", follows=True)
    ratio = Metric("1", along="theta")
    noise = Metric("1")

    def check(self) -> None:
        if self.a[0].value > 5:
            raise TypeError("too large")

    def measure(self):  # type: ignore[no-untyped-def]
        ratio = {x: x.value / y.value for x, y in zip(self.a, self.b, strict=True)}
        return {"ratio": ratio, "noise": self.rng.normal()}


def test_equal_results_do_not_become_one_entry_of_a_curve() -> None:
    with pytest.raises(TypeError, match=r"a has equal entries: give each its theta, axes="):
        Toy(a=[Value(1), Value(1)], b=[Value(1), Value(2)])()
    one, two = (Value(1, axes={"theta": f"{angle} deg"}) for angle in (20, 90))
    found = Toy(a=[one, two], b=[Value(1), Value(2)])()
    assert [each.value for each in found.ratio.values()] == [1, 0.5]


def test_check_is_not_asked_about_a_result_that_is_missing() -> None:
    found = Toy(a=[Value.missing("no hits")], b=[Value(1)])()
    assert found.noise.why == "a: no hits"
    with pytest.raises(TypeError, match="too large"):
        Toy(a=[Value(6)], b=[Value(1)])


def test_random_numbers_cannot_be_replaced_unnoticed() -> None:
    toy = Toy(a=[Value(1)], b=[Value(1)])
    with pytest.raises(AttributeError):
        toy.rng = np.random.default_rng(1)  # type: ignore[misc]
    assert toy().noise == toy().noise


def test_entries_are_a_count() -> None:
    assert type(Value(1, 2, np.int64(3)).entries) is int  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        Value(1, 2, "many")  # type: ignore[arg-type]


# --- events of files --------------------------------------------------------------------------


class Matched(Measurement):
    """Hits, and the links of reconstructed particles to the true ones."""

    hits = Collection("SimCalorimeterHit")
    links = Collection("Link<ReconstructedParticle,MCParticle>", default="RecoMCLink")
    photons = Events("simulation", hits, links)
    energy = Metric("GeV")
    linked = Metric("1")

    def measure(self) -> dict[str, Value]:
        energy = [sum(h.getEnergy() for h in e.hits) for e in self.photons]
        return {
            "energy": Value.mean(energy),
            "linked": Value.mean(len(e.links) for e in self.photons),
        }


def test_a_class_reads_its_collections_of_a_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from tests.support.simulation import COLLECTION, Event, Hit, Hits
    from tests.support.simulation import Collection as Elements

    link = "podio::Link<edm4hep::ReconstructedParticle,edm4hep::MCParticle>"
    events = [
        Event(**{COLLECTION: Hits([Hit(1, 2.0), Hit(2, 4.0)]), "RecoMCLink": Elements([1], link)}),
        Event(**{COLLECTION: Hits([Hit(3, 3.0)]), "RecoMCLink": Elements([1, 2], link)}),
    ]
    from k4opt import edm4hep

    monkeypatch.setattr(edm4hep, "_frames", lambda path: events)
    path = tmp_path / "photons.edm4hep.root"
    path.write_bytes(b"")
    photons = Sample.read(path, energy="10 GeV")
    assert len(photons) == 2 and photons.files == (path,) and photons.at("energy", "GeV") == 10
    result = Matched(photons=photons, hits=COLLECTION)()
    assert (result.energy.value, result.linked.value) == (4.5, 1.5)
    with pytest.raises(TypeError, match="give the events to a class"):
        list(photons)
    with pytest.raises(FileNotFoundError, match="no file"):
        Sample.read(tmp_path / "missing.edm4hep.root")
    with pytest.raises(ValueError, match=r"not root://eos/a\.root: copy it with xrdcp"):
        Sample.read("root://eos/a.root")
