# Strategy API

Everything is imported from `k4opt`. [Search for the best design](../guides/search.md#write-your-own-strategy) shows an
example.

A strategy is a class that derives from `Strategy`, with one method:

| `propose(self)` | |
| --- | --- |
| returns `{parameter: value}` | The next candidate, with a value for each parameter. |
| returns `None` | Waits until one of the running candidates has ended, and is asked again. |
| raises `Stop` | The search is finished, for good: it is not asked again, not even after `--repeat-failed`. |

## What it says of itself

| Attribute | Meaning |
| --- | --- |
| `NAME: TYPE = Setting(...)`, or `NAME: TYPE = DEFAULT` | What a study can choose under `with`, as [in a measurement](measurement-api.md#what-a-class-declares). |
| `constraints = True` | It can handle constraints, and the `min` or `max` of a formula, which are constraints too, at every level of a search. |
| `several_objectives = True` | It can handle more than one objective. |
| `discrete = True` | It can handle lists of values, and ranges with a `step`. |

A study that needs what the class does not say is refused.

## What it knows

| | |
| --- | --- |
| `self.parameters` | By name, a `Range` with `unit`, `min`, `max` and `step`, or for a list a `Choice` with `unit` and `values`. |
| `self.trials` | The candidates that ended, in this order. |
| `self.running` | Those that are measured now. |
| `self.rng` | Random numbers of numpy, others for each proposal, and the same when a search goes on. They follow from the `seed` of the strategy in the study, or else of the study. |
| `self.limit_sizes` | The size of each limit, in the order of `violations`: divided by it, several can be compared. |

Each entry of `self.trials` and `self.running` is a `Trial`:

| | |
| --- | --- |
| `candidate` | `{parameter: value}`, numbers in the unit of the parameter, texts or booleans: each a `Number`. |
| `state` | `running`, `complete`, `infeasible`, `invalid`, `inconclusive` or `failed`: a `State`. |
| `objectives` | The values, in the order of the study. **Smaller is always better**, so one to be maximized has its sign changed. Empty if there are none. |
| `uncertainties` | One for each objective, or `None`. |
| `violations` | How far each constraint is missed, in its unit: above 0 it is violated. First the constraints of the study, with one number for each point of `at: every`, then the limits of formulas. |

An `infeasible` candidate was measured and has everything. One that is beyond the limit of a formula is `invalid` and has
only the `violations` of formulas.

## Rules

- The object is made anew for each proposal, so keep nothing in it. Everything follows from the trials.
- Each proposal counts as a trial, a repeated one too. It is not measured again.
- A range includes both ends. A value outside, or between two steps, stops the study.
- Returning `None` while nothing runs is an error.

## Built in

`optuna` and `grid` in a study are the classes `TPE` of `k4opt.strategy.tpe` and `Grid` of `k4opt.strategy`, which
proposes every combination of the values, the last parameter first. `optuna` works with Optuna 4.4, which the Key4hep
stack brings, and with Optuna 5; `k4opt check` says how to install it where there is none.

## In a test

```python
from k4opt import Range, Trial
from strategies.compass import Compass

parameters = {"x": Range("mm", 0, 10)}
trials = []
for _ in range(10):
    candidate = Compass(parameters, trials).propose()
    trials.append(Trial(candidate, "complete", objectives=((candidate["x"] - 3) ** 2,)))
```
