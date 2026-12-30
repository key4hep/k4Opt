"""Muon tracks, matched to the generated muon."""

from k4opt import Collection, Events, Measurement, Metric, Results


class TrackResolution(Measurement):
    """Impact-parameter and momentum resolution at one angle, from a fit over momenta."""

    links = Collection("Link<Track,MCParticle>")
    particles = Collection("MCParticle", default="MCParticles")
    muons = Events(
        "reconstruction", links, particles, along="momentum", min_points=4, min_events=100
    )
    d0_constant = Metric("um", "a in sigma(d0) = a + b/(p sin^3/2 theta), in quadrature")
    d0_scattering = Metric("um GeV", "b in the same formula")
    d0 = Metric("um", "impact-parameter resolution at each momentum", along="momentum")

    def measure(self): ...


class TrackEfficiency(Measurement):
    """Share of the generated muons with a track linked to them."""

    links = Collection("Link<Track,MCParticle>")
    particles = Collection("MCParticle", default="MCParticles")
    muons = Events("reconstruction", links, particles)
    efficiency = Metric("1", "generated muons with a track")

    def measure(self): ...


class LowestOverMomentum(Measurement):
    """The lowest value over the momenta."""

    values = Results(along="momentum")
    lowest = Metric(values, "the lowest over the momenta")

    def measure(self):
        return {"lowest": min(self.values, key=lambda v: v.value)}


class LowestOverTheta(Measurement):
    """The lowest value over the angles."""

    values = Results(along="theta")
    lowest = Metric(values, "the lowest over the angles")

    def measure(self):
        return {"lowest": min(self.values, key=lambda v: v.value)}
