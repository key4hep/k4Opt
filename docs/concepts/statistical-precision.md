# Statistical precision

Every measured value in k4Opt comes with the statistical uncertainty its evaluator reports. For
per-event averages, that is the standard error of the mean, `s/√N`. This page explains what the
uncertainties mean when candidates are compared, and what they do not cover.

## Events and seeds

A study sets how many events of each sample every candidate is evaluated on (`events`) and the
evaluation `seed`. The seed of each stage is derived from it and from the sample's name, the same
on every machine and whatever the order in which trials run. Every candidate of a study is
therefore evaluated with the same random seeds.

## Same seeds, same showers?

Whether the same seed gives the same events depends on the parameter.

- **A parameter that changes only the readout** (a cell size defined by the readout segmentation,
  an evaluator threshold, a reconstruction setting): Geant4 tracks exactly the same particles
  through the same material. In the CLD ECAL cell-size study, every one of 50 events checked had
  identical generated and secondary particles, and the same deposited energy to 10⁻⁸, between
  5.1 mm and 20 mm cells. Differences between candidates are then far more precise than each
  value: in the [first study](../getting-started/first-study.md), each residual is ±0.035 mrad,
  but the difference between 10 mm and 5.1 mm cells is +0.039 ± 0.006 mrad.
- **A parameter that changes material or volumes** (an absorber angle, a layer thickness, the
  number of plates): particles can take other steps, so Geant4 draws its random numbers in
  another order and the events differ. In the ALLEGRO absorber study of k4OptHub, merely
  splitting a volume in two changed the events one by one. Unless you have checked otherwise,
  treat such candidates as statistically independent: their difference has the combined
  uncertainty of both.

k4Opt reports each candidate's own uncertainty. A per-event comparison between candidates needs
per-event values, which an evaluator can write as an artifact.

## Choosing the number of events

Choose enough events that the differences you care about exceed the uncertainties. Run one
candidate first with `k4opt evaluate`: the uncertainty scales as `1/√N`, so it tells you how many
events you need. A search can run on fewer events, and its best candidates be checked on many
more.

## Selection is optimistic

The best of many candidates evaluated on the same events is partly best by chance. This matters
whenever a study picks a winner:

- Check the winner on new events: `k4opt evaluate STUDY --replicate N` evaluates it with another
  set of seeds.
- In [nested studies](../guides/nested-optimization.md), k4opt does this automatically for the
  best candidate of every inner study.

## What the uncertainties do not include

- **Systematic uncertainties**: of the physics list, the detector model, the calibration, the
  absence of noise and digitization. Vary them as parameters or samples where they matter.
- **Constraints and the Pareto front** are decided on central values. A candidate close to a
  limit, or two candidates closer than their uncertainties, may be ranked by chance.
- **Optimization noise**: with few trials an optimizer may not have found the optimum. Look at
  where the trials went (`history_figure`, `slice_figure`) before concluding.
