# Write a search strategy

Optuna and the grid cover most studies. Write your own strategy to try a search method, wrap
another optimizer, or encode expert knowledge about where to look. k4opt still does everything
else: it checks each proposal against the study's domains, evaluates it, records it and resumes
the study.

## A strategy is a class

The smallest useful one draws every parameter at random from its range:

```python title="examples/workspace/strategies/random_search.py"
--8<-- "examples/workspace/strategies/random_search.py:8:"
```

It has three methods:

- `propose(trial)` returns the values to evaluate, as a `Proposal`, or `EXHAUSTED` when there is
  nothing more to try, or `WAITING` to wait until a trial under way has ended.
- `proposed(trial, proposal)` is told each proposal the study kept.
- `tell(trial, feedback)` is told how the trial ended: `feedback.status`, and `feedback.values`,
  the objectives of a valid trial.

The constructor receives the study's context (its domains, objectives, constraints and a `seed`)
and the strategy's settings as keyword arguments.

## Use it in a study

```yaml title="examples/workspace/studies/cld-ecal-random-search.yaml"
--8<-- "examples/workspace/studies/cld-ecal-random-search.yaml:5:"
```

## Make it resumable

Decide in `propose`; change the strategy's state only in `proposed` and `tell`. When a study is
resumed, k4opt rebuilds the strategy and replays every `proposed` and `tell` call in the original
order, without calling `propose` again for recorded trials, so a strategy written this way
continues exactly where it stopped. A random draw must be repeatable: derive it from the seed and
the trial, as above, or store it in the proposal's note (`Proposal(values, note)`).

The study also records the strategy's code and the modules it imports, from wherever they are. It
stops if one of them changes while it runs, and is not resumed after a change.

## Complete examples

- [`strategies/compass.py`](https://github.com/key4hep/k4Opt/blob/main/examples/workspace/strategies/compass.py):
  compass search over several parameters. It proposes a batch of neighbors at once, waits until
  they have ended, and can prefer fewer fired cells among equally good residuals. Used by
  [`studies/cld-pi0-compass.yaml`](https://github.com/key4hep/k4Opt/blob/main/examples/workspace/studies/cld-pi0-compass.yaml).
- [`strategies/evolution.py`](https://github.com/key4hep/k4Opt/blob/main/examples/workspace/strategies/evolution.py):
  a (1+1) evolution strategy that saves its own state with `checkpoint` and `restore`.

Everything a strategy is given and told is listed in the [Strategy API](../reference/strategy-api.md).
