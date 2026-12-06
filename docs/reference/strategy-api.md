# Strategy API

A strategy proposes the candidates of a study and is told how each trial ended. k4opt does
everything else: it checks each proposal, evaluates it, records it, and resumes the study. For a
walk-through, see [Write a search strategy](../guides/custom-strategy.md). Everything below is
imported from `k4opt.optimization`.

```python
from k4opt.optimization import EXHAUSTED, WAITING, Feedback, Proposal, StudyContext


class MyStrategy:
    def __init__(self, study: StudyContext, *, step: float = 0.25):  # settings, by keyword
        ...

    def propose(self, trial: int) -> Proposal:  # or WAITING, EXHAUSTED
        return Proposal({"ecal_cell_size": 5.0}, {"why": "the middle"})

    def proposed(self, trial: int, proposal: Proposal) -> None:  # remember what was kept
        ...

    def tell(self, trial: int, feedback: Feedback) -> None:  # learn how a trial ended
        ...
```

A study names it with `strategy: {implementation: FILE.py:Class, settings: {...}, seed: N}`. The
settings are the constructor's keyword arguments; an unknown one refuses the study. The file is
executed as ordinary Python: name only code you trust.

## Methods

| Method | Meaning |
| --- | --- |
| `propose(trial)` | Return a `Proposal(values, note)`, `WAITING` (ask again when a trial ends: for batches) or `EXHAUSTED` (nothing more to propose). |
| `proposed(trial, proposal)` | The proposal as the study kept it. Update state here, not in `propose`. |
| `tell(trial, feedback)` | How the trial ended. |
| `checkpoint()`, `restore(state)` | Optional, both or neither: save and restore a JSON state (up to 16 MiB) the calls above cannot rebuild. |

The `note` of a proposal is a JSON object kept with the trial (values and note together at most
64 KiB): put there what cannot be decided again, such as a random draw.

**Resuming.** When a study is resumed, a strategy without `checkpoint` is rebuilt and told every
`proposed` and `tell` call again, in the original order; `propose` is never called again for a
recorded trial. A strategy that decides in `propose` and updates its state only in `proposed` and
`tell` therefore continues exactly where it stopped.

## `StudyContext`

| Field | Meaning |
| --- | --- |
| `study` | The study's id. |
| `seed` | A seed for the strategy's random numbers, derived from the study's strategy seed. |
| `parameters` | The searched parameters: `name`, `kind`, `choices`, `unit`, `title`. |
| `domains` | Name → `Domain` with `range` (low, high) or `values`. |
| `fixed` | The values every trial holds. |
| `objectives` | Each with `label`, `direction`, `title`, in the order of `Feedback.values`. |
| `constraints`, `limits` | The constraints, and the names of their limits (`label:min`, `label:max`). |

## `Feedback`

| Field | Meaning |
| --- | --- |
| `status` | `valid`, `invalid`, `failed`, `rejected`, `malformed`, `error` or `unscored` ([statuses](statuses.md)). A trial whose evaluation stopped without a verdict (Ctrl-C, a crash, a killed process) is evaluated again, never told. |
| `values` | The objective values of a valid trial; `None` otherwise. |
| `constraints`, `feasible` | Each limit's normalized margin (≤ 0 when satisfied) and whether all are satisfied. |
| `result` | The trial as read back: `result.measurements` holds every metric of every valid evaluation, named by the study or not; `result.measurement(label)` looks one up (`None` if not measured). |
| `record`, `message` | The trial's `summary.json`, and why a trial without values ended as it did. |

A metric that was not measured is absent, never 0.

## Examples

- [`strategies/compass.py`](https://github.com/key4hep/k4Opt/blob/main/examples/workspace/strategies/compass.py):
  compass search, proposes in batches with `WAITING`.
- [`strategies/evolution.py`](https://github.com/key4hep/k4Opt/blob/main/examples/workspace/strategies/evolution.py):
  a (1+1) evolution strategy that keeps its state with `checkpoint` and `restore`.
