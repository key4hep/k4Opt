# Problem specification (draft `k4opt.problem/v1alpha1`)

> **Status: draft.** The file format below can be loaded and statically validated by
> `k4opt.problem` (see [Validation and Python API](#validation-and-python-api)). `k4opt evaluate`
> runs a single candidate through the stages of each of its samples (a particle gun or an event
> file, `ddsim`, a `k4run` reconstruction) once and measures it with each evaluator the problem
> binds, for example those in `examples/workspace/evaluators` (see [evaluators](evaluators.md)).
> From Python, an `EvaluationSession` evaluates many candidates of a problem the same way
> ([evaluation](execution.md#evaluating-candidates-evaluationsession)). What to optimize of a
> problem (the parameters searched and their search domains, the objectives and constraints) is a
> **study's**, a file of its own that `k4opt optimize` runs ([optimization](optimization.md#study-files)).
> No evaluator registry, no analysis stage. Parsing a file alone does not check that its
> evaluators, metrics or geometry targets exist. Everything here may change.

k4opt aims to standardize **optimization problems, measurement definitions and evaluation
records**. It does not replace the Key4hep tools that do the work (`ddsim`, `k4run`, ...).
The physicist decides which parameters, ranges, objectives and constraints are
scientifically meaningful; k4opt records them precisely and reproducibly.

A **problem** says what can be evaluated and how it is measured: the parameters a candidate
gives values to and what each sets, how the events of each sample are made, and the
evaluators that measure it. A **study** says what is done with it: how many events of each
sample every candidate is evaluated on and from which seed (its statistics), which parameters it
searches in which domains, which it holds, by which objectives and constraints the candidates
are judged, and the strategy and budget ([optimization](optimization.md#study-files)). Many
studies can share one problem: changing a range, an objective, the number of events or the seed
changes no problem. A study that searches nothing evaluates one candidate (`k4opt evaluate`),
judged by nothing but its workflow.

| Concept | What it is | Example |
| --- | --- | --- |
| Problem | the scientific workflow: geometry, parameters and what each sets, samples and how their events are made, evaluators | `problems/cld-pi0.yaml` |
| Study | one investigation of a problem: the events of each sample and the seed every candidate is evaluated with, what is searched or fixed, the criteria, the strategy and budget | `studies/cld-pi0-explore.yaml` (200 events, a search), `studies/cld-pi0-check.yaml` (2000 events, one candidate) |
| Candidate | one point of the parameter space: a value of each parameter | `ecal_cell_size = 8.0 mm`, the threshold at its default |
| Replicate | the same candidate evaluated again with another random stream: every stage's seed another of its stream, on as many events | the best of an inner study, evaluated on new events |

**How to read this page.** Everything you write in a problem is in `geometry`, `parameters`,
`samples`, `stages` and `evaluators` ([Key reference](#key-reference)), in files of a
[workspace](#workspaces-and-composed-files). The objectives and constraints a study writes name
metrics of the problem's evaluations ([Objectives and constraints](#objectives-and-constraints)).
Evaluation records, provenance and identities ([Concepts](#concepts-and-boundaries-future),
[Identity](#identity-and-provenance)) describe what k4Opt records and are not part of the file.

The example is [`examples/workspace/problems/cld-ecal-granularity.yaml`](../examples/workspace/problems/cld-ecal-granularity.yaml),
measured by the example evaluator
[`calo_photon.py`](../examples/workspace/evaluators/calo_photon.py) (see
[evaluators](evaluators.md)), and searched by the study
[`studies/cld-ecal-granularity.yaml`](../examples/workspace/studies/cld-ecal-granularity.yaml).
It asks how fine the ECAL barrel cells of CLD should be: finer cells measure the direction of a
photon better, but every photon fires more cells, and each cell is a readout channel. What a scan
of it finds is in [evaluators](evaluators.md#the-example-study).

```yaml
schema_version: k4opt.problem/v1alpha1
name: cld-ecal-granularity

geometry: FCCee/CLD/compact/CLD_o2_v09/CLD_o2_v09.xml

parameters:
  # CLD uses 5.1 mm; 20 mm is about the width of a photon shower
  ecal_cell_size:
    type: continuous
    unit: mm
    default: geometry  # CLD's value, from ECal_cell_size in its compact XML
    # what it varies: the constant ECal_cell_size of the geometry, written as <value>*mm
    targets:
      geometry: ECal_cell_size

# the events each candidate is measured on: one sample of 10 GeV photons; the gun fires inside
# ddsim, which simulates the photons (how many of them, and from which seed, is a study's)
samples:
  gamma_10gev:
    generation:  # the particle gun, a generation's default executor
      particle: gamma
      energy:
        value: 10
        unit: GeV
      # the middle of the barrel, where photons enter the ECAL almost head-on
      direction:
        distribution: uniform
        theta: [80, 100]
        phi: [0, 360]
        unit: deg
    simulation:  # ddsim, a simulation's default executor
      physics.list: FTFP_BERT  # any ddsim option, named as in `ddsim --help`

evaluators:
  calo.photon:  # the binding: what objectives, tasks and records call this evaluation
    implementation: evaluators/calo_photon.py:CaloPhoton  # relative to the workspace root
    stage: simulation
    collections:
      hits: ECalBarrelCollection
    settings:
      # a cell fires above half the most probable energy a MIP leaves in 0.5 mm of silicon
      threshold:
        value: 70
        unit: keV
```

Its study evaluates every candidate on 1000 photons, from the seed 42, and searches the cell
size between 2.5 and 20 mm, by the angular residual and the number of fired cells:

```yaml
schema_version: k4opt.study/v1alpha1
problem: problems/cld-ecal-granularity.yaml
seed: 42
events: {gamma_10gev: 1000}
optimization:
  parameters:
    ecal_cell_size: {range: [2.5, 20.0]}
  objectives:
    - {stage: simulation, metric: ecal_barrel.angular_residual, direction: minimize}
    - {stage: simulation, metric: ecal_barrel.fired_cells, direction: minimize}
  trials: 30
```

## What each part means

Eight things are kept apart; mixing them is the main way two studies silently stop being
comparable.

| Concept | Where | Who decides | Example |
| --- | --- | --- | --- |
| Scientific choices | the problem's `parameters`; a study's search domains, `objectives` and `constraints` | the physicist | `ECal_cell_size` is a length in mm (CLD's 5.1 mm by default); a study varies it in 2.5-20 mm, minimizes the photon's angular residual and the number of fired cells (and, optionally, limits a metric) |
| Samples | `samples`: each sample's stages, with their executors, the gun or a `file`, written in the sample or completed from the shared `stages` | the physicist, checked by k4opt; shared by every evaluator that measures the sample | `gamma_10gev`: photons of 10 GeV into the barrel, simulated with FTFP_BERT |
| Statistics | a study's `seed` and `events` ([optimization](optimization.md#statistics-events-and-seed)) | the physicist, for each study | 1000 events of `gamma_10gev`, seed 42 |
| Evaluator inputs | `evaluators[*].collections`, `.settings` | each evaluator's contract, filled by the physicist | the hits in `ECalBarrelCollection`, a threshold of 70 keV |
| Executor options | the other keys of a stage, such as `physics.list` | the physicist, validated by the tool | `physics.list: FTFP_BERT` |
| Execution environment | `geometry`, the active shell | the physicist chooses, k4opt [identifies](software.md) | CLD_o2_v09 on the LCG nightly built Sat Nov 7 2026 |
| Measured results | evaluation records | the evaluator | `angular_residual = 0.90 ± 0.03 mrad` |
| Provenance | evaluation records | k4opt records | resolved versions, geometry fingerprint, argv |

A problem file holds the first five but the search and the statistics: what a candidate is and
how it is measured; a study adds on how many events and from which seed it is evaluated, what to
search and what is better. Internally they stay separate (see
[Identity](#identity-and-provenance)).

**What the problem leaves out.** How many events a candidate is evaluated on, and the seed of
their random numbers, are a study's: the same problem is searched on few events and a candidate
of it checked on many, without changing it. How a candidate is evaluated beyond its own workflow
(validation on other events, systematics) and software that depends on the candidate (a
calibration made for each geometry) belong neither to the problem nor to a study's strategy,
and the problem names only what each candidate runs.

## Key reference

### Top level

| Key | Required | Meaning |
| --- | --- | --- |
| `schema_version` | yes | `k4opt.problem/v1alpha1`. Draft; incompatible changes are expected until a `v1`. |
| `name` | no | Human-readable label of the problem. It carries no semantics and is not an identity; if omitted, the file name is used. |
| `timeout` | no | Seconds every stage that runs and every evaluation may take, unless it sets its own `timeout` ([Time limits](#time-limits)). |
| `geometry` | yes | The starting detector description: its compact file, and what the problem writes into it for every candidate (`set`). |
| `parameters` | yes | The quantities that vary between candidates. |
| `stages` | no | Stages every sample starts from, so that samples say only what differs. |
| `samples` | no | The events a candidate is measured on: named samples, each with the stages that make its data, each stage run by an executor or given as a file. Not needed when no evaluator reads a stage. |
| `evaluators` | yes | Who measures a candidate: a mapping from each binding to its implementation, the stage it reads and of which samples. |

A problem has no `objectives`, `constraints` or search ranges: they are a
[study's](optimization.md#study-files), so that many studies of one problem compare.

### Workspaces and composed files

Every path a problem or a study names locally is relative to its **workspace root**, never to
the current directory or to the file that names it: the nearest directory above the file's real
location (symlinks resolved) that holds an empty file `.k4opt-root`, or, without one, the file's
own directory. So a problem, a study and an evaluator side by side need no marker
([`examples/standalone/`](../examples/standalone/)), and a workspace of many
([`examples/workspace/`](../examples/workspace/), marked by its `.k4opt-root`) names
`evaluators/pfo_pi0.py` from every file in it, whichever subdirectory the file is in:

```text
examples/workspace/
├── .k4opt-root
├── evaluators/pfo_pi0.py, ecal_channels.py, ...
├── parameters/cld/geometry.yaml, pandora.yaml     fragments of problems
├── samples/pi0.yaml
├── problems/cld-pi0.yaml, ...
├── strategies/compass.py, compass.yaml
└── studies/cld-pi0-explore.yaml, cld-pi0-nested.yaml, ...
```

A local reference has no `..` component: a file reaches nothing above its root. Data elsewhere,
such as a stage's `file`, a reconstruction's `directory` or `data`, may also be absolute or start
with `~` or `$VARIABLE`. The configuration a root reads (included fragments, evaluator and
strategy files) must belong to it: a symlink to a fragment or code of another workspace is
refused, since its references were written for another root; data may be symlinked anywhere.
The root is found once per load, from the entry file; neither its location nor its marker is
part of any identity, so a workspace can move.

A problem or a study can be made of several files. `!include PATH` stands for the content of the
file `PATH` (relative to the root), and `!join [A, B, ...]` for its items joined: lists one after
another, or mappings side by side, a key in two of them being an error:

```yaml
parameters: !join
  - !include parameters/cld/geometry.yaml
  - !include parameters/cld/pandora.yaml
samples: !include samples/pi0.yaml
```

Nothing is overridden or merged deeper, and nothing is executed: an included file is YAML data,
validated with the rest once composed. Includes are followed up to 32 deep but not in a cycle, a
YAML alias may not refer to a value that holds it, a YAML merge key (`<<:`) is refused (it
overrides keys silently, and PyYAML expands nested merges before anything can bound them: use
`!join`), and a composed document holds at most a million values (aliases expanded). An error names the file and line a value was written in, and
the includes that lead there. `k4opt problem resolve PROBLEM` prints the composed problem as one
YAML document, as k4opt reads it.

### `geometry`

The compact geometry file, relative to the installed k4geo (`$K4GEO`), resolved as
described in [docs/geometry.md](geometry.md#where-the-geometry-comes-from). Resolution is
the job of `k4opt.geometry`, not of this component.

A problem may also write values into the geometry for **every** candidate: `geometry` is then a
mapping of the compact file (`file`) and what it sets (`set`), each attribute by its reference (a
constant by its name, or any attribute by the reference `k4opt geometry inspect` prints) to the
text written there:

```yaml
geometry:
  file: FCCee/ALLEGRO/compact/ALLEGRO_o1_v03/ALLEGRO_o1_v03.xml
  set:
    # the number of absorber plates follows the inclination a parameter sets
    ECalBarrelNumPlanes: 2*round(pi/asin((Pb_thickness + 1.4*mm + Sensitive_thickness)/(2*EMBarrel_rmin*cos(InclinationAngle)))/2)
    # absorbers record their deposits (a calibration of the sampling fraction reads them)
    EM_barrel.passive.inner.sensitive: true
parameters:
  ecal_plate_inclination:
    type: continuous
    unit: deg
    default: 50.18
    targets:
      geometry: InclinationAngle
```

`parameters` are what may vary between candidates; `set` is what defines the problem's detector
besides the starting geometry, the same for all of them. Use it for what a parameter's value
implies elsewhere in the geometry (a value is a DD4hep expression, evaluated by DD4hep when the
candidate's geometry is built, so it may follow the constants the parameters set) and for what
every candidate needs that the geometry does not hold (making passive material sensitive, to read
its deposits). k4opt writes each value as it is and never evaluates it, as for a parameter's
values; `true`/`false` and integers are written as YAML gives them, a fractional number is
refused (write its unit: `2.5*mm`).

An attribute is either fixed in `set` or set by one parameter, never both, and each value names
one attribute of its own; a reference that is unknown or ambiguous is refused when the problem is
loaded, with the files it was found in. What `set` writes is part of the problem: another value
is another problem, which a study made with the first refuses to resume
([optimization](optimization.md#resuming-a-study)). It reaches the candidate's geometry like a
parameter's value, so the geometry's [fingerprint](geometry.md#fingerprint) and every stage that
reads the geometry tell it apart: a simulation of another value is never reused. A record keeps
it apart from what the parameters changed, under its geometry's `set` (where each value is, and
its text before and after), and a publication keeps it with the problem.

A value that the geometry cannot build with fails the candidate's evaluation, as any geometry
that cannot be built does: k4opt does not know what DD4hep makes of it. That a geometry builds,
and builds what was meant, for every value a study may give a parameter, is for the problem's
author to check (an evaluator that checks the geometry, [`required`](#evaluators), checks each
candidate).

### `parameters`

`parameters` maps a name to a parameter, in the order the problem lists them. A parameter is a
scientific quantity: its `type` (and a categorical one's `choices`) and `unit` say which values
exist, an optional `default` is its reference value, and its **targets** say which software
settings receive its value. Which values a study searches, its *search domain*, is the study's
([optimization](optimization.md#study-files)). The name is what identifies it everywhere else: a
candidate maps each name to a value (`k4opt evaluate --param ecal_cell_size=6.0`), and records,
study reports, exports and the strategy key the values by it. It starts with a lowercase letter
and holds only lowercase letters, digits and `_`, at most 64 characters. A strategy searches the
domain alone and never sees the targets. An optional [`title`](#titles) is what figures and the
dashboard show instead of the name.

```yaml
parameters:
  ecal_cell_size:
    type: continuous
    unit: mm
    default: geometry                   # CLD's value, as the geometry holds it
    targets:
      geometry: ECal_cell_size          # the geometry's constant
      evaluators:
        readout: cell_size              # the setting cell_size of the evaluator bound as readout
```

The parameter's name and the names of what it targets belong to different pieces of software,
and k4opt never relates them by their spelling: `ecal_cell_size` (the problem's quantity),
`ECal_cell_size` (a DD4hep constant) and `cell_size` (a setting of the evaluator `readout`) are
the same physical quantity only because the parameter says so.

Values. `type` is one of:

| `type` | Required keys | Takes |
| --- | --- | --- |
| `continuous` | none | a real number |
| `integer` | none | an integer |
| `categorical` | `choices: [...]` | one of the listed values |

`choices` must be a non-empty list of unique strings, or of unique booleans, or of unique finite
numbers, not a mixture; they are the values that exist, and a study searches all of them or a
subset. `choices` goes with `categorical` only, and a categorical parameter has no `unit`. A
boolean or a string is never a number. `unit` names the unit of the parameter's numbers (its
default, a study's domain, a candidate's value); k4Opt never infers a unit from a textual XML
expression such as `5.1*mm`, and never evaluates DD4hep expressions. A problem has no numeric
bounds: what a destination cannot take is refused by its checks (below), and a geometry that
cannot be built fails its evaluation. The ranges a study searches are not measurement
constraints either.

Default. An optional `default` is the parameter's reference value, the one a candidate takes
unless it gives one: `k4opt evaluate` without `--param` evaluates the defaults, and a study takes
the default of each parameter it neither searches nor fixes. It must be a value of the parameter
(its type, one of its choices, written exactly as below). `default: geometry`, for a continuous or
integer parameter with a geometry target, is the value the geometry holds there, read when the
problem is loaded with its geometry: a plain number in the parameter's unit (`5.1*mm` for a
parameter in mm), the same at every geometry target of the parameter, so that the default
writes the geometry back as it is. Where the geometry holds none (an expression, another unit,
which are not converted, or targets that hold different values, between which k4opt does not
choose), a candidate or a study that needs the default is refused, saying why and what to write
instead; one that gives the parameter a value of its own needs none. A record holds it as the
number it is.
Without a default, every candidate must give the parameter a value. A default is never taken
from software files other than the geometry.

Targets. `targets` maps each kind of target to what the value goes to there; a kind takes one
target, or a list of them when the parameter sets several of that kind:

| Key | Target | Written as |
| --- | --- | --- |
| `geometry` | a constant by its name (`ECal_cell_size`), or any other attribute by the canonical reference `k4opt geometry inspect` prints (`InnerTrackerBarrel.layer[id=1].rphi_layout.nphi`) | a DD4hep expression: `6.0*mm` with a `unit`, the bare number without, `true`/`false`, a string as it is |
| a stage, `generation`, `simulation` or `reconstruction` | an option of that stage: the option alone (`physics.rangecut`) in a problem with one sample, otherwise `{option: physics.rangecut, samples: [gamma, pion]}` | as the stage's executor reads the option (below) |
| a stage that runs from a copy of a directory (`reconstruction`) | a value in an XML file of that directory: `{file: PATH, xpath: EXPRESSION}`, with `samples` as for an option ([below](#values-in-files-of-a-stage)) | the value's text: the number, `true`/`false`, a string as it is |
| `evaluators` | a mapping from an evaluator binding (its key under `evaluators`) to the setting that receives the value, or to a list of them | `{value: v, unit: u}` with a `unit`, as a problem writes a quantity; the value alone without one |

```yaml
targets:
  geometry: [ECal_cell_size, ECal_endcap_cell_size]       # two constants
  simulation:
    - option: physics.rangecut
      samples: [gamma]
    - option: part.minimalKineticEnergy
      samples: [pion]
  evaluators:
    readout: [cell_size, cell_pitch]                      # two settings of one evaluator
    calo.photon: threshold
```

A stage target names its samples wherever the problem has several: k4opt never guesses which
one a parameter means. Options and values in files of one stage mix in one list. An evaluator
binding is named whole (`calo.photon`), never split at a dot; where a binding measures samples
with settings of their own, the setting is set in each.

The options of a stage a parameter can set, and how each is written:

| Executor | Options | Written as |
| --- | --- | --- |
| `gun` (`generation`) | `particle` (a categorical of strings); `energy` (continuous or integer, with a unit of `MeV`, `GeV`, `TeV`) | the string; `{value: v, unit: u}` |
| `ddsim` (`simulation`) | any option that takes one value, named as in `ddsim --help` (`physics.rangecut`, `part.minimalKineticEnergy`) | as ddsim's command line reads it: `0.5*mm` for a number with a unit (DD4hep evaluates it, so `--physics.rangecut=0.5*mm` means what it says), the number, a string or a boolean |
| `k4run` (`reconstruction`) | any argument of the job (`cms`) or Gaudi property (`GeoSvc.OutputLevel`), named as in `k4run OPTIONS.py --help`, or a key of a map property (`MyDDMarlinPandora_10ns.Parameters[ECalMipThreshold]`, [k4run](k4run.md#the-job)) | the value itself (`--cms=240`), a number, a string or a boolean; the parameter has no `unit`, since the job decides the unit of what it reads and k4opt cannot convert into it |

Not settable, each refused with its reason: `executor`, `file`, `events`, `seed`, `timeout` and
`edits` (k4opt's own keys of a stage; `edits` is what the parameters write into its files, which
a problem does not write itself), the gun's `direction` and `vertex`, the options k4opt sets or refuses, a ddsim
option that names a file (`physics.pdgfile`, identified once per session, not per candidate),
`numberOfThreads` (how many processors the simulation keeps busy, not what is simulated), a
flag (ddsim cannot switch one off) and an option that takes a list; for k4run, `options`,
`directory`, `geometry` and `input` (which job runs, identified once per session) and the
arguments k4opt sets. A stage given as a `file:` is not run, so no parameter can set an option
of it. Whether the job takes a value a parameter sets is the job's to say: each end of a study's
search domain is tried before anything runs (`k4run --dry-run`, below).

An evaluator setting is a target only if the evaluator's implementation **declares** it in its
`settings`, of a kind the parameter's values fit; an evaluator that declares no settings takes
none. That is checked when a session binds the implementations, and a refusal names the
parameter and the target (`parameters.ecal_cell_size.targets.evaluators.readout: setting
'cell_size' expects a quantity in mm, a unit of length (um, mm, cm, m), but the parameter's values
are numbers in GeV`):

| Declared | Takes a parameter whose values are |
| --- | --- |
| `Quantity(unit)` | numbers with a unit of the same dimension (they arrive converted to its unit) |
| `float` | numbers without a unit |
| `int` | integers without a unit |
| `str`, `bool` | strings, booleans |
| `list`, `dict` | never |

An evaluator reads a candidate only through its settings: the request has no parameter values
of its own, so what an evaluator measures depends on no parameter's name.

How targets are checked. A target is set once: two parameters, or one twice, that set the same
attribute, option or setting are refused, also when they spell it differently (`ECal_cell_size`
and `constants.ECal_cell_size` are one attribute; two references a geometry resolves to one
attribute are refused when it is loaded). A target the problem also writes is refused too: the
gun of a sample whose `energy` a parameter sets has no `energy` of its own, nor may the shared
`stages` give it one, and a setting a parameter sets is not in the entry's `settings`. A value
written there would read as used, yet no candidate would use it. So the problem holds what it
declares and nothing else: its targets hold no value (the parameter's `default` is the
parameter's, not a target's), no placeholder. Its stages are checked in two
phases. Each stage is first read on its own; once the parameters are known, its executor checks
it with the options parameters set *pending*: a required one (the gun's `energy`) may be missing,
and every option the stage gives is checked in full. When a study is read, each such option is
checked at each end of the study's search domain of its parameter (both ends of a range, or
every value), written in as a candidate would write it: `range: [0, 50]` on an `energy` is refused at
`0`, since the gun takes a positive energy. Every settable option's check decides a value by an
interval or a set, so the ends decide every value between them. Each candidate's stages,
complete, are checked again before anything is created, so a value given to `k4opt evaluate` is
checked as it is, and `k4opt evaluate --dry-run` shows what a candidate sets
([execution](execution.md#k4opt-evaluate)).

Precision. A candidate's values are exact: its key holds the exact decimal of each number. A
target that reads its value as text (the geometry, a stage option) has it evaluated as a
double, so its parameter's choices and default, and every study's search domain of it, must hold
only numbers a double holds exactly (an integer range within 2⁵³, numeric choices and values
and the ends of a continuous range that are doubles), and a candidate value that is not one is refused: no record says a
value the tool rounded. An evaluator `Quantity` setting
receives a float, the exact value scaled and then rounded once (the record keeps both, as
written and as received); one that would be infinite, or zero or subnormal although it is not
zero, is refused. A `float` or `int` setting receives the value unchanged.

#### Values in files of a stage

Some settings live in no option of a stage, but in a file its program reads: Pandora's in an
XML file of CLD's reconstruction directory, `PandoraSettingsCLD/PandoraSettingsDefault.xml`. A
target `{file, xpath}` sets such a value. `file` is the file's path relative to the stage's
`directory` (a reconstruction must name one: k4opt copies it for each candidate and edits the
copy alone); `xpath` is an XPath 1.0 expression that selects the element whose text is the value,
or, ending in `/@name`, the attribute:

```yaml
parameters:
  photon_cone_separation:
    type: continuous
    default: 250.0
    targets:
      reconstruction:
        file: PandoraSettingsCLD/PandoraSettingsDefault.xml
        xpath: //algorithm[@description='PhotonClusterFormation']/ConeApproachMaxSeparation
  clustering_distance:          # an attribute; in one of several samples, with an option too
    type: continuous
    targets:
      reconstruction:
        - {file: Settings/Clustering.xml, xpath: /settings/Clustering/@distance, samples: [pion]}
        - {option: SomeComponent.SomeProperty, samples: [pion]}
```

The expression need only be as long as it takes to tell the value apart: an element whose tag
is unique in the file is `//ShouldDisplayAlgorithmInfo`. Start with the tag; if it is not unique,
the session refuses it and lists an expression for each value it selects, to copy:

```text
PandoraSettingsCLD/PandoraSettingsDefault.xml: '//ConeApproachMaxSeparation' selects 2 values;
it must select exactly one, so say which (or name each as a target of its own):
  //algorithm[@description='MuonClusterFormation']/ConeApproachMaxSeparation
  //algorithm[@description='PhotonClusterFormation']/ConeApproachMaxSeparation
```

An element or attribute in a namespace is named without a prefix, which the problem could not
bind: `//*[local-name()='threshold' and namespace-uri()='urn:cfg']`; the locations k4opt records
and the expressions it suggests are written so too, with the namespace, so that names alike in
two namespaces stay apart. The file must be in UTF-8, UTF-16 or an encoding that writes ASCII as
ASCII (Latin-1), and is written back in it, its declaration kept; one in another (UTF-32) is
refused.

A value is changed only where it exists: the expression must select exactly one element that
holds text alone (no element, comment or entity in it), or one attribute the element has. One
that selects nothing, several values, text nodes or a computed value is refused; k4opt creates no element and removes none. Two targets that select one
value, however differently they spell it (`//Cut` and `/pandora/algorithm/Cut`), are refused, by
one parameter or two. Where a value lies needs the file, which a problem is read without: the
problem checks the path (relative, inside the directory, no `..`, `~` or `$`), that the
expression compiles and that the stage's executor lets a parameter set values in its files; the
session finds each value when it opens, in the files it identifies, and refuses one that is not
where its target says before anything runs ([execution](execution.md#values-in-files-of-a-stage)).

Values. A value is written as text: an integer as its digits, a float as the shortest text that
reads back as the same double (`250.0`, `1e-05`), a boolean as `true` or `false` (for other
spellings, use string choices: `choices: ["True", "False"]`), a string as it is, escaped by the
XML library (`<` as `&lt;`). The parameter has no `unit`: what reads the file decides the unit
of its number, and k4opt converts nothing; a string holds only characters XML can. Since the text
is the value exactly, no precision is assumed of what reads it: an integer beyond 2⁵³ is its
digits (unless the parameter also sets a destination that reads a double, below). What reads
the file decides how it reads the text too (Pandora reads `float`s); the record says the text
written.

The file must be XML. Its own reader may be lenient where XML is not: every XML file of
CLDConfig opens with a license comment holding `--`, which XML forbids. k4opt reads past that
and only that; a file with another error (one of several top-level elements, as Pandora's
likelihood data are) is refused.

#### What a target changes

Each kind of target changes something else about the experiment, and each is a legitimate thing
to optimize:

- the **geometry** changes the detector itself (a cell size);
- **generation** changes the events measured (a particle's energy);
- **simulation** changes the conditions or the model of the simulation (a range cut);
- **reconstruction** changes how the events are reconstructed (an argument of the job, or a value
  of Pandora's settings), on the same simulation;
- an **evaluator setting** changes how an observable is computed from the events (a threshold).

The last is the easiest to misuse. An objective that the varied definition itself moves can be
"optimized" without a better detector: minimizing the number of cells above a threshold while
varying that threshold favors simply raising it. k4opt records what each parameter targets and
what each objective measures, but whether the objectives and constraints make the search
scientifically meaningful is the physicist's to decide; the study
[`cld-ecal-bindings.yaml`](../examples/workspace/studies/cld-ecal-bindings.yaml) varies a
threshold and, for that reason, does not minimize the number of fired cells.

[`problems/cld-ecal-bindings.yaml`](../examples/workspace/problems/cld-ecal-bindings.yaml) is a
runnable example with a target of each kind on two samples, with the command that previews a
candidate of it.

For the example: the checked k4geo description has `ECal_cell_size = 5.1*mm`. The constant
is used for the `CartesianGridXY` cell size of both `ECalBarrel_o2_v01_03.xml` and
`ECalEndcap_o2_v01_03.xml`, so changing it alters barrel *and* endcap readouts, even if the
study evaluates only barrel hits.

### `samples`

The events a candidate is measured on. `samples` maps a name to a sample, in the order the
problem lists them, which is the order records and reports follow. A sample name is a label:
lowercase letters, digits and `_`, starting with a letter, at most 64 characters
(`gamma_10gev`), so that no two names differ only in case. A study's objectives and
constraints, and records, refer to a sample by it, and a run directory holds each sample's work
in `samples/<name>`.

A sample maps a stage to how it is made, and may also have `properties` (below) and a
[`title`](#titles). Its stage keys may be in any order:

| Stage | Reads | Run by `executor:` | Or given as `file:` |
| --- | --- | --- | --- |
| `generation` | nothing | `gun`: a particle gun, fired inside ddsim | an event file (HepMC, ...) that ddsim reads |
| `simulation` | `generation`, the candidate geometry | `ddsim` | an EDM4hep file, unless a parameter reaches the stage (see below) |
| `reconstruction` | every event of `simulation`, the candidate geometry | `k4run`: a Gaudi job, such as CLD's reconstruction | an EDM4hep file, unless a parameter reaches the stage |

A stage is run by its `executor` (k4opt runs it for each candidate) or given as a `file` (its
output exists; a relative path is read from the [workspace root](#workspaces-and-composed-files),
and the path, size and SHA-256 of the file are recorded), not both. A stage that names neither is
run by its stage type's default executor, the one in the table: `gun`, `ddsim`, `k4run`. Writing
it out (`executor: ddsim`) gives the same stage, and the problem as k4opt records it always names
it. A stage given as a file takes no other keys. No stage of a problem has `events` or a `seed`:
how many events a candidate is evaluated on, and the seed of their random numbers, are a
study's ([optimization](optimization.md#statistics-events-and-seed)), and either written in a
problem is refused with where to write it instead (`samples.gamma.simulation.events: how many
events a candidate is evaluated on is a study's, not the problem's: write events: {gamma: N} in
the study`). An executor takes only its own keys:

- `gun`: the particle gun, `particle`, `energy`, `direction` and an optional `vertex`
  ([ddsim](ddsim.md#particle-gun-generation-executor-gun)). The gun is fired inside ddsim,
  makes as many events as the simulation is asked for and draws from its random numbers.
- `ddsim`: any key is a ddsim option named as `ddsim --help` names it, such as
  `physics.list: FTFP_BERT` ([ddsim](ddsim.md#options-simulation)). It simulates as many events
  as the study asks of the sample, from the seed k4opt derives for it from the study's.
- `k4run`: the job's `options` files (required; one or a list), an optional `directory` the job
  runs from a copy of (the options files are then named relative to it), optional `geometry`
  and `input` naming the job's own arguments that take the compact file and the input files,
  optional `data` naming the job's arguments that name the data it reads (`{dataFolder:
  /scratch/calibration/}`, passed by k4opt and identified file by file), and any other key is an
  argument of the job, named as `k4run OPTIONS.py --help` names it, such
  as `cms: 91` ([k4run](k4run.md)). The job reconstructs every event of the simulation, and
  draws its own random numbers (the smearing of hits, an overlay) from the seed k4opt derives
  for it from the study's ([k4run](k4run.md#random-numbers)).

Every stage that runs (not one given as a `file:`) may take a `timeout`: how many seconds it may
take, the problem's `timeout` when not given ([Time limits](#time-limits)).

Samples share nothing but the candidate's geometry, which every simulation reads, and what the
problem writes once for all of them in [`stages`](#stages). The stages of a sample, once
completed from `stages`, must fit together and fit the evaluators that measure it, which loading
checks:

- a stage that runs needs the stage it reads, run or given as a file ("samples.gamma.simulation:
  simulation reads generation: add samples.gamma.generation with executor: gun, or give its
  output as file:");
- every stage an evaluator reads is defined in each sample it measures;
- every sample is measured by an evaluator, and every stage of a sample is used, by an evaluator
  that measures the sample or by a stage that runs (a generation next to a simulation given as a
  file, which needs none, is an error);
- a file cannot stand in for a stage that a parameter reaches: one that sets an option of the
  stage, or of a stage it reads, or sets the geometry when the stage reads it (the simulation
  does). Such a file was not made from a candidate's values, and every candidate would measure
  the same events. A study whose parameters set only evaluator settings (a threshold) may read a
  fixed simulation file: nothing it stands for depends on the candidate. To try an evaluator on
  an existing simulation, use `k4opt evaluate --input gamma/simulation=FILE`, which records
  whether the run represents the candidate ([evaluators](execution.md#k4opt-evaluate)).

All evaluators of a sample measure the same events. Each sample is simulated on its own, once
per candidate, from seeds of its own (k4opt derives each stage's from the study's seed, the
sample's name and the stage), also when two samples are written alike: that is a warning, since
they simulate the same conditions on other events. A file that several samples read is hashed
once and recorded for each.

The executor options are a pass-through, with three rules:

1. *Written as ddsim reads them.* k4opt translates each key into the command line according to
   how ddsim reads that kind of option (flag, single value, repeated, several values), in the
   order of the problem, and refuses what it cannot write faithfully
   ([ddsim](ddsim.md#options-simulation)).
2. *Tool-owned validation.* k4opt does not track every option of the installed `ddsim`;
   unknown or invalid names and values are rejected by the tool when it starts.
3. *What an evaluation defines is protected.* The geometry, output and primaries come from the
   problem, the event count and the seed from the study; an option that would change one of them is an error rather
   than silently winning or losing, and so is a steering file, which ddsim executes as Python
   and which could change anything. A file an option names (`physics.pdgfile`) is recorded with
   its hash, taken before ddsim starts; a file that changes while ddsim runs fails the
   simulation, since the record could not say which content was read.

Options are part of the evaluation context: they can change physics, not only logging, so the
same evaluator name and version with different options is a **different evaluation context**,
and results are not assumed comparable. Choices such as fast versus full simulation change the
validity of the metrics and are never left to a raw option.

A reconstruction is a Gaudi job k4opt runs with `k4run` on the candidate's geometry and every
event of the sample's simulation:

```yaml
reconstruction:
  executor: k4run
  directory: $CLDCONFIG/share/CLDConfig   # runs from a copy of it; $NAME is an environment variable
  options: CLDReconstruction.py           # one file or a list, relative to directory
  geometry: compactFile                   # the job's own argument that takes the compact file
  cms: 91                                 # any argument of the job: --cms=91
  truthTracking: true                     # a flag: --truthTracking
```

Its options follow the same three rules, with what differs for a job that is a Python program
of its own ([k4run](k4run.md)):

1. *Written as k4run reads them.* A key is `--<key>=<value>`, a list `--<key> v1 v2` and `true`
   the bare flag. `false` is refused: a flag of the job's own (`--truthTracking`) takes no value
   and cannot be switched off, and k4opt does not know the job's default; a Gaudi property is
   given the text `'False'`.
2. *The job validates.* The options files define the job's arguments, so k4opt keeps no table of
   them: before anything is simulated, the session runs `k4run --dry-run` with the arguments of
   each reconstruction (each end of the domain of a parameter that sets one), on the problem's
   own geometry and an input of one empty event, and refuses the problem with what k4run said
   (`samples.gamma.reconstruction: the job does not take its arguments: k4run: error: argument
   --cms: invalid choice: '92'`). The ends of a domain do not decide the values between them
   (`--cms` takes four choices), so each candidate that sets an argument is tried too, and
   rejected if the job does not take it ([k4run](k4run.md#the-dry-run)).
3. *What an evaluation defines is protected, and verified.* k4opt gives the job the candidate's
   geometry (`GeoSvc.detectors`, or the job's argument `geometry` names), the simulation's
   events (`IOSvc.Input`, or the argument `input` names), the file to write (`IOSvc.Output`) and
   every event (`--num-events=-1`; CLD's reconstruction sets 3 events itself). An option naming
   one of these, in either of k4run's spellings (`GeoSvc.detectors`, `detectors.GeoSvc`), is an
   error. After the job ran, its resolved options (Gaudi's `JobOptionsSvc` dump) must show that
   it read that geometry and those events and wrote that file, or the reconstruction fails: a
   job such as CLD's, which takes its geometry by an argument of its own and has a default
   (CLD_o2_v07), would otherwise reconstruct the candidate's events on another geometry without
   a word. Every file of `directory` (or each options file) and of what `data` names is
   recorded with its hash, taken
   when the session opens, so that a study refuses to resume with another job; a file that
   changes while k4run runs fails the reconstruction; a file that appears in or goes from those
   directories after the session opened stops the next candidate. An environment variable or a `~` in
   `directory`, `options` or `data` is read when the session opens, too, so every candidate runs
   that job.

The reconstruction's output must hold every event of the simulation it read.

Sample `properties` is an optional mapping of JSON facts for evaluators, for example:

```yaml
properties:
  process: "e+e- -> ZH"
  cross_section: {value: 200, unit: fb}
```

These values reach the sample's evaluator as `request.properties` and combined evaluators as
`RoleInput.properties`. They are immutable copies, recorded in the normalized problem and
compared when a study resumes. k4opt does not interpret units, normalize yields or use these
properties to run stages. Properties alone do not define a sample: it still needs stages, its
own or from `stages`.

### `stages`

Samples often differ in one or two keys, a particle or an energy, and agree on the rest.
`stages` writes the rest once: it maps a stage to what that stage of every sample starts from.

```yaml
stages:
  generation:
    executor: gun
    particle: gamma
    direction: {distribution: uniform, theta: [80, 100], phi: [0, 360], unit: deg}
  simulation: {executor: ddsim, physics.list: FTFP_BERT}

samples:
  gamma_10gev:
    generation: {energy: {value: 10, unit: GeV}}
  gamma_50gev:
    generation: {energy: {value: 50, unit: GeV}}
```

Each sample takes the shared stages as follows:

- a sample that defines no such stage takes the shared one as it is;
- a sample stage completes the shared one key by key: its keys win, a nested value (an `energy`,
  a `direction`) replaces the shared one whole, and nothing is removed. Naming the shared stage's
  executor (or the default executor, where the shared stage names none) changes nothing;
- a sample stage that gives a `file`, names another executor than the shared one's, or says
  `inherit: false` replaces the shared one: none of its keys are taken, and the sample's stage
  stands alone (run by its default executor unless it names one).

A shared stage is run by an executor (its default unless it names one) or given as a `file`, like
any stage; a shared `file` takes no other keys, and a sample cannot complete it, only replace it
(`inherit: false`, or a `file` of its own). `inherit` takes only `false`, and only in a sample's
stage that has a shared one. Every sample takes every shared stage, so a sample that does not
use one (an event file that nothing simulates, next to a shared `simulation`) is an error; define
that stage in the samples that use it instead. A shared stage that every sample replaces is an
error too, and so is `stages` without `samples`.

With the shared stages above:

```yaml
samples:
  gamma_10gev:
    generation: {energy: {value: 10, unit: GeV}}
    simulation: {timeout: 7200}                         # completes stages.simulation
  gamma_qgsp:
    generation: {energy: {value: 10, unit: GeV}}
    simulation: {inherit: false, physics.list: QGSP_BERT}  # ddsim with these keys alone
```

A stage is checked once completed, as if it had been written out in the sample. An error names
both places: `samples.gamma_10gev.generation (completing stages.generation): missing required
key(s) ['energy']`, and an invalid key is reported where it was written
(`stages.simulation.physics.list` or `samples.gamma_10gev.simulation.physics.list`).

`stages` is only a way of writing samples. The normalized problem in records and studies holds
each sample written out in full and no `stages`, so writing the samples out in full or sharing
their stages gives the same problem and the same study; so does naming a default executor or
leaving it out.

### `evaluators`

Who measures a candidate: a mapping from each **binding** to the evaluator it binds and how.
The binding is the one name of that evaluation everywhere: a study's objectives and constraints
name it, parameter targets set its settings, and a run's record and its directory in a run are
named after it. Letters, digits, `.`, `_` and `-`, starting with a letter or digit, and the
bindings of a problem differ also when the case of their letters is ignored (a file system may
fold it); not `geometry` or a stage type (`generation`, `simulation`, `reconstruction`): a run's
record names those steps beside the evaluators. Each entry:

| Key | Meaning |
| --- | --- |
| `implementation` | Where its class is: `FILE.py:Class`, a file of the [workspace](#workspaces-and-composed-files) (relative to its root, belonging to it), or `package.module:Class`, imported as Python imports it. Optional: a binding without one is given its class when the problem is evaluated (`k4opt evaluate --evaluator BINDING=FILE.py:Class`, `implementations={binding: cls}`), and a class given for a binding that names its own is refused. Reading, explaining or resolving a problem imports nothing; evaluating it executes the file. Several bindings may name one implementation. |
| `version` | Optional. The version the problem expects of the implementation's contract, a string: a class that declares another is refused. The implementation's name, version, metrics and stage are its class's to declare, and the record keeps them per binding. |
| `stage` | The pipeline stage it reads. Required when the evaluator reads one, and absent when it reads none (a cost model working from the parameters alone needs no stage). It must equal the evaluator's own `stage`, so the problem file shows what each evaluator reads, without importing it. |
| `samples` | The samples whose `stage` it measures, each on its own: one evaluation per sample, each with its own result. A list, or a mapping from each sample to `settings` and `collections` of its own, merged key by key over the binding's (below). May be left out when the problem has one sample; an evaluator without a `stage` measures the candidate, once, and has none. The problem as k4opt records it always lists them. |
| `collections` | The collection of the stage's file that each role the evaluator declares reads, such as `hits: ECalBarrelCollection`. Roles with a default (`particles`, read from `MCParticles`) may be left out. Only with a `stage`. |
| `roles` | For a combined evaluator: named references to evaluations or stage files of samples. Mutually exclusive with `stage`, `samples` and `collections`; see below. |
| `settings` | Optional. Evaluator-defined, semantically meaningful inputs (a threshold, a cut, ...). |
| `required` | Optional, and only `true`. Makes the candidate's status depend on this binding on each of its samples, as it does on one an objective or constraint names; see below. |
| `timeout` | Optional. Seconds each evaluation of this binding may take, its evaluator's creation included; the problem's `timeout` when not given ([Time limits](#time-limits)). |
| `data` | Optional. The files the evaluator reads beyond the stages it is given (a calibration, a reference histogram, an efficiency map, a trained model), by the name it reads each under: `data: {calibration: data/calibration.json, models: models/}`. A file or a directory, written as a reconstruction's `data` is (relative to the workspace root, absolute, `~` or `$VARIABLE`). The session identifies each file by content when it opens (a directory by every file in it), hands the evaluator their absolute paths (`request.data`), and stops if one changes, appears or goes; each evaluation it calls records them by path, size and SHA-256 (`data` of its part of the record), a resume compares them too, as every file the study's stages read, and a study refuses a trial record that names other ones. An evaluator reads its data from there, never from a path of its own, which k4opt cannot watch. |

**Required evaluations and diagnostics.** The candidate's status is decided by its required
evaluations alone: in a study, those whose metrics an objective or a constraint of the study
names, those of an entry marked `required: true`, and everything they read (the stages of their
samples, the evaluations a combined evaluator reads, the geometry). A problem evaluated alone
(`k4opt evaluate`, an `EvaluationSession` opened without criteria) has no objectives: there every
evaluation is required, and the candidate is valid when all succeed. In a study, every other
evaluation is a *diagnostic*: it runs once
per candidate like any other, and its result is recorded, but a diagnostic that fails, is
invalid or is blocked leaves the candidate's status, its objectives and its feasibility as they
are. So does a stage that only diagnostics read, such as the simulation of a sample measured by
a diagnostic alone, and a file supplied for it with `--input`, and a diagnostic whose evaluator's
`check` rejects the candidate: it is not run and is recorded `invalid`, where a required
evaluation's rejection rejects the whole candidate. A check meant to veto candidates
without an objective or constraint of its own, an overlap check say, therefore needs
`required: true`:

```yaml
evaluators:
  overlaps:
    implementation: evaluators/overlaps.py:Overlaps
    required: true      # no objective reads it, but an invalid result must make the candidate invalid
```

`required: false` is refused: an evaluation is already optional unless something needs it.
`k4opt optimize` lists the diagnostics when it starts, and the record of each candidate lists
its `required` tasks and each diagnostic that did not succeed (`diagnostics`); a standalone
evaluation has none.

**One set of stages per sample, several evaluators.** The stages of a sample run once per
candidate, however many evaluators read them (see [Stages](evaluation.md#stages)). An evaluator's
`collections` and `settings` hold only what is its own, such as the collection it reads and a
threshold; they may select among the events of a sample but never change how the events are
made. Evaluators that need other events, event counts or seeds measure another sample.

**Bindings.** Each entry binds an evaluator to the problem with its own `collections` and
`settings`. One evaluator may be bound several times, each binding with a name of its own: two
thresholds of `calo.photon` read one simulation and are measured separately. Every evaluation,
of every binding and every sample, gets an instance of its own. Two bindings with the same
`collections` and `settings` (their defaults filled in) on one sample measure the same twice;
that is a warning, not an error. One binding may measure samples with settings of their own:
`samples` is then a mapping, and each sample's `settings` and `collections` are merged key by
key over the binding's (its keys win).

```yaml
samples:
  gamma_10gev:
    generation: {executor: gun, particle: gamma, energy: {value: 10, unit: GeV},
                 direction: {distribution: uniform, theta: [80, 100], phi: [0, 360], unit: deg}}
    simulation: {executor: ddsim, physics.list: FTFP_BERT}
  gamma_50gev:
    generation: {executor: gun, particle: gamma, energy: {value: 50, unit: GeV},
                 direction: {distribution: uniform, theta: [80, 100], phi: [0, 360], unit: deg}}
    simulation: {executor: ddsim, physics.list: FTFP_BERT}

evaluators:
  calo.photon:                      # one binding, measuring both samples
    implementation: evaluators/calo_photon.py:CaloPhoton
    stage: simulation
    samples: [gamma_10gev, gamma_50gev]
    collections: {hits: ECalBarrelCollection}
    settings: {threshold: {value: 70, unit: keV}}
  photon_200kev:                    # the same code, a second configuration on one sample
    implementation: evaluators/calo_photon.py:CaloPhoton
    stage: simulation
    samples: [gamma_10gev]
    collections: {hits: ECalBarrelCollection}
    settings: {threshold: {value: 200, unit: keV}}
```

and a study judging them:

```yaml
optimization:
  objectives:
    - {sample: gamma_10gev, evaluator: calo.photon, stage: simulation,
       metric: ecal_barrel.angular_residual, direction: minimize}
    - {sample: gamma_50gev, stage: simulation,          # the one evaluator of the sample
       metric: ecal_barrel.angular_residual, direction: minimize}
  constraints:
    - {evaluator: photon_200kev, stage: simulation,     # the one sample of the evaluator
       metric: ecal_barrel.fired_cells, max: 150, unit: "1"}
```

Each sample is simulated once; there are three evaluations, `gamma_10gev/calo.photon`,
`gamma_10gev/photon_200kev` and `gamma_50gev/calo.photon`. With a threshold per sample instead,
one binding is enough:

```yaml
evaluators:
  calo.photon:
    implementation: evaluators/calo_photon.py:CaloPhoton
    stage: simulation
    collections: {hits: ECalBarrelCollection}
    settings: {threshold: {value: 70, unit: keV}}
    samples:
      gamma_10gev: {}                                       # 70 keV
      gamma_50gev: {settings: {threshold: {value: 100, unit: keV}}}
```

**Metrics and their evaluations.** Every objective and constraint of a study names the evaluation that
measures its metric: the binding (`evaluator`) and, for an evaluator that reads a stage, the
sample it measures (`sample`). Either may be left out where the problem leaves one choice: the
sample of an evaluator that measures only one, the evaluator of a sample that only one measures,
and both in a problem with one evaluation; an error lists the choices otherwise. A metric of the
same name, of two bindings or of one binding on two samples, makes different references,
labeled `sample/evaluator/stage/metric` (`gamma_10gev/photon_200kev/simulation/ecal_barrel.fired_cells`),
or `evaluator/stage/metric` for an evaluator of the candidate (a `%` or `/` within a part is
percent-escaped, so the stage `analysis/x` with the metric `y` is `e/analysis%2Fx/y` and never
the stage `analysis` with the metric `x/y`; the last two parts are always stage and metric). If the
evaluator declares its `metrics` ([evaluation](evaluation.md#writing-an-evaluator)), the metric
must be among them and a constraint's `unit` must be the unit it declares; a session checks
this before anything is created. An evaluator that declares none is checked when its
result arrives. `stage` on a metric only classifies it: an evaluator may report `analysis`
metrics without an analysis stage. An evaluator reads the files of its stage and of the stages
before it.

**Evaluator.** The `name` and `version` its class declares are the label of a measurement
contract. The evaluator owns the metric definitions and the interpretation of the stage outputs.
k4opt ships none: the physicist writes one (the example is
[`calo_photon.py`](../examples/workspace/evaluators/calo_photon.py)) and names it in the
problem, `implementation: evaluators/calo_photon.py:CaloPhoton`, or gives it when evaluating,
`--evaluator calo.photon=FILE.py:Class`. What its class declares (name, version, stage, metrics,
artifacts, roles), and the class itself, is recorded per binding, so two classes that declare the
same name and version stay two implementations. A registry that resolves the label itself is
deferred.

**Collections.** The roles an evaluator reads and the type of each belong to its contract, and
the roles of its entry are checked against them before anything runs; a collection name the
simulation is not expected to write is a warning, and the simulation's file decides
([evaluation](evaluation.md#collections)). In the example:

| Role | Meaning |
| --- | --- |
| `hits` | the calorimeter hits to measure (`SimCalorimeterHit`), here `ECalBarrelCollection` |
| `particles` | the generated particles (`MCParticle`), `MCParticles` unless named |

**Settings.** The allowed keys of an evaluator's `settings` belong to that evaluator's
contract, and the evaluator checks them before anything runs. A setting with a unit is written
as `value` and `unit`, in any unit of its dimension; the evaluator receives it in the unit it
declares, and the run records both. In the example:

| Key | Meaning |
| --- | --- |
| `threshold` | the energy above which a cell fires (`value: 70`, `unit: keV`); the evaluator receives GeV |

**Combined evaluators.** A candidate-level binding may read several samples through roles:

```yaml
pi0_rejection:
  implementation: evaluators/separation.py:Separation
  roles:
    signal: {sample: gamma_50gev, evaluator: calo.shower_shape}
    background: {sample: pi0_50gev, evaluator: calo.shower_shape}
  settings: {signal_efficiency: 0.9}
```

Each reference has exactly one of `sample` or `samples`, and exactly one of `evaluator` (a
binding name) or `stage`. `samples: [zz, ww]` expands to one input per sample in that order;
a role may also hold a list of references. The normalized problem stores explicit lists of
single-sample references. A sample and binding must exist, and the binding must measure that
sample. Candidate-level bindings cannot be referenced yet. A stage reference must name a
stage that produces a file; gun generation runs inside simulation and has no file of its own.

An item cannot appear twice within a role; it may fill several roles or feed several combined
evaluators. Every producer runs once per candidate. The implementation declares which roles
accept several items and what metrics or artifacts they need; session opening checks these
contracts. A failed, invalid or blocked input blocks the combined evaluator, which is never
called with an incomplete set of inputs. When the combined evaluator is required, what it reads
is required too: an input that failed makes the candidate `failed`, and one that is only invalid
makes it `invalid`.

A combined result belongs to its binding, with no sample, for example
`pi0_rejection/analysis/background_rejection`. The full
[photon/pi0 example](../examples/workspace/problems/cld-ecal-pi0-rejection.yaml) runs with gun samples.
Combining process yields for a physics sensitivity needs appropriate input event files and
reconstruction; k4opt performs no implicit arithmetic across samples.

### Titles

A parameter and a sample of a problem, and an objective and a constraint of a study, may have a
`title`: one line of text that
figures, the pipeline graph and the dashboard show instead of the name (or, of an objective or a
constraint, the metric). Units are added to it where a value is shown (`ECAL cell size [mm]`), so
a title holds none. It is plain text: Greek letters and other Unicode characters show everywhere,
LaTeX does not. Without one, the name is shown. The name stays what identifies the thing
everywhere else: `--param`, records, exports and the optimizer never read a title.

```yaml
parameters:
  ecal_cell_size:
    title: ECAL cell size
    # type, unit, default, targets as above

samples:
  gamma_10gev:
    title: 10 GeV γ
    # its stages
```

and in a study:

```yaml
optimization:
  objectives:
    - sample: gamma_10gev
      metric: ecal_barrel.angular_residual
      title: Angular residual
      direction: minimize
```

A title is one line: a line break, also one at its end (as a YAML `|` block leaves), is refused.
An objective's title names what is measured, not the sample it is measured on: the sample has
a title of its own. Where two objectives (or two constraints) would be called alike, a figure adds
the sample (`Angular residual · 10 GeV γ`), and where even that is alike, the whole label; two
parameters titled alike are each called by the title and the name (`Cell size
(ecal_barrel_size)`). An objective and a constraint on one metric are each called by their own
title ([`names`](visualization.md#names)). A title is no part of the problem's identity, nor of
the study's criteria: a study whose problem or study file gained or changed titles resumes, and
keeps its records. A study shows the titles it and its problem had when the study was made (its
`study.json` is written once), also the results a resume with other titles returns.

## Objectives and constraints

A study judges the candidates of a problem by `objectives` and `constraints`, written under its
`optimization` ([optimization](optimization.md#study-files)); a problem has none. Each names a
metric of an evaluation of the problem (a binding, and the sample it measures), and is read
against the problem's bindings when the study is read, without importing an evaluator. They
change no measurement: a study of other objectives reuses the same stages, and every candidate's
assessment is computed from its own measurements by the criteria it was judged by, which its
record holds ([record](record.md)).

### `objectives`

A non-empty list, the study's `optimization.objectives`. Each item:

| Key | Meaning |
| --- | --- |
| `sample` | The sample the metric is measured on, for an evaluator that reads a stage; none for one that measures the candidate. It may be left out when the evaluator measures one sample. |
| `evaluator` | The binding that measures the metric (its key under the problem's `evaluators`). It may be left out when the sample (or, without one, the problem) has one evaluation, and an error lists the choices otherwise. The criteria as k4opt records them, in every record and study, always name both. |
| `stage` | Scientific classification of the measurement: `simulation`, `reconstruction`, `geometry` or `analysis`. It is not a request to run a particular pipeline step (that is the evaluator's `stage`), and it does not create separate problem types. |
| `metric` | Metric name defined by the binding's evaluator, e.g. `ecal_barrel.angular_residual` (measured by `calo.photon`). The part before the dot names what is measured (here the ECAL barrel); collection names appear only in `collections`. |
| `title` | Optional: what figures and the dashboard call the metric ([titles](#titles)). |
| `direction` | `minimize` or `maximize`. |

`stage` and `metric` are separate fields, not a combined `simulation.some_metric` string.
Several objectives can be listed. The order has no meaning: it is not a priority and does not
weight anything; it only fixes the order in which results are reported. How objectives are
combined (priorities, weights, scalarization) is deferred.

### `constraints`

Optional hard limits on measured quantities, the study's `optimization.constraints`. Each item has `sample`, `evaluator`, `stage`,
`metric` and an optional `title` as above, plus `min` and/or `max` (inclusive), `unit` where the
metric has one, and `scale` where the study has constraints on more than one metric (below).

A constraint is judged on the central value of the measurement: `max` is satisfied when the
value is at most the limit, `min` when it is at least the limit, and equality satisfies both.
The uncertainty is recorded next to the value but does not decide (whether it should is an
[unresolved choice](#unresolved-choices)), so a candidate close to a limit is judged by its
central value. Only a `valid` evaluation is judged; an unavailable metric never counts as
satisfied and is never replaced by an invented number. Each run records the verdict and the
margin of every bound, and whether the candidate is feasible
([assessment](record.md#assessment-objectives-limits-and-feasibility)). k4Opt adds no
scientifically motivated constraints of its own: whether a candidate is physically sensible
is the researcher's responsibility. For instance, a requirement on the photon direction:

```yaml
optimization:
  constraints:
    - stage: simulation
      metric: ecal_barrel.angular_residual
      max: 1.0
      unit: mrad
```

A limit such as this needs a baseline measurement before it means anything; in the
[example study](evaluators.md#the-example-study) this one keeps cells up to about 12 mm.

**`scale`.** How far a candidate is beyond a limit is its *margin*, in the metric's unit
(`value - max`, `min - value`; zero or below when satisfied). An optimizer that compares
infeasible candidates adds their margins, which means nothing across metrics of different
units or magnitudes: 2 mrad and 300 cells. `scale` is a characteristic size of the metric, a
positive number in the unit of its limits, and an optimizer is told the margin in units of it,
`margin / scale`, which is dimensionless. Choose it as the amount by which a violation starts
to matter, or the spread of the metric over the search space: it says how a violation of one
constraint weighs against a violation of another, which is a scientific choice the study
states, never one k4opt makes. Once the constraints name two or more metrics, every constraint
needs a `scale`; with one, it may be left out and counts as 1, which cannot change how its
violations rank. It changes no verdict (a limit is satisfied or not by the physical comparison)
and both the margin and the normalized margin are recorded
([assessment](record.md#assessment-objectives-limits-and-feasibility)). The scales are part of
the study's criteria, so a resume needs the same.

```yaml
optimization:
  constraints:
    - {stage: simulation, metric: ecal_barrel.angular_residual, max: 1.0, unit: mrad, scale: 0.2}
    - {evaluator: readout, stage: geometry, metric: ecal_barrel.channels, max: 5.0e+7, unit: "1", scale: 1.0e+6}
```

## Time limits

A stage that runs or an evaluation that takes longer than its `timeout` (in seconds) is stopped
and fails, and its candidate is `failed` with its logs kept: a simulation on which Geant4
stalls, an evaluator that never returns, cannot hold an unattended campaign. `timeout` may be
given at the top level, for every stage that runs and every evaluation, and on a stage of a
sample (or of the shared `stages`) or on an entry of `evaluators`, which wins:

```yaml
timeout: 1800                      # every stage and evaluation, unless it says otherwise
samples:
  gamma_10gev:
    simulation: {executor: ddsim, timeout: 7200}
evaluators:
  calo.photon: {implementation: evaluators/calo_photon.py:CaloPhoton, stage: simulation, timeout: 600}
```

The limits are part of the problem, so of a study's identity: a study is judged under one set of
limits, and resuming it with others is refused. How a limit is kept is the executor's
([execution](execution.md#execution-inline-or-in-worker-processes)): a worker process that runs
too long is stopped with every program it started; inline, a stage's program (ddsim) is still
killed at its limit, but nothing stops an evaluation that runs in the session's own process, so a
problem that limits its evaluations needs workers to be evaluated (`--workers 1`; a `--dry-run`
works inline). The geometry is not limited by the problem: k4opt's own work on files, it has a
fixed limit of 10 minutes in a worker.

## Metrics are defined by the evaluator

A metric name alone does not make two studies measure the same thing. The evaluator and its
version must define each metric precisely: meaning, unit, estimator, event selection and
thresholds, and the uncertainty and statistical conventions. For the example, the evaluator
defines a fired cell (a deposit of at least 70 keV), the measured direction (from the photon's
vertex to the energy-weighted center of the fired cells), the selection (photons that do not
convert in the tracker) and the estimator (the mean, with the standard error of the mean)
([evaluators](evaluators.md)). Neither metric is the whole story: fine cells are chosen above
all to tell nearby showers apart in particle flow, which needs reconstruction.

## Concepts and boundaries (future)

They are named so the YAML sections have a clear home. The evaluator contract (`Evaluator`,
`EvaluationRequest`, `EvaluationResult`, `Measurement`, `EvaluationRecord`) is implemented in
`k4opt.evaluation`, see [evaluation.md](evaluation.md), and `k4opt evaluate` evaluates one
candidate with the evaluators the problem binds; from Python, an `EvaluationSession`
evaluates many, one after another. A registry, a `Run` that records a campaign and a store of
records do not exist yet, and `load_problem()` neither imports nor runs an evaluator.

| Concept | Role |
| --- | --- |
| `Problem` | The scientific definition of what is evaluated: parameters (types, choices, defaults, targets), samples, evaluator bindings. It does not change when the stack or the executor options change, nor when a study searches it otherwise. |
| `Study` | What to optimize of a problem: search domains, held values, objectives, constraints, levels, strategy and budget ([optimization](optimization.md#study-files)). |
| `Evaluator` | A curated, versioned component. Receives a candidate configuration and the outputs of the stages of a sample it reads, returns measurements with uncertainties, a status and provenance; the stages run the Key4hep tools. |
| `EvaluationRecord` | One evaluator's result for one candidate in one context. Parameter variations belong here: one unchanged problem evaluates many candidate geometries. |
| `Run` | One execution session producing records, for example one optimization campaign or one manual scan. |

### Evaluation outcomes

Three outcomes of an evaluation are distinguished and are never collapsed into a number:

- **valid**: the evaluation ran and the measurements are scientifically usable;
- **invalid**: the evaluation ran, but the result is not scientifically valid (for
  example, the evaluator's own checks failed);
- **failed**: execution failed (crash, missing output, a time limit reached).

A candidate an evaluator's `check` **rejects** is not evaluated at all: nothing of it runs, and
it has none of these outcomes ([execution](execution.md#what-ends-a-candidate-and-what-stops-a-session)).

Only required evaluations and the tasks they read decide the candidate's outcome; a diagnostic
is recorded with its own outcome
([required evaluations and diagnostics](#evaluators)).

Failures are never encoded as zero, infinity or another objective value. Successful
execution alone does not show that a detector variation makes sense; k4Opt does not
adjudicate the user's scientific choices.

## Identity and provenance

Four identities are kept separate:

1. **Problem identity**: the geometry and what `geometry.set` writes into it, parameters (types,
   choices, defaults and targets), the workflow of each
   sample, the evaluator bindings with their settings, collections and roles; not the problem's
   `name` or any [title](#titles), which only name things for a reader, and not where its
   implementations or its workspace are.
2. **Study configuration**: the search domains, the values held (defaults included), the
   objectives and constraints with their scales, the levels with their budgets and objectives;
   the strategy is recorded beside it. A resume compares both with the study's own
   ([optimization](optimization.md#resuming-a-study)); none of them is part of a stage's
   signature, so studies of one problem share stages.
3. **Evaluation context identity**: everything that can change what a measurement means
   for the same candidate: the [software](software.md) it ran on, geometry, each binding's
   implementation (its class, the name and version it declares, its source), `collections` and
   `settings`, and each sample's stages: their executors, `events`, `seed`, the gun or file, and
   the exact executor options. Changing the nightly or a ddsim option does not change the
   problem, but it **does** change the context.
4. **Run identity**: one execution session.

A problem and a study each have three representations: the runtime models, with their locations
(`ProblemSpec`, `StudySpec`, which know their workspace); what `summary.json` and `study.json`
record (no top budget, no location) and a resume compares (no titles either); and the portable
form a study's JSON export and a publication hold, which also leaves out where each
implementation, workspace and source file is (the files a study was composed of are named
relative to their workspace).

Four versions identify different things and are never substituted for one another; all
are recorded in provenance:

| Version | What it identifies |
| --- | --- |
| `schema_version` | how the problem YAML is interpreted |
| the software's `id` | the build of the stack (DD4hep, Geant4, EDM4hep, k4geo, ...), the system and the variables ([software](software.md)) |
| an evaluator's `version` | the definition and implementation of an evaluation procedure and its metrics, as its class declares it (`evaluators.<binding>.version` only checks it) |
| geometry fingerprint | the exact materialized detector input |

A candidate is identified by the problem's definition and its key (each parameter's name, kind
and exact value); what it configures, the attribute of the geometry, the stage option and the
setting each value goes to, follows from the two alone, so a record holds it and is checked
against it ([record](record.md)). The geometry fingerprint identifies the geometry only: two
candidates that differ only in a ddsim option or an evaluator setting share it, and differ in
their key and in what they configure.

A bare evaluator version `"1"` is fine for this proposal, but it must eventually resolve to
a precise implementation revision (for example a release of the package that ships the
evaluator), and that revision is what the record stores.

Provenance recorded per evaluation: `k4opt evaluate` writes the geometry snapshot fingerprint,
each attribute the candidate changed (with its parameter, file, locator and values), what the
geometry's external references read (see [Fingerprint](geometry.md#fingerprint)), each
binding's implementation (its class, the name, version and stage it declares), its
settings and the import-time SHA-256 of the file defining its class, the executed `ddsim`
command (which holds the options in
order), the size and SHA-256 of every given or supplied file and of the files options name, the
k4opt version with the SHA-256 of its code, and the active stack to `summary.json`
([evaluators](execution.md#k4opt-evaluate)).
The normalized problem definition is kept in the summary, and so are the criteria the
candidate was judged by (`null` for a standalone evaluation), so later edits to the YAML cannot
change the parameters, objectives or constraints recorded for an earlier run.
The resolved versions of the individual Key4hep packages are not recorded yet.

A candidate is checked against the parameters' values (each a value of its parameter) before
it is evaluated, by `k4opt evaluate` and the internal bridge behind it that produces an
`EvaluationRecord`; see [Evaluation contract](evaluation.md#problem-evaluator-record). A study's
search domains are a study's check: a strategy's proposal outside them is refused, while a value
given to `k4opt evaluate` may lie anywhere its parameter allows. Intrinsic validity (the
problem's), domain membership (the study's) and feasibility (the constraints') are three checks,
made in three places.

## Validation and Python API

`k4opt.problem` turns a file into immutable, typed models. `load_problem(path)` is the
complete loading operation: it composes the file in its
[workspace](#workspaces-and-composed-files) (the root found from the file, or given as `root`),
validates it **and** resolves its geometry. It locates
`geometry` in the active k4geo tree (`$K4GEO` for a relative path), discovers the
geometry catalog once, including reachable XML includes, and resolves every
`geometry` target of a parameter against it, each to an attribute of its own. It fails with a clear error if the geometry
cannot be located or read, or if a target is missing, malformed or ambiguous. The result is
the declarative problem alone; `resolve_problem(path)` keeps what it resolved (the workspace
root, the files the problem was composed of, the discovered geometry, the attribute each
parameter sets, and each default, `default: geometry` read from it), as an evaluation session
does. The resolved targets' current XML values stay raw text (`5.1*mm`).

`read_problem(path)` composes and validates a file without reading its geometry, as a study and
`k4opt explain` read their problem: no Key4hep is needed, and a geometry target that does not
resolve is not noticed. `parse_problem(data)` only validates an already-decoded specification.
It is pure: it touches neither the file system nor a geometry tree and needs no Key4hep
installation. None of them imports an evaluator.

```python
from k4opt.problem import load_problem, parse_problem

problem = load_problem("problems/cld-ecal-granularity.yaml")  # geometry and targets resolved
problem.parameters[0].unit, problem.parameters[0].geometry_default  # ("mm", True)
problem.samples["gamma_10gev"].stages["simulation"].options  # {"physics.list": "FTFP_BERT"}
problem.evaluators[0].binding  # "calo.photon"
problem.evaluators[0].implementation  # "evaluators/calo_photon.py:CaloPhoton"
data = problem.to_dict()  # plain JSON-compatible data, a fresh copy each call
assert parse_problem(data) == problem  # parse already-decoded data, no file needed
```

`$K4GEO` must point at the intended installed geometry tree: the geometry comes from the active
environment, whose build every record names ([software](software.md)), and a resolved target is no
proof that it is physically valid. The
[CLD example](../examples/workspace/problems/cld-ecal-granularity.yaml) loads only where a
suitable CLD geometry is installed.

A target that exists in several reachable files cannot be selected in `v1alpha1`, which has
no per-file disambiguator; loading reports every candidate instead of choosing one.

What is checked, with the location of the first problem in the message, and the file and line
for a value of an included file (`parameters.ecal_cell_size.default: ... (in
parameters/cld/geometry.yaml, line 12)`):

- `schema_version` is exactly `k4opt.problem/v1alpha1`; unknown keys are rejected in every
  section the schema defines (not inside an evaluator's `settings`), as are wrong types.
- `samples`: at least one, each named as above; every key of a sample is a stage type with at
  most one of `executor` (one the stage allows; its default without) and `file`; the particle gun's keys and the
  ddsim options are checked as they will be passed on ([ddsim](ddsim.md)); `events` (a positive
  integer, required by ddsim) and `seed` (an integer) only where the executor takes them; and
  each sample's stages fit together and fit the evaluators that measure it (see
  [`samples`](#samples)).
- Identifiers (`name`, `entry`, bindings and versions, `stage`, `metric`, units, ...)
  are non-empty strings and are never trimmed or changed. `name` is optional and defaults to
  the file name when loaded from a file.
- `evaluators` binds at least one evaluator, each by a binding made of letters, digits, `.`,
  `_` and `-`, starting with a letter or digit, that differs from the others whatever the case
  of its letters; optionally with its `implementation` (`FILE.py:Class`, a workspace reference,
  or `package.module:Class`; checked as written, never imported), an expected `version`, the
  `stage` it reads and the `samples` it measures (each once, each a sample of the problem; only
  with a `stage`). `collections` maps roles to non-empty collection names and needs a `stage`.
  Booleans are not numbers anywhere.
- `parameters`: a `default` is a value of its parameter; `default: geometry` only for a numeric
  parameter with a geometry target, and one plain number in its unit at every geometry target
  (checked when the default is needed: a candidate or a study that leaves the parameter out).
- Local paths (an `!include`, an `implementation`, a stage's `file`, a reconstruction's
  `directory`, `options` and `data`) are workspace references: relative without `..`, or, for
  data, absolute, `~` or `$VARIABLE`.
- `settings` may hold any nested data made of `null`, booleans, numbers, strings, lists and
  mappings with string keys. Non-finite numbers, dates, binary data, sets and
  self-referencing YAML aliases are rejected, because they could not be recorded.
- A study's objectives have a `minimize`/`maximize` direction and at least one is required. A
  constraint has `min` and/or `max`, with `min <= max`. Each names an evaluation of the problem
  (a binding and the sample it measures), or leaves out what the problem leaves one choice for.
  Duplicate parameters, objectives (same `sample`, `evaluator`, `stage` and `metric`) and
  constraints (the same) are rejected; an objective and a constraint
  may name the same metric. They are checked when the study is read.
- Duplicate YAML mapping keys, non-string keys, YAML tags that construct Python objects,
  invalid UTF-8 and unreadable files are reported as `ProblemConfigError`.

What is not checked: that the Key4hep version is installed or matches the active geometry,
that the evaluator, its settings or the metrics are defined, that units are consistent, that
ddsim knows an option's name and value (it reports that when it starts), and that a study's
domains or limits make scientific sense.
There is no fingerprint of a problem yet.

## Deferred

Out of scope until later increments: evaluating many candidates from the command line (`k4opt
evaluate` takes one; an `EvaluationSession` takes many from Python); the evaluator registry (the
problem names each implementation's file or module) and metric metadata beyond units; an
analysis stage;
steering files for ddsim (refused until they can be captured, as a reconstruction's directory
is); a problem fingerprint; a multi-objective strategy beyond the Pareto front; samples entering
at any stage, and chained combined evaluators; branches of the stages (truth and pattern-
recognition tracking as two reconstructions of one simulation); a reconstruction of part of the
events, or on several threads (a Gaudi Hive job counts as one processor); a parameter with a
unit that sets a reconstruction option, a nested setting, a file option, `events`, `seed` or
`numberOfThreads`; derived parameters and transforms (a log scale); numeric bounds of a
parameter's own (its values are limited by what its destinations take, and a study's domain);
conditional search spaces and a language of constraints between parameters; evaluation
protocols (replicates, validation, systematics) and software built for each candidate; a problem
without a geometry. The defaults are the baseline: `k4opt evaluate` without `--param` evaluates
them, a candidate like any other, configured as every candidate is, which is why a target holds
no value of its own.

## Unresolved choices

- **Value and unit composition.** `unit: mm` is declared for the parameter's numbers, while the
  XML holds `5.1*mm` (`default: geometry` reads only a plain number in that unit). `k4opt evaluate` writes `<value>*<unit>` for a fixed list of DD4hep
  units; whether more units, or a check against the unit of the original XML expression, are
  needed is open.
- **Quantity notation in `settings` and stages.** The convention is a number with an explicit
  `unit` (`energy` with `value: 10` and `unit: GeV`, or a shared `unit` for a group such as
  `theta`/`phi`), never a quoted expression. An evaluator declares such a setting as a
  `Quantity`; energies and lengths are supported, other dimensions are open.
- **Constraint units.** `unit` on a constraint states the unit of `min`/`max`; whether
  the evaluator may convert or must match exactly is undecided.
- **Constraints and uncertainty.** A constraint such as `angular_residual <= 1 mrad` is judged
  on a measurement with an uncertainty. k4opt compares the central value and records the
  uncertainty next to it, the same for every optimizer. Whether satisfaction should instead be
  required at some confidence is undecided: such a rule would depend on the number of events,
  and it belongs in the study's criteria so that results stay comparable across strategies.
