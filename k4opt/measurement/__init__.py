"""Measurements of version 1: the attributes of a class say what it reads, sets and measures.

::

    class Hits(Measurement):
        \"\"\"Hits above a threshold.\"\"\"
        hits = Collection("SimCalorimeterHit")
        events = Events("simulation", hits)
        threshold: float = Setting("GeV", default="70 keV")
        count = Metric("1", "hits above threshold, per event")

        def measure(self):
            above = [sum(h.getEnergy() > self.threshold for h in e.hits) for e in self.events]
            return {"count": Value.mean(above)}

The declaration is read once: it decides what the constructor takes, what a study writes under
``with:``, and what :func:`describe` says.
"""

from k4opt.measurement.base import Configured, Declared, Measurement, configure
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
    "Configured",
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
    "configure",
    "describe",
]
