# Statistical precision

Every measured value in k4Opt comes with the statistical uncertainty its evaluator reports. For
per-event averages, that is the standard error of the mean, `s/√N`. This page explains what the
uncertainties mean when candidates are compared, and what they do not cover.

## Events and seeds

A study sets how many events of each sample every candidate is evaluated on (`events`) and the
evaluation `seed`. The seed of each stage is derived from it and from the sample's particle gun or
file, as the problem writes them, the same on every machine and whatever the order in which trials
run. The name of the sample plays no part, so you can rename it. Every candidate of a study is
therefore evaluated with the same random seeds. Each event of a simulation has its own, made of
the stage's seed and the event's number, so a particle gun shoots the same particles, event by
event, whatever a candidate changes.

## Same seeds, correlated candidates

The same particles enter every candidate, but what they do there can differ. How strongly two
candidates are correlated depends on what the parameter changes and on what is measured, and is
best measured rather than assumed.

- **A parameter that changes only the readout** (a cell size defined by the readout segmentation,
  an evaluator threshold, a reconstruction setting): Geant4 tracks the same particles through
  the same material. For the CLD ECAL cell size this was checked: in all 50 events compared, 5.1 mm
  and 20 mm cells had identical generated and secondary particles and the same deposited energy to
  10⁻⁸. The candidates then differ only in what the readout makes of the same showers, and their
  difference is more precise than from independent events: in the
  [first study](../getting-started/first-study.md), the angular residual with 2.5 mm cells is
  0.096 ± 0.004 mrad smaller than with 5.1 mm cells; independent events would give ±0.008 mrad.
- **A parameter that changes material or volumes** (an absorber angle, a layer thickness, the
  number of plates): the particles take other steps, Geant4 draws its random numbers in another
  order, and the showers differ. What remains in common are the generated particles. For 181
  photons of 10 GeV and tungsten plates of the CLD ECAL of 1.8 mm instead of 1.9 mm, the energy
  deposited in the ECAL was still correlated (ρ = 0.59): the difference is known to ±1.3 MeV, not
  the ±2.1 MeV of independent samples. The angular residuals were less correlated (ρ = 0.27).

For a difference between two candidates A and B,

<p align="center">σ²(A − B) = σ²(A) + σ²(B) − 2 Cov(A, B).</p>

Ignoring a positive covariance overestimates the uncertainty of the difference; assuming one
that is not there underestimates it. To estimate a difference with its proper uncertainty,
compare the candidates event by event (the mean and standard error of the per-event
differences), or estimate the covariance. k4Opt reports each candidate's own uncertainty; per-event
values for such a comparison can be written by an evaluator as an artifact.

## Samples with the same particles

Two samples with the same particle gun, or the same event file, get the same particles, event by
event. Use this to compare two physics lists, or two reconstructions, on the same particles: the
difference is more precise. Their results are correlated, so do not combine them as if they were
independent. Two samples whose guns differ only in a value that parameters set, such as their
energies, are correlated too.

For independent events of one gun, for example to calibrate on one part and to measure on the other,
use one larger sample and split it in the evaluator.

Write the gun the same way in both samples: `10 GeV` and `10000 MeV` give different particles.

If the samples also have the same `simulation` and number of events, k4Opt
[simulates them once](reuse.md).

## Choosing the number of events

Choose enough events that the differences you care about exceed the uncertainties. Run one
candidate first with `k4opt evaluate`: the uncertainty scales as `1/√N`, so it tells you how many
events you need. A search can run on fewer events, and its best candidates be checked on many
more.

## Selection is optimistic

The best of many candidates evaluated on the same events is partly best by chance. This matters
whenever a study picks a winner:

- Check the winner on new events: write its values into a study without `optimization` and
  evaluate that with `k4opt evaluate --replicate N`, another set of seeds
  ([how](../guides/nested-optimization.md#check-a-chosen-configuration-on-new-events)).
- In [nested studies](../guides/nested-optimization.md), k4opt does this automatically for the
  best candidate of every inner study.

## What the uncertainties do not include

- **Systematic uncertainties**: of the physics list, the detector model, the calibration, the
  absence of noise and digitization. Vary them as parameters or samples where they matter.
- **Constraints and the Pareto front** are decided on central values. A candidate close to a
  limit, or two candidates closer than their uncertainties, may be ranked by chance.
- **Optimization noise**: with few trials an optimizer may not have found the optimum. Look at
  where the trials went (`history_figure`, `slice_figure`) before concluding.
