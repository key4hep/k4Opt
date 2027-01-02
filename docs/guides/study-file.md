# Write a study file

A study file says which detector is simulated, which particles are shot at it, what is measured, and what is
changed. This one asks how the size of the ECAL cells changes how well CLD sees where a photon went:

```yaml
--8<-- "examples/workspace/studies/cell_size.yaml"
```

It takes the detector from a second file, which other studies share:

```yaml
--8<-- "examples/workspace/configurations/cld.yaml"
```

Before anything runs, look at what k4opt makes of it:

```bash
k4opt explain studies/cell_size.yaml   # what is measured, on which events, and how many
k4opt check studies/cell_size.yaml     # also opens the detector and the files, and tries the reconstruction
```

A mistake is reported with its line, and mostly with what was meant:

```text
k4opt: error: studies/cell_size.yaml:8:5: unknown unit Gev in '10 Gev'
    did you mean 10 GeV?
```

[Every key](../reference/study.md) is listed in the reference.

## Quantities

A quantity is a number, a space and a unit: `10 GeV`, `5.1 mm`, `80 deg`. `10000 MeV` is the same as `10 GeV`.
A number without a unit is written alone. The [units](../reference/study.md#units) k4opt knows are in the
reference.

## Change something

A parameter is a name for something that can change, and `sets` says where:

```yaml
parameters:
  cell_size: {sets: geometry.ECal_cell_size, title: ECAL cell size, min: 0.5 mm}
  range_cut: {sets: simulation.physics.rangecut, title: Range cut of Geant4}
  mip_threshold: {sets: "reconstruction.MyDDMarlinPandora_10ns.Parameters[ECalMipThreshold]"}
  core: {sets: measurements.shower.core, title: Size of the shower core}
```

| `sets:` | Changes |
| --- | --- |
| `geometry.NAME` | a constant of the detector's XML files |
| `simulation.OPTION` | an option of `ddsim`, by its own name |
| `reconstruction.ALGORITHM.PROPERTY` | a property of an algorithm of the `k4run` job; `PROPERTY[key]` is one entry of a map |
| `measurements.NAME.SETTING` | a setting of a measurement |

To find the constants of a detector:

```bash
k4opt geometry inspect FCCee/CLD/compact/CLD_o2_v09/CLD_o2_v09.xml --filter ECal
```

`min` and `max` are the limits of what can be built. A value beyond them is refused. A parameter that no study
varies changes nothing, so a shared file can offer many of them. With `value:`, it has this value wherever nothing
varies it.

### Several places at once

One parameter can set a list of places, and a parameter can follow from others:

```yaml
parameters:
  absorber: {sets: [geometry.Barrel_absorber, geometry.Endcap_absorber], min: 1 mm}
  gap: {sets: geometry.Barrel_gap, min: 0.5 mm}
  layer: {formula: absorber + gap, sets: geometry.Barrel_layer, max: 6 mm}
```

The names of the constants are those of your detector.

A formula has `+ - * / ( )` and `sqrt`, and k4opt checks its units. Where a formula goes beyond its own `min` or
`max`, that detector cannot be built: it is reported as `invalid`, and not simulated.

## Try values

`scan` measures every combination of the values:

```yaml
scan:
  cell_size: [2.5 mm, 5.1 mm, 10 mm, 20 mm]
  mip_threshold: {min: 0.5, max: 2.5, step: 0.5}
```

These are 4 × 5 = 20 candidates. The threshold belongs to the reconstruction, so each cell size is simulated once
and reconstructed five times. `explain` prints the cost:

```text
Cost
  4 simulations (4,000 events), 20 reconstructions
```

A study without `scan` measures the detector as it is. To let k4opt look for the best values itself, see
[Search for the best design](search.md).

## Share parts between studies

`include` takes over what other files say: a detector, samples, measurements. What the study itself says wins.

```yaml
include: [configurations/cld.yaml, samples/photons.yaml]
samples:
  photons: {energy: 20 GeV}                   # the rest of photons as in samples/photons.yaml
simulation:
  with: {physics.list: null}                  # null takes something away
```

- Mappings are joined key by key. A list, a range or a value is replaced as a whole.
- Another `use:` replaces the whole entry, since the options belonged to the old one.
- If two included files disagree, k4opt says so, and the study has to decide.
- `explain` lists everything that was replaced, with both values.

`k4opt describe configurations/cld.yaml` prints what a file offers.

### Paths

Paths start at the workspace, whichever file they are written in. The workspace is the nearest directory above the
study that has a file named `.k4opt-root`. `k4opt init` makes one.

```text
my-workspace/
├── .k4opt-root
├── configurations/   cld.yaml
├── measurements/     photons.py
├── studies/          cell_size.yaml
└── runs/             the results
```

The compact file of a detector is relative to `$K4GEO`, the detectors that come with Key4hep. Paths to detectors,
event files and other data can also be absolute, or start with a variable such as `$CLDCONFIG`.

## Share a question

If several people answer the same question, put it in a file of its own and name it with `problem:` instead of
`include:`. It is joined in the same way, but what it says holds. A study may choose what to scan, but cannot
change the samples, the measurements or their settings:

```yaml
k4opt: 1
title: Smaller cells for the photon direction
problem: problems/photon_direction.yaml
events_per_point: 1000
seed: 42
scan:
  cell_size: [2.5 mm, 5.1 mm]
```

## Let your editor help

```bash
k4opt schema > k4opt.schema.json
```

With this file, an editor completes the keys and marks mistakes. In VS Code, install the YAML extension and
begin a study with:

```yaml
# yaml-language-server: $schema=../k4opt.schema.json
```
