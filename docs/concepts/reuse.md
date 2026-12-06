# Reuse

Simulation is the expensive part of a study, so k4Opt never runs a stage twice if an identical
stage has already run.

A stage is identified by its **signature**: everything it is made from. That covers its
definition (options, events, seed), its inputs (the candidate's geometry, the stages it reads),
the files it reads, the programs and software it runs, and k4opt's own code. The sample's name and
the candidate play no part: two stages with the same signature give the same output, so one output
serves both.

What this means in practice:

- **Several evaluators on one sample** read the same simulation.
- **Candidates that differ only in the reconstruction or an evaluator setting** share one
  simulation. A grid of 4 cell sizes × 3 Pandora thresholds runs 4 simulations and 12
  reconstructions; a nested study tuning the reconstruction for each geometry shares one
  simulation among the reconstruction settings of each geometry, plus one simulation of new events
  per geometry to evaluate the selected setting again (`k4opt explain` shows the plan).
- **Resuming** a study reuses every stage its trials completed.
- **Earlier runs and studies** can be offered with `--reuse DIR`, for example to refine a
  search on the same events.

A reused output is checked by its SHA-256 before use. The record of the candidate that reused it
says where it came from, so every result can still be traced to the run that made each file.

When something a stage depends on changes (a new nightly, an edited evaluator, another seed), its
signature changes and it runs again. Reuse never trades correctness for time.
