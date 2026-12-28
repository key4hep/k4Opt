---
title: Shower width
collections:
  hits: Hits of the calorimeter
settings:
  threshold: Energy above which a cell fires
  radius: Distance from the shower axis where the halo starts
  low: Lower edge of the histogram
  high: Upper edge of the histogram
  bins: Number of bins of the histogram
metrics:
  ecal_barrel.halo_fraction: Mean share of the energy farther than the radius from the shower axis
artifacts:
  histogram: "Halo fractions as JSON: edges, counts, underflow, overflow"
---
The share of the energy of each event that lies far from the shower axis, before any reconstruction.

A photon keeps most of its energy near its axis. The two photons of a neutral pion put energy off the
axis of their common center, where only cells finer than their separation can place it. The histogram
counts what lies beyond its edges, so that an evaluator that reads it cannot lose the tails unnoticed.
