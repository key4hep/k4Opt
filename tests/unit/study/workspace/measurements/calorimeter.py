"""Calorimeter measurements."""

import numpy as np

from k4opt import Collection, Events, Measurement, Metric, Setting, Value


def xyz(vector):
    """A vector of EDM4hep as a tuple."""
    return vector.x, vector.y, vector.z


class PhotonShower(Measurement):
    """Direction and size of a photon shower."""

    hits = Collection("SimCalorimeterHit")
    particles = Collection("MCParticle", default="MCParticles")
    photons = Events("simulation", hits, particles)
    threshold: float = Setting("GeV", "hits below this energy are left out", min=0)

    residual = Metric("mrad", "angle between the photon and its shower")
    cells = Metric("1", "cells above threshold, per photon")

    def measure(self):
        angles, cells = [], []
        for event in self.photons:
            hits = [h for h in event.hits if h.getEnergy() > self.threshold]
            cells.append(len(hits))
            if hits:
                weight = np.array([h.getEnergy() for h in hits])
                position = np.average([xyz(h.getPosition()) for h in hits], axis=0, weights=weight)
                true = np.asarray(xyz(event.particles[0].getMomentum()))
                cosine = position @ true / np.linalg.norm(position) / np.linalg.norm(true)
                angles.append(1e3 * np.arccos(np.clip(cosine, -1, 1)))
        return {"residual": Value.mean(angles), "cells": Value.mean(cells)}


class EnergyResolution(Measurement):
    """Stochastic and constant term of the energy resolution, from a fit over energies."""

    hits = Collection("SimCalorimeterHit")
    showers = Events("simulation", hits, along="energy", min_points=3, min_events=100)

    stochastic_term = Metric("% sqrt(GeV)", "a in sigma/E = sqrt(a^2/E + c^2)")
    constant_term = Metric("%", "c in sigma/E = sqrt(a^2/E + c^2)")
    resolution = Metric("%", "sigma/E at each energy", along="energy")

    def visible(self, sample):
        """Energy sum of every event."""
        return np.array([sum(h.getEnergy() for h in event.hits) for event in sample])

    def measure(self):
        energies, sigma, error = [], [], []
        for sample in self.showers:
            sums = self.visible(sample)
            if not sums.any():
                self.inconclusive(f"{sample.name}: no energy in {self.hits}")
            energies.append(sample.at("energy", "GeV"))
            sigma.append(100 * sums.std(ddof=1) / sums.mean())
            error.append(sigma[-1] / np.sqrt(2 * (len(sums) - 1)))
        e, s, ds = map(np.array, (energies, sigma, error))
        # s^2 = a^2 / E + c^2 is a straight line in 1/E
        (a2, c2), cov = np.polyfit(1 / e, s**2, 1, w=1 / (2 * s * ds), cov="unscaled")
        if a2 <= 0:
            self.inconclusive("the resolution does not improve with energy")
        a, c = np.sqrt(a2), np.sqrt(max(c2, 0))
        return {
            "stochastic_term": Value(a, np.sqrt(cov[0, 0]) / (2 * a)),
            "constant_term": Value(c, np.sqrt(cov[1, 1]) / (2 * c) if c else None),
            "resolution": {x: Value(y, dy) for x, y, dy in zip(self.showers, s, ds)},
        }


class SamplingFraction(Measurement):
    """Share of its energy that an electron leaves in the active material."""

    hits = Collection("SimCalorimeterHit")
    electrons = Events("simulation", hits)
    fraction = Metric("1", "deposited over true energy")

    def measure(self):
        true = self.electrons.at("energy", "GeV")
        return {
            "fraction": Value.mean(
                [sum(h.getEnergy() for h in e.hits) / true for e in self.electrons]
            )
        }
