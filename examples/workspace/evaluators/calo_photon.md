---
title: Photon direction from the calorimeter
collections:
  hits: Hits of the calorimeter
  particles: Generated particles
settings:
  threshold: Energy above which a cell fires
metrics:
  ecal_barrel.angular_residual: Mean angle between the measured and the true direction
  ecal_barrel.fired_cells: Mean number of cells per photon with at least the threshold energy
---
Compares the direction from the photon's vertex to the center of its shower with the photon's true
direction. Photons that convert in the tracker are left out.

The center of the shower is an average over the fired cells of its core, weighted by the logarithm of
their energy (Awes et al., NIM A 311 (1992) 130). The core is where, seen from the vertex, most energy
lies within 20 mm of one cell. An average over all cells would hide what the cell size does: a few
cells far from the shower move it more than the size of the cells.

The uncertainties are statistical only. There is no noise, digitization or reconstruction, which would
change both metrics.
