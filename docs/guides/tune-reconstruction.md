# Tune reconstruction

A detector is only as good as its reconstruction, and reconstruction settings tuned for one
geometry need not suit another. k4Opt runs a Gaudi reconstruction, such as CLD's, on every
candidate and lets parameters set its options, alone or together with the geometry.

## Add a reconstruction stage

```yaml title="examples/workspace/samples/pi0.yaml"
--8<-- "examples/workspace/samples/pi0.yaml"
```

The job runs from a private copy of `directory` for every candidate, on the candidate's geometry
and every simulated event. Every other key is passed to the job as an argument (`--cms=240`,
`--truthTracking`). Before anything is simulated, k4opt runs the job with `--dry-run` and these
arguments, so a mistake stops the study at once. [Executors](../reference/executors.md#k4run-reconstruction)
lists the keys.

An evaluator with `Events("reconstruction")` reads the output, here
[`pfo.pi0`](https://github.com/key4hep/k4Opt/blob/main/examples/workspace/evaluators/pfo_pi0.py):
the fraction of π⁰s whose two photons are each reconstructed as a photon of their own
(`pi0.resolved`).

## Bind a parameter to a reconstruction setting

Many reconstruction settings are entries of a map property, such as the parameters of CLD's
Pandora processor. Bind them with `Component.Property[key]`:

```yaml title="examples/workspace/parameters/cld/pandora.yaml"
--8<-- "examples/workspace/parameters/cld/pandora.yaml"
```

Settings that only exist in an XML file of the job, such as Pandora's algorithm settings, are
bound by file and XPath:

```yaml
parameters:
  photon_cone_separation:
    type: continuous
    default: 250.0
    targets:
      reconstruction:
        file: PandoraSettingsCLD/PandoraSettingsDefault.xml
        xpath: //algorithm[@description='PhotonClusterFormation']/ConeApproachMaxSeparation
```

k4opt changes the value in the candidate's copy of the job directory only, and checks that the
job read that copy.

!!! warning "Check that a setting matters"

    That a value is set does not mean the reconstruction uses it. In the example study
    [`cld-pi0-pandora.yaml`](https://github.com/key4hep/k4Opt/blob/main/examples/workspace/studies/cld-pi0-pandora.yaml),
    the photon cone separation above gave identical reconstructed particles in all 100 events
    for values from 50 to 1000 (Key4hep nightly of 2026-12-04). Before a long study, evaluate two
    extreme values on a few events and compare.

## Scan geometry and reconstruction together

```yaml title="examples/workspace/studies/cld-pi0-grid.yaml"
--8<-- "examples/workspace/studies/cld-pi0-grid.yaml"
```

Twelve candidates, but only four simulations: the threshold does not change the simulation, so
candidates of the same cell size share their simulated events, and only the reconstruction runs
again. The study took 9 minutes on 12 workers.

Fraction of π⁰s with both photons reconstructed (`pi0.resolved`):

| Pandora ECAL threshold | 2.5 mm | 5.1 mm (CLD) | 7.5 mm | 10 mm |
| ---: | ---: | ---: | ---: | ---: |
| 0.1 MIP | 0.06 ± 0.02 | **0.61 ± 0.04** | 0.08 ± 0.02 | 0.02 ± 0.01 |
| 0.5 MIP (CLD) | 0.15 ± 0.03 | 0.46 ± 0.04 | 0.06 ± 0.02 | 0.01 ± 0.01 |
| 1.0 MIP | **0.54 ± 0.04** | 0.35 ± 0.04 | 0.06 ± 0.02 | 0.01 ± 0.01 |

<small>142 selected π⁰s of 50 GeV, the same events for every threshold of a cell size; Key4hep
nightly of 2026-12-04.</small>

The best threshold depends on the cell size: finer cells want a higher threshold, CLD's cells a
lower one. Compared at CLD's threshold, 2.5 mm cells look far worse than 5.1 mm; with its own
threshold the gap nearly closes. Comparing geometries at one fixed reconstruction setting can
therefore answer the wrong question. The reconstruction was tuned for CLD's cells, and these
numbers measure the reconstruction as configured, not the cells alone.

To tune the reconstruction anew for every geometry candidate and compare geometries each at its
best, see [Nested optimization](nested-optimization.md).
