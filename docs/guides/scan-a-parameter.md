# Scan a parameter

A scan evaluates a fixed list of values. Use it when you want a curve over a known range, a
comparison of a few designs, or a reference before an optimization. Unlike an optimizer, a scan
proposes the same candidates whatever it measures, so its result does not depend on the order in
which trials end.

## One parameter

```yaml title="examples/workspace/studies/cld-ecal-cell-size-scan.yaml"
--8<-- "examples/workspace/studies/cld-ecal-cell-size-scan.yaml:6:"
```

`strategy: {name: grid}` evaluates every value of every searched parameter. No `trials` is
needed.

| Domain | The grid takes |
| --- | --- |
| `{values: [...]}` | each value, in the order given |
| `{range: [low, high]}` of an integer parameter | every integer from `low` to `high` |
| `{}` of a categorical parameter | every choice |

A continuous parameter needs `values`: a range has no finite set of points.

## Several parameters

The grid is every combination, the last parameter varying fastest. From
[`studies/cld-pi0-grid.yaml`](https://github.com/key4hep/k4Opt/blob/main/examples/workspace/studies/cld-pi0-grid.yaml),
4 cell sizes × 3 Pandora thresholds:

```yaml
optimization:
  parameters:
    ecal_cell_size: {values: [2.5, 5.1, 7.5, 10.0]}
    ecal_mip_threshold: {values: [0.1, 0.5, 1.0]}
  objectives: [...]
  strategy: {name: grid}
```

Only the cell size changes the simulation, so the 12 points need 4 simulations: candidates that
differ only in the reconstruction reuse the same simulated events ([Reuse](../concepts/reuse.md)).
`k4opt explain` prints the grid and, for each task, an upper limit of one run per point (12
simulations here) and the parameters that make it run again.

A grid of more than 10 000 points is refused.

## Hold other parameters

Every parameter the study does not search takes the problem's `default`. To make a value
explicit, or to scan at another value, use `fixed`:

```yaml
fixed: {ecal_mip_threshold: 0.5}
```

## Then

- Plot the scan: [Inspect and compare results](inspect-results.md).
- Let an optimizer search between the points: [Optimize a detector geometry](optimize-geometry.md).
