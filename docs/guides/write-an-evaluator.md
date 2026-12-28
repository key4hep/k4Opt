# Write a performance metric

An evaluator measures a candidate: it reads the events of a stage and returns metrics with units
and uncertainties. This guide writes one from scratch: the share of a photon's ECAL energy that
lands in its most energetic cell, a simple measure of how concentrated the shower core looks to
the readout.

## The class

```python title="examples/workspace/evaluators/hottest_cell.py"
--8<-- "examples/workspace/evaluators/hottest_cell.py:7:"
```

- `events = Events("simulation", hits=...)` is what it reads: the simulated events of a sample, and
  of each event the hits. k4opt runs the simulation first; the evaluator never starts ddsim itself.
  The problem says what the collection of hits is called, so the same code serves other detectors.
- `metrics` declares each metric with its unit (`"1"` for a ratio). A study can only optimize
  or limit declared metrics, and every value is recorded with this unit.
- `for event in self.events` gives one event at a time, with each declared collection as an
  attribute (`event.hits`).
- `Mean(...)` reports the mean of one number per event, with the standard error of the mean.
  `Efficiency(...)` does the same for a list of `True` and `False` (did this event pass?). Return a
  plain number for a quantity without an uncertainty, and `Value(number, uncertainty)` for one with
  an uncertainty of your own.
- A valid result holds every declared metric. Return anything else that is worth recording as a
  [diagnostic](../reference/evaluator-api.md#diagnostics).
- `self.invalid("...")` says the candidate gives no usable measurement; `self.fail("...")` says
  something went wrong. Never return a made-up value such as 0.

## Bind it in the problem

```yaml title="examples/workspace/problems/cld-ecal-hottest-cell.yaml (excerpt)"
evaluators:
  calo.hottest_cell:
    implementation: evaluators/hottest_cell.py:HottestCell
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
evaluator:   calo.hottest_cell on gamma_10gev: valid
metric:      ecal_barrel.hottest_cell_fraction = 0.037326 ± 0.000537099 [1]
```

| Cell size | Share of the energy in the hottest cell |
| ---: | ---: |
| 5.1 mm | 0.0373 ± 0.0005 |
| 20 mm | 0.0626 ± 0.0009 |

<small>200 photons of 10 GeV each, Key4hep nightly of 2026-12-22; about 2 minutes per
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
  - {evaluator: calo.hottest_cell, metric: ecal_barrel.hottest_cell_fraction, direction: maximize}
```

## Settings

To make a value configurable, give the class an attribute with a type. One without a default must be
given in the problem. A setting with a unit is written there with its unit, and the evaluator gets
the number in its own unit:

```python
from k4opt.evaluation import Setting

class CellCount(Evaluator):
    ...
    # in the problem: threshold: {value: 70, unit: keV}
    threshold: float = Setting(unit="GeV", min=0)
    layers: int = 40  # 40 unless the problem gives another

    def evaluate(self):
        ...  # self.threshold is 7e-05
```

`min`, `max` and `above` are limits, checked before anything runs.

A parameter can be bound to a setting, so a threshold can be optimized with the geometry
([Parameters and bindings](../concepts/parameters.md)).

## Describe it for others

What the numbers mean in words goes into a Markdown file of the same name beside the Python file. It is
optional. Studio shows its first paragraph and the lines of the metrics with your study:

```markdown title="examples/workspace/evaluators/hottest_cell.md"
--8<-- "examples/workspace/evaluators/hottest_cell.md"
```

You can change it at any time: it is no part of the measurement, so a study still resumes. A name the
class does not have gives a warning when a study starts. The reference lists
[what it can hold](../reference/evaluator-api.md#description).

See what others will see of it, with its units, limits and defaults:

```bash
k4opt evaluator show examples/workspace/evaluators/hottest_cell.py:HottestCell
```

## Files it reads

If the evaluator needs a calibration, a lookup table or a trained model, make the file a setting of
the type `Path`:

```python
from pathlib import Path

class Energy(Evaluator):
    calibration: Path

    def evaluate(self):
        calibration = json.loads(self.calibration.read_text())
        ...
```

The problem names the file, relative to the workspace root:

```yaml
evaluators:
  calo.energy:
    implementation: evaluators/energy.py:Energy
    collections: {hits: ECalBarrelCollection}
    settings: {calibration: calibration/ecal.json}
```

The study records the content of the file, so all its trials are measured with one calibration. A
file of the workspace is copied when the study starts. If a file from elsewhere changes, the study
stops and is not resumed.

Only a file you name is certain to be watched. k4opt also notices most files you open in Python
without naming them, and treats them the same way, and the Python modules you import, from
wherever they are, compiled ones (`.so`) too. It cannot see a file that a C++ library (ROOT,
ONNX Runtime) or a program you start opens itself.

Write everything the evaluator makes to `self.workdir`, also the output of programs it starts.
Do not update a file that the evaluator also reads, such as a table beside its code: the result of a
trial would depend on the trials before it, so k4opt stops the study. If you need a cache that
outlives a trial, keep it below `~/.cache`, which k4opt does not watch.

## Test it

Test an evaluator on inputs with a known answer, including the cases where it must report
`invalid` or `failed`. For an evaluator that returns uncertainties, check on many toy samples that
they cover the true value as often as they should.

`measure` calls an evaluator without a problem or a simulation. Make up the events, here in a test to
run in the workspace root:

```python
from types import SimpleNamespace
from k4opt.evaluation import Event, load_evaluator, measure

HottestCell = load_evaluator("evaluators/hottest_cell.py:HottestCell")

def hit(energy):
    return SimpleNamespace(getEnergy=lambda: energy)

def test_the_hottest_of_two_cells():
    result = measure(HottestCell, inputs={"events": [Event(hits=[hit(3), hit(1)])]})
    assert result["ecal_barrel.hottest_cell_fraction"].value == 0.75
```

or give a file, `inputs={"events": "photons.edm4hep.root"}`, with
`collections={"hits": "ECalBarrelCollection"}`. [All it takes](../reference/evaluator-api.md#measure)
is in the reference; the tests of
[`calo.photon`](https://github.com/key4hep/k4Opt/blob/main/tests/unit/examples/test_calo_photon.py)
are a larger example.

Everything an evaluator can declare and receive: [Evaluator API](../reference/evaluator-api.md).
A larger example, reading reconstructed particles and their truth links:
[`evaluators/pfo_pi0.py`](https://github.com/key4hep/k4Opt/blob/main/examples/workspace/evaluators/pfo_pi0.py).
