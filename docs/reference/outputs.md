# Outputs

## Study directory

`k4opt optimize STUDY --output DIR` writes:

```text
DIR/
├── study.json       what the study was made with: problem, evaluators, software, strategy (written once)
├── trials.jsonl     the ledger: every trial, in order, and how it ended
├── software/        what a rerun on other machines needs to know about the software
├── about.json       the title, description, topics and authors, once you correct them with `publish --about`
├── strategy/        the saved state of a custom strategy that checkpoints
├── trial-000000/    one candidate, laid out as below
├── trial-000001/
└── inner/           the studies of nested levels, one per trial of the level above
```

Nothing in a study directory is rewritten or deleted, except `about.json`. A study is read back with `k4opt study`,
which needs neither the problem files nor the Key4hep stack.

## Candidate directory

`k4opt evaluate STUDY --output DIR`, and every `trial-NNNNNN/` of a study:

```text
DIR/
├── summary.json                               the record (below)
├── geometry/                                  the candidate's compact files
├── samples/<sample>/
│   ├── simulation/attempts/<id>/              events.edm4hep.root, ddsim logs
│   ├── reconstruction/attempts/<id>/          the job's copy, output and logs
│   └── evaluators/<evaluator>/attempts/<id>/  the evaluator's artifacts and log
└── evaluators/<evaluator>/                    evaluators of the whole candidate
```

Each task runs in its own attempt directory; `accepted.json` beside `attempts/` names the attempt
the record uses. `attempts/<id>.stage.json` says what a finished stage was made from, so that it can
be [reused](../concepts/reuse.md#what-survives-an-interruption) even if the candidate never gets a
record. Paths in `summary.json` are relative to the candidate directory, so a run can be
moved or archived.

## `summary.json`

The record of one candidate (`"schema": "k4opt.run/1"`). The fields most often needed:

| Field | Holds |
| --- | --- |
| `status` | `valid`, `invalid` or `failed`, and `message` saying why. |
| `candidate` | The parameter values. |
| `statistics` | The events of each sample and the seed. |
| `metrics` | Every measurement: `label`, `value`, `unit`, `uncertainty`. |
| `criteria`, `assessment` | The objectives and constraints it was judged by, and the verdict: values, margins, feasibility. |
| `samples` | Each stage and evaluation of each sample: status, timing, peak memory, outputs with SHA-256, and the stage's signature (what it was made from). |
| `geometry` | The geometry's fingerprint and what was changed in it. |
| `implementations` | Each evaluator: class, source hash and what it declares. |
| `environment` | The software it ran on, the programs, and the files each stage was observed to read. |
| `diagnostics`, `warnings` | Evaluations that did not succeed but do not decide the status, and warnings. |

To read one in Python, checked against its problem:

```python
import json
from pathlib import Path
from k4opt.problem import read_problem
from k4opt.record import CheckedRecord

problem = read_problem("examples/workspace/problems/cld-ecal-granularity.yaml")
summary = json.loads(Path("runs/cell-size-scan/trial-000000/summary.json").read_text())
record = CheckedRecord.from_summary(problem, summary)
record.measurements    # every measurement of each valid evaluation
```

## Export

```bash
k4opt study export runs/cell-size-scan --format csv --output scan.csv
k4opt study export runs/cell-size-scan --format json --output scan.json
```

**CSV**: one row per trial, columns `study`, `trial`, `status`, `feasible`, `pareto`,
`parameter:<name>`, `objective:<label>` with `:unit` and `:uncertainty`,
`limit:<label>:<bound>:value|margin|normalized|satisfied`, `elapsed_seconds`, per-stage times,
the record's path and SHA-256, and `message`. A missing value is empty, never 0.

**JSON** (`k4opt.study-results/1`): the study's definition without local paths, its map (what
it runs at each level: `study_map`), every trial with its tasks and measurements, the Pareto
front, and whether the strategy was exhausted. It also holds `effects`: for each objective, its averages over
the other parameters, for every parameter (with the band from `low` to `high` that holds the middle 68% of
the settings of the others) and pair of parameters, with the settings and software that made them
([Parameter effects](../guides/inspect-results.md#in-the-browser)). `--no-effects` leaves them out, and so does
k4opt if the file would pass the 50 MB that Studio opens. `commands` holds what it takes to
[run a trial again by hand](../guides/share-and-reproduce.md#run-one-trial-yourself): the `ddsim` and `k4run`
commands, and the detector and job files k4opt changed. A file exported
without a map is not read: export the study again.
`k4opt.optimization.StudyResults.from_dict` reads it back.

## Publication

`k4opt publish DIR --output PUBLICATION` writes a portable copy for sharing:

```text
PUBLICATION/
├── catalog.json                       every published study
└── studies/<id>/
    ├── snapshots/<hash>.json          the study's JSON export, without `about`, `effects` and `commands`
    ├── effects/<hash>.json            its parameter effects
    ├── commands/<hash>.json           the commands to run its trials again by hand
    ├── software/<hash>.json           what it ran on
    └── artifacts/<hash>               files it chose to include
```

`catalog.json` (`k4opt.catalog/1`) holds what a list of studies shows and searches. For each study:
its title, description, authors and topics, the detector, the Key4hep build, its samples,
parameters, objectives and constraints, the strategy of each level, its problem, evaluators and
shared files, how its trials ended, and a small plot of its results (`preview`).

See [Share and reproduce](../guides/share-and-reproduce.md).
