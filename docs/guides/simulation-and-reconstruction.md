# Simulation and reconstruction

k4opt runs `ddsim` and `k4run` for you. It chooses the detector, the events, the random numbers and the names of the
files. Everything else is yours.

## Options of ddsim

Under `with`, by the names `ddsim --help` prints, without the dashes:

```yaml
simulation:
  with: {physics.list: FTFP_BERT, physics.rangecut: 0.7*mm}
```

Values are passed on as they are written, so a length here is `0.7*mm`, as `ddsim` wants it. A parameter that sets
such an option is given as a quantity, `0.7 mm`.

`numberOfThreads: 4` lets one simulation use four cores. The events are the same, but not their showers.

`k4opt check` asks `ddsim` which options it has (`ddsim --dumpSteeringFile`), once for each Key4hep build, and refuses
a name it does not have. A physics list that is none of Geant4's reference lists is noted; the simulation says whether
Geant4 has it:

```text
studies/cells.yaml:7:21: simulation.with.physics.rangcut: ddsim has no option physics.rangcut
    did you mean physics.rangecut?
```

A `timeout` limits how long one simulation may run: see [Limit the time of a stage](large-studies.md#limit-the-time-of-a-stage).

## A k4run job

```yaml
reconstruction:
  use: CLDReconstruction.py
  directory: $CLDCONFIG/share/CLDConfig
  geometry_option: compactFile
  input_option: inputFiles
  with: {cms: 240, truthTracking: true}
```

| Key | Meaning |
| --- | --- |
| `use` | The options file, relative to `directory` if there is one. |
| `directory` | The directory the job must run in. CLD's reads its settings from there. It runs in a copy, without what Git ignores. |
| `geometry_option` | The job's own option for the detector. Without it, k4opt sets `GeoSvc.detectors`. |
| `input_option` | The job's own option for its input files. Without it, k4opt sets `IOSvc.Input`. |
| `with` | The job's own options, and properties of its algorithms, by the names they have in the job: `ALGORITHM.PROPERTY: VALUE`. |

Before `k4opt run` simulates a candidate, it runs the job without events (`k4run --dry-run`). A property that does not
exist or a value of the wrong kind is found there, and not after an hour of simulation. `k4opt check` does the same
before you start, and names the line of the study and what the job has that comes close:

```text
configurations/cld.yaml:15:19: the reconstruction of pions fails its dry run: the job has no component MyDDMarlinPandora_10s
    close: MyDDMarlinPandora_10ns
```

A sample is reconstructed only if a measurement reads its reconstruction.

## Tune the reconstruction

This study looks for both photons of a π⁰, for two cell sizes and three thresholds of Pandora:

```yaml
--8<-- "examples/workspace/studies/pion_separation.yaml"
```

It took ten minutes with two workers on lxplus, for two simulations and six reconstructions. This is the share of
pions of which both photons were found, among those whose photons have at least 1 GeV each:

| Threshold | Cells of 5.1 mm | Cells of 10 mm |
| ---: | ---: | ---: |
| 0.5 MIP | 0.66 ± 0.03 | 0.08 ± 0.02 |
| 1 MIP | 0.66 ± 0.03 | 0.09 ± 0.02 |
| 2 MIP | 0.58 ± 0.04 | 0.10 ± 0.02 |

At 40 GeV the two photons can be as close as 15 mm when they reach the ECAL, so the size of the cells decides. All
candidates with one cell size saw the same showers, so the thresholds are compared more precisely than the uncertainties
of the single numbers suggest.

The threshold belongs to the reconstruction. The two cell sizes are simulated once each, and reconstructed three
times.

### Settings in XML files

Some settings are not properties of the job, but values in XML files that it reads from its `directory`, such as
those of Pandora. A parameter sets one by its file and an XPath expression:

```yaml
parameters:
  cone_separation: {sets: {reconstruction.file: PandoraSettingsCLD/PandoraSettingsDefault.xml, xpath: "//algorithm[@description='PhotonClusterFormation']/ConeApproachMaxSeparation"}, min: 0}
scan: {cone_separation: [50, 250, 1000]}
```

The job of each candidate runs in its own copy of the directory, with the value written in. The expression must
select one element or one attribute; `k4opt check` shows what it selects otherwise. Without a unit in the file, the
value is a bare number; a parameter with a unit names the one the file expects: `{..., unit: mm}`.

That a value is set does not mean the reconstruction uses it. Before a long study, run two extreme values on a few
events and compare.

## Options for one sample

A sample can have options of its own, which are joined with those above. `null` takes one away:

```yaml
simulation:
  with: {physics.list: FTFP_BERT, physics.rangecut: 0.7*mm}
samples:
  muons:
    particle: mu-
    momentum: 10 GeV
    theta: 90 deg
    simulation:
      with: {physics.rangecut: null}
```

A sample can also have its own `reconstruction`. To compare two reconstructions of the same events, give two samples
the same gun and the same `stream`.

## Files that a job reads

Write a trained model or a calibration as `{file: ...}`. k4opt then hands over the path, and records the content of
the file, so that a new model under the old name is noticed:

```yaml
reconstruction:
  with: {"CaloTopoCluster.calibration": {file: calibrations/ecal.root}}
```

## Your own detector or software

- **A detector of your own:** give the absolute path of its compact file, or set `K4GEO` to your copy of k4geo.
- **Your own builds** of Key4hep packages, set up with `k4_local_repo`, are used as in your shell. A study runs on
  a copy, so you can go on working on them ([what is copied](large-studies.md#keep-working-while-it-runs)).
