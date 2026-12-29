# Reuse components

The evaluators and samples of k4OptHub's studies can serve other studies, too. [The Hub in k4Opt Studio](https://k4opt-dashboard.app.cern.ch/?hub&kind=evaluator) says what each measures and which detectors it
applies to.

## In a problem

Paths in a problem are relative to the k4OptHub workspace, so put the problem in your k4OptHub
checkout (in a branch) and name components by their path:

```yaml
samples:
  photons:
    generation:
      particle: gamma
      energy: {values: [1, 2, 5, 10, 20, 50, 100, 150], unit: GeV}
      direction: {distribution: uniform, theta: [85, 95], phi: [0, 360], unit: deg}
    simulation: {physics.list: FTFP_BERT}

evaluators:
  calo.energy_resolution:
    implementation: evaluators/calorimetry/energy_resolution.py:EnergyResolution
    collections: {hits: ECalBarrelModuleThetaMerged}
    inputs:
      energies:
        samples: [photons]
```

The samples can be copied from their page in [the Hub](https://k4opt-dashboard.app.cern.ch/?hub&kind=samples).
With the same particles, you can compare your detector with the ones studied there.

What depends on the detector, such as the name of a collection, is given in the problem or read
from the simulated file, never a constant in the evaluator. So the same evaluator serves another
detector.

What an evaluator reads and which settings it has, with units, limits and defaults, is on its page in
Studio, or in the terminal:

```bash
k4opt evaluator show evaluators/calorimetry/energy_resolution.py:EnergyResolution
```

## Check that it applies

An evaluator's documentation states what it assumes of the detector: `calo.energy_resolution`, for
example, needs a calorimeter that records its passive deposits, and does not apply to CLD's
silicon-tungsten ECAL. Read it before using a component on another detector, and check its output
on a few events: the numbers of an evaluator outside its assumptions can look valid and still be
wrong.

## Geometry checks

`geometry.check` builds every candidate's geometry, checks it for overlaps and for volume IDs that
do not fit the readout, and reports quantities DD4hep derived from the parameters. Mark it
`required: true` so that a broken candidate is invalid rather than measured:

```yaml
evaluators:
  geometry.check:
    implementation: evaluators/geometry/dd4hep_check.py:GeometryCheck
    required: true
    settings: {overlaps_in: ECalBarrel, quantities: {ECalBarrelNumPlanes: "1"}}
```
