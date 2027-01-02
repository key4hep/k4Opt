# Study file

A study file is YAML and begins with `k4opt: 1`. [Write a study file](../guides/study-file.md) explains it with
examples. Paths start at the [workspace](../guides/study-file.md#paths), and can be absolute for detectors and data.

## Top level

| Key | Required | Meaning |
| --- | --- | --- |
| `k4opt` | yes | The version of the format: `1`. |
| `title` | no | What the study is, in a few words. |
| `description` | no | The question it answers. |
| `topics` | no | Topics to find it by, a list. |
| `authors` | no | Who made it, a list. |
| `include` | no | Files whose content is taken over. What this file says wins. |
| `problem` | no | One file whose content is taken over and cannot be changed. |
| `geometry` | for events made here | The compact file, relative to `$K4GEO`. Or `{use: FILE, with: {CONSTANT: VALUE}}`, to change constants. |
| `simulation` | no | `{with: {OPTION: VALUE}}`: [options of `ddsim`](../guides/simulation-and-reconstruction.md#options-of-ddsim). With `timeout: 2 h`, a simulation that runs longer fails. |
| `reconstruction` | if a class reads it | The [`k4run` job](#reconstruction). |
| `samples` | for events | The [events](#samples), by name. |
| `parameters` | no | What can [change](#parameters), by name. |
| `measurements` | yes | What is [measured](#measurements), by name. |
| `seed` | for events made here | A whole number that decides the random numbers of the events and measurements, and of the strategy unless it has a seed of its own. |
| `events_per_point` | for events made here | The number of events at each point. |
| `scan` | no | The values to try: `{PARAMETER: [VALUES]}` or `{PARAMETER: {min: A, max: B, step: C}}`. Every combination is measured. |
| `optimize` | no | A [search](#optimize) for the best values, instead of `scan`. |

A name is made of letters, digits and `_`. `null` removes what an included file says. Text, lists and quantities are
YAML 1.2: only `true` and `false` are booleans, and a key given twice is an error.

What several places share is written once, as an anchor `&NAME` before a value, and used with `*NAME`. In a mapping,
`<<: *NAME` takes over the keys of another mapping, and what the mapping itself says wins:

```yaml
measurements:
  fine:
    use: measurements/readout.py:BarrelChannels
    with: &barrel {radius: 2150 mm, length: 4420 mm, layers: 40, cell: 5 mm}
  coarse:
    use: measurements/readout.py:BarrelChannels
    with: {<<: *barrel, cell: 10 mm}
```

An error in a shared value names the line where it is written, and the `<<` that took it over.

## `samples`

One of the first four keys is required.

| Key | Meaning |
| --- | --- |
| `particle` | A gun fires this particle, by its Geant4 name. A list makes several points. |
| `generated` | A file of generated events, to simulate. |
| `simulated` | Files of simulated events, to reconstruct or measure. |
| `reconstructed` | Files of reconstructed events, to measure. |
| `energy` | The total energy, with the mass: a value, or a list, which makes several points. For photons and other particles without a mass also a range, `{min: ..., max: ...}`. |
| `momentum` | The momentum, instead of `energy`: a value, a range, or a list of them. |
| `theta` | The polar angle: a value, a range `{min: ..., max: ...}`, or a list of them. Required for a gun. |
| `phi` | The azimuth, in the same way. The full circle if left out. |
| `vertex` | Where the gun stands: `[x, y, z]`. The origin if left out. |
| `distribution` | In what a range of theta is filled evenly: `uniform`, `cos(theta)` or `eta`. Required for a range. |
| `stream` | A name for events of its own, where another sample has the same gun. |
| `at` | For files: the conditions they were made at, such as `{sqrt_s: 240 GeV}`. |
| `properties` | For files: other facts, such as `{cross_section: 0.2 pb}`. |
| `skip` | For files: leave out the first events. |
| `events_per_point` | Events at each point of this sample. |
| `simulation` | `{with: {OPTION: VALUE}}`: options of `ddsim` for this sample, over those of the study. `timeout:` replaces that of the study. |
| `reconstruction` | The reconstruction of this sample, over that of the study. `timeout:` replaces that of the study. With another `use`, nothing of the study's is taken, its `timeout` included. |

## `reconstruction`

A text alone is the options file.

| Key | Meaning |
| --- | --- |
| `use` | The options file of `k4run`, relative to `directory` if there is one. |
| `with` | Options of the job, and properties as `Algorithm.Property` or `Algorithm.Property[key]`. |
| `directory` | The directory the job must run in. |
| `geometry_option` | The job's own option for the detector. |
| `input_option` | The job's own option for its input files. |
| `timeout` | How long one reconstruction may run, such as `30 min`. One that runs longer fails. |

## `parameters`

| Key | Meaning |
| --- | --- |
| `title` | What it is, for people. |
| `sets` | The place it changes, or a list: `geometry.NAME`, `simulation.OPTION`, `reconstruction.ALGORITHM.PROPERTY`, `measurements.NAME.SETTING`, or a value in an XML file of the reconstruction: `{reconstruction.file: FILE, xpath: EXPRESSION}`. |
| `min` | The smallest value that can be built. |
| `max` | The largest value that can be built. |
| `value` | Its value where nothing varies it. |
| `formula` | How it follows from other parameters: `+ - * / ( )` and `sqrt`. |

A property of a reconstruction takes a bare number. If the parameter has a unit, name the one the property is in:
`sets: {reconstruction.InnerPlanarDigiProcessor.ResolutionU: mm}`.

A value in an XML file of the reconstruction, such as a setting of Pandora, is named by the file, relative to the
job's `directory`, and an XPath expression that selects one element or one attribute:
`sets: {reconstruction.file: PandoraSettingsCLD/PandoraSettingsDefault.xml, xpath: "//algorithm[@description='PhotonClusterFormation']/ConeApproachMaxSeparation"}`.
Each candidate's job runs in its own copy of the directory, with the value written in. The value is written as a bare
number; for a parameter with a unit, add `unit:`. `k4opt check` refuses a file that is not there or is no XML, and an
expression that selects nothing or more than one value.

One place can also be changed for a single sample: `samples.NAME.simulation.OPTION`, or
`samples.NAME.reconstruction.file`.

## `measurements`

A text alone is the class.

| Key | Meaning |
| --- | --- |
| `use` | The class: `FILE.py:Class`, or `package.module:Class` of an installed package. |
| `with` | Its events, collections and settings, by the names in the class. |
| `timeout` | How long one measurement may run, such as `10 min`. One that runs longer fails. |

Under `with`, plain values are given to the class as they are. A mapping says where a value comes from:

| Key | Meaning |
| --- | --- |
| `sample` | The events of a sample. The name of the sample alone means the same. |
| `metric` | What another measurement found: `NAME.METRIC`. |
| `geometry` | A constant of the detector. |
| `file` | A file the class reads. It receives the path. |
| `at` | Only the points with these values: `{energy: 10 GeV}`. |
| `every` | The axes for all of whose values the same events are used. |

## `optimize`

[Search for the best design](../guides/search.md) explains it with an example.

| Key | Required | Meaning |
| --- | --- | --- |
| `parameters` | yes | What the search may change: `{PARAMETER: {min: A, max: B}}`, with `step:` for whole steps, or a list of values. |
| `objectives` | yes | What to improve, a list: `{minimize: NAME.METRIC}` or `{maximize: NAME.METRIC}`, with `title:` to call it so in figures and Studio, a title of its own. |
| `constraints` | no | What a design has to meet, a list: `{metric: NAME.METRIC, max: VALUE}`, or `min`, or both. |
| `strategy` | yes | What proposes the candidates: `optuna`, `grid` for every combination, or [a class of your own](strategy-api.md), `strategies/FILE.py:CLASS`. With settings: `{use: ..., with: {NAME: VALUE}}`. `seed: N` gives it random numbers of its own, so that a search can be repeated differently on the same events, which are then reused; without it, the `seed` of the study decides them, and the same value gives the same candidates. |
| `trials` | except with `grid` | At most so many candidates. |
| `inner` | no | A search [inside each candidate](../guides/search.md#tune-each-design), with its own `parameters`, `objectives` (one), `constraints`, `strategy` and `trials`. |
| `confirm` | with several objectives | How many of the best candidates are [measured again on new events](../guides/search.md#measure-the-best-again), `{candidates: 3}`, with `events_factor: 10` for ten times the events of every sample. Without it, the best one is measured again with as many events. `{candidates: 0}`: none. |

A metric with several values needs `at`, such as `{minimize: shower.residual, at: {energy: 10 GeV}}`. A constraint can
have `at: every`: each of the values has to meet it.

## Units

| | |
| --- | --- |
| Energy, momentum, mass | `eV`, `keV`, `MeV`, `GeV`, `TeV` |
| Length | `um`, `mm`, `cm`, `m` |
| Time | `ps`, `ns`, `us`, `ms`, `s` |
| Angle | `deg`, `rad`, `mrad`, `urad` |
| Magnetic field | `T` |
| Cross-section | `fb`, `pb`, `nb`, `ub`, `mb`, `b` |
| Luminosity | `1/pb`, `1/fb`, `1/ab` |
| Share | `%` |

A `timeout` takes `s`, `min`, `h` or `d`: `90 s`, `30 min`, `2 h`.

A number without a unit has none. A metric can have any other unit, such as `% sqrt(GeV)`: it is shown and never
converted.
