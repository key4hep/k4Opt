# Combine samples

Some figures of merit need several samples at once: a rejection of background at a given signal
efficiency, a resolution fitted over several energies, a significance from signal and background.
A *combined evaluator* measures the candidate as a whole. It reads what other evaluators measured on
each sample, or the simulated events of the samples themselves.

## The example

Can the CLD ECAL tell a single 50 GeV photon from the two photons of a 50 GeV π⁰, and how does
that depend on the cell size?
[`problems/cld-ecal-pi0-rejection.yaml`](https://github.com/key4hep/k4Opt/blob/main/examples/workspace/problems/cld-ecal-pi0-rejection.yaml)
simulates both samples, and:

1. `calo.shower_shape` measures, on each sample, the fraction of every shower's energy more than
   10 mm from its axis, and writes the distribution as a histogram file (an *artifact*);
2. `pi0_rejection` takes the photon histogram as signal and the π⁰ histogram as background, and
   reports the fraction of π⁰ rejected at 90 % photon efficiency.

```yaml
evaluators:
  calo.shower_shape:
    implementation: evaluators/shower_shape.py:ShowerShape
    stage: simulation
    samples: [gamma_50gev, pi0_50gev]
    collections: {hits: ECalBarrelCollection}
    settings:
      threshold: {value: 70, unit: keV}
      radius: {value: 10, unit: mm}
      low: 0
      high: 1
      bins: 1000
  pi0_rejection:
    implementation: evaluators/separation.py:Separation
    roles:
      signal: {sample: gamma_50gev, evaluator: calo.shower_shape}
      background: {sample: pi0_50gev, evaluator: calo.shower_shape}
    settings: {signal_efficiency: 0.9}
```

`roles` wires each input of the combined evaluator to an evaluation of a sample. The combined
evaluator has no `stage`: it runs once per candidate, after its inputs succeeded. If an input
fails, it is not run (`blocked`).

The study optimizes the rejection against the number of readout channels:

```yaml title="examples/workspace/studies/cld-ecal-pi0-rejection.yaml"
--8<-- "examples/workspace/studies/cld-ecal-pi0-rejection.yaml"
```

## Writing one

A combined evaluator declares `roles` instead of a `stage`, and finds its inputs in
`request.roles`:

```python
from k4opt.evaluation import Evaluator, Role, Setting


class Separation(Evaluator):
    name, version = "calo.separation", "1"
    roles = {"signal": Role(artifacts=("histogram",)), "background": Role(artifacts=("histogram",))}
    metrics = {"background_rejection": "1"}

    signal_efficiency: float = Setting(above=0, max=1)

    def evaluate(self, request):
        (signal,) = request.roles["signal"]
        (background,) = request.roles["background"]
        signal_histogram = signal.artifacts["histogram"].path
        ...
```

Each input also carries its sample's `measurements`, `events`, `seed`, `settings` and the
sample's `properties` (for example a cross section). `Role(many=True)` accepts any number of
inputs, such as one per energy of a resolution fit. The complete code is in
[`evaluators/separation.py`](https://github.com/key4hep/k4Opt/blob/main/examples/workspace/evaluators/separation.py).

## Reading the samples itself

A combined evaluator can also read the simulated events of its samples, without another evaluator
in between. Its problem then needs one entry only:

```python
class Resolution(Evaluator):
    name, version = "calo.resolution", "1"
    roles = {"energies": Role(many=True, stage="simulation")}
    collections = {"hits": Collection("SimCalorimeterHit", about="Hits of the calorimeter")}
    metrics = {"resolution": "%"}

    def evaluate(self, request):
        for item in request.roles["energies"]:  # one per sample
            for event in self.events(request, item):
                energy = sum(hit.getEnergy() for hit in event.hits)
        ...
```

```yaml
calo.resolution:
  implementation: evaluators/resolution.py:Resolution
  collections: {hits: ECalBarrelCollection}
  roles:
    energies: {samples: [gamma_1gev, gamma_10gev, gamma_100gev], stage: simulation}
```

Prefer this when nobody needs the results per sample on their own. With an evaluator in between,
the samples can be read at the same time, and each has its own result, status and time limit.

!!! note

    The example with photons and π⁰ is a simplified separation variable with a binned cut and no systematic
    uncertainties. k4OptHub's `calo.energy_resolution` is a production-quality combined evaluator:
    it reads photons of many energies, calibrates each layer and fits the resolution, with
    bootstrap uncertainties.

## Combining further

A combined evaluator can also read an evaluator that measures the candidate as a whole: another
combined evaluator, or a cost. Such an input names no sample:

```yaml
performance_per_cost:
  implementation: evaluators/merit.py:PerformancePerCost
  roles:
    performance: {evaluator: pi0_rejection}
    cost: {evaluator: construction_cost}
```

This goes to any depth, as long as no evaluator ends up reading itself. In the class, such an
input has no `sample`, `events`, `seed` or `properties`.
