# Samples and stages

A **sample** is a kind of event a candidate is measured on: 10 GeV photons in the barrel, 50 GeV
neutral pions, Z → qq̄ events from a generator file. It is made by up to three **stages**:

| Stage | Made by | Or given as |
| --- | --- | --- |
| generation | a particle gun (fired inside ddsim) | an event file (HepMC, ...) |
| simulation | ddsim, on the candidate's geometry | an EDM4hep file |
| reconstruction | a Gaudi job run with k4run, such as CLD's reconstruction | an EDM4hep file |

```yaml
samples:
  pi0_50gev:
    generation: {particle: pi0, momentum: {value: 50, unit: GeV}, direction: {distribution: uniform, theta: [80, 100], phi: [0, 360], unit: deg}}
    simulation: {physics.list: FTFP_BERT}
    reconstruction: {directory: $CLDCONFIG/share/CLDConfig, options: CLDReconstruction.py, geometry: compactFile, cms: 240, truthTracking: true}
```

To measure at several energies, particles or angles, write a list: `momentum: {values: [10, 50], unit: GeV}`
([Several values](../reference/executors.md#several-values)).

Each stage of each sample runs **once per candidate**, however many evaluators read it.

A sample has no event count or seed: those are the study's, so the same problem can be studied on
100 events or on 100 000.

A stage *given as a file* is not run. That is useful to try an evaluator on existing events, but
a simulation given as a file was not made with the candidate's geometry, and has no new events: it cannot be
used for [nested studies](../guides/nested-optimization.md) or `--replicate`. A generation file can: new events
are later ones of the file ([Event file](../reference/executors.md#event-file-generation)).

Options of each stage: [Executors](../reference/executors.md).
