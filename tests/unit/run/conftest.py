"""Studies that ``k4opt run`` runs in this process, with a fake ddsim on a small detector."""

from __future__ import annotations

import io
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from k4opt.cli import main
from tests.support import stack
from tests.support.geometry import MINI_COMPACT, MINI_GEO

TRACKER = "InnerTrackerBarrelCollection"
RADIUS = "InnerTracker_Barrel_radius_1"
CLASSES = '''
from k4opt import Artifact, Collection, Events, Measurement, Metric, Results, Setting, Value


class Hits(Measurement):
    """Hits per event; the threshold says how the measurement ends."""

    c = Collection("SimTrackerHit", default="InnerTrackerBarrelCollection")
    events = Events("simulation", c)
    threshold: float = Setting("GeV", default="70 keV", min=0)
    table: str = Setting(default="")
    count = Metric("1", "hits per event")

    def measure(self):
        if self.threshold > 5:
            raise ValueError("cannot do this")
        if self.threshold > 2:
            self.invalid("no such threshold")
        if self.threshold > 0.5:
            self.inconclusive("too few hits")
        return {"count": Value.mean([len(event.c) for event in self.events])}


class Yield(Measurement):
    """Expected hits of a signal over those of its backgrounds."""

    c = Collection("SimTrackerHit", default="InnerTrackerBarrelCollection")
    signal = Events("simulation", c)
    backgrounds = Events("simulation", c, along="sample", follows=True)
    ratio = Metric("1", "signal over background")

    def measure(self):
        def expected(sample):
            hits = sum(len(event.c) for event in sample)
            return hits * sample.at("cross_section", "pb")

        return {"ratio": expected(self.signal) / sum(map(expected, self.backgrounds))}


class Largest(Measurement):
    """The largest value over the energies."""

    values = Results(along="energy")
    largest = Metric(values, "the largest")

    def measure(self):
        return {"largest": max(self.values, key=lambda value: value.value)}


class Channels(Measurement):
    """A number of the detector alone."""

    radius: float = Setting("mm")
    channels = Metric("1", "cells around")

    def measure(self):
        return {"channels": self.radius / 5}
'''
HEAD = f"k4opt: 1\ngeometry: {MINI_COMPACT}\nseed: 1\nevents_per_point: 3\n"
SAMPLE = "samples:\n  g: {particle: gamma, energy: [1 GeV, 2 GeV], theta: 90 deg}\n"
HITS = "measurements:\n  hits: {use: 'm.py:Hits', with: {events: g}}\n"
ONE = HEAD + SAMPLE + HITS
SCAN = (
    f"{ONE}parameters:\n  r: {{sets: geometry.{RADIUS}}}\n"
    "  t: {sets: measurements.hits.threshold}\n"
    "scan: {r: [390 mm, 410 mm], t: [70 keV, 1 GeV, 3 GeV, 6 GeV]}\n"
)


def workspace(directory: Path, monkeypatch: pytest.MonkeyPatch, **told: object) -> Path:
    """A workspace with the classes above, whose ddsim marks each start in ``marks`` beside it
    and does what ``told`` says."""
    monkeypatch.setenv("K4GEO", str(MINI_GEO))
    monkeypatch.chdir(directory)  # what the tests' own tools write is no input of a study
    marks = directory / "marks"
    marks.mkdir()
    stack.install(monkeypatch, marks, **{"*": {"others": [TRACKER], **told}})
    root = directory / "space"
    root.mkdir()
    (root / ".k4opt-root").touch()
    (root / "m.py").write_text(CLASSES)
    return root


def edit(classes: Path, text: str) -> None:
    """Write ``text`` into ``classes``, which this process imports again, as a new one would."""
    classes.write_text(text)
    for name in [each for each in sys.modules if each.startswith(f"k4opt_user_{classes.stem}_")]:
        del sys.modules[name]


def command(*argv: object) -> tuple[int, str, str]:
    """``k4opt ARGV`` in this process: its exit status, its output and its messages."""
    out, err = io.StringIO(), io.StringIO()
    code = main([str(each) for each in argv], stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


def results(root: Path, text: str, *options: object, name: str = "a") -> list[dict[str, Any]]:
    """Runs the study ``text`` into ``runs/<name>``: what is known of its candidates."""
    (root / f"{name}.yaml").write_text(text)
    _, out, err = command("run", root / f"{name}.yaml", "--workers", "inline", "--json", *options)
    found = json.loads(out)
    assert "candidates" in found, (found, err)
    candidates: list[dict[str, Any]] = found["candidates"]
    return candidates


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return workspace(tmp_path, monkeypatch)


@pytest.fixture
def run(root: Path) -> Callable[..., list[dict[str, Any]]]:
    return lambda text, *options, name="a": results(root, text, *options, name=name)


def simulated(root: Path) -> int:
    """How many candidates and samples were simulated so far, by the marks of ddsim."""
    return len(list((root.parent / "marks").glob("*.started")))
