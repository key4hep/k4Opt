"""Measurements of version 1: the attributes of a class say what it reads, sets and measures.

::

    class Hits(Measurement):
        \"\"\"Hits above a threshold.\"\"\"
        hits = Collection("SimCalorimeterHit")
        events = Events("simulation", hits)
        threshold: float = Setting("GeV", default="70 keV")
        count = Metric("1", "hits above threshold, per event")

        def measure(self):
            above = [sum(h.energy > self.threshold for h in e.hits) for e in self.events]
            return {"count": Value.mean(above)}

The declaration is read once: it decides what the constructor takes, what a study writes under
``with:``, and what :func:`describe` says. No command uses these classes yet; ``k4opt optimize``
and ``k4opt run`` use those of :mod:`k4opt.evaluation`.
"""

from k4opt.measurement.base import Declared, Measurement
from k4opt.measurement.declarations import (
    Artifact,
    Collection,
    Events,
    Geometry,
    Metric,
    Results,
    Setting,
)
from k4opt.measurement.description import describe
from k4opt.measurement.errors import InconclusiveError, InvalidError
from k4opt.measurement.values import Bins, Interval, Sample, Value

__all__ = [
    "Artifact",
    "Bins",
    "Collection",
    "Declared",
    "Events",
    "Geometry",
    "InconclusiveError",
    "Interval",
    "InvalidError",
    "Measurement",
    "Metric",
    "Results",
    "Sample",
    "Setting",
    "Value",
    "describe",
]
