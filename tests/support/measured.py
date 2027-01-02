"""Measurement classes for the engine's tests, loaded by their module as k4opt loads a study's
(``tests.support.measured:CellCount``); :mod:`tests.support.measurements` binds them to a
problem. The events are those of the fake ddsim (:mod:`tests.support.simulation`)."""

import json
import math
import os
import signal
import struct
import subprocess
import sys
import time
from pathlib import Path
from typing import Literal

from k4opt.errors import MeasurementFailed
from k4opt.geometry import GeometrySource
from k4opt.measurement import (
    Artifact,
    Collection,
    Events,
    Geometry,
    Measurement,
    Metric,
    Results,
    Setting,
    Value,
)


class CellCount(Measurement):
    """The distinct cells hit per event; invalid without hits."""

    hits = Collection("SimCalorimeterHit", default="ECalBarrelCollection")
    events = Events("simulation", hits)
    cells = Metric("1", "distinct cells hit per event")

    def measure(self):
        cells = [len({hit.getCellID() for hit in event.hits}) for event in self.events]
        if max(cells) == 0:
            self.invalid("no hits in any event")
        return {"cells": Value.mean(cells)}


class Cautious(Measurement):
    """The events of the simulation counted; a reader that fails them makes it ``verdict``."""

    hits = Collection("SimCalorimeterHit", default="ECalBarrelCollection")
    events = Events("simulation", hits)
    count = Metric("1", "events read")
    verdict: Literal["invalid", "inconclusive"] = Setting(default="inconclusive")

    def measure(self):
        try:
            count = sum(1 for _ in self.events)
        except MeasurementFailed as exc:
            if self.verdict == "invalid":
                self.invalid(f"no events: {exc}")
            self.inconclusive(f"no events: {exc}")
        return {"count": count}


class HitEnergy(Measurement):
    """The energy deposited per event: a second reader of the simulation."""

    hits = Collection("SimCalorimeterHit", default="ECalBarrelCollection")
    events = Events("simulation", hits)
    energy = Metric("GeV", "energy deposited per event")

    def measure(self):
        return {"energy": Value.mean(sum(h.getEnergy() for h in e.hits) for e in self.events)}


class RecoCells(Measurement):
    """The distinct cells hit per event of the reconstruction."""

    hits = Collection("SimCalorimeterHit", default="ECalBarrelCollection")
    events = Events("reconstruction", hits)
    cells = Metric("1", "distinct cells hit per event")

    def measure(self):
        return {"cells": Value.mean(len({h.getCellID() for h in e.hits}) for e in self.events)}


class Reader(Measurement):
    """Reads no event, and notes the names of the files of its events in ``mine``."""

    events = Events("simulation")
    read = Metric("1", "files read")
    mine = Artifact("the names of the files")

    def measure(self):
        (self.workdir / "read.txt").write_text(" ".join(path.name for path in self.events.files))
        return {"read": len(self.events.files), "mine": "read.txt"}


class Clobbers(Measurement):
    """Writes ``result.json``, k4opt's own file, into its workdir: returned as its ``table``, as
    a stray file beside it, or made a directory."""

    made: Literal["table", "file", "directory"] = Setting()
    n = Metric("1")
    table = Artifact("a table")

    def measure(self):
        (self.workdir / "table.txt").write_text("1\n")
        if self.made == "directory":
            (self.workdir / "result.json").mkdir()
        else:
            (self.workdir / "result.json").write_text("1\n")
        return {"n": 1, "table": "result.json" if self.made == "table" else "table.txt"}


class Leaves(Measurement):
    """Removes its own workdir as it measures."""

    n = Metric("1")

    def measure(self):
        os.rmdir(self.workdir)
        return {"n": 1}


class Slow(Measurement):
    """Reads the simulation's events, no collection: takes half a second to check a candidate and a
    second to measure it, by ``time.sleep``, which a test may make a clock's."""

    events = Events("simulation")
    seconds = Metric("1")

    def check(self):
        time.sleep(0.5)

    def measure(self):
        time.sleep(1.0)
        return {"seconds": 1.0}


class Pooled(Measurement):
    """Keeps what it measured on its class: the next candidate would find it there."""

    x: float = Setting()
    seen = Metric("1", "the candidates measured so far")
    _pool = []

    def measure(self):
        self._pool.append(self.x)
        return {"seen": len(self._pool)}


