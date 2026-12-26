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
title       ECAL cell size in four steps
            Angular residual and fired cells of 10 GeV photons, for cells of 2.5 to 20 mm.
topics      calorimetry
code        nothing local to publish
scan        nothing found
to          published/
```

The publication holds the study's definition, every trial with every measurement, the Pareto front,
and what a rerun needs. It never includes simulated events. The paths k4opt records itself are left
out; a path you wrote into the study, for example in the options of a stage, is published, and
`publish` names each one.

If the study used local code or files (your own evaluator, a modified reconstruction, a local
build), `publish` lists them and asks before including them, and scans them for anything that
looks like a secret. `--yes` approves the listed code; `--exclude NAME` leaves something out.

### Correct the title or description

Others find the study by its title, description, topics and authors. To change them after the
run, edit the study file and publish again:

```bash
k4opt publish runs/cell-size-scan --output published/ --about examples/workspace/studies/cld-ecal-cell-size-scan.yaml
```

The correction is kept in the study directory as `about.json`, and every later `publish` and
`study export` uses it. The results and the date of the study stay the same, and nothing you publish
holds the earlier text. If you corrected the study from another copy of its directory, `publish`
asks for `--about` rather than bring the earlier text back. A study that was run before these keys
existed needs `--about` the first time it is published.

### Where it goes

A publication is a plain directory: serve it as static files (for example from a WebEOS site),
or copy it. Others read it with [`open_publication`](../reference/python-api.md#problems-and-records),
from the directory or its address.

The shared publication of k4Opt is at `https://k4opt-data.web.cern.ch`, and
[k4Opt Studio](inspect-results.md#in-the-browser) shows every study in it. Ask the k4Opt maintainers for
access to add one.

## Reproduce a study

- **The same study again** on the same software: run the same study file with a new output
  directory. Every stage runs with the same seeds.
- **On independent events**: write a candidate's values into a study without `optimization` and
  evaluate it with `k4opt evaluate --replicate N`, other seeds: an independent check of a result
  ([how](nested-optimization.md#check-a-chosen-configuration-on-new-events)).
- **Elsewhere**: `k4opt software show` prints the software of the current shell and the id a
  study made there would record. Two shells with the same id run on the same software.

!!! warning "Nightlies are overwritten"

    A study run on a Key4hep nightly can be rerun exactly only while that build exists: a later
    nightly replaces it. The study's records keep what it ran on, so a later rerun can tell what
    differs. They and a publication name the commit of every package that the nightly built from
    the head of a repository (k4geo, DD4hep, …), so its versions can still be looked up and built.
