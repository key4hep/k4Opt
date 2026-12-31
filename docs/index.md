---
title: k4Opt
hide: [toc]
---

![k4Opt](https://raw.githubusercontent.com/key4hep/k4Opt/main/assets/k4opt-logo-light.svg#only-light){ width="300" }
![k4Opt](https://raw.githubusercontent.com/key4hep/k4Opt/main/assets/k4opt-logo-dark.svg#only-dark){ width="300" }

# Detector optimization on Key4hep

k4Opt answers detector design questions by simulation: how fine should calorimeter cells be, how does the energy
resolution depend on the absorber, which reconstruction settings suit a new layout. You describe the question in one
YAML file. k4Opt builds every candidate detector, simulates and reconstructs it with Key4hep, measures it, and keeps a
complete record of every result.

- **Any detector of [k4geo](https://github.com/key4hep/k4geo).** Change any constant of the geometry, any option of the
  simulation or the reconstruction, without touching the detector's code.
- **Your own measurements.** A short Python class turns events into numbers, with units and uncertainties.
- **Nothing is simulated twice.** Detectors that differ only in the reconstruction share their simulation, and a
  study that was stopped goes on where it was.
- **On one machine or many.** The same study runs on your cores, on HTCondor or on Slurm.

## A first look

```yaml
--8<-- "examples/workspace/studies/cell_size.yaml"
```

```bash
k4opt run studies/cell_size.yaml --workers 4
```

```text
candidate 2:  complete      cell_size=5.1 mm  shower.direction_error=0.3612 ± 0.0063 mrad  shower.cells_hit=369.56 ± 0.79
candidate 3:  complete      cell_size=10 mm  shower.direction_error=0.4265 ± 0.0073 mrad  shower.cells_hit=254.58 ± 0.59
candidate 4:  complete      cell_size=20 mm  shower.direction_error=1.138 ± 0.020 mrad  shower.cells_hit=172.54 ± 0.44
candidate 1:  complete      cell_size=2.5 mm  shower.direction_error=0.3466 ± 0.0062 mrad  shower.cells_hit=543.7 ± 1.1
candidates: 4 complete
values:     candidate  cell_size  shower.direction_error  shower.cells_hit
            1          2.5 mm     0.3466 ± 0.0062 mrad    543.7 ± 1.1
            2          5.1 mm     0.3612 ± 0.0063 mrad    369.56 ± 0.79
            3          10 mm      0.4265 ± 0.0073 mrad    254.58 ± 0.59
            4          20 mm      1.138 ± 0.020 mrad      172.54 ± 0.44
results:    runs/cell_size/results.csv
```

Four cell sizes of the CLD calorimeter with 1,000 photons each, in five minutes: cells of 20 mm lose the direction of
the photon, and cells smaller than CLD's 5.1 mm hardly improve it.

## Get started

- [Install k4Opt](getting-started/installation.md) on lxplus or any machine with CVMFS.
- [Run your first study](getting-started/first-study.md) in two minutes.
