# Inspect and compare results

A study directory can be read at any time, also while the study runs, on another machine, or
long after: reading it needs neither the problem files nor the Key4hep stack.

## In the terminal

```bash
k4opt study show runs/cell-size-scan        # what was optimized, how trials ended, the Pareto front
k4opt study trial runs/cell-size-scan 3     # one trial: every value with uncertainty and unit, timing
```

The best trial of a study is partly selected for its fluctuations, so
[check it on new events](nested-optimization.md#check-a-chosen-configuration-on-new-events) before you rely on it.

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

[k4Opt Studio](https://k4opt-dashboard.app.cern.ch/) shows a study without any installation. **Study** shows
what it does, as a map. **Results** shows its trials on any two of its objectives and parameters, a table of
them you can sort, and for the selected trial its values with their uncertainties, its constraints, timing and
provenance.

Click a trial in the figure or the table to select it. Click it again, press Escape, or click the × beside its name to select none: the
figure then has no circle or highlighted line.

**Find a study.** The first page lists the published studies, each with a small plot of its results. An arrow
beside an objective says which way is better, and blue marks the best trials.

- **Search** for a detector, particle, parameter, evaluator, problem, file or author. Several words narrow the
  search. `e+` finds positrons alone. Suggestions appear as you type: choose a value to filter by it, or a study
  to open it.
- **Filter** with the buttons below. Choices of one filter add up, different filters narrow. The number beside a
  choice is how many of the studies found have it.
- **Table**, **Cards** and **List** show the same studies: Table compares them, Cards show larger plots, List says
  most about each.
- The address holds the search, the filters and the view: copy it to share the list.

**Open a study.** It opens on its map. The address names the study, what you are looking at and the selected
trial: copy it to show them to someone else. A link to a trial opens its results. **Studies** leads back to the
list as you left it, and the title opens a search for another study.

**What a study does.** The line above the map says what the study is for. The map reads from left to right: what
varies, the geometry built from it, what runs for each sample, what measures it, and what decides. In a
[nested](nested-optimization.md) study, a frame such as *For each ECAL cell size* holds the steps repeated for each
one, in order from the top: its best settings are found first, then what the study compares is measured with them.

- Click a card to see its settings and what it depends on and influences. Everything else fades. **Trace only
  this** follows one direction alone.
- A **simulation** or **reconstruction** also shows one trial: its parameter values, what they set there, and whether
  the stage ran, failed or reused an earlier output. Choose the trial in the list. It is the one selected in
  **Results**, too; with none selected there, select one here. **Execution statistics** counts the runs of the whole study.
- In a nested study, a tuning step shows one of the settings tried for that trial, at first the one that was chosen.
- An **objective** or **constraint** says what it asks for and which metric of which evaluator measures it. **View in
  Results** shows it for the same trial.
- *every candidate* on a stage means that it runs anew for each one. *once, shared by 5* means that 5 candidates
  use one output, because nothing that changes between them reaches that stage. These are planned runs: a
  stage that fails is tried again by the next candidate.
- A colored arrow leads from a parameter to what it sets, a gray one from a result to what uses it. Each
  parameter has one arrow to a step: what else it sets there shows it too, an evaluator by name (*uses Cell size*)
  and a stage by a colored dot.
- Samples that run through the same steps share a card, and so do their objectives: a row for each sample, with its
  own best trial. They remain separate objectives. **Show each** draws samples and objectives one by one.
- The arrow on a sample, a step or an objective folds it, and **Collapse all** folds everything. Moving the map or
  folding something keeps the rest in place.
- Switching between **Study** and **Results** keeps the selected card and the selected trial.

**Scatter and parallel coordinates.** The tabs above the figure choose the view of the trials.
*Scatter* compares two quantities. *Parallel coordinates* shows many at once: each trial is a line, which
crosses an axis for every parameter and objective at the value it has there. A study has this view if it has at
least three of them.

- The lines are colored by the first objective: the strongest is the highest value of one to maximize, the
  lowest of one to minimize. That says nothing of the other objectives, nor of uncertainties: the trade-off
  between objectives is the Pareto front, which has the wider lines. **Color** chooses another quantity, or the
  outcome.
- Drag along an axis to keep a range of it, or click the choices of a categorical parameter. The lines that
  remain show which values of the other parameters go with it. Move the range or its ends, or click beside it to
  take it away.
- **Axes** chooses what the lines cross. The objectives and the first parameters are there from the start.
- A trial without a result has a line through its parameters that stops before the objectives. With one
  parameter, it is an open mark on the axis.
- Point at a line to read its trial, and click it to select the trial.

Lines that run together show that trials have values in common, not that one causes the other.

**Parameter effects.** This tab shows how one objective changes with one parameter (on the diagonal) or two
(below it), averaged over the full ranges of the other parameters. Click a curve or a cell to read its value and
the trials nearest to that point. Selecting one of those keeps the reading open; selecting a trial in the figure
or the table closes it. A study that varies one parameter has no such tab: the scatter plot shows its effect.

Where a model predicts the averages, the colors change smoothly, and lines join equal values like the contours of
a map: where they are close together, the objective changes fast. Enlarge a panel to read their values, or
click anywhere to read the value there; the arrow keys in an enlarged panel then go through the values that
k4opt computed. The colors between those are interpolated, never across a blank or crossed-out area. Exact
averages and parameters with listed values are drawn as boxes, as there is nothing between two settings.

The band around a curve shows where the objective is for most settings of the other parameters, each value of
their search ranges counting the same. For exact averages it holds at least 68% of the measured combinations; for
predicted ones it is an estimate of the central 68% of the model's predictions.

- A wide band means that the objective typically varies more as the other parameters change.
- A narrow band can still hide a large effect in a small part of their ranges.
- It is not an uncertainty of the curve. From limited evidence there is none: it could be far too narrow.

The label above the figure says how far to trust it:

| Label | Meaning |
| --- | --- |
| ● **Exact averages** | Every combination was measured. Each average is a plain mean. |
| ≈ **Predicted averages** | A model (a Gaussian process) fitted to the trials predicts what was not measured. |
| ◐ **Predicted, limited evidence** | The same, but the prediction is weak or few trials support it. |
| ○ **Measurements only** | No averages. The text beside the figure says why. |

Click the label for the details:

- **Prediction quality** compares the model with trials left out of its fit. 1 is perfect, 0 no better than the
  mean. It is tested only where there are trials: after a search that concentrated on good designs, it can be too
  optimistic elsewhere.
- **Well supported** is the share of the two-parameter averages (of the curves, if there are no others) with enough trials nearby that also vary the other parameters.
  The others are hatched or dashed, blank where there are none, and crossed out where designs were invalid.
- **A parameter that never varied** is named beside the figure. The averages hold only at its one value: predicted
  ones are then limited evidence at most.

Use predicted averages to choose what to measure next, not to rule out designs:

- A flat curve can hide an effect: a parameter can help at one value of another and hurt at another. The
  two-parameter panels can show that, but only if enough trials cover both. A few dozen trials can miss it even
  with a prediction quality near 1.
- Every value of the other parameters counts the same, also designs that the search avoided or that do not work.
- The model takes listed numbers as equally far apart, in their order. `[0.01, 0.1, 1]` are three even steps.
- The model takes the uncertainties of the trials as independent. Trials that share simulated events are not quite.

The averages are made by `k4opt study export --format json` and `k4opt publish`, with scikit-learn. The Key4hep
stack has it; elsewhere, `pip install scikit-learn`. `--no-effects` leaves them out.

**Which trials match.** **+ Cut** keeps the trials with a value in a range, or with some of the choices of a
parameter: every design with at least half of the photons resolved and no more than 150 M channels, say. Write
a number as `150000000`, `1.5e8` or, where it has no unit, `150 M`. The key above the figure leaves out the
trials of an outcome. Figure, table and count always agree:

- A trial matches if it passes every cut. The cut is on the measured value, not on its uncertainty.
- The others stay in sight, faint, and below the matching ones in the table. Untick **Show excluded trials** to
  see the matching ones alone. The axes stay as they are.
- Pareto front and feasibility are those of the whole study, whatever you leave out.
- The image you download says which cuts it was made with.

Few matching trials in a region can mean that the search tried few designs there, not that others are worse.

**The settings tried for each trial.** Some studies try several settings anew for each trial and use the best,
such as several reconstruction thresholds for each geometry. k4Opt calls them
[nested studies](nested-optimization.md), and the settings tried for one trial its inner study. Studio says so
below the name of the study.

- The column **Settings tried** says how many there were for each trial. Click the number, or **See the settings
  tried** in the details of a trial, to see them with the same figure, cuts and table.
- The line below the name of the study then says what they were tried for, such as *cld-pi0-nested › Trial 3 ›
  Settings tried, for ECAL cell size 8.867 mm*. **Back to trial 3** leads back, and so does each name in the line.
- **Settings tried** above the scatter plot draws them all at once, as small marks behind the trials. An objective
  against a parameter of the study shows how much the tuning gains at each value. A tuned parameter instead of the
  objective, colored by the objective, shows how the best setting moves. The small marks are measured on the events
  the setting was chosen by, the trials on independent ones.
- All axes, cuts, the order and the selected trial are kept while the file is open, so that you find the
  comparison as you left it. Another study or file starts with its own; only the choice
  of the tab stays.
- *best, used for trial 3* marks the settings that were chosen. Looking at others changes nothing of the result.
- The best settings are measured twice: when they were chosen among the others, and again for the trial that
  uses them, on independent events. The two values can differ, and the first tends to look better than it is
  ([why](nested-optimization.md#why-the-best-is-evaluated-again)). Studio shows both and says which is which.
- Settings can also be chosen by something the trials themselves are not compared by, such as the efficiency of
  the reconstruction in a study of costs. Studio then says by what, and there is nothing to compare it with.
- Trials are numbered from 0 among the settings of every trial. To name one to someone, copy the address.

**Your own results.** Export the study, choose **Open your results**, and drop the file there:

```bash
k4opt study export runs/cell-size-scan --format json --output cell-size-scan.json
```

The file stays in your browser: that page cannot connect to anything, and keeps nothing after you close
it. Studio does not check the values of your file, which `load_results` and `StudyResults.from_dict` do.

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
