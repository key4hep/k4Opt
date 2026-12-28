---
title: Photons resolved from neutral pions
collections:
  pfos: Particle-flow objects
  particles: Generated particles
  links: Links from the particle-flow objects to the generated particles
settings:
  min_energy: Photons below this energy are left out
metrics:
  pi0.resolved: Share of these pions with a reconstructed photon for each of the two photons
  pi0.photons: Mean number of reconstructed photons of at least the minimum energy
---
Uses the pions that decayed into two photons, neither converted in the tracker and each of at least the
minimum energy.

A pion is resolved if each generated photon is the main origin of a reconstructed photon of its own.
The main origin is the generated photon that deposited most of the reconstructed photon's energy in the
calorimeter, so split showers are not rewarded.

It measures the reconstruction as configured, not the cells alone: Pandora's settings were tuned for
CLD's cells. It is a demonstration, not a validated identification of neutral pions.
