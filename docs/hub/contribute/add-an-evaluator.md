# Add an evaluator

An evaluator in k4OptHub should serve more than one study. How to write one is described in
[Write a performance metric](../../guides/write-an-evaluator.md);
this page says what makes one reusable and trustworthy.

## Keep the detector in the problem

Collection names, cell ID encodings, numbers of layers and similar specifics are **settings**,
written in the problem, never constants in the code. The same evaluator then serves another
detector by its settings.

## Say where it applies

The module docstring opens with what the evaluator measures. A section `Applicability` says which
detectors it applies to and what it assumes of them:

```python
"""``calo.energy_resolution``: the energy resolution of a sampling calorimeter.

Applicability
-------------
Sampling calorimeters whose readout records the energy in the passive material.
"""
```

[The Hub in k4Opt Studio](https://k4opt-dashboard.app.cern.ch/?hub&kind=evaluator) shows both. Without this section it says nothing about
where the evaluator applies. Describe the method in full in the docstring: selection, estimator,
calibration, uncertainties, units.

## Say what it is

A physicist who has never seen your code finds the evaluator in the Hub and fills in its
settings. The class says what they need:

```python
class EnergyResolution(Evaluator):
    name, version = "calo.energy_resolution", "1"
    title = "Calorimeter energy resolution"
    about = "Half of the events calibrate the calorimeter, the other half are measured."
    labels = {"Detector": ["ECAL"], "Measures": ["Energy resolution"]}
    collections = {"hits": Collection("SimCalorimeterHit", about="The simulated hits of the calorimeter")}
    settings = {
        "layers": Setting(int, about="Number of longitudinal layers"),
        "threshold": Quantity("GeV", about="Energy above which a cell counts"),
    }
    metrics = {"resolution": Metric("%", about="Width of the response over its mean")}
```

- `title`: words that make sense without knowing the code.
- `labels`: from the lists in `labels.yaml`, in the root of k4OptHub. Leave a group out if the
  evaluator is not restricted in it. If a label is missing, add it there in the same pull request.
- `about` of the evaluator: how it measures, in one or two sentences, and what it leaves out. Studio shows it with
  the results, too.
- `about` of every metric: what the number is, in a few words.
- `about` of every setting, collection and role: what to put there, in a few words.

## Let it work on its own

An evaluator in k4OptHub needs no other evaluator in the problem. If it combines several samples, it
[reads them itself](../../guides/combine-samples.md#reading-the-samples-itself). Code that two
evaluators share goes into a file beside them that both import.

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
