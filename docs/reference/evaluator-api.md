# Evaluator API

An evaluator is a Python class that measures a candidate. For a walk-through, see
[Write a performance metric](../guides/write-an-evaluator.md). Everything below is imported from
`k4opt.evaluation`.

```python
from k4opt.evaluation import Evaluator, Events, Mean, Setting


class CellCount(Evaluator):
    name = "demo.cell_count"
    version = "1"
    events = Events("simulation", hits="SimCalorimeterHit")
    metrics = {"ecal.cells": "1"}

    threshold: float = Setting(unit="GeV", min=0)

    def evaluate(self):
        cells = [
            len({hit.getCellID() for hit in event.hits if hit.getEnergy() >= self.threshold})
            for event in self.events
        ]
        return {"ecal.cells": Mean(cells)}  # the mean over the events ± its standard error
```

## Class attributes

An evaluator is a subclass of `Evaluator`. Only `name`, `version` and `evaluate` are required. These
attributes are plain data on the class. What it reads are its [inputs](#inputs), and every other
attribute with a type is a [setting](#settings).

| Attribute | Meaning |
| --- | --- |
| `name` | The measurement's name, such as `calo.photon`. Recorded with every result. |
| `version` | The version of what the metrics mean. Change it when their definition changes. |
| `required` | `True` for a check that should decide whether a candidate is valid, such as one for overlaps. k4OptHub then shows it with `required: true`; k4opt itself goes by the problem file. |
| `metrics` | Metric → unit (`"1"` for dimensionless). A name holds letters, digits, `.`, `_` and `-`. Every valid result returns all of them, so that all candidates are compared by the same metrics in the same units. |
| `artifacts` | The names of the files a valid result returns, such as `("histogram",)`. |

What these are in words goes into a [description](#description) beside the class.

## Inputs

An input is an attribute that says what the evaluator reads. In `evaluate`, it is what was read:

```python
events = Events("simulation", hits="SimCalorimeterHit")  # self.events: the events of a sample
energies = Events("simulation", many=True, hits="SimCalorimeterHit")  # several samples
signal = Results(metrics={"efficiency": "1"}, artifacts=("histogram",))  # another evaluator
geometry = Geometry()  # self.geometry: the path of the candidate's compact file
```

| Input | Meaning |
| --- | --- |
| `Events(stage, many=False, **collections)` | The events of a stage (`"generation"`, `"simulation"`, `"reconstruction"`). Each collection gets a name and its EDM4hep type without `edm4hep::` (`"SimCalorimeterHit"`), or a link (`"Link<ReconstructedParticle,MCParticle>"`). The problem says what the collection is called in its detector. `Collection(type, default="MCParticles")` makes that optional. |
| `Results(metrics={}, artifacts=(), many=False)` | What another evaluator measured. `metrics` gives the unit you expect of each; another unit is refused before anything runs. |
| `Geometry()` | The candidate's compact file. |

With `many=True`, the input is a tuple.

**What an evaluator measures follows from its inputs.** If `Events` of one sample is all it reads
(besides `Geometry`), it measures each sample on its own. Otherwise it measures the candidate, and the
problem says under [`inputs:`](problem.md#evaluators) what each input reads
([Combine samples](../guides/combine-samples.md)).

| `Events` give | Meaning |
| --- | --- |
| `for event in self.events` | One event at a time, with its collections as attributes (`event.hits`), all from that event. |
| `.path` | The file. |
| `.name` | The sample's name. |
| `.count`, `.seed` | The number of events and the seed of the stage. `None` where k4opt does not know it, such as the seed of a file the problem gives. |
| `.properties` | The sample's `properties`, such as a cross section. |
| `.collections` | Name → the collection's name in this detector. |

| `Results` give | Meaning |
| --- | --- |
| `self.signal["efficiency"]` | A declared metric, with `.value`, `.uncertainty` and `.unit`. |
| `.artifacts["histogram"]` | The path of a declared file. |
| `.evaluator`, `.sample`, `.label` | Who measured it, and which sample (`None`: the candidate). |
| `.settings` | The settings it was measured with. |
| `.count`, `.seed`, `.properties` | Of the sample it measured. |

## Settings

A setting is an attribute with a type. Without a default, the problem or a parameter must give it.
In the evaluator, `self.threshold` is its value. It cannot be changed there. Use it only in methods:
outside them, as in `window = 2 * cut`, `cut` is always the default.

```python
threshold: float = Setting(unit="GeV", min=0)  # required, with a unit
layers: int = 11  # 11 unless the problem gives another
mode: Literal["fast", "full"] = "fast"
energies: tuple[float, ...] = Setting((10.0, 45.6), unit="GeV", above=0)
cut: float | None = None
calibration: Path  # a file or a directory
```

| Part | Meaning |
| --- | --- |
| type | `bool`, `int`, `float`, `str`, `Literal[...]`, or, with `T` one of these, `tuple[T, ...]` for a list, `Mapping[str, T]` or `T \| None`. `Path` or `Path \| None` for a file or a directory. |
| `unit` | The unit the evaluator gets. The problem writes `{value: 70, unit: keV}`, or `{value: [10, 45.6], unit: GeV}` for a list; a number without its unit is refused. |
| `min`, `max`, `above` | Limits, in `unit`; of each number of a list. `above=0` refuses 0 itself. |

Units: energy `eV`, `keV`, `MeV`, `GeV`, `TeV`; length `um`, `mm`, `cm`, `m`; angle `mrad`, `rad`,
`deg`; time `ps`, `ns`, `us`, `ms`, `s`.

A `Path` is written relative to the workspace root, also as a default (`Path("calibration.json")`), or
absolute; `self.calibration` is absolute. k4opt identifies the file by its content. No parameter can
set it.

A subclass has the settings of its base. To change one that has a unit or limits, write the whole
`Setting(...)` again.

k4opt checks the settings before anything runs. A study whose parameter would go beyond a limit does
not start. Limits are compared after the conversion to `unit`, so a value exactly at a limit may be
refused if it was given in another unit: π/6 rad is 29.999999999999996 deg.

## Methods

| Method | Meaning |
| --- | --- |
| `evaluate(self)` | Required. Returns a result (below). |
| `check(self)` | Optional, for what types and limits cannot say, such as one setting that must be below another. Called before anything of a candidate runs. Call `self.reject("why")` to reject a candidate it cannot measure; raise `EvaluationContractError` for a mistake in the problem. Must be cheap: it has the settings, and the names, numbers of events, seeds and properties of the inputs, but no files or values yet. |
| `extra_metrics(self)` | Optional: more `{metric: unit}`, for metric names that depend on settings (a resolution at each listed energy). It may not read a setting that a parameter sets: all candidates must have the same metrics. |

An evaluator has no `__init__`: k4opt creates it with its settings. Prepare what you need in
`evaluate`, in local variables: nothing can be stored on `self`.

Every evaluation gets a new instance, but one process runs many of them, one after another. So create
the lists you fill in `evaluate`, not on the class or in the module, where the values of one candidate
would count for the next. k4opt stops a study whose evaluator changes a list, dict or set of its class.
It does not check numbers or other objects on the class, such as histograms, nor
long NumPy arrays inside a list or dict, nor the module's own variables.

If the evaluator draws random numbers, seed them from `self.seed`, so that the study gives the same
values again.

What `self` offers besides inputs and settings:

| Helper | Meaning |
| --- | --- |
| `self.workdir` | The directory to write files in; only in `evaluate`. |
| `self.seed` | The seed of the sample it measures; 0 if it measures the candidate, or the problem gives the file. |
| `self.invalid("why", result)` | Ends the evaluation as `invalid`: it ran, but the candidate gives no usable measurement. `result` is optional: whatever `evaluate` could have returned, kept for you to look at. |
| `self.fail("why")` | Ends the evaluation as `failed`: something went wrong (a bad file, an unexpected event). |

To read files directly: `read_events`, `read_collection`, `available_collections` and
`count_events` (all in `k4opt.evaluation`).

## The result

Return a value for each declared metric:

```python
return {
    "ecal.cells": Mean(cells),             # one number per event
    "ecal.found": Efficiency(found),       # True or False per event
    "ecal.response": Value(0.95, 0.01),    # a number with your own uncertainty
    "ecal.channels": 91_500_000,           # a number without an uncertainty
}
```

| Value | Meaning |
| --- | --- |
| `Mean(values)` | The unweighted mean, with its standard error `s/√N`. A single value has no uncertainty. Weighted events need a `Value` with your own estimate. |
| `Efficiency(passed)` | The fraction that is `True`, for a metric with the unit `"1"`, with the standard deviation of the efficiencies these counts allow (a Beta distribution with a flat prior, see [Casadei, JINST 7 (2012) P08021](https://arxiv.org/abs/0908.0130)). It is close to `√(p(1−p)/N)`, but not zero when every event passes, or none. |
| `Value(value, uncertainty)` | Your own estimate. |
| a number | No uncertainty is stated, which does not mean that it is zero. |

ROOT's `TEfficiency` gives a Clopper-Pearson interval by default, with different uncertainties up and
down. k4opt records one symmetric uncertainty, so the two differ when nearly all events pass, or nearly
none: for 199 of 200, k4opt gives 0.995 ± 0.007 and ROOT 0.995 −0.011 +0.004.

A plain list is refused, because k4opt cannot know how to combine it. If a `Mean` or `Efficiency` has
no events, the result is `invalid`. A `valid` result needs every declared metric, and a name that is
not declared is refused. The unit always comes from `metrics`.

### Diagnostics

Return a `Result` to record more than the metrics, or to return files:

```python
return Result(
    {"ecal.cells": Mean(cells)},
    diagnostics={"energy_layer_1": Mean(energies, unit="GeV"), "fit_chi2": Value(9.5, unit="1")},
    artifacts={"histogram": self.workdir / "histogram.json"},
)
```

A diagnostic is any other `Value`, `Mean` or `Efficiency`. A `Value` and a `Mean` need their `unit`
here, `"1"` if there is none. Diagnostics may differ from candidate to candidate, such as one value
for each layer. They are saved in the record of the trial, but cannot be an objective, a limit or the
input of another evaluator.

### Status

| Status | Meaning |
| --- | --- |
| `valid` | The measurement is usable. |
| `invalid` | It ran, but the candidate gives no usable measurement (`self.invalid`). |
| `failed` | Something went wrong (`self.fail`). |
| `blocked` | Set by k4opt when something the evaluator reads did not succeed. |

`self.invalid` and `self.fail` also end the evaluation inside a `try` with `except Exception`, such as
one around a fit. Never return a made-up value such as 0 instead.

## `measure`

Calls an evaluator in a test or a notebook, without a problem file:

```python
result = measure(HottestCell, inputs={"events": "photons.edm4hep.root"}, collections={"hits": "ECalBarrelCollection"})
result.status, result["ecal_barrel.hottest_cell_fraction"].value
```

| Argument | Value |
| --- | --- |
| `inputs` | Each input by name. `Events`: a file or a list of `Event(hits=[...])`, with exactly the collections the class declares, `particles=[]` for an empty one. `Results`: what the other evaluator returns, such as `{"width": Value(4.1, 0.2)}`, or what `measure` gave for it. `Geometry`: the compact file. With `many=True`: a mapping of a name to each, `{"gamma_1gev": "low.root", "gamma_10gev": "high.root"}`; for `Results`, `"gamma_1gev/calo.photon"` names the sample and the evaluator. |
| `collections`, `settings` | As in a problem. The path of a file is relative to the current directory. A list of events needs no `collections`. |
| `seed`, `workdir` | `self.seed`, and an existing directory as `self.workdir`. |

Settings, `check` and the result are checked as in a study. `self.invalid` and `self.fail` give a
result with that `status` and a `message`; `self.reject` raises `CandidateRejected`. What only
a study knows is missing: the `properties` and `seed` of a sample, its `count` if you give a
file, and the `settings`, `count`, `seed` and `properties` of a result. An input without `many=True`
has its own name as `name` or `evaluator`, and no `sample`.

Two mistakes go unnoticed: a wrong collection name where the evaluator opens the file itself, and an
evaluator that keeps something from one call to the next.

## Description

`energy_resolution.md` describes the evaluator of `energy_resolution.py` in words. The file and every
part of it are optional:

```markdown
---
title: Calorimeter energy resolution
labels: {Detector: [ECAL]}
settings:
  bootstrap: Number of resamplings for the uncertainties
metrics:
  constant_term: c in σ/E = √(a²/E + c²)
  resolution_at_*: σ/E from the fit, at this energy
---
Half of the events calibrate the calorimeter, the other half are measured.

## Applicability
Sampling calorimeters whose readout also records the passive material.
```

| Part | Meaning |
| --- | --- |
| `title` | The measurement in a few words. |
| `labels` | Group → list of labels. What k4OptHub sorts evaluators by. |
| `inputs`, `collections`, `settings`, `metrics`, `diagnostics`, `artifacts` | One line for each name. A trailing `*` covers names that settings make, such as those of `extra_metrics`. |
| first paragraph | How it measures and what it leaves out, in one or two sentences. Studio shows it with the results. |
| `## Applicability` | Which detectors it is for. k4OptHub shows it. |
| the rest | Free: the method, equations, references. |

Types, units, limits and defaults stand in the class alone. The title, the first paragraph and the lines
of the metrics are recorded when a study starts. Changing the file changes no result, needs no new
`version` and does not keep a study from resuming. A mistake in it, such as a name the class does not
have, is a warning when a study starts and an error in k4OptHub.

Put a text in quotes if it holds `: ` or ` #`, or starts with a special character such as `%` or `*`.

If a file holds several evaluators, its description is not used, which is a warning too. Classes whose
name starts with `_`, such as a shared base, do not count.
