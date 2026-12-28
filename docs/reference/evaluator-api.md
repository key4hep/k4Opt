# Evaluator API

An evaluator is a Python class that measures a candidate. For a walk-through, see
[Write a performance metric](../guides/write-an-evaluator.md). Everything below is imported from
`k4opt.evaluation`.

```python
from k4opt.evaluation import Collection, Evaluator, Mean, Setting


class CellCount(Evaluator):
    name = "demo.cell_count"
    version = "1"
    stage = "simulation"
    collections = {"hits": Collection("SimCalorimeterHit")}
    metrics = {"ecal.cells": "1"}

    threshold: float = Setting(unit="GeV", min=0)

    def evaluate(self, request):
        cells = [
            len({hit.getCellID() for hit in event.hits if hit.getEnergy() >= self.threshold})
            for event in self.events(request)
        ]
        return {"ecal.cells": Mean(cells)}  # the mean over the events ± its standard error
```

## Class attributes

An evaluator is a subclass of `Evaluator`. Only `name`, `version` and `evaluate` are required. These
attributes are plain data on the class; every other attribute with a type is a
[setting](#settings).

| Attribute | Meaning |
| --- | --- |
| `name` | The measurement's name, such as `calo.photon`. Recorded with every result. |
| `version` | The version of what the metrics mean. Change it when their definition changes. |
| `title` | The measurement in a few words, for people who look for one. |
| `about` | How it measures, in one or two sentences: what is compared, which events are left out. Shown in Studio with the results. |
| `labels` | Group → list of labels, such as `{"Detector": ["ECAL"]}`. What k4OptHub sorts evaluators by; k4opt itself takes any. |
| `required` | `True` for a check that should decide whether a candidate is valid, such as one for overlaps. k4OptHub then shows it with `required: true`; k4opt itself goes by the problem file. |
| `stage` | The stage it reads (`simulation`, `reconstruction`). Omit for an evaluator that reads no stage. |
| `collections` | Role → `Collection(type, default=None)`. The type is an EDM4hep type without `edm4hep::` (`"SimCalorimeterHit"`), or a link (`"Link<ReconstructedParticle,MCParticle>"`). The problem names the collection of each role; a `default` makes that optional. For a combined evaluator, the collections of the stage its roles read. |
| `metrics` | Metric → unit (`"1"` for dimensionless), or `Metric(unit, about="...")` to also say what the metric is. A name holds letters, digits, `.`, `_` and `-`. Every valid result returns all of them, so that all candidates are compared by the same metrics in the same units. |
| `artifacts` | Name → description of the files a valid result returns. |
| `roles` | For combined evaluators: role → `Role(metrics=..., artifacts=..., many=False, stage=None)`. |

`Setting`, `Collection` and `Role` take `about="..."`, what to put there in a few words
(`"Number of layers"`). k4opt repeats it when one is missing or wrong, and k4OptHub shows it.

The `about` of the evaluator and of its metrics are recorded with a study and shown to everyone who
opens it. They are texts for readers: changing one changes no result and needs no new `version`.
Like any other change of the evaluator's file, a new text cannot come between a study and its `--resume`.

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
```

| Part | Meaning |
| --- | --- |
| type | `bool`, `int`, `float`, `str`, `Literal[...]`, or, with `T` one of these, `tuple[T, ...]` for a list, `Mapping[str, T]` or `T \| None`. |
| `unit` | The unit the evaluator gets. The problem writes `{value: 70, unit: keV}`, or `{value: [10, 45.6], unit: GeV}` for a list; a number without its unit is refused. |
| `min`, `max`, `above` | Limits, in `unit`; of each number of a list. `above=0` refuses 0 itself. |
| `about` | What to put there. |

Units: energy `eV`, `keV`, `MeV`, `GeV`, `TeV`; length `um`, `mm`, `cm`, `m`; angle `mrad`, `rad`,
`deg`; time `ps`, `ns`, `us`, `ms`, `s`.

A subclass has the settings of its base. To change one that has a unit or limits, write the whole
`Setting(...)` again.

k4opt checks the settings before anything runs. A study whose parameter would go beyond a limit does
not start. Limits are compared after the conversion to `unit`, so a value exactly at a limit may be
refused if it was given in another unit: π/6 rad is 29.999999999999996 deg.

## Methods

| Method | Meaning |
| --- | --- |
| `evaluate(self, request)` | Required. Returns a result (below). |
| `check(self, request)` | Optional, for what types and limits cannot say, such as one setting that must be below another. Called before anything of a candidate runs. Call `self.reject("why")` to reject a candidate it cannot measure; raise `EvaluationContractError` for a mistake in the problem. Must be cheap: no files, no physics. |
| `extra_metrics(self)` | Optional: more `{metric: unit}`, for metric names that depend on settings (a resolution at each listed energy). It may not read a setting that a parameter sets: all candidates must have the same metrics. |

An evaluator has no `__init__`: k4opt creates it with its settings. Prepare what you need in
`evaluate`, in local variables: nothing can be stored on `self`.

Every evaluation gets a new instance, but one process runs many of them, one after another. So create
the lists you fill in `evaluate`, not on the class or in the module, where the values of one candidate
would count for the next. k4opt stops a study whose evaluator changes a list, dict or set of its class.
It does not check numbers or other objects on the class, such as histograms, nor
long NumPy arrays inside a list or dict, nor the module's own variables.

If the evaluator draws random numbers, seed them from `request.seed`, so that the study gives the same
values again. For a combined evaluator, one that reads no stage, or a stage given as a file, it is
`None`, with which most generators give other values each time: use a fixed number there.

Helpers of `Evaluator`:

| Helper | Meaning |
| --- | --- |
| `self.events(request)` | Iterates over the events of the stage's file; each event has the declared collections as attributes (`event.hits`), all from that event. In a combined evaluator, `self.events(request, item)` for an item of a role that reads a stage. |
| `self.invalid("why", result)` | Ends the evaluation as `invalid`: it ran, but the candidate gives no usable measurement. `result` is optional: whatever `evaluate` could have returned, kept for you to look at. |
| `self.fail("why")` | Ends the evaluation as `failed`: something went wrong (a bad file, an unexpected event). |

## The request

`EvaluationRequest` fields:

| Field | Meaning |
| --- | --- |
| `collections` | Role → collection name. |
| `inputs` | Stage → path of its output (`inputs["simulation"]`), and `inputs["geometry"]`, the candidate's compact file. |
| `workdir` | A directory to write artifacts in. |
| `events`, `seed` | The events and seed of the stage it reads; `seed` is `None` if it reads none, or a stage given as a file. |
| `properties` | The sample's `properties`. |
| `roles` | For combined evaluators: role → tuple of `RoleInput` (`sample`, `measurements`, `artifacts`, `events`, `seed`, `settings`). `sample`, `events` and `seed` are `None` for an evaluator that measures the candidate. |
| `data` | Name → path of the `data` files the problem gives it. |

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
    artifacts={"histogram": request.workdir / "histogram.json"},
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
