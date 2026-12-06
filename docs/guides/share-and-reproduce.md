# Share and reproduce

## What is recorded

Every candidate's `summary.json` records what was run and what it measured: the parameter values,
the events and seeds, each stage's command, the evaluators' code (by content hash), the Key4hep
build, the system, and the files each stage was observed to read. A study's `study.json` records
the problem, the study and the software it was started with. Nothing has to be written down by
hand to know later how a number was obtained. See [Reproducibility](../concepts/reproducibility.md).

## Share the definition

The problem, the study and the evaluators are small text files: commit them to version control,
and they define the study completely. To share them with others working on the same detector,
contribute them to [k4OptHub](../hub/contribute/index.md), where they are
reviewed and kept runnable.

## Publish the results

A study directory holds every simulated event and is tied to the machine it ran on. To share the
results, publish a portable snapshot:

```bash
k4opt publish runs/cell-size-scan --output published/
```

```text
code        nothing local to publish
scan        nothing found
to          published/
```

The publication holds the study's definition, every trial with every measurement, the Pareto front,
and what a rerun needs, without any local path. It never includes simulated events.

If the study used local code or files (your own evaluator, a modified reconstruction, a local
build), `publish` lists them and asks before including them, and scans them for anything that
looks like a secret. `--yes` approves the listed code; `--exclude NAME` leaves something out.

A publication is a plain directory: serve it as static files (for example from a WebEOS site),
copy it, or browse it locally with the dashboard ([Inspect and compare
results](inspect-results.md#in-the-dashboard)).

## The k4Opt dashboard

The [k4Opt dashboard](https://k4opt-dashboard.app.cern.ch/) shows the studies of the shared
publication: their Pareto fronts, trade-offs, trials and the software they need. To add a study
there, publish it into the shared publication; ask the k4Opt maintainers for access.

## Reproduce a study

- **The same study again** on the same software: run the same study file with a new output
  directory. Every stage runs with the same seeds.
- **On other events**: write a candidate's values into a study without `optimization` and
  evaluate it with `k4opt evaluate --replicate N`, other seeds: an independent check of a result
  ([how](nested-optimization.md#check-a-chosen-configuration-on-new-events)).
- **Elsewhere**: `k4opt software show` prints the software of the current shell and the id a
  study made there would record. Two shells with the same id run on the same software.

!!! warning "Nightlies are overwritten"

    A study run on a Key4hep nightly can be rerun exactly only while that build exists: a later
    nightly replaces it. The study's records keep what it ran on, so a later rerun can tell what
    differs.
