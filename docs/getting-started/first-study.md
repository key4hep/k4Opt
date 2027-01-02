# Your first study

How large should the cells of an electromagnetic calorimeter be? Small cells measure better where a photon went, but
there are more of them to read out. This page answers the question for the CLD detector, first with a few photons and
then with enough of them.

## Make a workspace

```bash
k4opt init my-study
cd my-study
```

It holds two files, both written to be read and changed:

- `studies/example.yaml`: the detector, the photons shot at it, what is measured, and the cell sizes to try.
- `measurements/example.py`: how the measurement works, in Python.

## See what will run

```bash
k4opt explain studies/example.yaml
```

```text
studies/example.yaml: scan of 2 candidates
How large should the cells of an electromagnetic calorimeter be?

Detector
  FCCee/CLD/compact/CLD_o2_v09/CLD_o2_v09.xml

Events
  photons         1 point, 50 events each
    particle      gamma
    energy        10 GeV
    theta         {min: 80 deg, max: 100 deg}
    distribution  uniform
    simulation    changes with cell_size

Measured for each candidate
  shower               measurements/example.py:PhotonShower, once
    photons            photons
    hits               ECalBarrelCollection
    → direction_error  [mrad]
    → cells_hit        [1]

Varied
  cell_size  5.1 mm; 20 mm  geometry.ECal_cell_size

Cost
  2 simulations (100 events)
```

A *candidate* is one version of the detector: here, one cell size. Each `→` line is a metric the measurement
gives, with its unit; a search marks those it decides by.

## Run it

```bash
k4opt run studies/example.yaml --workers 2
```

After one or two minutes:

```text
candidate 2:  complete      cell_size=20 mm  shower.direction_error=1.269 ± 0.095 mrad  shower.cells_hit=176.3 ± 3.0
candidate 1:  complete      cell_size=5.1 mm  shower.direction_error=0.304 ± 0.025 mrad  shower.cells_hit=369.3 ± 4.0
candidates: 2 complete
values:     candidate  cell_size  shower.direction_error  shower.cells_hit
            1          5.1 mm     0.304 ± 0.025 mrad      369.3 ± 4.0
            2          20 mm      1.269 ± 0.095 mrad      176.3 ± 3.0
results:    runs/example/results.csv
```

Photons in cells of 20 mm hit fewer cells, and their direction is known four times worse than with CLD's 5.1 mm. The table
`runs/example/results.csv` holds the same numbers, one in each row, with the unit, the uncertainty and the photons used.

## Get a result you can show

In `studies/example.yaml`, use more photons and more cell sizes:

```yaml
events_per_point: 1000
scan:
  cell_size: [2.5 mm, 5.1 mm, 10 mm, 20 mm]
```

A changed study needs a new place for its results:

```bash
k4opt run studies/example.yaml --workers 4 --output runs/cell-size
```

This took five minutes on lxplus:

| Cell size | Error of the direction | Cells hit by a photon |
| ---: | ---: | ---: |
| 2.5 mm | 0.347 ± 0.006 mrad | 543.7 ± 1.1 |
| 5.1 mm (CLD) | 0.361 ± 0.006 mrad | 369.6 ± 0.8 |
| 10 mm | 0.426 ± 0.007 mrad | 254.6 ± 0.6 |
| 20 mm | 1.138 ± 0.020 mrad | 172.5 ± 0.4 |

<small>Key4hep nightly of December 2026, 1,000 photons of 10 GeV; 915 of them reached the calorimeter as photons.</small>

- **Cells of 20 mm are too large.** The error is three times that of CLD's cells.
- **Cells smaller than 5 mm hardly help here.** What limits the direction is no longer the cell, but how the energy
  of a shower is spread, and how the class computes its center. Before you conclude that a detector does not get
  better, check that the measurement could see it.
- **All cell sizes saw the same photons**, so the differences are more precise than the uncertainties suggest.
- These numbers come from the simulated hits, without noise or reconstruction, and with one photon in each event.
  How well two close showers are told apart is another question.

## Make it yours

The comments in both files name four next steps: several energies, a setting of the measurement, a finer scan, and a
metric of your own. Then:

- [Write a study file](../guides/study-file.md) for another detector or another parameter.
- [Choose the events](../guides/samples.md) for your question.
- [Write a measurement](../guides/measurements.md) for what matters to you.
