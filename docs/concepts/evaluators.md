# Evaluators and metrics

An **evaluator** turns events into numbers: the angular residual of photons, the fraction of π⁰s
whose photons are reconstructed, the stochastic term of an energy resolution. It is a small
Python class that reads the output of a stage, the geometry or what other evaluators measured (or
nothing, for a cost model computed from the parameters) and returns **metrics**, each with a unit and, where it can, a statistical
uncertainty.

k4Opt has no built-in evaluators: what to measure is the physicist's decision. The one in a new
workspace (`k4opt init`), the examples in `examples/workspace/evaluators/` and the evaluators of
[k4OptHub](../hub/index.md) are starting points.

## What an evaluator does not do

An evaluator never runs ddsim or the reconstruction, never chooses its events, and never sees the
parameter values. k4opt runs the stages, once per sample, and hands the evaluator their output.
Everything else that depends on the candidate reaches the evaluator through its declared
**settings**, which a parameter can be bound to. So an evaluator measures what it is given, the same way for
every candidate, and the same evaluator serves any problem that provides the collections it
reads.

## Which code measured it

A problem gives each evaluator a name and says which class it is. The record of every result keeps
both with a hash of the code, so a result can always be traced to the definition that produced it.
A metric keeps its name when its method improves. Give it another name if it becomes another quantity,
such as an effective RMS instead of the width of a Gaussian core.

## Outcomes

An evaluation is `valid` (its metrics are usable), `invalid` (it ran, but the candidate gives no
usable measurement, such as no photon reaching the calorimeter) or `failed` (something went
wrong). An evaluator never invents a value such as 0 for something it could not measure.

## Several samples at once

A **combined evaluator** reads several samples, or what other evaluators measured on them, and
measures the candidate as a whole: a background rejection from signal and background samples, a resolution
fitted over several energies. It can read other combined evaluators too. See [Combine samples](../guides/combine-samples.md).

## What decides whether a candidate is valid

In a study with `optimization`, the evaluations that an objective or constraint needs decide whether a
candidate is valid: those it reads, and those that these read. The others run and are recorded, but
cannot invalidate a candidate. In a study without it, every evaluation must succeed. Mark an evaluation `required: true` to make it decide without being an
objective, as a geometry-overlap check should.

## Metrics and diagnostics

Every candidate has the same metrics, so a study can compare candidates by them. What only helps to
understand a result, such as the energy in each layer, is a **diagnostic**: it is recorded and shown
in Studio, may differ from candidate to candidate, and cannot be an objective or a constraint.

How to write one: [Write a performance metric](../guides/write-an-evaluator.md).
