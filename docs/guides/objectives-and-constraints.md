# Several objectives and constraints

Detector design is about trade-offs: resolution against channel count, efficiency against cost.
k4Opt keeps them as trade-offs instead of folding them into one number.

## Several objectives

List more than one objective, each with a direction:

```yaml
objectives:
  - {stage: simulation, metric: ecal_barrel.angular_residual, direction: minimize}
  - {stage: simulation, metric: ecal_barrel.fired_cells, direction: minimize}
```

The result is the **Pareto front**: the feasible candidates that no other candidate dominates. One
candidate dominates another if it is at least as good in every objective and strictly better in
at least one. `k4opt study show` lists it. Objectives are never weighted or combined, and their
order has no meaning. Choosing a point on the front is a physics decision k4opt leaves to you.

The front is decided on the measured central values. Two candidates whose values differ by less
than their uncertainties may both be on it, or one may hide the other by chance: look at the
uncertainties before reading a ranking from it.

## Constraints

A constraint is a requirement a candidate must meet to count:

```yaml title="examples/workspace/studies/cld-pi0-cost.yaml"
--8<-- "examples/workspace/studies/cld-pi0-cost.yaml"
```

This asks for the fewest readout channels such that at least 70 % of π⁰s have both photons
reconstructed. A candidate that violates a limit is *infeasible*: it is recorded with its values,
but it is never on the Pareto front, and the optimizer is told by how much it missed.

- `min` and `max` are inclusive; give the `unit` of the metric.
- The limit is applied to the central value; the uncertainty does not enter. Near a limit, use
  enough events that the uncertainty is small compared with the margin, or check the final
  candidates on more events.
- With constraints on two or more metrics, give each a `scale`: the size of a violation that
  matters, in the metric's unit. It sets how violations of different metrics are weighed against
  each other while the optimizer searches.

```yaml
constraints:
  - {stage: simulation, metric: ecal_barrel.angular_residual, max: 1.0, unit: mrad, scale: 0.2}
  - {evaluator: readout, stage: geometry, metric: ecal_barrel.channels, max: 5.0e+7, unit: "1", scale: 1.0e+6}
```

## Metrics that only inform

An evaluator may return metrics that no objective or constraint names. They are recorded with
every trial and shown by `k4opt study trial`, and a custom strategy can use them, but they never
decide a candidate's status. The same holds for evaluators that no objective reads: they are
*diagnostics*. Mark an evaluator `required: true` when its failure must make a candidate invalid.
