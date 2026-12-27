# Optimize a detector geometry

This guide varies a value of a k4geo geometry and lets an optimizer search it.

## Find the value

Geometries are DD4hep compact XML files. `k4opt geometry inspect` lists every value k4opt can
change, with the reference to use:

```bash
k4opt geometry inspect FCCee/CLD/compact/CLD_o2_v09/CLD_o2_v09.xml --filter ECal_cell_size
```

```text
FCCee/CLD/compact/CLD_o2_v09/ECalBarrel_o2_v01_03.xml  (4)
     ECal_cell_size.name                            ECal_cell_size
     constants.ECal_cell_size                       5.1*mm
     ECalBarrelCollection.segmentation.grid_size_x  ECal_cell_size
```

A constant is named by its name (`ECal_cell_size`). Any other attribute is named by the
reference in the first column, such as `InnerTrackerBarrel.layer[id=1].rphi_layout.nphi`.
Geometry paths are relative to `$K4GEO`, the k4geo of the active stack.

A `U` in front of a constant means that nothing else in the geometry files uses it, such as
`InnerTracker_inner_radius` in CLD. Changing it does nothing, unless the detector's C++ code reads
the constant by its name. k4opt warns when a parameter sets such a constant. If all trials of a
study then have the same objective values, `k4opt study show` says so: this means that the parameter
had no effect on them, not that the detector does not depend on it.

## Bind a parameter to it

```yaml
parameters:
  ecal_cell_size:
    type: continuous
    unit: mm
    default: geometry          # CLD's value, read from the geometry: 5.1 mm
    targets: {geometry: ECal_cell_size}
```

k4opt writes each candidate's value into a private copy of the geometry as `<value>*mm`. The
original is never modified. A parameter can set several values at once
(`geometry: [ECal_cell_size, ECal_endcap_cell_size]`).

Where the geometry has a unit, the parameter needs one of the same kind: DD4hep reads a bare number
in cm, GeV or rad, so `6.0` in place of `5.1*mm` would be a cell of 6 cm. k4opt refuses that.

## Search it

```yaml title="examples/workspace/studies/cld-ecal-granularity.yaml"
--8<-- "examples/workspace/studies/cld-ecal-granularity.yaml:6:"
```

Optuna's TPE sampler starts with 10 random candidates, then proposes where the results so far
look most promising. With two objectives it spreads the trials along the Pareto front. Set the
strategy's `seed` to make the proposals reproducible with one worker; with several workers they
also depend on the order in which trials end.

```bash
k4opt optimize examples/workspace/studies/cld-ecal-granularity.yaml --workers 8 --output runs/cld-ecal-granularity
```

## When one value implies others

Often a parameter cannot change alone: in the ALLEGRO ECAL, changing the absorber inclination
changes how many plates fit and how long each readout layer is. `geometry.changes` writes such
values into the geometry of every candidate, as DD4hep expressions of the parameters' constants,
and says what they are for. This excerpt shows the first of the 11 readout layers; the others are
written in the same way, and without them the plates do not fit:

```yaml title="Excerpt: not a complete geometry"
geometry:
  file: FCCee/ALLEGRO/compact/ALLEGRO_o1_v03/ALLEGRO_o1_v03.xml
  description: For each inclination, the plates and readout layers are adapted to fit.
  changes:
    - title: Number of plates
      description: As many as keep the liquid-argon gap at the inner radius close to nominal.
      set:
        ECalBarrelNumPlanes: 2*round(pi/asin((Pb_thickness + 0.1*mm + 0.1*mm + Sensitive_thickness + 1.2*mm)/(2*EMBarrel_rmin*cos(InclinationAngle)))/2)
    - title: Liquid-argon gap
      description: The gap that this number of plates leaves.
      set:
        EM_barrel.active.thickness: 2*EMBarrel_rmin*cos(InclinationAngle)*sin(pi/ECalBarrelNumPlanes) - Pb_thickness - Steel_thickness - Glue_thickness - readout_thickness
    - title: Readout layers
      description: Each layer keeps its nominal share of the plate length.
      set:
        EM_barrel.layers.layer[1].thickness: planeLength*2.33596/57.39372
        # layers 2 to 11: each with its own nominal length
parameters:
  ecal_plate_inclination: {type: continuous, unit: deg, default: 50.18, targets: {geometry: InclinationAngle}}
```

The study then measures a *family* of designs, and its result is only as meaningful as these
choices. Say for each change why it is made, and whether what it preserves is preserved exactly or
approximately: Studio shows this to everyone who opens the study. For a single value that needs no
explanation, `set: {ECalBarrel_outer_radius: 2399*mm}` below `file` is enough. The complete example
is the [ALLEGRO absorber inclination study](../hub/index.md) in k4OptHub.

## Reject geometries that do not work

A candidate whose geometry cannot be built, or that Geant4 refuses, ends as `failed`, and the
study continues. To catch problems that do not stop the simulation, such as overlaps, add an
evaluator that checks the geometry and mark it `required: true`: the candidate is then `invalid`
when the check fails. k4OptHub provides one, `geometry.check`, for any DD4hep geometry
([Reuse k4OptHub components](../hub/reuse-components.md#geometry-checks)).
