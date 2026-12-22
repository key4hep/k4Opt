# Quickstart

This page runs a complete k4Opt study in about three minutes: two ECAL cell sizes of the CLD
detector, each simulated with 50 photons and measured. It shows the workflow; with so few photons
the numbers are not yet a measurement. The [next page](first-study.md) makes one.

Run everything from the `k4Opt` directory, after `source setup.sh`
([Installation](installation.md)).

## The question

CLD's electromagnetic calorimeter has 5.1 mm × 5.1 mm silicon cells. Finer cells measure a
photon's direction better, but every photon fires more cells, and the detector needs more readout
channels. How does the cell size trade one against the other?

## The study

A study says what to vary and on which events:

```yaml title="examples/workspace/studies/quickstart.yaml"
--8<-- "examples/workspace/studies/quickstart.yaml:6:"
```

It refers to a *problem*,
[`problems/cld-ecal-granularity.yaml`](https://github.com/key4hep/k4Opt/blob/main/examples/workspace/problems/cld-ecal-granularity.yaml),
which says what can be varied and how a candidate is measured: the CLD geometry, the parameter
`ecal_cell_size` and the geometry constant it sets, 10 GeV photons fired into the barrel, and the
evaluator `calo.photon`, which measures two things per photon:

- `ecal_barrel.angular_residual`: the angle between the photon's true direction and the direction
  from the vertex to the center of the shower, in mrad;
- `ecal_barrel.fired_cells`: the number of cells above 70 keV.

## Check what it will do

```bash
k4opt explain examples/workspace/studies/quickstart.yaml
```

```text
quickstart · problem cld-ecal-granularity ─────────────────────────────────────

Parameters
ECAL cell size   5.1 · 20 mm   → geometry ECal_cell_size

Search
search ECAL cell size (grid of 2 points)
└── compare by ▼ Angular residual and ▼ Fired cells

Each candidate · evaluation seed 1
                                            runs  changes with
geometry         CLD_o2_v09.xml                   ECAL cell size
10 GeV γ · 50 events
├── generation   gun, run by ddsim
├── simulation   ddsim                        2×  ECAL cell size
└── calo.photon  calo_photon.py:CaloPhoton    2×  ECAL cell size
    ├── ▼ Angular residual
    └── ▼ Fired cells

At most · if every stage succeeds
simulation 2× (100 events) · calo.photon 2×
```

Read it top to bottom: what each parameter changes in the detector or the software, how the
candidates are chosen and compared, then what runs for each candidate, at most how many times,
and which parameters make it run again. A task that no searched parameter changes runs once and is
shared by every candidate. Nothing has run yet. `explain` is free: use it before every study.

## Run it

```bash
k4opt optimize examples/workspace/studies/quickstart.yaml --workers 2 --output runs/quickstart
```

For each cell size, k4opt writes the modified geometry, simulates the photons with ddsim and runs
the evaluator. `--workers 2` runs both candidates at once.

```text
trial 0:   valid    feasible    ecal_cell_size=5.1  .../ecal_barrel.angular_residual=0.231833  .../ecal_barrel.fired_cells=337.532
trial 1:   valid    feasible    ecal_cell_size=20  .../ecal_barrel.angular_residual=1.29551  .../ecal_barrel.fired_cells=156.872
study:    quickstart-d22227b0, 2 objective(s), 0 limit(s), runs/quickstart/study.json
trials:   2: 2 valid (2 feasible, 0 infeasible)
pareto:   0, 1
```

The metric labels are shortened here. Most of the three minutes is Geant4 starting up.

## Look at one result

```bash
k4opt study trial runs/quickstart 0
```

```text
trial:      0: valid, feasible, on the Pareto front
candidate:  ecal_cell_size = 5.1 mm
objectives: gamma_10gev/calo.photon/simulation/ecal_barrel.angular_residual = 0.23183293429622132 ± 0.017971108081624453 mrad, minimize
            gamma_10gev/calo.photon/simulation/ecal_barrel.fired_cells = 337.531914893617 ± 2.7332622520045384 1, minimize
...
```

Every value comes with its statistical uncertainty, here the standard error of the mean over the
photons. Cells of 5.1 mm measure the direction to 0.23 ± 0.02 mrad, cells of 20 mm to
1.30 ± 0.10 mrad: 50 photons are enough to tell these two apart. Closer cell sizes need more
photons, as on the next page.

Everything a trial did is in `runs/quickstart/trial-000000/`: the geometry, the simulated events
and `summary.json`, the record of what was run, on which software, and what it measured.

## Next steps

- [Your first scientific study](first-study.md): the same question, with enough photons to
  answer it.
