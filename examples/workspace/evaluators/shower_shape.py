"""Toy ECAL halo fractions for photon/pi0 gun samples, before reconstruction.

Each event contributes the fraction of its energy deposited farther than ``radius`` from the
radial shower axis. A photon keeps most of its energy near its axis; the two photons of a pi0
put energy off the axis of their common center, where only cells finer than their separation
can place it. The histogram keeps overflow counts so a combined evaluator cannot silently
discard tails.
"""

import json

import numpy as np

from k4opt.evaluation import (
    Collection,
    EvaluationContractError,
    Evaluator,
    Mean,
    Metric,
    Result,
    Setting,
)


class ShowerShape(Evaluator):
    name, version, stage = "calo.shower_shape", "1", "simulation"
    title = "Shower width"
    collections = {"hits": Collection("SimCalorimeterHit", about="Hits of the calorimeter")}
    threshold: float = Setting(unit="GeV", min=0, about="Energy above which a cell fires")
    radius: float = Setting(
        unit="mm", above=0, about="Distance from the shower axis where the halo starts"
    )
    low: float = Setting(min=0, about="Lower edge of the histogram")
    high: float = Setting(about="Upper edge of the histogram")
    bins: int = Setting(min=1, about="Number of bins of the histogram")
    metrics = {
        "ecal_barrel.halo_fraction": Metric(
            "1", about="Mean share of the energy farther than the radius from the shower axis"
        )
    }
    artifacts = {"histogram": "halo fractions: JSON edges, counts, underflow, overflow"}

    def check(self, request):
        if self.low >= self.high:
            raise EvaluationContractError("low must be below high")

    def evaluate(self, request):
        fractions = []
        for event in self.events(request):
            hits = [h for h in event.hits if h.getEnergy() > self.threshold]
            if not hits:
                self.invalid("an event has no energy above threshold; no halo fraction")
            weights = np.array([h.getEnergy() for h in hits])
            positions = np.array(
                [(h.getPosition().x, h.getPosition().y, h.getPosition().z) for h in hits]
            )
            center = np.average(positions, axis=0, weights=weights)
            radius = np.linalg.norm(center)
            if not radius:
                self.invalid("the shower center is at the origin; no radial axis")
            axis = center / radius
            offsets = positions - center
            distances = np.linalg.norm(offsets - np.outer(offsets @ axis, axis), axis=1)
            halo = weights[distances > self.radius].sum()
            fractions.append(float(halo / weights.sum()))
        if not fractions:
            self.invalid("no showers to measure")
        edges = np.linspace(self.low, self.high, self.bins + 1)
        counts, _ = np.histogram(fractions, bins=edges)
        histogram = {
            "edges": edges.tolist(),
            "counts": counts.tolist(),
            "underflow": sum(f < float(edges[0]) for f in fractions),
            "overflow": sum(f > float(edges[-1]) for f in fractions),
        }
        path = request.workdir / "histogram.json"
        path.write_text(json.dumps(histogram), encoding="utf-8")
        return Result({"ecal_barrel.halo_fraction": Mean(fractions)}, artifacts={"histogram": path})
