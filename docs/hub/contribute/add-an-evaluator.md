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

The [catalog](../explore/evaluators.md) shows both. Without this section it says nothing about
where the evaluator applies. Describe the method in full in the docstring: selection, estimator,
calibration, uncertainties, units.

## Give it a title

Add a line to `titles.yaml` in the root of k4OptHub, with the evaluator's name and a title a
physicist understands without knowing the code:

```yaml
calo.energy_resolution: Calorimeter energy resolution
```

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
