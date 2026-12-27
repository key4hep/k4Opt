"""Example evaluator ``calo.photon``: how well the ECAL measures a photon's direction, and how
many cells it fires doing so.

A complete, working evaluator to copy from. It is not part of the k4opt package; a problem names
it (``implementation: evaluators/calo_photon.py:CaloPhoton``), and the quickstart runs it::

    k4opt optimize examples/workspace/studies/quickstart.yaml --workers 2 --output runs/quickstart

``stage = "simulation"``: k4opt runs the problem's stages (the gun and ``ddsim``) first and hands
over the EDM4hep file. In each event the photon is the one generated particle (generator status
1); a photon that converted in the tracker reaches the calorimeter as an electron pair, and its
event is left out. A cell *fires* when it holds at least ``threshold``.

- ``simulation`` / ``ecal_barrel.fired_cells`` [1]: the number of fired cells per photon;
- ``simulation`` / ``ecal_barrel.angular_residual`` [mrad]: the angle between the photon's true
  direction and the line from its vertex to the center of the shower, each cell at its center,
  which is how the cell size enters.

The center of the shower is an average over the fired cells of its core, weighted by the logarithm
of their energy (Awes et al., NIM A 311 (1992) 130). The core is where, seen from the vertex, most
energy lies within ``CORE`` of one cell. An average over all cells would hide what the cell size
does: a few cells far from the shower move it more than the size of the cells.

Both are means over the photons with the standard error of the mean, statistical only. There is
no noise, digitization or reconstruction, which would change both.
"""

import numpy as np

from k4opt.evaluation import Collection, Evaluator, Metric, Quantity

PHOTON = 22  # PDG code
CORE = 20.0  # mm, the radius of the core of a shower, across the photon's direction
# a cell counts from a share of exp(-LOG_WEIGHT) of the energy, here 0.7 %. A larger value lets
# in more cells: better for large cells, worse for small ones
LOG_WEIGHT = 5.0


def xyz(vector):
    """An EDM4hep vector (a position, a momentum) as a numpy array."""
    return np.array((vector.x, vector.y, vector.z))


def shower_center(positions, energies):
    """The center of a shower, from the positions of its cells (from the vertex, in mm) and their
    energies; None if every cell holds too little of the energy to count."""
    lengths = np.linalg.norm(positions, axis=1)
    directions = positions / lengths[:, np.newaxis]

    def near(direction):
        """Whether each cell is within CORE of the line from the vertex along the direction."""
        return lengths * np.arccos(np.clip(directions @ direction, -1.0, 1.0)) <= CORE

    # the core is around the cell with most energy near it. The hottest cell may be elsewhere: one
    # strongly ionizing particle can leave more in a cell than the shower in any of its own
    around = [energies[near(direction)].sum() for direction in directions]
    core = near(directions[np.argmax(around)]) & (energies > 0)
    positions, energies = positions[core], energies[core]
    weights = np.maximum(0, LOG_WEIGHT + np.log(energies / energies.sum()))
    return np.average(positions, axis=0, weights=weights) if weights.any() else None


class CaloPhoton(Evaluator):
    # must match the name of an entry of evaluators in the problem file
    name = "calo.photon"
    title = "Photon direction from the calorimeter"
    # how it measures, for those who look at a study of it
    about = (
        "Compares the direction from the photon's vertex to the center of its shower with the "
        "photon's true direction. Photons that convert in the tracker are left out."
    )
    # must match the version of that entry
    version = "1"
    # the stage it reads: k4opt runs the gun and ddsim first and checks the event count; the
    # problem's entry says the same, stage: simulation
    stage = "simulation"
    # the collections it reads from that stage's file, by role, with the type of their elements:
    # the problem names the calorimeter hits; the generated particles have a default name
    collections = {
        "hits": Collection("SimCalorimeterHit", about="Hits of the calorimeter"),
        "particles": Collection("MCParticle", default="MCParticles"),
    }
    # the settings of that entry: the threshold above which a cell fires (required). The problem
    # writes it with any energy unit; the evaluator gets it in GeV, the energy unit of EDM4hep
    settings = {"threshold": Quantity("GeV", about="Energy above which a cell fires")}
    # metric -> unit and what it is; the metrics are classified under `stage`
    metrics = {
        "ecal_barrel.angular_residual": Metric(
            "mrad", about="Mean angle between the measured and the true direction"
        ),
        "ecal_barrel.fired_cells": Metric(
            "1", about="Mean number of cells per photon with at least the threshold energy"
        ),
    }

    def evaluate(self, request):
        threshold = request.settings["threshold"]
        residuals, fired_cells = [], []
        # one event at a time, its hits and particles read from that same event
        for event in self.events(request):
            # the particle of the gun, one per event
            primaries = [p for p in event.particles if p.getGeneratorStatus() == 1]
            if len(primaries) != 1:
                self.fail(f"expected one generated particle per event, found {len(primaries)}")
            photon = primaries[0]
            # the metrics are defined for photons; any other particle would give values that
            # look valid but measure something else
            if photon.getPDG() != PHOTON:
                self.fail(f"expected a photon (PDG {PHOTON}), generated PDG {photon.getPDG()}")
            # its true direction; checked first, so no skipped event hides a malformed gun
            true = xyz(photon.getMomentum())
            if not np.linalg.norm(true):
                self.fail("the generated photon has no momentum, so no direction to compare with")
            # a photon that converted in the tracker arrives as an electron and a positron
            if photon.isDecayedInTracker():
                continue
            fired = [hit for hit in event.hits if hit.getEnergy() >= threshold]
            fired_cells.append(len(fired))
            energies = np.array([hit.getEnergy() for hit in fired])
            # nothing to take a direction from: no cell fired, or (threshold 0) none has energy
            if energies.sum() <= 0:
                continue
            # measured direction: from the vertex to the center of the shower (a hit sits at the
            # center of its cell)
            vertex = xyz(photon.getVertex())
            measured = shower_center(
                np.array([xyz(hit.getPosition()) - vertex for hit in fired]), energies
            )
            if measured is None:  # leaving such photons out would bias the mean
                self.fail("no cell holds enough of the shower to count: LOG_WEIGHT is too small")
            cosine = measured @ true / (np.linalg.norm(measured) * np.linalg.norm(true))
            residuals.append(1e3 * np.arccos(np.clip(cosine, -1.0, 1.0)))  # mrad
        # the evaluation ran, but there is nothing to measure
        if not residuals:
            self.invalid("no photon reached the calorimeter and fired a cell")
        # lists are averaged: their mean with the standard error becomes the measurement
        return {"ecal_barrel.angular_residual": residuals, "ecal_barrel.fired_cells": fired_cells}
