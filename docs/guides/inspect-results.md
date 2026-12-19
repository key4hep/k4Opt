# Inspect and compare results

A study directory can be read at any time, also while the study runs, on another machine, or
long after: reading it needs neither the problem files nor the Key4hep stack.

## In the terminal

```bash
k4opt study show runs/cell-size-scan        # what was optimized, how trials ended, the Pareto front
k4opt study trial runs/cell-size-scan 3     # one trial: every value with uncertainty and unit, timing
```

`study show` ends with what a rerun of the study needs: the software, local code and input files,
counted by kind, with any that are gone or altered listed. `study show --needs` lists every one.

## As a table

```bash
k4opt study export runs/cell-size-scan --format csv --output cell-size-scan.csv
```

One row per trial: status, feasibility, Pareto membership, every parameter, every objective with
its uncertainty and unit, every constraint's value and margin, and timing. Missing values are
empty, never 0. `--format json` writes the complete study, including every measurement of every
evaluator. See [Outputs](../reference/outputs.md).

## As figures

Install Plotly once (`pip install plotly` in the environment), then:

```python
from k4opt.optimization import load_results
from k4opt.visualization import trials_figure

study = load_results("runs/cell-size-scan")
trials_figure(study).write_html("trials.html")
```

`trials_figure` draws the trials on two objectives (or parameters), marking feasible, infeasible
and Pareto-optimal trials, with their uncertainties as error bars; hovering over a trial shows its
values. `history_figure`, `parallel_figure`, `slice_figure`, `rank_figure` and `edf_figure` give
other views
([Python API](../reference/python-api.md#figures)).

## In the browser

[k4Opt Studio](https://k4opt-dashboard.app.cern.ch/) shows a study without any installation. Export
it, then drop the file on the page, or choose **Open results**:

```bash
k4opt study export runs/cell-size-scan --format json --output cell-size-scan.json
```

You see how the trials ended, every trial in a table you can sort by any column, and for the selected
one its objectives with their uncertainties, its constraints, timing and provenance. The arrow keys
move through the trials.

The file stays in your browser: nothing of it is sent to a server or kept after you close the page.
Studio draws no figure of your file, since figures are made in Python ([As figures](#as-figures)); its
built-in example shows what they look like there. It does not check your file's values, which
`load_results` and `StudyResults.from_dict` do.

## In Python

```python
from k4opt.optimization import load_results

study = load_results("runs/cell-size-scan")
for trial in study.trials:
    print(trial.number, trial.candidate, trial.status)
```

Every value is read from the trials' records and checked against the study; nothing is
recomputed. See [Python API](../reference/python-api.md).

## Comparing studies

Two studies of the same problem with the same `seed` and `events` evaluate their candidates with
the same seeds. Whether that makes their results correlated, and how strongly, depends on what the
candidates differ in ([Statistical precision](../concepts/statistical-precision.md)). Results from
different software versions or geometry versions are comparable only after checking that nothing
relevant changed: their records say what each ran on.