RADIUS = "InnerTracker_Barrel_radius_1"


def radius_of(compact):
    """The radius the candidate's geometry gives the inner tracker, in mm (a number alone, as the
    tests write it, too)."""
    for path in Path(compact).parent.glob("*.xml"):
        for line in path.read_text().splitlines():
            if f'name="{RADIUS}"' in line:
                return float(line.split('value="')[1].split('"')[0].removesuffix("*mm"))
    raise ValueError(f"no {RADIUS} in the geometry")


class Echo(Measurement):
    """The radius of the inner tracker of the candidate's geometry: reads no events; invalid from
    ``invalid_from`` on."""

    geometry = Geometry()
    invalid_from: float = Setting("mm", default="1000 m")
    radius = Metric("mm", "the radius of the inner tracker")

    def measure(self):
        radius = radius_of(self.geometry)
        if radius >= self.invalid_from:
            self.invalid("too far out")
        return {"radius": radius}


class TradeOff(Measurement):
    """Two metrics that pull apart, ``a = x`` and ``b = 1/x``; below ``invalid_below`` invalid,
    below ``failed_below`` failed."""

    x: float = Setting()
    invalid_below: float = Setting(default=0.0)
    failed_below: float = Setting(default=0.0)
    a = Metric("mm")
    b = Metric("1/mm")

    def measure(self):
        if self.x < self.failed_below:
            raise ValueError(f"x = {self.x} is below failed_below")
        if self.x < self.invalid_below:
            self.invalid(f"x = {self.x} is below invalid_below")
        return {"a": self.x, "b": 1 / self.x}


def log(line):
    """A line in the file ``MEASURED_LOG`` names, if it names one: what a test sees of what each
    process did. One write per line: lines never mix."""
    if "MEASURED_LOG" in os.environ:
        with open(os.environ["MEASURED_LOG"], "a") as file:
            file.write(f"{line}\n")


class Checked(Measurement):
    """Logs ``check <pid> <x>`` and ``measure <pid> <x>``; rejects ``x == rejects``."""

    x: float = Setting()
    rejects: float = Setting(default=-1.0)
    seen = Metric("1")

    def check(self):
        log(f"check {os.getpid()} {self.x}")
        if self.x == self.rejects:
            raise ValueError(f"cannot measure {self.x:g}")

    def measure(self):
        log(f"measure {os.getpid()} {self.x}")
        return {"seen": self.x}


class Yields(Measurement):
    """How many events of a sample pass a selection, as sums of weights (every event weighs 1),
    and the energy each event deposited as the file ``histogram``."""

    hits = Collection("SimCalorimeterHit", default="ECalBarrelCollection")
    events = Events("simulation", hits)
    min_energy: float = Setting("GeV", default="0 GeV")
    selected = Metric("1")
    generated = Metric("1")
    histogram = Artifact("the energy each event deposited, in GeV")

    def measure(self):
        energies = [sum(hit.getEnergy() for hit in event.hits) for event in self.events]
        chosen = sum(1 for energy in energies if energy >= self.min_energy)
        (self.workdir / "histogram.json").write_text(json.dumps(energies))
        return {
            "selected": Value(chosen, chosen**0.5),
            "generated": len(energies),
            "histogram": "histogram.json",
        }


class ToySignificance(Measurement):
    """A TOY: the Asimov significance of a signal over its backgrounds, from the yields of each
    sample and its cross section (``cross_section``, in fb, where it was measured)."""

    selected = Results(along="sample")
    generated = Results(along="sample", follows=True)
    luminosity_invab: float = Setting(default=10.8)
    significance = Metric("1")

    def measure(self):
        luminosity = 1e3 * self.luminosity_invab  # fb^-1
        expected = [
            each.at("cross_section", "fb") * luminosity * each.value / total.value
            for each, total in zip(self.selected, self.generated, strict=True)
        ]
        s, b = expected[0], sum(expected[1:])
        if b <= 0:
            self.invalid("no expected background")
        return {"significance": math.sqrt(2 * ((s + b) * math.log1p(s / b) - s))}


class Sum(Measurement):
    """The sum of the values of other measurements."""

    values = Results(along="sample")
    total = Metric(values)

    def measure(self):
        return {"total": Value(sum(each.value for each in self.values))}


