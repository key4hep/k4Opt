# Statuses

## Candidates and evaluations

| Status | Meaning |
| --- | --- |
| `valid` | Every required stage and evaluation succeeded; the measurements are usable. |
| `invalid` | It ran, but an evaluator found no usable measurement (no photon reached the calorimeter, a geometry check found overlaps). A scientific verdict about the candidate. |
| `failed` | The candidate's own work went wrong: ddsim exited with an error or crashed, a stage wrote no output, a time limit was reached. |
| `blocked` | An evaluation was not run because something it reads did not succeed. |

In a study with `optimization`, the status of an evaluation that is neither `required` nor needed by an objective, a constraint or a
required evaluation is recorded but does not decide the candidate's.

## Trials

| Status | Meaning |
| --- | --- |
| `valid` | Evaluated; *feasible* if every constraint holds, *infeasible* otherwise. Only feasible trials can be on the Pareto front. |
| `invalid`, `failed` | As above. The study goes on, unless its first five trials all failed. |
| `rejected` | An evaluator's `check` refused the candidate before anything ran (or a reconstruction job refused an argument). |
| `malformed` | The strategy proposed values outside the study's domains. Nothing ran. |
| `unscored` | A nested level found no feasible trial for this one. |
| `error` | The trial stopped the study: an evaluator breaking its contract, a strategy failure, a file that only this candidate reads and that changed. |
| `running` | Under way, or without a result yet: left by a stopped session, `--resume` evaluates it again. |

A trial that is not `valid` never gets invented values (0, infinity). Optuna is told that an
`invalid`, `failed`, `rejected` or `unscored` candidate is worse than any with a result, so it looks
elsewhere.

A new study stops when its first five trials all failed: the cause is then most likely in the
problem or the setup, and the other trials would fail too. `k4opt study trial <output> 0` shows why
one failed. If only these candidates fail, for example at one end of a grid, go on with
`--resume`.

An evaluation that stops without a verdict on its candidate gives no status at all: the trial is
evaluated again, with the same values and events, and its strategy hears nothing of it. That is
what happens when you stop a study (Ctrl-C) or it crashes, and when the machine fails the work: a
task's process is killed from outside (most often by the kernel, out of memory), a program cannot
be started, a disk or your quota is full, a file system such as EOS or CVMFS does not respond, a
batch system loses its job. k4opt also reads the log of a program that failed: one that says
`No space left on device` or `Input/output error` was failed by the machine. A task is first
retried twice; a trial whose evaluation is lost three times in one session stops the study, and
`--resume` evaluates it again. If the study's directory cannot be written, the study stops at
once. No trial counts towards `--trials` until it has a result.

A study also stops when something all its trials run on changes and was
[not copied](../guides/large-studies.md#keep-working-while-it-runs): a file outside the workspace, or
a local build k4opt named as it started. Undo the change and `--resume` evaluates the trials that
were under way again; to keep the change, start a new study.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Success. `k4opt evaluate`: the candidate is valid. `k4opt optimize`: every trial asked for ended, and at least one is valid. |
| 1 | An error k4opt reports (`✘ ...` in a terminal, `k4opt: error: ...` in a log), an invalid or failed candidate of `k4opt evaluate`, a study without a valid trial, or an interrupted study. |
| 2 | A usage error on the command line. |
