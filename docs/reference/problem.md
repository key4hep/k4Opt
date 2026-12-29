# Problem file

A problem file (`schema_version: k4opt.problem/v1alpha1`) describes what can be varied in a
detector and how a candidate is measured. What to vary, on how many events, and by which criteria
is a [study's](study.md). For an introduction, see
[Problems and studies](../concepts/problems-and-studies.md).

```yaml title="examples/workspace/problems/cld-ecal-granularity.yaml (excerpt)"
--8<-- "examples/workspace/problems/cld-ecal-granularity.yaml:12:40"
```

`k4opt problem resolve PROBLEM` prints a problem as k4opt reads it, with every include resolved
and every default filled in. `k4opt explain PROBLEM` says what each parameter changes.

!!! note "Draft schema"

    `v1alpha1` is a draft: incompatible changes are possible until `v1`.

## Top level

| Key | Required | Meaning |
| --- | --- | --- |
| `schema_version` | yes | `k4opt.problem/v1alpha1` |
| `name` | no | A label; the file name when omitted. |
| `timeout` | no | Seconds every stage and evaluation may take, unless it sets its own. Needs worker processes (`--workers`). |
| `geometry` | yes | The compact file, and optionally values written into it for every candidate ([below](#geometry)). |
| `parameters` | yes | What varies between candidates ([below](#parameters)). |
| `stages` | no | Stage settings shared by all samples ([below](#stages)). |
| `samples` | no | The events a candidate is measured on ([below](#samples)). Not needed if no evaluator reads a stage. |
| `evaluators` | yes | What measures a candidate ([below](#evaluators)). |

A problem has no objectives, constraints, search ranges, event counts or seeds: those belong to
the study, so that one problem serves many studies.

Paths in a problem are relative to its [workspace root](workspaces.md), never to the current
directory.

## `geometry`

Either the compact file as a string, relative to `$K4GEO`:

```yaml
geometry: FCCee/CLD/compact/CLD_o2_v09/CLD_o2_v09.xml
```

or a mapping with the file and what is written into the geometry of every candidate:

| Key | Meaning |
| --- | --- |
| `file` | The compact file, relative to `$K4GEO`. |
| `description` | What a reader should know of the detector as this problem studies it, for example which dimensions stay the same. |
| `set` | Attribute reference → value. A reference is a constant's name or the reference `k4opt geometry inspect` prints. A value is written as text, so it may be a DD4hep expression of the constants (`2*EMBarrel_rmin*cos(InclinationAngle)`); a number needs a unit (`2.5*mm`) if it is fractional or the geometry has one there. `true`, `false` and integers are written as given. |
| `changes` | The same, explained: a list of [changes](#geometry-changes), instead of `set`. |

Use them for what has to change with a parameter elsewhere in the geometry, and for what every
candidate needs but the geometry lacks, such as making passive material sensitive. An attribute
is either written here or set by a parameter, not both.

### Geometry changes

`set` is enough for a value that needs no explanation. Otherwise list the `changes`, each with what
it is for. k4Opt Studio shows the titles and descriptions, and the expressions on demand:

```yaml title="Excerpt: not a complete geometry"
geometry:
  file: FCCee/ALLEGRO/compact/ALLEGRO_o1_v03/ALLEGRO_o1_v03.xml
  description: For each inclination, the readout layers are adapted to the plate length.
  changes:
    - title: Readout layers
      description: Each layer keeps its nominal share of the plate length.
      set:
        EM_barrel.layers.layer[1].thickness: planeLength*2.33596/57.39372
        EM_barrel.layers.layer[2].thickness: planeLength*4.75685/57.39372
        # layers 3 to 11: each with its own nominal length
```

| Key | Required | Meaning |
| --- | --- | --- |
| `title` | yes | What changes, in one line. |
| `description` | no | Why, and how exactly: what stays the same, and whether exactly or approximately. |
| `set` | yes | Attribute reference → value, as above. An attribute can be in one change only. |

Titles and descriptions are the author's words: k4opt does not check them against the expressions.
They do not affect the simulation, and a study can be resumed after they were edited.

The [ALLEGRO absorber inclination](https://github.com/key4hep/k4OptHub/blob/main/problems/allegro/o1_v03/ecal_plate_inclination.yaml)
problem in k4OptHub is a complete example.

## `parameters`

Name → parameter. A name has lowercase letters, digits and `_`, starts with a letter, and has at
most 64 characters. It is what studies, records and `--param` use.

| Key | Required | Meaning |
| --- | --- | --- |
| `type` | yes | `continuous`, `integer` or `categorical`. |
| `choices` | categorical only | The values: unique strings, booleans or numbers, not mixed. |
| `unit` | if the geometry has one | The unit of the parameter's numbers: `um`, `mm`, `cm`, `m`, `mrad`, `rad`, `deg`, `MeV`, `GeV`, `TeV`, `ns`, `ms`, `s` or `tesla`. Required where the geometry holds a value with a unit (`5.1*mm`). Not for categorical parameters: write the unit into each choice (`'5*mm'`). |
| `default` | no | The reference value. `geometry` takes the value the geometry holds at the parameter's geometry target (continuous or integer parameters). Without a default, every candidate must give a value. |
| `targets` | yes | Where the value goes: the [parameter bindings](#targets). |
| `title` | no | What figures and Studio show instead of the name (one line, no unit). |

A problem has no bounds: search ranges are the study's. Numeric values sent to the geometry or
to a stage option must be exactly representable as doubles.

### Targets

`targets` maps a kind of target to one target, or a list of them:

| Key | Target | Value written as |
| --- | --- | --- |
| `geometry` | A constant (`ECal_cell_size`) or any attribute, by the reference `k4opt geometry inspect` prints. | A DD4hep expression: `6.0*mm` if the parameter has a unit. |
| `generation`, `simulation`, `reconstruction` | An option of that stage: `physics.rangecut`, or `{option: ..., samples: [...]}` when the problem has several samples. | As the stage's executor reads it ([executors](executors.md)). |
| `reconstruction` | A value in an XML file of the job's directory: `{file: PATH, xpath: EXPRESSION, samples: [...]}`. | The value's text. |
| `evaluators` | `{evaluator-name: setting}` or `{evaluator-name: [settings]}`. Only settings the evaluator declares. | `{value, unit}` if the parameter has a unit, else the value. |

```yaml
targets:
  geometry: [ECal_cell_size, ECal_endcap_cell_size]
  simulation: {option: physics.rangecut, samples: [gamma_10gev]}
  evaluators: {calo.photon: threshold}
```

A target can be set by one parameter only. A parameter cannot set k4opt's own stage keys
(`executor`, `file`, `events`, `seed`, `timeout`, `edits`), the gun's `direction` or `vertex`,
`numberOfThreads`, a ddsim flag, list or file option, or a reconstruction's `options`,
`directory`, `geometry` or `input`.

An evaluator setting accepts a parameter whose values fit what the evaluator declares:

| The evaluator declares | The parameter's values |
| --- | --- |
| a number with a `unit` | numbers with a unit of the same dimension (converted) |
| `float` | numbers without a unit |
| `int` | integers without a unit |
| `str`, `Literal`, `bool` | strings, the strings it lists, booleans |

All of the parameter's values must be within the limits of the setting.

## `samples`

Name → sample (same naming rules as parameters). Each sample has stage keys, and optionally:

| Key | Meaning |
| --- | --- |
| `title` | What figures and Studio show. |
| `properties` | Free-form data for evaluators, such as a cross section: `.properties` of an [input](evaluator-api.md#inputs). |

| Stage | Reads | Default executor | Or read from |
| --- | --- | --- | --- |
| `generation` | nothing | `gun`, a particle gun fired inside ddsim | `file:`, an event file ddsim reads (HepMC, ...) |
| `simulation` | generation, candidate geometry | `ddsim` | `files:`, [EDM4hep files you have](executors.md#existing-events-simulation-reconstruction) |
| `reconstruction` | simulation, candidate geometry | `k4run` | `files:`, the same |

A stage that runs a program may also set `timeout` (seconds). `events` and `seed` are refused here: they are the study's. Executor options are listed in [Executors](executors.md).

To measure at several energies, particles or angles, give the particle gun a list of
[`values`](executors.md#several-values): one sample then stands for all of them.

## `stages`

Stage → settings every sample starts from. A sample's own stage completes the shared one key by
key; a nested value (an `energy`, a `direction`) replaces the shared one whole. A stage read from a
`file` or `files`, or with another `executor`, replaces the shared stage.

```yaml
stages:
  generation: {momentum: {value: 50, unit: GeV}, direction: {distribution: uniform, theta: [80, 100], phi: [0, 360], unit: deg}}
  simulation: {physics.list: FTFP_BERT}
samples:
  photons: {generation: {particle: gamma}}
  pions: {generation: {particle: pi0}}
```

## `evaluators`

Name → evaluator entry. The name (letters, digits, `.`, `_`, `-`) is how studies, parameter
targets and records refer to this measurement. Names must differ ignoring case, and cannot be
`geometry` or a stage name.

| Key | Meaning |
| --- | --- |
| `implementation` | `FILE.py:Class` (relative to the workspace root) or `package.module:Class`. May be left out and given on the command line with `--evaluator NAME=FILE.py:Class`, where `FILE` is relative to the current directory and is executed. An entry that names its implementation cannot be given one with `--evaluator`. |
| `stage` | Rarely needed: k4opt finds the stage in the text of the class, `Events("simulation")`, without running it. If it cannot, for example because the class inherits its `Events` from another file, it asks you to write `stage: simulation`, or `stage: null` for a class that reads no events. Without `implementation`, always write it. |
| `samples` | List of the samples it measures, once each. May be omitted with one sample. To measure samples with different settings, add the evaluator again under another name. |
| `collections` | Name → EDM4hep collection, for the names the class declares (`hits: ECalBarrelCollection`). |
| `settings` | The evaluator's settings. A quantity is written `{value: 70, unit: keV}`, a file as its path from the workspace root ([example](../guides/write-an-evaluator.md#files-it-reads)). |
| `inputs` | For a [combined evaluator](../guides/combine-samples.md): input → `{sample or samples}` for its `Events`, with `evaluator: NAME` for its `Results`; an evaluator that measures the candidate is named without a sample: `{evaluator: NAME}`. Excludes `stage` and `samples`; `collections` are those its `Events` read. |
| `required` | `true`: the candidate is invalid if this evaluation does not succeed, even though no objective reads it (a geometry check). |
| `timeout` | Seconds each evaluation may take. |

In a study with `optimization`, an evaluation decides whether a candidate is valid if it is `required`, if an objective or
constraint reads it, or if another one that decides reads it. The others run and are recorded, but
cannot make a candidate invalid. In a study without `optimization`, every evaluation must succeed.

In a nested study, each level goes by its own objective and the constraints. The levels below the top
run only what decides there.

## Composing files

A problem may be split into fragments with `!include PATH` and `!join [...]`. See
[Workspaces and includes](workspaces.md).
