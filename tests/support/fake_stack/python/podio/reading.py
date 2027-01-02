"""``get_reader`` of the fake ``podio``: the events of a file the fake ``ddsim`` wrote.

Self-contained: a worker process imports it as ``podio.reading``, where ``tests`` need not be
importable (the repository's ``tests`` is no package, and another one may be on the path). The
environment variable ``PYTEST_FAKE_PODIO_SLEEP`` makes opening a file take that many seconds:
k4opt's own reading of a stage's output hanging, after the program the stage ran ended.
"""

from __future__ import annotations

import atexit
import json
import os
import signal
import time
from pathlib import Path
from typing import Any

COLLECTION = "ECalBarrelCollection"
TRACKER = "InnerTrackerBarrelCollection"  # of the small detector of the tests
HIT_TYPE = "edm4hep::SimCalorimeterHit"


class Hit:
    def __init__(self, cell: int) -> None:
        self.cell = cell

    def getCellID(self) -> int:  # noqa: N802 - podio's spelling
        return self.cell

    def getEnergy(self) -> float:  # noqa: N802
        return 1.0  # GeV


class Hits(list[Hit]):
    kind = HIT_TYPE

    def getValueTypeName(self) -> str:  # noqa: N802
        return self.kind


class Event:
    def __init__(self, cells: list[int], others: tuple[str, ...] = ()) -> None:
        self.hits = Hits(Hit(cell) for cell in cells)
        self.names = (COLLECTION, *others)

    def getAvailableCollections(self) -> tuple[str, ...]:  # noqa: N802
        return self.names

    def get(self, name: str) -> Hits:
        if name == TRACKER:
            hits = Hits(self.hits)
            hits.kind = "edm4hep::SimTrackerHit"
            return hits
        return self.hits


class Run:
    """The frame in which ddsim says what it ran on."""

    def __init__(self, compact: str | None) -> None:
        self.compact = compact

    def get_parameter(self, name: str) -> str:
        if name != "compactFile" or not self.compact:
            raise KeyError(name)
        return f"['{self.compact}']"


class Reader:
    """A podio reader of a file the fake ``ddsim`` wrote: one hit per cell of each event. The file
    may also say the ``compact`` file of its detector, or those of its ``runs`` (``None``: a run
    that does not say), and the ``others`` collections it holds, or,
    to try what a reader does with one it cannot read, that opening it crashes the process
    (``crash``), or that the process crashes as it ends (``crash_late``)."""

    def __init__(self, path: str) -> None:
        if path.startswith("root://"):  # of the fake xrdfs's server, which holds this machine's
            path = "/" + path.removeprefix("root://").partition("//")[2]
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if data.get("crash"):
            os.kill(os.getpid(), signal.SIGSEGV)
        print("ROOT says", end="", flush=True)  # and leaves the line open
        if data.get("crash_late"):
            atexit.register(os.kill, os.getpid(), signal.SIGSEGV)
        self.events = [Event(cells, tuple(data.get("others", ()))) for cells in data["events"]]
        said = data.get("runs", [data["compact"]] if "compact" in data else [])
        self.runs = [Run(compact) for compact in said]
        self.categories = ("events", "runs") if self.runs else ("events",)

    def get(self, category: str) -> list[Any]:
        return self.events if category == "events" else self.runs


def get_reader(path: str) -> Reader:
    time.sleep(float(os.environ.get("PYTEST_FAKE_PODIO_SLEEP", "0")))
    return Reader(path)
