# Samples and stages

A **sample** is a kind of event a candidate is measured on: 10 GeV photons in the barrel, 50 GeV
neutral pions, Z → qq̄ events from a generator file. It is made by up to three **stages**:

| Stage | Made by | Or read from |
| --- | --- | --- |
| generation | a particle gun (fired inside ddsim) | an event file (HepMC, ...) |
| simulation | ddsim, on the candidate's geometry | EDM4hep files you have |
| reconstruction | a Gaudi job run with k4run, such as CLD's reconstruction | EDM4hep files you have |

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

## Events you already have

To tune a reconstruction or an analysis, the simulation can come from files, for example of a central
production:

```yaml
samples:
  zbb: {simulation: {files: /eos/experiment/fcc/.../zbb/*.root}}
```

The files are one long list of events. A study with `events: {zbb: 1000}` reads the first 1000. Where it needs
new events, for a [nested study](../guides/nested-optimization.md) or a check, it reads the next 1000. Only what
comes after the files can be optimized: the detector they were simulated with is fixed. See
[Existing events](../reference/executors.md#existing-events-simulation-reconstruction).

Options of each stage: [Executors](../reference/executors.md).
