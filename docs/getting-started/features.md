# Features

An overview of what k4Opt does today, with where to read more.

## Describe a design question

- A **problem** file: the detector geometry from k4geo, the parameters that vary, the events a
  candidate is measured on, and the evaluators that measure it.
  [Problems and studies](../concepts/problems-and-studies.md)
- **Parameter bindings**: one parameter can set geometry constants or any attribute of the
  compact XML, ddsim and reconstruction options, values in reconstruction XML files, and evaluator
  settings. [Parameters and bindings](../concepts/parameters.md)
- **Geometry changes** (`geometry.changes`): what else changes in the geometry with a parameter,
  and why. [Optimize a detector geometry](../guides/optimize-geometry.md)
- **Reusable fragments** with `!include` and `!join`. [Workspaces and includes](../reference/workspaces.md)

## Simulate and reconstruct

- Particle guns and event files, simulated with **ddsim**.
- Gaudi reconstructions such as CLD's, run with **k4run**.
  [Tune reconstruction](../guides/tune-reconstruction.md)
- Each stage runs once per candidate and sample, however many evaluators read it, and is
  **reused** wherever it would be made the same way. [Reuse](../concepts/reuse.md)

## Measure

- **Evaluators**: small Python classes that read EDM4hep files and return metrics with units and
  uncertainties. [Write a performance metric](../guides/write-an-evaluator.md)
- **Combined evaluators** that use several samples at once, such as signal against background.
  [Combine samples](../guides/combine-samples.md)
- Evaluators and studies shared by others in **[k4OptHub](../hub/index.md)**.

## Search

- **Grid** scans and **Optuna**'s TPE sampler. [Scan a parameter](../guides/scan-a-parameter.md)
- **Several objectives** (a Pareto front) and **constraints**. [Objectives and constraints](../guides/objectives-and-constraints.md)
- **Nested optimization**: tune the reconstruction for every geometry candidate.
  [Nested optimization](../guides/nested-optimization.md)
- **Search strategies of your own**. [Write a search strategy](../guides/custom-strategy.md)

## Run

- `k4opt explain` says what a study will run before it runs.
- **Parallel** worker processes on one machine, **resume** after an interruption.
  [Run large studies](../guides/large-studies.md)
- **Batch systems**: the same study as [HTCondor](../guides/run-on-htcondor.md) or
  [Slurm](../guides/run-on-slurm.md) jobs.
- **Containers**, where Key4hep does not run on the machine itself.
  [Run in a container](../guides/run-in-a-container.md)

## Results

- `k4opt study show`, `trial`, `check` (a trial on new events), `export` (CSV, JSON), and Plotly figures.
  [Inspect and compare results](../guides/inspect-results.md)
- **[k4Opt Studio](https://k4opt-dashboard.app.cern.ch/)**: look at published studies, or at your own, in the browser.
  [In the browser](../guides/inspect-results.md#in-the-browser)
- **Publish** studies as portable snapshots, which k4Opt Studio shows.
  [Share and reproduce](../guides/share-and-reproduce.md)
- Every candidate's **record** holds what it measured, the software it ran on and the files each
  stage read. [Reproducibility](../concepts/reproducibility.md)

For what is planned, see the [Roadmap](../roadmap.md).
