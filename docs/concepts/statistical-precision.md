# Statistical precision

Every measured value in k4Opt comes with the statistical uncertainty its evaluator reports. For
per-event averages, that is the standard error of the mean, `s/√N`. This page explains what the
uncertainties mean when candidates are compared, and what they do not cover.

## Events and seeds

A study sets how many events of each sample every candidate is evaluated on (`events`) and the
evaluation `seed`. The seed of each stage is derived from it and from the sample's name, the same
on every machine and whatever the order in which trials run. Every candidate of a study is
therefore evaluated with the same random seeds.

## Same seeds, correlated candidates

Sharing seeds does not by itself make two candidates see the same events, and different events
are not necessarily independent measurements. How strongly two candidates are correlated depends
on what the parameter changes, and is best measured rather than assumed.

- **A parameter that changes only the readout** (a cell size defined by the readout segmentation,
  an evaluator threshold, a reconstruction setting): Geant4 can track the same particles through
  the same material. For the CLD ECAL cell size this was checked: in all 50 events compared, 5.1 mm
  and 20 mm cells had identical generated and secondary particles and the same deposited energy to
  10⁻⁸. The candidates are then strongly correlated, and their difference is far more precise than
  each value: in the [first study](../getting-started/first-study.md), each residual is
  ±0.035 mrad, but the difference between 10 mm and 5.1 mm cells is +0.039 ± 0.006 mrad.
- **A parameter that changes material or volumes** (an absorber angle, a layer thickness, the
  number of plates): particles can take other steps, Geant4 draws its random numbers in another
  order, and the showers differ. In the ALLEGRO absorber study of k4OptHub, splitting a volume in
  two changed the events one by one. The candidates can still be correlated, for example through
  the generated particles they share, so do not assume independence either.

For a difference between two candidates A and B,

<p align="center">σ²(A − B) = σ²(A) + σ²(B) − 2 Cov(A, B).</p>

Ignoring a positive covariance overestimates the uncertainty of the difference; assuming one
that is not there underestimates it. To estimate a difference with its proper uncertainty,
compare the candidates event by event (the mean and standard error of the per-event
differences), or estimate the covariance. k4Opt reports each candidate's own uncertainty; per-event
values for such a comparison can be written by an evaluator as an artifact.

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
