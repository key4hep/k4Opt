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
| 2.5 mm | 0.159 ± 0.005 mrad | 488.8 ± 0.9 |
| 5.1 mm (CLD) | 0.254 ± 0.006 mrad | 333.2 ± 0.7 |
| 10 mm | 0.496 ± 0.010 mrad | 229.0 ± 0.5 |
| 20 mm | 1.455 ± 0.026 mrad | 156.0 ± 0.4 |

<small>Key4hep nightly of 2026-12-22, 1000 photons of 10 GeV, θ uniform in 80°–100°; 914 of them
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

**Each step to smaller cells helps less.** From 20 mm to 10 mm, the angular residual falls to a
third, from 10 mm to 5.1 mm to half, from 5.1 mm to 2.5 mm by somewhat more than a third. Each
time, the number of cells a photon fires grows by half.

**The result depends on how the direction is computed.** The evaluator averages the cells in the
core of the shower, weighted by the logarithm of their energy. Averaging all fired cells, weighted
by their energy, gives another picture on the same events: 0.87, 0.87, 0.92 and 1.37 mrad from
2.5 mm to 20 mm, as if cells smaller than 10 mm hardly helped. What limits that average is a few
cells far from the shower, not the size of the cells. The weights matter too: with `LOG_WEIGHT` 6
instead of 5, the residual is 0.30 mrad at 2.5 mm and 1.00 mrad at 20 mm. Before you conclude that
a detector does not get better, check that the evaluator could see it. After a change in the
evaluator only, the events need not be simulated again: add `--reuse runs/cell-size-scan` and a new
`--output`.

**Fired cells are not readout channels.** `fired_cells` counts the cells one photon fires. The
number of channels of the whole calorimeter grows with the inverse square of the cell size:
halving the cells quadruples it. The example evaluator `ecal.channels` estimates it (CLD barrel:
about 9.2 × 10⁷ channels at 5.1 mm and 3.8 × 10⁸ at 2.5 mm), and the
[π⁰ studies](../guides/tune-reconstruction.md) use it as their cost.

**The candidates saw the same showers.** The cell size only changes how the calorimeter is read
out, not its material, so with the same seed every candidate simulated the same photons and the
same showers (checked: each photon leaves the same energy in the calorimeter). That makes the
differences between candidates more precise than from independent events. Compared photon by
photon, relative to 5.1 mm:

| Cell size | Change in angular residual | Uncertainty for independent events |
| ---: | ---: | ---: |
| 2.5 mm | −0.096 ± 0.004 mrad | ± 0.008 mrad |
| 10 mm | +0.242 ± 0.009 mrad | ± 0.012 mrad |
| 20 mm | +1.201 ± 0.025 mrad | ± 0.026 mrad |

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
