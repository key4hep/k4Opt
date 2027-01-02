"""Measurements of photons in a calorimeter: the direction and the energy it sees."""

import numpy as np

from k4opt import Collection, Events, Measurement, Metric, Setting, Value


class PhotonShower(Measurement):
    """Where a photon shower is, and how many cells it hits."""

    # What to read: the events after the simulation, and of each event these collections. The
    # study says which hits; the particles have a default.
    hits = Collection("SimCalorimeterHit")
    particles = Collection("MCParticle", default="MCParticles")
    photons = Events("simulation", hits, particles)

    # What a study can choose, with its unit.
    core: float = Setting("mrad", "size of the core of a shower", default="10 mrad", min=0)

    # What is measured, with its unit ("1" for a plain number).
    direction_error = Metric("mrad", "angle between the photon and its shower")
    cells_hit = Metric("1", "cells hit by a photon")

    def measure(self):
        errors, cells = [], []

        for event in self.photons:
            # The photon that was shot, as the simulation knows it: the truth.
            photon = next(p for p in event.particles if p.getGeneratorStatus() == 1)
            if photon.isDecayedInTracker():
                continue  # it became an electron pair before the calorimeter

            # The measurement: the center of the shower, each cell weighted by its energy (in GeV).
            energies = np.array([hit.getEnergy() for hit in event.hits])
            if energies.sum() <= 0:
                continue  # it missed the calorimeter
            positions = np.array([xyz(hit.getPosition()) for hit in event.hits])
            # Only the core of the shower counts: a few cells far from it would move the center
            # more than the size of the cells does. The core is around the cell that has the most
            # energy near it, seen from the origin (10 mrad are 20 mm at a distance of 2 m).
            directions = positions / np.linalg.norm(positions, axis=1, keepdims=True)
            near = directions @ directions.T > np.cos(self.core / 1000)  # is cell j near cell i?
            core = near[np.argmax(near @ energies)]
            center = np.average(positions[core], axis=0, weights=energies[core])

            # Compare the two. Photons start at the origin, so the center is also a direction.
            errors.append(1000 * angle(center, xyz(photon.getMomentum())))
            cells.append(len(event.hits))

        if not cells:
            self.inconclusive("no photon reached the calorimeter")

        # One number per photon was collected: the mean, with its statistical uncertainty.
        return {
            "direction_error": Value.mean(errors),
            "cells_hit": Value.mean(cells),
        }


class EnergyResolution(Measurement):
    """Stochastic and constant term of the energy resolution, from a fit over the energies."""

    hits = Collection("SimCalorimeterHit")
    showers = Events("simulation", hits, along="energy", min_points=3, min_events=100)

    stochastic_term = Metric("% sqrt(GeV)", "a in sigma/E = sqrt(a^2/E + c^2)")
    constant_term = Metric("%", "c in sigma/E = sqrt(a^2/E + c^2)")
    resolution = Metric("%", "sigma/E at each energy", along="energy")

    def measure(self):
        energies, sigma, error = [], [], []
        for sample in self.showers:  # one for each energy
            sums = np.array([sum(hit.getEnergy() for hit in event.hits) for event in sample])
            if not sums.any():
                self.inconclusive(f"{sample.name}: no energy in {self.hits}")
            energies.append(sample.at("energy", "GeV"))
            # The plain standard deviation: photons that lost energy before or behind the
            # calorimeter count too. A fit of the peak alone gives a smaller resolution.
            sigma.append(100 * sums.std(ddof=1) / sums.mean())
            # Its uncertainty grows with these tails: the fourth moment measures them. It is 3 for
            # a Gaussian, which gives the usual sigma / sqrt(2 n).
            fourth = np.mean(((sums - sums.mean()) / sums.std()) ** 4)
            error.append(sigma[-1] * np.sqrt((fourth - 1) / (4 * len(sums))))
        e, s, ds = map(np.array, (energies, sigma, error))
        # s^2 = a^2 / E + c^2 is a straight line in 1/E
        (a2, c2), cov = np.polyfit(1 / e, s**2, 1, w=1 / (2 * s * ds), cov="unscaled")
        if a2 <= 0:
            self.inconclusive("the resolution does not improve with energy")
        a, c = np.sqrt(a2), np.sqrt(max(c2, 0))
        points = zip(self.showers, s, ds, strict=True)
        return {
            "stochastic_term": Value(a, np.sqrt(cov[0, 0]) / (2 * a)),
            "constant_term": Value(c, np.sqrt(cov[1, 1]) / (2 * c) if c else None),
            "resolution": {x: Value(y, dy) for x, y, dy in points},
        }


def xyz(vector):
    """A position or momentum of an event as a numpy array."""
    return np.array([vector.x, vector.y, vector.z])


def angle(a, b):
    """The angle between two directions, in radians."""
    cosine = a @ b / (np.linalg.norm(a) * np.linalg.norm(b))
    return np.arccos(np.clip(cosine, -1, 1))