def _materialize_as_told(make):
    def materialize(self, *args, **kwargs):
        told = json.loads(os.environ.get("PYTEST_WORKER_PROBE", "{}")).get("materialize", {})
        time.sleep(told.get("sleep", 0))
        return make(self, *args, **kwargs)

    return materialize


if "k4opt.execution._worker" in sys.modules and sys.argv[0] == "-c":  # a worker process alone
    GeometrySource.materialize = _materialize_as_told(GeometrySource.materialize)


class Probe(Measurement):
    """Whatever a test of worker processes needs a measurement to do there, which no monkeypatch
    reaches: reads the simulation's events (none of its collections) and measures ``checked``, 1.

    What else it does is said by the environment variable ``PYTEST_WORKER_PROBE``, a JSON object
    keyed by the binding, and by ``<run>.<binding>`` for one run directory alone (a worker keeps
    the environment it started with): ``mark`` writes a file first, ``await`` waits until each
    file of a list exists, ``allocate`` holds that many MiB for a moment, ``print`` prints that
    text to stdout and stderr, ``raise`` raises a ``ValueError`` with that text, ``errno`` the
    ``OSError`` of that number, ``kill`` sends its own process SIGKILL, or the signal it names
    (only the first time if ``once`` names a file, which it then creates), ``crash`` crashes it
    (SIGSEGV), ``stall`` writes the start of an answer to the coordinator and never the rest,
    ``sleep`` sleeps that many seconds, ``ignore_term`` ignores SIGTERM first (so that only
    SIGKILL ends it), ``child`` starts a ``sleep`` program that would outlive it, writing its pid
    to that file, ``setenv`` sets the variables it maps in its process. In a worker process that
    loaded it, ``{"materialize": {"sleep": S}}`` makes every candidate's geometry take S seconds
    more to make: k4opt's own work hanging there."""

    events = Events("simulation")
    checked = Metric("1")

    def measure(self):
        workdir = self.workdir  # <run>/measurements/<binding>/attempts/<id>
        if workdir.parent.name == "attempts":
            workdir = workdir.parents[1]  # <run>/measurements/<binding>
        binding, run = workdir.name, workdir.parents[1].name
        given = json.loads(os.environ.get("PYTEST_WORKER_PROBE", "{}"))
        told = {**given.get(binding, {}), **given.get(f"{run}.{binding}", {})}
        if "mark" in told:
            Path(told["mark"]).write_text(str(os.getpid()))
        os.environ.update(told.get("setenv", {}))
        if "ignore_term" in told:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        if "child" in told:
            child = subprocess.Popen(["sleep", "600"])  # in the worker's process group
            Path(told["child"]).write_text(str(child.pid))
        time.sleep(told.get("sleep", 0))
        deadline = time.monotonic() + 60
        while not all(Path(name).exists() for name in told.get("await", [])):
            if time.monotonic() > deadline:
                raise TimeoutError(f"still waiting for {told['await']}")
            time.sleep(0.01)
        if "allocate" in told:
            held = bytearray(told["allocate"] << 20)
            held[:: 1 << 12] = b"x" * len(held[:: 1 << 12])  # every page resident
            del held
        if "print" in told:
            print(told["print"], flush=True)
            print(told["print"], file=sys.stderr, flush=True)
        if "raise" in told:
            raise ValueError(told["raise"])
        if "errno" in told:
            raise OSError(told["errno"], os.strerror(told["errno"]), "/eos/cells.csv")
        if "kill" in told and "once" in told:
            try:
                Path(told["once"]).touch(exist_ok=False)
            except FileExistsError:
                told = {key: value for key, value in told.items() if key != "kill"}
        if "kill" in told:
            # SIGKILL, or the signal ``kill`` names (SIGTERM: stopped as a batch system stops)
            named = told["kill"] if isinstance(told["kill"], str) else "SIGKILL"
            os.kill(os.getpid(), signal.Signals[named])
            time.sleep(60)  # a signal the worker handles reaches it here
        if "crash" in told:
            os.kill(os.getpid(), signal.SIGSEGV)
        if "stall" in told:  # the header of an answer whose rest never comes, then nothing
            answers = int(sys.argv[2])  # the worker's end of its socket (``_worker.main``)
            os.write(answers, struct.pack("!i", 1000))
            time.sleep(600)
        return {"checked": 1}
