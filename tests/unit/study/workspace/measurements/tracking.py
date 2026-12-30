"""Tracking measurements."""

import numpy as np

from k4opt import Bins, Collection, Events, Measurement, Metric, Results, Setting, Value


def xyz(vector):
    """A vector of EDM4hep as a tuple."""
    return vector.x, vector.y, vector.z


class TrackingEfficiency(Measurement):
    """Share of the generated muons that have a track."""

    tracks = Collection("Track")
    muons = Events("reconstruction", tracks)
    efficiency = Metric("1", "generated muons with a track")

    def measure(self):
        return {"efficiency": Value.fraction([len(event.tracks) > 0 for event in self.muons])}


class EfficiencyCurve(Measurement):
    """The same share in bins of the generated momentum, for samples with a momentum spectrum."""

    tracks = Collection("Track")
    particles = Collection("MCParticle", default="MCParticles")
    muons = Events("reconstruction", tracks, particles)
    true_momentum: Bins = Setting("GeV", "bin edges in generated momentum")
    efficiency = Metric("1", "generated muons with a track", along="true_momentum")

    def measure(self):
        p = np.array([np.linalg.norm(xyz(e.particles[0].getMomentum())) for e in self.muons])
        found = np.array([len(e.tracks) > 0 for e in self.muons])
        return {
            "efficiency": {
                b: Value.fraction(found[(p >= b.min) & (p < b.max)]) for b in self.true_momentum
            }
        }


class MomentumResolution(Measurement):
    """Multiple-scattering and intrinsic term of the momentum resolution, from a fit over momenta."""

    tracks = Collection("Track")
    muons = Events("reconstruction", tracks, along="momentum", min_points=3, min_events=500)
    multiple_scattering = Metric("1", "b in sigma(pT)/pT^2 = a + b / (p sin^(3/2) theta)")
    intrinsic = Metric("1/GeV", "a in the same formula")
    resolution = Metric("1/GeV", "sigma(pT)/pT^2 at each momentum", along="momentum")

    def measure(self): ...


class Worst(Measurement):
    """The largest value of any metric over the polar angles."""

    values = Results(along="theta")
    worst = Metric(values, "the largest over the angles")

    def measure(self):
        return {"worst": max(self.values, key=lambda v: v.value)}
