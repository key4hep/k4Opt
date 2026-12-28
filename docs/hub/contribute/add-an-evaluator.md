# Add an evaluator

An evaluator in k4OptHub should serve more than one study. How to write one is described in
[Write a performance metric](../../guides/write-an-evaluator.md);
this page says what makes one reusable and trustworthy.

## Keep the detector in the problem

Nothing specific to a detector is a constant in the code. The class declares the collections it
reads, and the problem gives their names under `collections:`. Cell ID encodings, numbers of layers
and similar specifics are **settings**. The same evaluator then serves another detector.

## Say what it is

A physicist who has never seen your code finds the evaluator in the Hub and fills in its settings. What
they need to know goes into a Markdown file beside the Python file
([what it can hold](../../reference/evaluator-api.md#description)):

```markdown title="evaluators/calorimetry/energy_resolution.md"
---
title: Calorimeter energy resolution
labels: {Detector: [ECAL], Measures: [Energy resolution]}
inputs:
  energies: One particle at three or more energies
collections:
  hits: The simulated hits of the calorimeter
settings:
  layer_field: Field of the cell ID that counts the layers
metrics:
  stochastic_term: a in σ/E = √(a²/E + c²)
diagnostics:
  response_*: Mean reconstructed over true energy
---
Half of the events calibrate the calorimeter, the other half are measured.

## Applicability
Sampling calorimeters whose readout records the energy in the passive material.

## Method
...
```

- `title`: words that make sense without knowing the code.
- `labels`: from the lists in `labels.yaml`, in the root of k4OptHub. Leave a group out if the
  evaluator is not restricted in it. If a label is missing, add it there in the same pull request.
- A line for every input, collection, setting, metric and diagnostic: what to put there, or what the
  number is.
- The first paragraph: how it measures, in one or two sentences, and what it leaves out. Studio shows it
  with the results, too.
- `## Applicability`: which detectors it applies to and what it assumes of them.
- The rest: the method in full, with selection, estimator, calibration and uncertainties. Equations,
  references and figures are welcome.

Give each evaluator a file of its own, since the Markdown file describes one. See how yours reads, and
whether a name in it is wrong:

```bash
k4opt evaluator show evaluators/calorimetry/energy_resolution.py:EnergyResolution
```

[The Hub in k4Opt Studio](https://k4opt-dashboard.app.cern.ch/?hub&kind=evaluator) shows the same, and
links to the file.

## Let it work on its own

An evaluator in k4OptHub needs no other evaluator in the problem. If it combines several samples, it
[reads them itself](../../guides/combine-samples.md#reading-the-samples-itself). Code that two
evaluators share goes into a file beside them that both import. A class there that only serves as a
base has a name that starts with `_`.

## Report what it could not measure

If a measurement cannot be made (a missing collection, a failed fit), report it as failed or
invalid with a message instead of returning a number. An event that deposited no energy is a valid
event, not a failure.

## Test it

- Test on inputs with a known answer, such as toy samples with a known resolution, including the
  failure cases.
- Check on many toy samples that the quoted uncertainties cover the true value as often as they
  should (pulls of unit width). Mark such slow statistical tests `@pytest.mark.slow`.
- Tests that need DD4hep or ddsim are marked `@pytest.mark.stack`.

`tests/unit/calorimetry/` and `tests/integration/` show them.

Place the evaluator in `evaluators/<domain>/`, with helpers it shares beside it.
Give each helper file a name that no other directory in `evaluators/` uses.
