# Outputs

`k4opt run STUDY` writes to `runs/<study>/` in the workspace, or to `--output DIR`:

```text
runs/cell_size/
├── results.csv       every value, as a table
├── results.jsonl     one line for each candidate, with its values and their keys
├── results.json      all of it in one file, with the map of the study and the commands to run a candidate again, for k4Opt Studio and other programs
├── proposals.jsonl   in a search: what the strategy proposed, in this order; last `{"stopped": true}` once it has no more
├── study.json        the study as it was started: the text of its files, its event files; whether it ended, and whether a fixed class still measures its results again
├── launch.json       the environment it was started in; it goes on in the same one
├── software/         what is needed to know the software again
├── candidates/
│   └── 000001/
│       ├── geometry/                       the changed detector
│       ├── samples/<sample>/simulation/    events, logs of ddsim
│       ├── samples/<sample>/reconstruction/
│       ├── measurements/<measurement>/     what a class printed (measurement.log)
│       └── summary.json                    commands, seeds, times, memory, and files that were read
├── inner/            with a search inside each candidate
│   └── 000001/       what was tried for candidate 1: its own results, proposals and candidates
└── confirm/          the best candidates on new events
    ├── selected.jsonl   which were chosen, each with its round
    ├── results.jsonl    a line for each, as above
    ├── results.csv
    └── candidates/
```

Below `simulation/`, `reconstruction/` and the like, each try has a directory of its own in `attempts/`.
`accepted.json` names the one that counts. What `--repeat-failed` measures again goes to a directory of its own,
`000001-2`. A path in `summary.json` starts at the directory of the candidate, so a study can be moved when it is
finished.

`k4opt run` tells each candidate's [outcome](../guides/results.md#how-a-candidate-ends).

## A line of `results.jsonl`

| Key | Holds |
| --- | --- |
| `candidate` | Its number. |
| `values` | The values of the parameters. |
| `outcome`, `why` | How it ended, and the first reason. The others are in `measured`. |
| `measured` | Each time a class was measured: `measurement`, the `key` in parts, and `metrics` with their values, uncertainties and the points they were measured `at`. |
| `events` | The event files, by sample and stage. With `--delete-events` they are gone once nothing needs them. |
| `directory` | Where its files are, below the directory of the results. |
| `seconds`, `ended` | How long it took, and when it ended. |

In a search, a line also has:

| Key | Holds |
| --- | --- |
| `objectives` | The value of each objective, with its uncertainty, `metric` and the point it is `at`, in the order of the study. |
| `violations` | How far each limit is missed, in its unit; 0 or less where it is met. First the constraints, then the limits of formulas; for a candidate that a formula excludes, only these. `null` where a formula has no value, such as the root of a negative number. |
| `same_as` | The candidate whose values the strategy proposed again. It was not measured again, so its numbers are there. |
| `inner` | With a search inside each candidate: the `candidate` that was the best there, which this one measures again, and the `directory` of that search. `null` if none could be used. |
| `within` | In the results of such a search: the candidate it belongs to. |

A line of `confirm/results.jsonl` has the number and values of the candidate it measures again, and also:

| Key | Holds |
| --- | --- |
| `round` | 1 for those chosen when the search ended; 2 for those that more trials made the best later, and so on. Each round has new events. |
| `limits` | For each constraint: `value`, `uncertainty`, the `goal`, and `sigmas`, how far the value is beyond the limit in units of its uncertainty; below 0 within it. |

`outcome` is `complete` whether the constraints are met or not: k4opt gives no verdict on them.

`k4opt run --json` also prints `best`, the numbers of the best candidates, and `confirmed`, the lines of
`confirm/results.jsonl`.

## Exit status

| Status | Meaning |
| --- | --- |
| 0 | At least one candidate is complete. |
| 1 | No candidate is complete, the study was stopped, or k4opt reports an error. |
| 2 | The command line is wrong. |
