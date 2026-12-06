# Adapt a study

The [first study](first-study.md) answered one question about one detector. This page shows how
to turn it into your own: start from a copy, then change one thing at a time. Check each change
with `k4opt explain` before running it.

## Start your own workspace

Start from a copy of the example workspace:

```bash
cp -r examples/workspace my-study
k4opt explain my-study/studies/cld-ecal-cell-size-scan.yaml
```

```text
my-study/
├── .k4opt-root     marks the workspace: every path in its files is relative to here
├── problems/       what can vary and how it is measured
├── studies/        what to vary, on which events, by which criteria
└── evaluators/     the measurements, in Python
```

Edit the copies, and remove what you do not need. Keep the workspace under version control: its
files are your study's complete definition.

## Search a range instead of a grid

A grid evaluates the values you list. To let an optimizer choose where to look, give a range and
a number of trials:

```yaml
optimization:
  parameters:
    ecal_cell_size: {range: [2.5, 20.0]}
  objectives: [...]
  strategy: {name: optuna, seed: 1}
  trials: 20
```

Optuna's TPE sampler proposes each new cell size from the results so far. With two objectives it
explores the whole Pareto front. A complete example:
[`studies/cld-ecal-granularity.yaml`](https://github.com/key4hep/k4Opt/blob/main/examples/workspace/studies/cld-ecal-granularity.yaml).

## Ask for a requirement

To find the coarsest cells that still measure the direction to 1 mrad, minimize the cell count
and constrain the residual:

```yaml
optimization:
  parameters:
    ecal_cell_size: {range: [5.0, 20.0]}
  objectives:
    - {stage: simulation, metric: ecal_barrel.fired_cells, direction: minimize}
  constraints:
    - {stage: simulation, metric: ecal_barrel.angular_residual, max: 1.0, unit: mrad}
  strategy: {name: optuna, seed: 1}
  trials: 15
```

A candidate that violates a constraint is *infeasible*. Constraints are judged on the measured
value, so choose enough events that the uncertainty is small compared with the distance to the
limit.

## Measure at more energies

Add a sample to the problem and evaluate it with the same evaluator:

```yaml
stages:  # what every sample shares
  generation: {particle: gamma, direction: {distribution: uniform, theta: [80, 100], phi: [0, 360], unit: deg}}
  simulation: {physics.list: FTFP_BERT}
samples:
  gamma_10gev: {generation: {energy: {value: 10, unit: GeV}}}
  gamma_50gev: {generation: {energy: {value: 50, unit: GeV}}}
evaluators:
  calo.photon:
    implementation: evaluators/calo_photon.py:CaloPhoton
    stage: simulation
    samples: [gamma_10gev, gamma_50gev]
    collections: {hits: ECalBarrelCollection}
    settings: {threshold: {value: 70, unit: keV}}
```

The study then needs `events` for each sample, and objectives name the sample they read
(`sample: gamma_50gev`). Complete example:
[`problems/cld-ecal-photon-energies.yaml`](https://github.com/key4hep/k4Opt/blob/main/examples/workspace/problems/cld-ecal-photon-energies.yaml).

## Vary more than the geometry

A parameter can set a geometry constant, a simulation or reconstruction option, or an evaluator
setting, or several at once. These are its *bindings* (`targets`):

```yaml
parameters:
  cell_threshold:
    type: continuous
    unit: keV
    default: 70.0
    targets: {evaluators: {calo.photon: threshold}}
```

[`problems/cld-ecal-bindings.yaml`](https://github.com/key4hep/k4Opt/blob/main/examples/workspace/problems/cld-ecal-bindings.yaml)
varies the cell size, the Geant4 range cut and the cell threshold together. See
[Parameters and bindings](../concepts/parameters.md).

## Change the detector

To find the name of a value in another geometry:

```bash
k4opt geometry inspect FCCee/ALLEGRO/compact/ALLEGRO_o1_v03/ALLEGRO_o1_v03.xml --filter Inclination
```

Then point the problem's `geometry` at that file and the parameter's `targets.geometry` at the
name. Check that the evaluator's collections exist in the new detector: k4opt warns before
running if a collection name is not one the geometry writes.

## Measure something else

When no existing evaluator measures what you need, write one: a Python class of about 30 lines.
See [Write a performance metric](../guides/write-an-evaluator.md). Before writing one, look in
[k4OptHub](../hub/index.md) for evaluators others have written.
