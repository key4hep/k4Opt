# Adapt a study

The quickest way to a study of your own is to start from an existing one: work in a branch of
your k4OptHub checkout, so that every path in the study keeps resolving.

```bash
git switch -c my-study
```

## Change what is scanned or how precisely

A study file holds what is varied, on how many events, and how candidates are judged. Copy it
next to the original and edit it:

```yaml
optimization:
  parameters:
    ecal_plate_inclination: {values: [40, 45, 50.18, 55]}
```

More events give smaller uncertainties; the study's README says how the cost grows with events. Check
every change with `k4opt explain` before running it. The keys are described in the
[k4Opt study file reference](../reference/study.md).

## Change what is measured

The problem file says what an evaluator reads (`collections`, `samples`) and how it measures
(`settings`, such as the reference energies of a resolution). Changing them changes what the study
measures, so make a new problem file rather than editing the shared one.

## Another detector version

A problem names one geometry version. To study another, add a problem for it and check with
`k4opt geometry inspect` that everything it changes still exists and means the same thing.
Results of different versions are separate studies.

## Keep it

If your study answers a question others will want too, [contribute it](contribute/index.md).
