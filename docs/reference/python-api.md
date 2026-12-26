# Python API

Everything the command line does is available from Python, for notebooks and for analysis of
results. Import from the package of each area, never from modules starting with `_`.

## Run a study

```python
from k4opt.optimization import load_study, optimize

study = load_study("examples/workspace/studies/cld-ecal-cell-size-scan.yaml")
results = optimize(study, "runs/cell-size-scan", workers=4)
results.pareto  # trial numbers on the Pareto front
```

`optimize(study, output, *, trials=None, workers=None, on=None, jobs=None, resume=False, reuse=(),
implementations=(), warn=None, progress=None)`: `study` is a `StudySpec` or a path;
`implementations` gives evaluator classes the problem names no file for
(`{"calo.photon": load_evaluator("examples/workspace/evaluators/calo_photon.py:CaloPhoton")}`, from `k4opt.evaluation`);
`progress` is called with each `TrialResult` as it ends. `evaluate(study, output, *, values=None,
replicate=0, implementations=(), workers=None, on=None, jobs=None)` evaluates the single candidate of a study without
`optimization`.

A study only takes evaluators loaded from a file, since a resume must know that their code is the
same. A class defined in a notebook works for a single candidate:
`evaluate(..., implementations={"calo.photon": CaloPhoton})` with the default `workers="inline"`.

`workers` is a number, `"auto"` or `"inline"` (the default). `on` names an
[execution profile](profiles.md) instead, with `jobs` at once for a batch profile. For a batch
profile, start Python in the environment the profile sets up: the command line does that by
itself, the Python API does not.

## Read results

```python
from k4opt.optimization import load_results

study = load_results("runs/cell-size-scan")
study.pareto, study.outcomes
for trial in study.trials:
    trial.number, trial.status, trial.candidate
    for objective in trial.assessment.objectives if trial.assessment else ():
        objective.label, objective.value, objective.uncertainty, objective.unit
    trial.measurement("gamma_10gev/calo.photon/simulation/ecal_barrel.fired_cells")  # or None
```

`load_results` checks every record against the study's ledger and needs neither the problem
files nor the Key4hep stack. `StudyResults.to_dict()` is the JSON export.

`trade_offs(study, reference, rules)` compares every trial with the trial numbered `reference`
under rules you state (`Rule`).

## What a study runs

`study_map` says what a study runs at each of its levels, before anything runs: one node for each
task at each level (named as the trials' records name it), the parameters, what judges the top
level and, for each level below, the choice that keeps its best trial. Edges say what reads what,
what sets what and what is measured by what.

```python
from k4opt.optimization import load_study, planned_runs, study_map

map_ = study_map(load_study("examples/workspace/studies/cld-pi0-nested.yaml"))
map_.node("1/pi0_50gev/simulation").fresh  # 0: one simulation for each cell size
planned_runs(map_)  # how often each task runs at most, if every stage succeeds
map_.to_dict()  # plain JSON
```

`k4opt explain` prints the same map in the terminal.

## Figures

Plotly figures (`pip install plotly` in the environment), from results alone:

```python
from k4opt.optimization import load_results
from k4opt.visualization import trials_figure

figure = trials_figure(load_results("runs/cell-size-scan"))
figure.write_html("trials.html")
```

| Function | Shows |
| --- | --- |
| `trials_figure` | Trials on two objectives or parameters: feasible, infeasible, Pareto front; uncertainties as error bars. |
| `history_figure` | Objective values in trial order, with the best so far. |
| `parallel_figure` | Parameters and objectives of every trial as parallel coordinates. |
| `slice_figure` | One objective against each parameter. |
| `rank_figure`, `edf_figure` | Parameter importance by rank; the distribution of objective values. |

In `trials_figure`, `history_figure`, `slice_figure` and `rank_figure`, the `customdata` of a trial's
point is `[study_id, number]`: the `id` of the results drawn and the trial's number there. After a
click in a notebook, `results.trial(number)` is the trial of the `results` with that `id`; the study
of a level below has an `id` of its own.

## Problems and records

| Function | Purpose |
| --- | --- |
| `k4opt.problem.read_problem(path)` | Read a problem without the Key4hep stack. |
| `k4opt.problem.load_problem(path)` | Read a problem and resolve its geometry targets against `$K4GEO`. |
| `k4opt.record.CheckedRecord.from_summary(problem, summary)` | Read the content of one `summary.json`, checked against its problem ([example](outputs.md#summaryjson)). |
| `k4opt.publication.open_publication(dir_or_url)` | Read a publication: its catalog and studies. |
| `k4opt.publication.rerun_steps(sheet)`, `rerun_missing(sheet)` | What a rerun of a published study takes, and what of it is not published. |
| `k4opt.evaluation.load_evaluator("FILE.py:Class")` | Load an evaluator class. |
