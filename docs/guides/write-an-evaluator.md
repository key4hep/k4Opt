# Write a performance metric

An evaluator measures a candidate: it reads the events of a stage and returns metrics with units
and uncertainties. This guide writes one from scratch: the share of a photon's ECAL energy that
lands in its most energetic cell, a simple measure of how concentrated the shower core looks to
the readout.

## The class

```python title="examples/workspace/evaluators/hottest_cell.py"
--8<-- "examples/workspace/evaluators/hottest_cell.py:8:"
```

- `name` and `version` identify the measurement. Change the version when the definition of a
  metric changes, so that results of the two definitions are never mixed up.
- `stage = "simulation"`: k4opt runs the simulation of each sample first and hands over its
  output. The evaluator never starts ddsim itself.
- `collections` declares the EDM4hep collections it reads, by role and type. Which collection
  fills a role is the problem's choice, so the same code serves other detectors.
- `metrics` declares each metric with its unit (`"1"` for a ratio). A study can only optimize
  declared metrics, and every value is recorded with this unit.
- `self.events(request)` yields one event at a time, with each declared collection as an
  attribute.
- Returning a **list** of per-event values makes k4opt report their mean with the standard error
  of the mean. A list of `True` and `False` (did this event pass?) becomes an efficiency. Return a
  number for a quantity that is not an average.
- `self.invalid("...")` says the candidate gives no usable measurement; `self.fail("...")` says
  something went wrong. Never return a made-up value such as 0.

## Bind it in the problem

```yaml title="examples/workspace/problems/cld-ecal-hottest-cell.yaml (excerpt)"
evaluators:
  calo.hottest_cell:
    implementation: evaluators/hottest_cell.py:HottestCell
    stage: simulation
    collections: {hits: ECalBarrelCollection}
```

`implementation` is relative to the [workspace root](../reference/workspaces.md). The key,
`calo.hottest_cell`, is how studies and records refer to this measurement.

## Try it on one candidate

A study without `optimization` evaluates a single candidate:

```yaml title="examples/workspace/studies/hottest-cell-check.yaml"
--8<-- "examples/workspace/studies/hottest-cell-check.yaml:5:"
```

```bash
k4opt evaluate examples/workspace/studies/hottest-cell-check.yaml --output runs/hottest-cell-5mm
k4opt evaluate examples/workspace/studies/hottest-cell-check.yaml --param ecal_cell_size=20 --output runs/hottest-cell-20mm
```

```text
status:      valid
evaluator:   calo.hottest_cell 1 on gamma_10gev: valid
metric:      simulation/ecal_barrel.hottest_cell_fraction = 0.0380733 +- 0.000756596 [1]
```

| Cell size | Share of the energy in the hottest cell |
| ---: | ---: |
| 5.1 mm | 0.0381 ± 0.0008 |
| 20 mm | 0.0636 ± 0.0011 |

<small>200 photons of 10 GeV each, Key4hep nightly of 2026-12-04; about 3.5 minutes per
candidate.</small>

Use `--dry-run` instead of `--output` to check the evaluator's settings and collections without
simulating anything. To try an evaluator on events you already have, give them as the
simulation's output: `--input gamma_10gev/simulation=events.edm4hep.root`. The file must hold
as many events as the study evaluates of the sample; the summary records that it was not made
with the candidate's geometry, and claims no seed for it.

## Use it in a study

Its metric is now available to any study of the problem:

```yaml
objectives:
  - {evaluator: calo.hottest_cell, stage: simulation, metric: ecal_barrel.hottest_cell_fraction, direction: maximize}
```

## Settings

To make a value configurable, declare it as a setting. A setting with a unit is a `Quantity`; the
problem writes it with its unit, and the evaluator receives a number in the declared unit:

```python
from k4opt.evaluation import Quantity

settings = {"threshold": Quantity("GeV")}  # required; in the problem: {value: 70, unit: keV}
...
threshold = request.settings["threshold"]  # 7e-05
```

A parameter can be bound to a setting, so a threshold can be optimized with the geometry
([Parameters and bindings](../concepts/parameters.md)).

## Test it

Test an evaluator on inputs with a known answer, including the cases where it must report
`invalid` or `failed`. For an evaluator that returns uncertainties, check on many toy samples that
they cover the true value as often as they should. The tests of
[`calo.photon`](https://github.com/key4hep/k4Opt/blob/main/tests/unit/examples/test_calo_photon.py)
show how to feed an evaluator events without running a simulation.

Everything an evaluator can declare and receive: [Evaluator API](../reference/evaluator-api.md).
A larger example, reading reconstructed particles and their truth links:
[`evaluators/pfo_pi0.py`](https://github.com/key4hep/k4Opt/blob/main/examples/workspace/evaluators/pfo_pi0.py).
