# Your first scientific study

The [quickstart](quickstart.md) ran the workflow on 50 photons. This page answers the question
with four cell sizes and 1000 photons each: about 7 minutes with four workers.

## The study

```yaml title="examples/workspace/studies/cld-ecal-cell-size-scan.yaml"
--8<-- "examples/workspace/studies/cld-ecal-cell-size-scan.yaml:6:"
```

Compared with the quickstart, only the cell sizes, the number of events and the seed changed.
The problem is the same.

```bash
k4opt optimize examples/workspace/studies/cld-ecal-cell-size-scan.yaml --workers 4 --output runs/cell-size-scan
```

## The result

```bash
k4opt study show runs/cell-size-scan
```

```text
statistics: each candidate evaluated on 1000 events of 10 GeV γ, evaluation seed 42
parameters: ecal_cell_size  continuous {2.5, 5.1, 10.0, 20.0} mm  (geometry constants.ECal_cell_size)
objectives: gamma_10gev/calo.photon/simulation/ecal_barrel.angular_residual  minimize  (mrad)
            gamma_10gev/calo.photon/simulation/ecal_barrel.fired_cells  minimize  (1)
trials:     4: 4 valid (4 feasible, 0 infeasible)
pareto:     0, 1, 2, 3
...
```

With the uncertainties from `k4opt study trial`:

| Cell size | Angular residual | Fired cells per photon |
| ---: | ---: | ---: |
| 2.5 mm | 0.861 ± 0.035 mrad | 489.9 ± 1.0 |
| 5.1 mm (CLD) | 0.864 ± 0.035 mrad | 332.9 ± 0.7 |
| 10 mm | 0.903 ± 0.035 mrad | 228.2 ± 0.5 |
| 20 mm | 1.331 ± 0.036 mrad | 154.9 ± 0.4 |

<small>Key4hep nightly of 2026-12-04, 1000 photons of 10 GeV, θ uniform in 80°–100°; 926 of them
did not convert in the tracker and enter the residual.</small>

![The four cell sizes on the two objectives](../assets/figures/cell-size-scan-light.png#only-light)
![The four cell sizes on the two objectives](../assets/figures/cell-size-scan-dark.png#only-dark)

<small>The scan drawn by `k4opt.visualization.trials_figure` ([Inspect and compare
results](../guides/inspect-results.md#as-figures)): each point a cell size, the line the Pareto
front.</small>

## Reading it

**There is no single best cell size.** In this scan, each larger cell size fires fewer cells and
has a larger measured residual, so every candidate is on the *Pareto front*: no other candidate is
at least as good in both objectives and better in one. (The front is decided on the measured
values; uncertainties do not enter it.) k4opt reports the front, not a winner; choosing a point on
it is a physics decision.

**The front has a knee.** From 5.1 mm to 2.5 mm, the number of cells a photon fires grows by half
while the angular residual does not change. From 5.1 mm to 20 mm, the residual grows by 50 %. Below a few
millimeters the shower's own fluctuations, not the cell size, limit the direction.

**Fired cells are not readout channels.** `fired_cells` counts the cells one photon fires. The
number of channels of the whole calorimeter grows with the inverse square of the cell size:
halving the cells quadruples it. The example evaluator `ecal.channels` estimates it (CLD barrel:
about 9.2 × 10⁷ channels at 5.1 mm and 3.8 × 10⁸ at 2.5 mm), and the
[π⁰ studies](../guides/tune-reconstruction.md) use it as their cost.

**The uncertainties of neighboring candidates overlap, but their difference is well measured.**
The cell size only changes how the calorimeter is read out, not its material. With the same seed,
the candidates simulated the same showers (checked event by event on the quickstart's photons), so
they are strongly correlated and their differences are far more precise than each value. Compared
photon by photon, relative to 5.1 mm:

| Cell size | Change in angular residual |
| ---: | ---: |
| 2.5 mm | −0.003 ± 0.002 mrad |
| 10 mm | +0.039 ± 0.006 mrad |
| 20 mm | +0.467 ± 0.019 mrad |

This holds because the parameter changes only the readout. A parameter that changes the
material or the shape of volumes changes how Geant4 uses its random numbers: the photons are the
same, but their showers differ, and how correlated such candidates still are has to be measured. See
[Statistical precision](../concepts/statistical-precision.md).

**What the numbers mean.** These are simulation-level quantities: no electronic noise,
digitization, clustering or reconstruction, and one photon per event. The residual measures a
photon's direction, not the ability to separate two nearby showers, which is the main reason for
fine cells in particle flow. Treat the study as a statement about this model, not as CLD's
performance.

## Export and plot

```bash
k4opt study export runs/cell-size-scan --format csv --output cell-size-scan.csv
```

The CSV has one row per trial, with every parameter, objective, uncertainty and unit. For
figures, see [Inspect and compare results](../guides/inspect-results.md).

## Next steps

- [Adapt the study](adapt.md) to a question of your own.
- [Concepts](../concepts/index.md): what problems, studies and evaluators are.
