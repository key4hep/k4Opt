# Statistical precision

## What the uncertainty means

Each value that a measurement gives comes with an uncertainty: one standard deviation, `0.4733 ± 0.0040 mrad`. It says
how much the value would scatter if the same detector were simulated again with other events, another `seed`. It
covers the statistics of the events and nothing else: not the physics model of Geant4, a calibration or the method of
the class.

- `Value.mean(numbers)` gives the standard deviation of the numbers divided by the square root of their count.
- `Value.fraction(passed)` gives that of a share, such as an efficiency. It is not 0 when all or none passed.
- A value from a fit has the uncertainty that the class gives it.

## Candidates that share events are correlated

All candidates of a study see the same generated particles: the `seed` decides them. A photon that converts early in
the tracker does so for every design. Such fluctuations are shared, so the values of two candidates move together.

In a study of 256 calorimeter designs with 1,000 photons each, the same 85 photons converted in the tracker for every
design. The angular resolutions of two designs, measured on these events, had a correlation of about 0.10.

What follows from it:

- **A difference between two candidates of one study is more precise than their two uncertainties suggest.** With a
  correlation ρ, the uncertainty of `a − b` is `√(σa² + σb² − 2ρ σa σb)`. The order of two designs is known better than
  their values.
- **A shift that all candidates share does not average out.** When the 256 designs above ran again on other events,
  the mean pull of all of them was −0.41. With a correlation of 0.10 its spread is about √0.10 ≈ 0.32, not 1/√256, so
  −0.41 is 1.3 standard deviations: a common fluctuation of the events. A whole curve can move up or down together.
- **Two studies with other seeds are independent.** Compare them by the pull `(a − b) / √(σa² + σb²)`, which scatters
  by about 1.
- **The best of many is partly the best by luck.** In a search of 40 designs, the best value came out about one standard
  deviation lower when the study ran again with other events. This is why a search measures its best design again on
  new events: see [Measure the best again](search.md#measure-the-best-again).

## When more events help

The uncertainty falls with the square root of the number of events: four times the events halve it. More events help
when the differences you look for are about as large as the uncertainties, or smaller. They do not help against:

- an effect that is not statistical, such as the model of the simulation or a bias of the method;
- the luck of the best of many: measure the best again on new events instead;
- a fluctuation that all candidates share: run the study again with another `seed`, which is an independent check.

More candidates make no single value more precise. Start with few events, look at the uncertainties in
`k4opt show`, and then choose `events_per_point`: see [How many events](samples.md#how-many-events).
