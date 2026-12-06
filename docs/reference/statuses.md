# Statuses

## Candidates and evaluations

| Status | Meaning |
| --- | --- |
| `valid` | Every required stage and evaluation succeeded; the measurements are usable. |
| `invalid` | It ran, but an evaluator found no usable measurement (no photon reached the calorimeter, a geometry check found overlaps). A scientific verdict about the candidate. |
| `failed` | Something went wrong: ddsim exited with an error, a file was unreadable, a time limit was reached. |
| `blocked` | An evaluation was not run because something it reads did not succeed. |

Evaluations that no objective or constraint reads, and that are not `required`, are diagnostics:
their status is recorded but does not decide the candidate's.

## Trials

| Status | Meaning |
| --- | --- |
| `valid` | Evaluated; *feasible* if every constraint holds, *infeasible* otherwise. Only feasible trials can be on the Pareto front. |
| `invalid`, `failed` | As above. The study goes on. |
| `rejected` | An evaluator's `check` refused the candidate before anything ran (or a reconstruction job refused an argument). |
| `malformed` | The strategy proposed values outside the study's domains. Nothing ran. |
| `unscored` | A nested level found no feasible trial for this one. |
| `interrupted` | The run stopped before the trial ended. `--resume` continues the study. |
| `error` | The trial stopped the study: a changed input file, an evaluator breaking its contract, a strategy failure. |
| `running` | Under way, or left by a session that was killed; `--resume` closes it. |

Invalid and failed trials never get invented values (0, infinity). Optuna treats them as
failures and ignores them.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Success. `k4opt evaluate`: the candidate is valid. `k4opt optimize`: every trial asked for ended, whatever its status. |
| 1 | An error k4opt reports (`k4opt: error: ...`), an invalid or failed candidate of `k4opt evaluate`, or an interrupted study. |
| 2 | A usage error on the command line. |
