# Reuse components

k4OptHub's evaluators and samples are written to serve other studies than the one they came
from. The [catalog](explore/evaluators.md) says what each measures and which detectors it
applies to.

## In a problem

Paths in a problem are relative to the k4OptHub workspace, so put the problem in your k4OptHub
checkout (in a branch) and name components by their path:

```yaml
samples: !include samples/photons/barrel_energy_grid.yaml

evaluators:
  calo.layer_energies:
    implementation: evaluators/calorimetry/layer_energies.py:LayerEnergies
    stage: simulation
    collections: {hits: ECalBarrelModuleThetaMerged}
    settings: {cell_id_encoding: "system:4,cryo:1,type:3,subtype:3,layer:8,module:11,theta:10", layers: 11}
```

Detector specifics (collection names, cell ID encodings, numbers of layers) are settings of the
problem, never constants in the evaluator, so the same evaluator serves another detector by its
settings.

## Check that it applies

An evaluator's documentation states what it assumes of the detector: `calo.layer_energies`, for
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
