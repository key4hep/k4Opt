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
the best by `pi0.resolved` represents that cell size. All thresholds of one cell size share one
simulation: only the reconstruction is repeated.

## The rules

- Each searched parameter belongs to exactly one level.
- Every inner level needs an `objective` that picks its best trial, and `trials` unless it is a
  grid.
- A level without a `strategy` uses the one above it.
- Constraints apply at every level. An inner study without a feasible trial leaves its outer trial
  `unscored`.

## Why the best is evaluated again

The best of several trials on the same events looks better than it is: it is partly selected for
its fluctuations. k4opt therefore evaluates the selected inner candidate once more, **on new
events**, and reports that to the outer level. Every sample must make its own events for this,
so a sample read from an event file is refused in nested studies.

The outer level still picks its best among its candidates, which is optimistic in turn. Check the
final choice on independent events:

```bash
k4opt evaluate examples/workspace/studies/cld-pi0-check.yaml --replicate 3 --output runs/check
```

`--replicate N` uses another set of seeds, derived from the study's seed and `N`; choose `N`
larger than the number of inner levels so that it differs from every set the study used.

## The directory

The study's own trials are in `trial-NNNNNN/`, and each inner study in `inner/trial-NNNNNN/`,
laid out like any study: `k4opt study show DIR/inner/trial-000002` shows one.
