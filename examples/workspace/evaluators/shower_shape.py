"""calo.shower_shape: the share of a shower's energy far from its axis (shower_shape.md)."""

import json

import numpy as np

from k4opt.evaluation import Evaluator, Events, Mean, Result, Setting


class ShowerShape(Evaluator):
    name, version = "calo.shower_shape", "1"
    events = Events("simulation", hits="SimCalorimeterHit")
    threshold: float = Setting(unit="GeV", min=0)
    radius: float = Setting(unit="mm", above=0)
    low: float = Setting(min=0)
    high: float
    bins: int = Setting(min=1)
    metrics = {"ecal_barrel.halo_fraction": "1"}
    artifacts = ("histogram",)

    def check(self):
        if self.low >= self.high:
            self.reject("low must be below high")

    def evaluate(self):
        fractions = []
        for event in self.events:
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
        path = self.workdir / "histogram.json"
        path.write_text(json.dumps(histogram), encoding="utf-8")
        return Result({"ecal_barrel.halo_fraction": Mean(fractions)}, artifacts={"histogram": path})
