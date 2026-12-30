"""Studies made of a few lines."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from k4opt.plan import Plan, plan_of
from k4opt.study import load
from tests.unit.study.conftest import workspace

__all__ = ["workspace"]

CLASSES = '''"""Classes for the tests."""
from k4opt import Bins, Collection, Events, Geometry, Interval
from k4opt import Measurement, Metric, Results, Setting


class Hits(Measurement):
    c = Collection("SimCalorimeterHit", default="Hits")
    events = Events("simulation", c)
    threshold: float = Setting("GeV", default="70 keV", min=0)
    layers: int = 3
    model: str = "none"
    count = Metric("1")

    def measure(self): ...


class Tracks(Measurement):
    c = Collection("Track", default="Tracks")
    events = Events("reconstruction", c, min_events=10)
    size = Metric("mm")

    def measure(self): ...


class Radii(Measurement):
    radii: list[float] = Setting("mm", "of the layers", min=0)
    smallest = Metric("mm")

    def measure(self): ...


class Volume(Measurement):
    detector = Geometry()
    name: str

    def measure(self): ...


class Curve(Measurement):
    c = Collection("Track", default="Tracks")
    events = Events("reconstruction", c)
    bins: Bins = Setting("GeV")
    efficiency = Metric("1", along="bins")

    def measure(self): ...


class Sum(Measurement):
    a = Results()
    b = Results(follows=True)
    total = Metric(a)

    def measure(self): ...


class Hadrons(Measurement):
    c = Collection("SimCalorimeterHit")
    events = Events("simulation", c)
    low: float = Setting("GeV", default="1 GeV")
    high: float = Setting("GeV", default="2 GeV")
    size = Metric("%")

    def check(self):
        if self.low >= self.high:
            raise TypeError("low must be below high")
        if self.events.at("particle") != "pi-":
            raise TypeError(f"{self.events.name} is {self.events.at('particle')}, not a pi-")

    def measure(self): ...


class Range(Measurement):
    where: Interval = Setting("deg")

    def measure(self): ...


class Fit(Measurement):
    c = Collection("Track", default="Tracks")
    events = Events("reconstruction", c, along="energy", min_points=2)
    slope = Metric("1")

    def measure(self): ...


class Unfinished(Measurement):
    pass


class Plain:
    def measure(self): ...
'''

GEOMETRY = "geometry: detector.xml\n"
GUN = "{particle: gamma, energy: 10 GeV, theta: 90 deg}"
RECO = "reconstruction: {use: reco.py, geometry_option: g}\n"
BASE = f"{GEOMETRY}seed: 1\nevents_per_point: 100\nsamples: {{g: {GUN}}}\n"

type Write = Callable[..., Path]
type Make = Callable[..., Plan]


@pytest.fixture
def make(workspace: Write, tmp_path: Path) -> Iterator[Make]:
    """The plan of a study made of a few lines, with the classes above in ``m.py``."""
    (tmp_path / "m.py").write_text(CLASSES)

    def made(study: str, **files: str) -> Plan:
        return plan_of(load(workspace(study=study, **files)))

    return made


def measures(**entries: str) -> str:
    """``measurements:`` with entries like ``a="Hits events: g"``."""
    lines = []
    for name, text in entries.items():
        cls, _, given = text.partition(" ")
        lines.append(f"  {name}: {{use: 'm.py:{cls}', with: {{{given}}}}}\n")
    return "measurements:\n" + "".join(lines)
