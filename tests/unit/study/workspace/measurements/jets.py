"""Jet measurements."""

from k4opt import Collection, Events, Measurement, Metric


class JetResolution(Measurement):
    """Width of the visible mass of two-jet events, at each collision energy."""

    pfos = Collection("ReconstructedParticle")
    jets = Events("reconstruction", pfos, along="sqrt_s", min_points=2, min_events=500)
    resolution = Metric("%", "RMS90 over mean of the visible mass", along="sqrt_s")

    def measure(self): ...
