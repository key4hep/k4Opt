# Executors

An executor runs one stage of a sample for every candidate. A stage that names no `executor` uses
its default: `gun` for generation, `ddsim` for simulation, `k4run` for reconstruction. How many
events and which seed are the study's, never the stage's.

## `gun` (generation)

A particle gun, fired inside ddsim: it has no events or seed of its own. One primary per event.

| Key | Required | Meaning |
| --- | --- | --- |
| `particle` | yes | The particle, as ddsim names it (`gamma`, `pi0`, `e-`). |
| `momentum` | this or `energy` | `{value, unit}`; unit `MeV`, `GeV` or `TeV`. |
| `energy` | photons only | The same for a photon (`gamma`), whose energy is its momentum. |
| `direction` | yes | `{distribution, theta: [low, high], phi: [low, high], unit}`. For a fixed angle, write it twice: `theta: [90, 90]`. `distribution` is `uniform` (flat in θ) or `cos(theta)` (flat in cos θ, isotropic); unit `deg` or `rad`. |
| `vertex` | no | `{value: [x, y, z], unit}`, unit `mm`, `cm` or `m`. Default: the origin. |

```yaml
generation:
  particle: gamma
  energy: {value: 10, unit: GeV}
  direction: {distribution: uniform, theta: [80, 100], phi: [0, 360], unit: deg}
```

ddsim fires a particle by its momentum. Its own `--gun.energy` is a momentum too, although ddsim calls it
the total energy: a "1 GeV" proton has 1.37 GeV. For a total energy E, give the momentum √(E² − m²).

A parameter can set `particle` (a categorical parameter), and `energy` or `momentum` (with an energy unit).

### Several values

To measure at several energies, particles, angles or vertices, write `values` with a list:

```yaml
samples:
  photons:
    title: Photons
    generation:
      particle: gamma
      energy: {values: [10, 45.6, 100], unit: GeV}
      direction: {distribution: uniform, theta: [85, 95], phi: [0, 360], unit: deg}
    simulation: {physics.list: FTFP_BERT}
```

This is short for three samples, `photons_10gev`, `photons_45p6gev` and `photons_100gev`. Each has its own
events and results.

| Setting | One | Several |
| --- | --- | --- |
| `particle` | `gamma` | `{values: [gamma, pi0]}` |
| `energy`, `momentum` | `{value: 10, unit: GeV}` | `{values: [10, 20], unit: GeV}` |
| `theta`, `phi` | `[85, 95]` | `{values: [[10, 25], [25, 40]]}`, or `{values: [[20, 20], [40, 40]]}` for the fixed angles 20 and 40 |
| `vertex` | `{value: [0, 0, 0], unit: mm}` | `{values: [[0, 0, 0], [0, 0, 100]], unit: mm}` |

- The names hold the value of every setting with `values`, in the order of the table: `photons_10gev_10to25deg`,
  `beam_piminus`, `muons_90deg`.
- Lists in several settings multiply: 5 particles at 10 energies are 50 samples. `k4opt explain` shows how
  many events that is.
- `photons` stands for all three wherever a problem lists samples: `samples: [photons]`. Where one sample
  is needed, such as in an objective, write `photons_10gev`.
- With another energy added later, `--reuse` keeps the simulations you have.

## Event file (generation)

```yaml
generation: {file: events/zh.hepmc}
```

ddsim reads the file (any format ddsim reads) and simulates the first `events` of it. Its path is
relative to the workspace root; its size and SHA-256 are recorded.

