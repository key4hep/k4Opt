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
that to the outer level. For a sample read from files (HepMC, or
[existing EDM4hep events](../reference/executors.md#existing-events-simulation-reconstruction)), these are the
next events of the files, so they must hold `events` for each level: twice as many for a study with one inner
level.

The outer level still picks its best among its candidates, which is optimistic in turn.

## Check a chosen configuration on new events

Whatever study found it, check the configuration you choose on independent events.

`k4opt study show` lists the best trials. Choose one, here trial 5, and let k4opt write the study
that checks it, next to the others in the workspace:

```bash
k4opt study show runs/nested
k4opt study check runs/nested 5 --output examples/workspace/studies/check-trial-5.yaml
```

The file is an ordinary study without `optimization`. It holds the trial's values, and the problem, seed and
events of the study:

```yaml title="examples/workspace/studies/check-trial-5.yaml"
schema_version: k4opt.study/v1alpha1
title: 'Check of trial 5: ECAL cell sizes, each at its best hit threshold'
description: Trial 5 of cld-pi0-nested, on events the study never used.
topics:
- particle flow
problem: /home/jdoe/k4Opt/runs/.k4opt/snapshots/workspace-7b7a…/problems/cld-pi0.yaml
fixed:
  ecal_cell_size: 4.2
  ecal_mip_threshold: 2.0
seed: 42
events:
  pi0_50gev: 200
check:
  replicate: 2
  measured: 3f9a…  # a SHA-256 of the values, replicate, problem, geometry, files and evaluators
  software: 81c2…
  k4opt: d07e…
```

Raise `events` for smaller uncertainties, then run the command that `study check` printed:

```bash
k4opt evaluate examples/workspace/studies/check-trial-5.yaml --output runs/nested-check-trial-5
```

`problem` names the study's own [copy](large-studies.md#keep-working-while-it-runs) of the
workspace, so the check needs `runs/.k4opt/`. `check` is written by k4opt; leave both as they are.
`replicate` gives other random seeds than the study used: 1 for an ordinary study, 2 for one with an
inner level. With another one, the check could repeat the events of the study, so k4opt refuses a changed `check`.
The problem, its geometry and its evaluators must still be those the study ran with.
k4opt refuses changed ones, both in `study check` and when the evaluation starts. That includes the
geometry and the reconstruction files a Key4hep stack brings, so use the stack of the study, which
`k4opt study show DIR --needs` names. Another stack that brings the same files, or another version
of k4opt, only gives a warning. To evaluate other values than the trial's, take `check` out of the
file.

For a sample read from files, the check uses the next events of them: with 200 events and one
inner level, events 400 to 599. Fewer `events` than in the study are refused, because the check would then read
some the study used. If you raise `events`, the files must hold more: `replicate + 1` times as many.

## The directory

The study's own trials are in `trial-NNNNNN/`, and each inner study in `inner/trial-NNNNNN/`,
laid out like any study: `k4opt study show DIR/inner/trial-000002` shows one.
