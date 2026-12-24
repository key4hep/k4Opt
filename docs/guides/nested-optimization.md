# Nested optimization

Sometimes the best value of one parameter depends on another. In CLD, 2.5 mm ECAL cells resolve
0.15 of 50 GeV π⁰s at Pandora's default threshold but 0.54 at a higher one, while 5.1 mm cells
prefer a lower threshold ([Tune reconstruction](tune-reconstruction.md#scan-geometry-and-reconstruction-together)).
Comparing cell sizes at one fixed threshold favors the cell size the threshold was tuned for. A nested study tunes the inner parameters
anew for every candidate of the outer ones, then compares the outer candidates each at its best.

## The example

```yaml title="examples/workspace/studies/cld-pi0-nested.yaml"
--8<-- "examples/workspace/studies/cld-pi0-nested.yaml"
```

For each of 8 cell sizes proposed by Optuna, an inner study scans five Pandora thresholds, and
the best by `pi0.resolved` represents that cell size. The five thresholds of one cell size share
one simulation; the selected threshold is then evaluated on independent events, which needs a second
simulation. `k4opt explain` shows the plan: 16 simulations and 48 reconstructions for the 8 cell
sizes.

```bash
k4opt explain examples/workspace/studies/cld-pi0-nested.yaml
k4opt optimize examples/workspace/studies/cld-pi0-nested.yaml --workers 16 --output runs/nested
```

## The rules

- Each searched parameter belongs to exactly one level.
- Every inner level needs an `objective` that picks its best trial, and `trials` unless it is a
  grid.
- A level without a `strategy` uses the one above it.
- Constraints apply at every level. An inner study without a feasible trial leaves its outer trial
  `unscored`.

## Why the best is evaluated again

The best of several trials on the same events looks better than it is: it is partly selected for
its fluctuations. k4opt therefore evaluates the selected inner candidate once more, **on
statistically independent events** (the same samples, generated with a new random seed), and reports
that to the outer level. For a sample read from a generation file (HepMC), these are the next events of the file,
so it must hold `events` for each level: twice as many for a study with one inner level. A sample whose
simulation is given as a file is refused in nested studies.

The outer level still picks its best among its candidates, which is optimistic in turn.

## Check a chosen configuration on new events

Whatever study found it, check the configuration you choose on independent events.

First read its values: `k4opt study show` lists, for every trial, the values its inner study
selected, and `k4opt study trial` prints the full candidate of one trial, every parameter
included:

```bash
k4opt study show runs/nested
k4opt study trial runs/nested 5
```

Write those values into a study without `optimization`, next to the others in the workspace, with
the same problem and events:

```yaml title="examples/workspace/studies/check-trial-5.yaml"
schema_version: k4opt.study/v1alpha1
title: Trial 5 of the nested study, checked on 2000 events
description: Does it hold on events the study never used?
topics: [particle flow]

problem: problems/cld-pi0.yaml
fixed: {ecal_cell_size: 4.2, ecal_mip_threshold: 2.0}   # the values study trial printed
seed: 42                                                 # the study's seed
events: {pi0_50gev: 2000}
```

and evaluate it on events the study never used:

```bash
k4opt evaluate examples/workspace/studies/check-trial-5.yaml --replicate 3 --output runs/check-trial-5
```

`k4opt evaluate` takes only a study without `optimization`: it cannot evaluate the winner of an
optimization study directly, which is why the values are written into a study of their own.
`--replicate N` derives other seeds from the study's seed and `N`. With the study's own seed,
choose `N` larger than the number of inner levels: replicates up to that number are the ones the
study itself used for its re-evaluations.

## The directory

The study's own trials are in `trial-NNNNNN/`, and each inner study in `inner/trial-NNNNNN/`,
laid out like any study: `k4opt study show DIR/inner/trial-000002` shows one.
