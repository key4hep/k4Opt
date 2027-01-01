# Search for the best design

A scan measures the values you list. A search chooses them itself: a strategy proposes a design, k4opt measures it, and
the strategy learns from the result what to try next. This pays off for several parameters, where a scan of every
combination would take too long. Each design that is measured is a candidate, and a trial of the search.

## A first search

How few readout channels does the barrel of the CLD ECAL need, if it has to see the direction of a 10 GeV photon to 0.5
mrad? This is in the [example workspace](https://github.com/key4hep/k4Opt/tree/main/examples/workspace):

```yaml
--8<-- "examples/workspace/studies/fewest_channels.yaml"
```

- `parameters` says between which values to search. The parameters themselves are declared as
  [for a scan](study-file.md), here in `configurations/cld.yaml`.
- `objectives` says what to make small or large, `constraints` what a design has to meet.
- `trials` is how many designs are measured at most.

Like any study, it runs with:

```bash
k4opt run studies/fewest_channels.yaml --workers 5
```

The twenty designs took 13 minutes on lxplus. Each is reported as it ends:

```text
candidate 5:  complete      cell_size=10.1547 mm  readout.channels=2.31615e+07
candidate 3:  complete      cell_size=5.9376 mm  readout.channels=6.77452e+07
...
candidate 7:  infeasible    cell_size=15.1084 mm  shower.direction_error is 0.669548 mrad, max 0.5 mrad
...
candidate 19:  infeasible    cell_size=14.4165 mm  shower.direction_error is 0.641356 mrad, max 0.5 mrad
candidate 20:  infeasible    cell_size=12.3925 mm  shower.direction_error is 0.536777 mrad, max 0.5 mrad
candidates: 14 complete, 6 infeasible
best:       candidate 16  cell_size=11.3715 mm  readout.channels=1.84699e+07
            measured only on the events that selected it
results:    runs/fewest_channels/results.csv
```

The first ten designs are spread over the whole range. Most of the later ones lie between 9 and 13 mm, around the limit.
These are the designs next to it, from `results.csv`:

| Candidate | Cell size | Channels of the barrel | Angle between photon and shower |
| --- | --- | --- | --- |
| 17 | 10.80 mm | 20.5 million | 0.466 ± 0.012 mrad |
| 15 | 11.17 mm | 19.2 million | 0.468 ± 0.012 mrad |
| **16** | **11.37 mm** | **18.5 million** | **0.476 ± 0.012 mrad** |
| 20 | 12.39 mm | 15.6 million | 0.537 ± 0.013 mrad |

So cells of 11.4 mm seem to be enough, and those of 12.4 mm are too large. More trials would not say much more: the
uncertainties are as large as the differences between the best designs. That takes more events.

## Choose the objectives

An objective is a number that a measurement returns, `NAME.METRIC`. If it has several values, say which:

```yaml
optimize:
  objectives:
    - {minimize: resolution.resolution, at: {energy: 10 GeV}}
    - {minimize: readout.channels}
```

With several objectives there is usually no single best design. k4opt then names all designs that no other one beats in
every objective, and the choice between them is yours. If you know what you need, a constraint makes the search
simpler: the fewest channels at 0.5 mrad, instead of channels against mrad.

A constraint on all values of a metric has `at: every`:

```yaml
optimize:
  constraints:
    - {metric: resolution.resolution, at: every, max: 20 %}
```

A design that misses a constraint is measured in full and reported as `infeasible`. The strategy learns from how far it
is off.

## Keep impossible designs out

A design that cannot be built should cost no simulation:

- **Limits of parameters and formulas.** A design beyond the `min` or `max` of a
  [formula](study-file.md#several-places-at-once) is `invalid`, and the strategy learns how far it is beyond.
- **A measurement without events.** A class that reads no events, such as a check for overlaps, runs before the
  simulation. If it calls `self.invalid("...")`, nothing is simulated for this design.

## Choose the strategy

| | |
| --- | --- |
| `strategy: optuna` | Learns from the results, with the sampler TPE of [Optuna](https://optuna.org). Designs are drawn at random until ten have finished; with `--workers 5` these are about the first 14. It proposes no design twice. |
| `strategy: grid` | Every combination, for parameters with a list of values or a `step`. Unlike `scan`, it judges the results by the objectives. |
| `strategy: {use: FILE.py:CLASS}` | [Your own](#write-your-own-strategy). |

As a start, give Optuna about 20 trials for each parameter. Whether that was enough shows in `results.csv`: the best
design should no longer change towards the end. To go on, raise `trials` in the study and give the same command again.
What was measured counts. Anything else that you change, such as a limit or the number of events, makes it another
study, with another `--output`.

## Tune each design

A design is judged fairly only if the rest is tuned for it. Pandora's threshold that suits small cells may not suit large
ones. `inner` is a search inside each design: it finds the best threshold for this cell size, and the outer search
compares the cell sizes at their best.

```yaml title="studies/tuned_cells.yaml"
--8<-- "examples/workspace/studies/tuned_cells.yaml"
```

With `--workers 4` it took 19 minutes on lxplus, for 8 simulations and 16 reconstructions. The share of pions of which
Pandora found both photons:

| Cell size | Best threshold | On the events that chose it | On new events | Channels of the barrel |
| --- | --- | --- | --- | --- |
| 4 mm | 1 MIP | 0.750 ± 0.031 | 0.712 ± 0.033 | 149 million |
| **6 mm** | **0.5 MIP** | **0.526 ± 0.036** | **0.508 ± 0.036** | **66 million** |
| 8 mm | 0.5 MIP | 0.182 ± 0.028 | 0.183 ± 0.028 | 37 million |
| 10 mm | 2 MIP | 0.099 ± 0.022 | 0.073 ± 0.019 | 24 million |

Cells of 6 mm are the largest that meet 0.4. The line of each threshold is reported as it ends, as `candidate 2.1`, the
first threshold for candidate 2:

```text
candidate 2.1:  complete      cell_size=6 mm  mip_threshold=0.5  separation.resolved=0.526 ± 0.036  readout.channels=6.63435e+07
candidate 2.2:  complete      cell_size=6 mm  mip_threshold=1  separation.resolved=0.490 ± 0.036  readout.channels=6.63435e+07
candidate 2.3:  complete      cell_size=6 mm  mip_threshold=2  separation.resolved=0.443 ± 0.036  readout.channels=6.63435e+07
candidate 2:  complete      cell_size=6 mm  mip_threshold=0.5  readout.channels=6.63435e+07  separation.resolved=0.508 ± 0.036
```

- For each cell size, the thresholds are compared on the same events. The best one is then measured again on new events,
  and only this result counts for the outer search.
- `inner` has one objective, which may be another than that of the outer search. A constraint of `inner` holds for the
  design too.
- If no threshold meets the constraints, the one that misses them least goes on. If none can be measured, the design
  ends as they did.
- All that was tried for candidate 3 is in `inner/000003`, with a `results.csv` of its own.
- Parameters of the detector belong to the outer search, those of the reconstruction and the measurement to `inner`: a
  simulation then serves all that is tried inside. `k4opt explain` says what it costs.
- Samples from files need `events_per_point`. The new events are those that follow in the files.

## Write your own strategy

A strategy is a Python class that looks at the results so far and proposes the next design. This one measures the center
of the range and one step to each side, moves to the best of these, and halves the step where the center is the best:

```python title="strategies/compass.py"
--8<-- "examples/workspace/strategies/compass.py"
```

A study names it like a measurement, and gives its settings under `with`:

```yaml title="studies/compass.yaml"
--8<-- "examples/workspace/studies/compass.yaml"
```

With `--workers 3` it measured 9 designs in 12 minutes and stopped by itself. Optuna found nearly the same size, 11.37 mm, with 20:

```text
$ k4opt run studies/compass.yaml --workers 3
...
candidate 7:  infeasible    cell_size=12.34375 mm  shower.direction_error is 0.525982 mrad, max 0.5 mrad
candidate 8:  complete      cell_size=10.703125 mm  readout.channels=2.08487e+07  shower.direction_error=0.462 ± 0.011 mrad  shower.cells_hit=245.34 ± 0.75
candidate 9:  infeasible    cell_size=11.796875 mm  shower.direction_error is 0.515409 mrad, max 0.5 mrad
candidates: 5 complete, 4 infeasible
best:       candidate 1  cell_size=11.25 mm  readout.channels=1.8871e+07
            measured only on the events that selected it
results:    runs/compass/results.csv
```

What to know when you write one:

- `propose` returns one design, `None` to wait for those that are still measured, or raises `Stop` when it is done.
- The object is made anew for each proposal. All it knows is in `self.trials` and `self.running`, so a search that was
  stopped goes on as if it had not been.
- Smaller objectives are always better. For `maximize`, the strategy sees the value with the other sign.
- `constraints = True` promises that the class looks at the constraints. A study with constraints is refused without it,
  as it is for lists of values (`discrete`) and for more than one objective (`several_objectives`).

`k4opt check` asks the class for its first design. All that it can see is in the
[reference](../reference/strategy-api.md).

## Do not trust the best result too much

The best of many designs is partly the best because its events were lucky. All designs see the same generated
particles, which helps, but their showers fluctuate. The more trials and the fewer events, the larger the effect:

- An objective that fluctuates looks better for the winner than it is.
- With a constraint, the winner may in truth miss the limit. The search above looks for designs right at the limit, so
  this can easily happen to it.

So leave a margin, and measure the design again with other events before you rely on it. This is a study of its own:

```yaml
k4opt: 1
title: Are cells of 11.4 mm really enough?
include: studies/fewest_channels.yaml
optimize: null
scan: {cell_size: [11.4 mm]}
seed: 43
events_per_point: 5000
```

In the search, the best design reached 0.476 ± 0.012 mrad with 500 events. With these 5,000 new ones it is
0.498 ± 0.009 mrad: just within the limit, and too close to it to be sure.

`confirm: {candidates: 0}` says that the search does not do so itself.

## Save time

- `k4opt explain` says how much the search can cost, and names samples that no objective or constraint reads.
- Few events are often enough to tell good designs from bad ones. An uncertainty much smaller than the differences you
  look for is a waste.
- With `--workers 5`, five designs are measured at once, and the strategy knows less when it proposes. Up to a quarter
  of the trials at once is fine.