Where new events are needed, k4opt takes the next ones of the file. With `events: {zh: 200}`, `--replicate 1`
simulates events 200 to 399, counted from 0, `--replicate 2` events 400 to 599, and so on. A
[nested study](study.md#nested-levels) with one inner level tunes on the first 200 and evaluates the selected
settings on the next 200, so its file must hold 400. Where several samples read one file, the largest of their
`events` counts for all of them: with 100 for one and 200 for another, `--replicate 1` starts at event 200 for
both. Name the file the same way in each of them: k4opt refuses a replicate whose samples read links or copies
of one file under different names, if their `events` differ. An event without any particles counts as the end of
the file if it is the last one simulated (with `numberOfThreads: N`, one of the last `N`), and the simulation
fails. k4opt cannot see that two different files hold the same events, for example a file and its compressed copy:
give samples files of different events, or the same file. k4opt counts the events of a HepMC text file before it
starts. With any other format, a simulation that runs out of events fails.

If the generator let the beams collide head-on, give ddsim half of the crossing angle in rad. For
FCC-ee, as in CLD's own steering file:

```yaml
simulation: {crossingAngleBoost: 0.015, physics.list: FTFP_BERT}
```

A parameter that sets it has no `unit`. k4opt refuses the option for a particle gun, whose particles would no longer
have the momentum and direction you give. If the option is in `stages:` for all samples, set it to 0 in those with a gun.

## `ddsim` (simulation)

Every key is a ddsim option, named as `ddsim --help` names it without the dashes, written flat:

```yaml
simulation: {physics.list: FTFP_BERT, physics.rangecut: 0.7*mm}
```

| YAML | Passed as |
| --- | --- |
| a text, number or boolean | `--physics.list=FTFP_BERT`, `--part.keepAllParticles=True` |
| `true` for a flag (`enable*`, `force*` options) | `--geometry.enableDebugVolumes` (flags cannot be switched off: leave them out) |
| a list, for `action.*` and `meta.*Parameters` | `--action.run=A --action.run=B` |

ddsim validates names and values when it starts. Options that would change what k4opt controls
are refused: the geometry, output, event count, seed, input, gun and steering files.
`numberOfThreads` is allowed; such a simulation holds that many `--workers` slots and
writes its events in another order.

A parameter can set any single-valued option; a value with a unit is written as `0.5*mm`.

## Existing events (simulation, reconstruction)

EDM4hep files you already have, in place of running ddsim or k4run:

```yaml
samples:
  zbb: {simulation: {files: /eos/experiment/fcc/.../zbb/*.root}}      # a pattern
  zcc: {simulation: {files: [/data/zcc_1.root, /data/zcc_2.root]}}    # or a list
  zqq: {reconstruction: {files: /data/zqq_reco.root}}                 # already reconstructed
```

Give absolute paths, and keep the files outside the workspace: k4opt copies the workspace for each study. `*`, `?`
and `[...]` work in the file name, not in the directory. The sample has no earlier stages, and k4opt ignores those
in the shared `stages`. A sample with `simulation: {files: ...}` can have a `reconstruction` that k4run runs.

**Files of a server.** Where EOS is not mounted, write the URL of the files, with two slashes after the server:
`root://eospublic.cern.ch//eos/.../zbb/*.root`. `*` and `[...]` work in the file name, `?` does not. If the files
are not public, get a Kerberos ticket first (`kinit`). A study needs the server when it starts and until each level
has its copy of the events. k4opt reads each file it needs in full when the study starts, and once more for each
copy, to be sure that the file did not change. For large files this takes time.

**Which events are read.** The files count as one list of events: in the order you list them, and by name within
a pattern (`zbb_10.root` comes before `zbb_2.root`). With `events: {zbb: 1000}`:

| Evaluation | Events, counted from 0 |
| --- | --- |
| a study, or `k4opt evaluate` | 0 to 999 |
| `--replicate 1` | 1000 to 1999 |
| `--replicate 2` | 2000 to 2999 |
| a study with one inner level | 0 to 999 for the inner level, 1000 to 1999 for the best of it |

All trials of a level read the same events. k4opt checks before it starts that the files hold enough, that all
have the same collections, and that none is a copy of another. The record
of each evaluation names the files it read and the events of each. If you add files to the directory later, use
names that sort last, or list the files: otherwise the study cannot be resumed, because its events would be others.

If several samples read the same files, list them the same way in each. The largest of their `events` then counts
for all, as for an [event file](#event-file-generation).

**The detector.** The files must have been simulated with the detector of the problem. k4opt compares the name of
the compact file that ddsim wrote into them, and refuses another one. It cannot see whether the values in it were
the same. It warns if a file does not name its detector, if that compact file is not on CVMFS (an edited copy, or
the geometry of a trial), or if the problem changes the geometry with `geometry.set`. No parameter can change the
geometry or the simulation of such a sample.

**Reconstructing them.** Digitizers such as CLD's take their random numbers from the run and event number of each
event. If every file counts its events from 0, as separate ddsim jobs do, event 5 of each file is smeared with the same
random numbers. The uncertainty of a resolution can then look too small. Prefer files whose run or event numbers
differ.

**Time and disk.** At each start, k4opt reads the files it needs once in full, to identify them by their content;
the others are only listed. It copies the events it needs once into the study, and every trial reads this copy:
about 5 s for 100 events of 0.3 MB each. Files of a server are read over the network, but not stored: if you start
many studies on them, copy them once yourself.

## `k4run` (reconstruction)

A Gaudi job such as CLD's reconstruction, run on the candidate's geometry and every simulated
event.

```yaml
reconstruction:
  directory: $CLDCONFIG/share/CLDConfig   # the job runs from a copy of this directory
  options: CLDReconstruction.py           # relative to directory
  geometry: compactFile                   # the job's argument for the compact file
  cms: 240                                # --cms=240
  truthTracking: true                     # --truthTracking
```

| Key | Required | Meaning |
| --- | --- | --- |
| `options` | yes | The options files, one or a list. |
| `directory` | no | A directory the job runs from a writable copy of. Needed when the job reads files relative to where it runs (CLD's Pandora settings), and for [XML targets](problem.md#targets). |
| `geometry` | no | The job's own argument for the compact file (CLD: `compactFile`). Without it, k4opt sets `GeoSvc.detectors`. |
| `input` | no | The job's own argument for input files (CLD: `inputFiles`). Without it, k4opt sets `IOSvc.Input`. |
| `data` | no | Argument → path of data the job reads (calibrations, models), identified by content. |
| any other key | | An argument or Gaudi property: `cms: 91` → `--cms=91`, a list → `--key v1 v2`, `true` → `--key`. `false` is refused. |

A key of a map property is set with `Component.Property[key]`, for example
`MyDDMarlinPandora_10ns.Parameters[ECalMipThreshold]: 2.0`. The key must be one the job already
sets, and the value one its type holds: for the overlay's time windows, a list of numbers
(`OverlayTiming.TimeWindows[VertexBarrelCollection]: [-0.5, 10.0]`).

Before anything is simulated, k4opt runs `k4run --dry-run` with each reconstruction's arguments
(at both ends of every searched domain), so a value the job refuses stops the study at once. Each
reconstruction is given its own seed, derived from the study's.
