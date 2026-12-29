# Reuse

Simulation is the expensive part of a study, so k4Opt never runs a stage twice if an identical
stage has already run.

A stage is identified by its **signature**: everything it is made from. That covers its
definition (options, events, seed), its inputs (the candidate's geometry, the stages it reads),
the files it reads, the programs and software it runs, and the part of k4opt that runs it. The
sample's name and the candidate play no part: two stages with the same signature give the same
output, so one output serves both.

What this means in practice:

- **Several evaluators on one sample** read the same simulation.
- **Samples that differ only in the reconstruction** share one simulation, if they have the same
  number of events. `k4opt explain` still counts one for each.
- **Candidates that differ only in the reconstruction or an evaluator setting** share one
  simulation. A grid of 4 cell sizes × 3 Pandora thresholds runs 4 simulations and 12
  reconstructions; a nested study tuning the reconstruction for each geometry shares one
  simulation among the reconstruction settings of each geometry, plus one simulation of new events
  per geometry to evaluate the selected setting again (`k4opt explain` shows the plan).
- **Resuming** a study reuses every stage its trials completed, also those of trials that were
  interrupted before they had a result (below).
- **Earlier runs and studies** can be offered with `--reuse DIR`, for example to refine a
  search on the same events.

A reused output is checked by its SHA-256 before use. The record of the candidate that reused it
says where it came from, so every result can still be traced to the run that made each file.

The output is not copied: it stays in the directory of the run that made it. Keep that directory
where it is for as long as you may resume the study that reused it. Without it, the study's results
can still be read and exported, but the study does not resume.

## What survives an interruption

A stage is kept as soon as it has ended and k4opt has accepted its output. If the study stops later
(Ctrl-C, a crash, a lost batch job, an error in an evaluator), that stage is not lost:

| When the study stopped | What happens next |
| --- | --- |
| The simulation had ended, the reconstruction or an evaluator had not | The simulation is reused. |
| The simulation was still running | It runs again from the start. |
| A batch job ended while k4opt itself was not running | It runs again: nothing had accepted its output. |
| The output was deleted or changed since, or a file the stage read changed | It runs again. If a trial with a result read that file too, the resume is refused: one study holds one set of inputs. |

- `k4opt optimize STUDY --resume --output DIR` continues **the same study** and finds these stages
  by itself. It says how many it found, and checks each one when a trial needs it.
- `--reuse DIR` offers them to **another study**, for example after you corrected an evaluator.
  Another study reuses a stage only if k4opt recorded every file it read (`--observe files`, the
  default) and it used no network.

The record of a trial that reused such a stage names the attempt that made it
(`reused.attempt`), and counts no run time for it.

Both need the software the stage ran on: after a change of the environment, nothing is reused.
A newer k4opt can reuse stages with `--reuse` if only other parts of it changed, such as plots,
exports or search strategies. `--resume` needs the same k4opt. If
nothing in a directory given with `--reuse` can be used, k4opt says so and why before it starts.

k4opt can only notice a changed file if it recorded that the stage read it. With
`--observe libraries` or `none`, or where `strace` is missing, a resume warns that it cannot tell:
start a new study if you changed a file that the simulation or the reconstruction reads.

When something a stage depends on changes (a new nightly, an edited evaluator, another seed), its
signature changes and it runs again. Reuse never trades correctness for time.
