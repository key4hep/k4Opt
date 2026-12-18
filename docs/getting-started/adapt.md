# Adapt a study

The [first study](first-study.md) answered one question about one detector. This page shows how
to turn it into your own: start a workspace, then change one thing at a time. Check each change
with `k4opt explain` before running it.

## Start your own workspace

`k4opt init` makes a directory with one small study, for you to change:

```bash
k4opt init my-study
cd my-study
k4opt explain studies/example.yaml
```

```text
my-study/
├── .k4opt-root                  marks the workspace: every path in its files is relative to here
├── .gitignore                   keeps results and Python caches out of Git
├── studies/example.yaml         which cell sizes to try, and what makes one better
├── problems/example.yaml        the detector, the photons shot at it, and what can be changed
└── evaluators/example.py        what is measured, in Python
```

Without a name, `k4opt init` asks for one; `k4opt init .` uses the current directory. It never
replaces a file.

Its question is that of the [quickstart](quickstart.md), with a shorter evaluator: for each photon,
how far the measured direction is off (`direction_error`) and how many cells it hits (`cells_hit`).
Start reading at `studies/example.yaml`. Each comment marked "Idea" is a next step, with the code
for it behind a `#`.

Try a first change. In `studies/example.yaml`, scan four cell sizes instead of two:

```yaml
ecal_cell_size: {values: [5.1, 10.0, 15.0, 20.0]}
```

`k4opt explain studies/example.yaml` now shows a grid of 4 points. Up to here any machine with
k4opt will do; running the study needs the Key4hep environment ([Installation](installation.md)):

```bash
k4opt optimize studies/example.yaml --workers 2 --output runs/example
k4opt study show runs/example
```

With 50 photons per candidate the numbers only show that it works: raise `events` to 1000 or more
for a measurement. Keep the workspace under version control: its files are your study's complete
definition.

The rest of this page changes this study further. For larger examples to take from, see the
[example workspace](https://github.com/key4hep/k4Opt/tree/main/examples/workspace); for studies
and evaluators by other physicists, see [k4OptHub](../hub/index.md).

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
and constrain its error:

```yaml
optimization:
  parameters:
    ecal_cell_size: {range: [5.0, 20.0]}
  objectives:
    - {stage: simulation, metric: cells_hit, direction: minimize}
  constraints:
    - {stage: simulation, metric: direction_error, max: 1.0, unit: mrad}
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
  photon_shower:
    implementation: evaluators/example.py:PhotonShower
    stage: simulation
    samples: [gamma_10gev, gamma_50gev]
    collections: {hits: ECalBarrelCollection}
```

The study then needs `events` for each sample, and objectives name the sample they read
(`sample: gamma_50gev`). Complete example:
[`problems/cld-ecal-photon-energies.yaml`](https://github.com/key4hep/k4Opt/blob/main/examples/workspace/problems/cld-ecal-photon-energies.yaml).

## Vary more than the geometry

A parameter can set a geometry constant, a simulation or reconstruction option, or an evaluator
setting, or several at once. These are its *bindings* (`targets`):

```yaml
parameters:
  range_cut:
    type: continuous
    unit: mm
    default: 0.7
    targets: {simulation: physics.rangecut}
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

Change `evaluators/example.py`, or write another evaluator beside it: a Python class of about 30
lines. After a change in an evaluator only, `--reuse` takes the simulated events of an earlier run:

```bash
k4opt optimize studies/example.yaml --reuse runs/example --output runs/example-2
```

See [Write a performance metric](../guides/write-an-evaluator.md). Before writing one, look in
[k4OptHub](../hub/index.md) for evaluators others have written.
