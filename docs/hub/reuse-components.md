# Reuse components

k4OptHub's evaluators and samples are written to serve other studies than the one they came
from. [The Hub in k4Opt Studio](https://k4opt-dashboard.app.cern.ch/?hub&kind=evaluator) says what each measures and which detectors it
applies to.

## In a problem

Paths in a problem are relative to the k4OptHub workspace, so put the problem in your k4OptHub
checkout (in a branch) and name components by their path:

```yaml
samples: !include samples/photons/barrel_energy_grid.yaml

evaluators:
  calo.energy_resolution:
    implementation: evaluators/calorimetry/energy_resolution.py:EnergyResolution
    collections: {hits: ECalBarrelModuleThetaMerged}
    inputs:
      energies:
        samples: [gamma_1gev, gamma_2gev, gamma_5gev, gamma_10gev, gamma_20gev, gamma_50gev, gamma_100gev, gamma_150gev]
```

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
