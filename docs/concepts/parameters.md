# Parameters and bindings

A **parameter** is a scientific quantity of the design: the ECAL cell size, the absorber
inclination, a particle-flow threshold. It has a type (`continuous`, `integer`, `categorical`), a
unit, and optionally a reference value (`default`).

A parameter's **bindings** (`targets`) say which software settings receive its value. The name of
the parameter and the names of its targets belong to different software, and k4Opt never relates
them by spelling:

```yaml
parameters:
  ecal_cell_size:               # the quantity, as studies and results call it
    type: continuous
    unit: mm
    default: geometry
    targets:
      geometry: ECal_cell_size  # the DD4hep constant
      evaluators:
        readout: cell_size      # a setting of the evaluator that counts readout channels
```

Here one quantity sets two places that must agree: the geometry's cells and the cell size a
channel-count model assumes. Writing it once keeps them consistent for every candidate.

A parameter can be bound to:

| Target | Example |
| --- | --- |
| geometry constants and attributes | `ECal_cell_size`, `InnerTrackerBarrel.layer[id=1].rphi_layout.nphi` |
| simulation options | `physics.rangecut` |
| reconstruction options and properties | `cms`, `MyDDMarlinPandora_10ns.Parameters[ECalMipThreshold]` |
| values in reconstruction XML files | Pandora's `ConeApproachMaxSeparation` |
| evaluator settings | the threshold above which a cell counts as fired |

Binding a parameter to an evaluator setting makes the analysis part of the design: a cell
threshold can be optimized together with the cell size.

## What is not a parameter

Values that hold for every candidate are part of the problem, not parameters: a ddsim option
written in the sample, or a value written into the geometry with `geometry.set` or
`geometry.changes`. The value may be an expression that takes the parameters into account, such as
the number of absorber plates that fits a given inclination. These choices define which family of
designs the study explores, so explain them: `geometry.changes` takes a title and a description for
each.

Search ranges are not part of the parameter either: they are the study's, so that different
studies can search different regions of the same problem.

Full syntax: [Problem file](../reference/problem.md#parameters).
