# Evaluator API

An evaluator is a Python class that measures a candidate. For a walk-through, see
[Write a performance metric](../guides/write-an-evaluator.md). Everything below is imported from
`k4opt.evaluation`.

```python
from k4opt.evaluation import Collection, Evaluator, Quantity


class CellCount(Evaluator):
    name = "demo.cell_count"
    version = "1"
    stage = "simulation"
    collections = {"hits": Collection("SimCalorimeterHit")}
    settings = {"threshold": Quantity("GeV")}
    metrics = {"ecal.cells": "1"}

    def evaluate(self, request):
        threshold = request.settings["threshold"]  # a float, in GeV
        cells = [
            len({hit.getCellID() for hit in event.hits if hit.getEnergy() >= threshold})
            for event in self.events(request)
        ]
        return {"ecal.cells": cells}  # per-event values: mean ± standard error
```

## Class attributes

Only `name`, `version` and `evaluate` are required. Subclassing `Evaluator` is optional but gives
the helpers below. Attributes must be plain data on the class.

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
| `settings` | Key → a type (`str`, `int`, `float`, `bool`, `list`, `dict`) for a required setting, a default value for an optional one, or `Quantity(unit, default=...)` for a number with a unit. `Setting(type or default, about="...")` also says what it is. |
| `metrics` | Metric → unit (`"1"` for dimensionless), or `Metric(unit, about="...")` to also say what the metric is. A name holds letters, digits, `.`, `_` and `-`. Every metric that a study optimizes or limits must be here, so that all candidates are compared in one unit. |
| `artifacts` | Name → description of the files a valid result returns. |
| `roles` | For combined evaluators: role → `Role(metrics=..., artifacts=..., many=False, stage=None)`. |

`Setting`, `Quantity`, `Collection` and `Role` take `about="..."`, what to put there in a few words
(`"Number of layers"`). k4opt repeats it when one is missing or wrong, and k4OptHub shows it.

The `about` of the evaluator and of its metrics are recorded with a study and shown to everyone who
opens it. They are texts for readers: changing one changes no result and needs no new `version`.
Like any other change of the evaluator's file, a new text cannot come between a study and its `--resume`.

A `Quantity` setting is written `{value: 70, unit: keV}` in the problem and arrives as a float in
the declared unit. Units: energy `eV`, `keV`, `MeV`, `GeV`, `TeV`; length `um`, `mm`, `cm`, `m`. A bare number is refused.

## Methods

| Method | Meaning |
| --- | --- |
| `evaluate(self, request)` | Required. Returns a result (below). |
| `check(cls, request)` | Optional classmethod, called before anything of a candidate runs. Call `cls.reject("why")` to reject a candidate it cannot measure; raise `EvaluationContractError` for a mistake in the problem. Must be cheap: no files, no physics. |
| `metrics_for(cls, settings)` | Optional classmethod: more `{metric: unit}`, for metric names that depend on settings (a resolution at each listed energy). It may not read a setting that a parameter sets: all candidates must have the same metrics. |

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
| `self.invalid("why")` | Ends the evaluation as `invalid`: it ran, but the candidate gives no usable measurement. |
| `self.fail("why")` | Ends the evaluation as `failed`: something went wrong (a bad file, an unexpected event). |

## The request

`EvaluationRequest` fields:

| Field | Meaning |
| --- | --- |
| `settings` | The settings, with defaults filled in and quantities converted. Parameters reach an evaluator only through settings. |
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

Return either a mapping or an `EvaluationResult`:

```python
return {
    "ecal.cells": [212, 198, 220],         # a list: mean ± standard error
    "ecal.found": [True, False, True],     # True or False: the fraction ± its uncertainty
    "ecal.channels": 91_500_000,           # a number: itself
}
```

For a value with an uncertainty of your own, return a `Measurement`. A pair `(0.95, 0.01)` would be
averaged as the values of two events:

```python
from k4opt.evaluation import EvaluationResult, Measurement

return EvaluationResult.valid(
    [Measurement("ecal.response", 0.95, unit="1", uncertainty=0.01)],
    artifacts={"histogram": request.workdir / "histogram.json"},
)
```

| Status | Meaning |
| --- | --- |
| `valid` | The measurement is usable. |
| `invalid` | It ran, but the candidate gives no usable measurement (`EvaluationResult.invalid("why")`, `self.invalid`). |
| `failed` | Something went wrong (`EvaluationResult.failed("why")`, `self.fail`). |
| `blocked` | Set by k4opt when something the evaluator reads did not succeed. |

A list of per-event values becomes its unweighted mean with the standard error of the mean
(`s/√N`); weighted events need the evaluator's own estimate. A list of `True` and `False` becomes
an efficiency: the fraction that is `True`, with the standard deviation of the efficiencies these
counts allow ([Ullrich and Xu](https://arxiv.org/abs/physics/0701199)). It is close to
`√(p(1−p)/N)`, but not zero when every event passes, or none. An uncertainty left out means *not
provided*, not zero. A missing measurement is absent, never replaced by 0 or infinity.
