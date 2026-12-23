---
title: k4Opt
hide: [toc]
---

![k4Opt](https://raw.githubusercontent.com/key4hep/k4Opt/main/assets/k4opt-logo-light.svg#only-light){ width="300" }
![k4Opt](https://raw.githubusercontent.com/key4hep/k4Opt/main/assets/k4opt-logo-dark.svg#only-dark){ width="300" }

# Detector optimization on Key4hep

k4Opt answers detector design questions by simulation: how fine should calorimeter cells be, how
does the energy resolution depend on the absorber geometry, which reconstruction settings suit a
new layout. You describe the question in two short YAML files; k4Opt builds every candidate
detector, simulates and reconstructs it with the Key4hep tools, measures it, and searches for the
best trade-offs, keeping a complete record of every result.

## Highlights

- Starts from the detector descriptions in [k4geo](https://github.com/key4hep/k4geo): vary any
  geometry constant, simulation or reconstruction option, without changing the detector code.
- Measures what matters for your question, with units and statistical uncertainties, through
  small Python evaluators, your own or [shared ones](hub/index.md).
- Scans, Bayesian optimization, several objectives, constraints, and nested optimization of
  geometry and reconstruction.
- Simulates each candidate once, however many quantities are measured on it, and reuses what it
  has already simulated.
- Records the software, inputs and code behind every number, and resumes a study only on the
  software it was started with.

## A first look

```bash
k4opt optimize examples/workspace/studies/cld-ecal-cell-size-scan.yaml --workers 4 --output runs/cell-size-scan
```

```text
grid: 4 points: ecal_cell_size 2.5, 5.1, 10.0, 20.0
Search ECAL cell size (grid of 4 points) by Angular residual (minimize) and Fired cells (minimize)
each candidate evaluated on 1000 events of 10 GeV γ, evaluation seed 42
trial 2:   valid    feasible    ecal_cell_size=10   .../angular_residual=0.49635   .../fired_cells=229.046
trial 1:   valid    feasible    ecal_cell_size=5.1  .../angular_residual=0.254484  .../fired_cells=333.172
trial 0:   valid    feasible    ecal_cell_size=2.5  .../angular_residual=0.158655  .../fired_cells=488.768
trial 3:   valid    feasible    ecal_cell_size=20   .../angular_residual=1.45538   .../fired_cells=156.01
pareto:   0, 1, 2, 3
```

Trials are printed as they end; the metric labels are shortened here.

Four CLD calorimeter cell sizes, 1000 simulated photons each, in seven minutes: with cells half
the size of CLD's 5.1 mm, each photon fires half again as many cells, and its direction is
measured more than a third better. [Run it yourself](getting-started/first-study.md).

## Get started

- [Install k4Opt](getting-started/installation.md) on lxplus or any machine with CVMFS.
- [Run the quickstart](getting-started/quickstart.md): a complete study in three minutes.
- [Browse k4OptHub](hub/index.md) for studies and evaluators by other
  physicists.
