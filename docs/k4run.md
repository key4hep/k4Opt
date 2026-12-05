# k4run

`k4opt.k4run` runs a Key4hep reconstruction (a Gaudi job, started with `k4run`) once, on the
candidate's geometry and every event of a simulation. A job is one or more Gaudi options files,
such as CLDConfig's `CLDReconstruction.py`, which are Python programs that read arguments of
their own. k4opt passes the stage's options on as the job's arguments, gives it the geometry,
the input and the output, has it reconstruct every event, and checks from the job's resolved
options that it read what it was given. It does not read the output; an evaluator does.
`k4opt evaluate` runs it as the `reconstruction` [stage](evaluation.md#stages) of each sample
that defines one, once per candidate, so evaluators never call it. Checked against the `k4run`
of the nightly 2026-10-20 (k4FWCore's `k4run` and `ApplicationMgr.py`) and the reconstructions
of CLD, ALLEGRO, IDEA and ILD as [k4Bench](https://github.com/key4hep/k4Bench) runs them.

```yaml
samples:
  pi0_50gev:
    simulation: {executor: ddsim}             # how many events, from which seed: the study's
    reconstruction:
      executor: k4run
      directory: $CLDCONFIG/share/CLDConfig   # the job runs from a copy of it
      options: CLDReconstruction.py           # one file or a list, relative to directory
      geometry: compactFile                   # the job's own argument for the compact file
      cms: 240                                # --cms=240
      truthTracking: true                     # --truthTracking
```

## The job

| Key | Meaning |
| --- | --- |
| `options` | Required. The job's options files, one or a list, in the order k4run loads them. With `directory`, each is named relative to it and lies inside it; without, a relative path is read from the directory of the problem file. |
| `directory` | Optional. A directory the job runs from a writable copy of, in the stage's own directory (`job/`). A reconstruction such as CLD's runs only from its own directory: its Pandora settings name files relative to where it runs. Its files identify the copy, so an empty directory in it (which a copy would hold, and no file identifies) is refused, as is a link that leads nowhere or into the directory itself. `$NAME` and `${NAME}` are environment variables (`$CLDCONFIG`, set by the Key4hep environment), read when the session opens: every candidate runs the job the session identified, and a variable that changes after that stops the session, as [any variable](software.md#the-variables) does. `~` is the home directory, also read when the session opens. |
| `geometry` | Optional. The job's own argument that takes the compact file (CLD's and ILD's `compactFile`), for a job that derives more than the geometry service from it. Without it, k4opt sets `GeoSvc.detectors` (ALLEGRO, IDEA). |
| `input` | Optional. The job's own argument that takes the input files (CLD's `inputFiles`). Without it, k4opt sets `IOSvc.Input`. |
| `data` | Optional. Each argument of the job that names a file or a directory of data it reads, with its path: `data: {dataFolder: /scratch/calibration/}` for ALLEGRO's calibration maps and ONNX models. k4opt passes it (`--dataFolder=/scratch/calibration/`, a trailing `/` kept, since a job may append file names to it) and identifies what it names, a directory by every file in it, as it identifies the job's own files; the data is read where it is, not copied. Paths are read as `directory`'s are. |
| any other key | An argument of the job or a Gaudi property, named as `k4run OPTIONS.py --help` names it, without the dashes: `cms: 91` is `--cms=91`, `GeoSvc.OutputLevel: 3` is `--GeoSvc.OutputLevel=3`, a list is `--key v1 v2`, `true` the flag `--key`. `false` is refused: a flag of the job's own (CLD's `--truthTracking`, an argparse `store_true`) takes no value and cannot be switched off, and leaving it out keeps the job's default, which k4opt does not know, so leave the key out yourself; a Gaudi property, which takes a value, is given the text `'False'` (`GeoSvc.EnableGeant4Geo: 'False'`). A mapping or `null` is refused, as is a list value starting with `-`, which k4run would read as an argument. |

Many settings of a job are keys of a map property, out of reach of an argument, which would replace
the whole map: CLD's Marlin processors hold theirs in `Parameters`. `<component>.<property>[<key>]`
sets one key:

```yaml
reconstruction:
  executor: k4run
  directory: $CLDCONFIG/share/CLDConfig
  options: CLDReconstruction.py
  geometry: compactFile
  MyDDMarlinPandora_10ns.Parameters[ECalMipThreshold]: 2.0   # Pandora's cut on ECAL hits, in MIPs
```

The names are those of the job's resolved options (`joboptions.txt` of any run). k4opt's own options
file, loaded after the job's, changes that key and leaves the rest of the map as the job set it. The
key must be one the job sets: a processor ignores a parameter it does not know, so a misspelt key is
refused when the session opens, with the keys it resembles, and so is a parameter it does not set
itself and leaves at the processor's default. Only a key that holds a list of texts can be set, as
those of a Marlin processor do; a map of plain texts or numbers is refused when the session opens,
and so is a property that is no map. A value is a number, a text or a list of them, written as the
texts a Marlin processor reads (a boolean as the text `'true'`). The resolved options must show the
value after the run, or the stage fails. A parameter can set such a key
([problem](problem.md#parameters)).

### Values in the job's files

Other settings live in files the job reads: Pandora's in
`PandoraSettingsCLD/PandoraSettingsDefault.xml`, which CLD's `ParticleFlow/Pandora.py` names
relative to where it runs (it refuses to run from anywhere but its own directory). A parameter
sets such a value with a target `{file, xpath}` ([problem](problem.md#values-in-files-of-a-stage)):

```yaml
parameters:
  photon_cone_separation:
    type: continuous
    default: 250.0
    targets:
      reconstruction:
        file: PandoraSettingsCLD/PandoraSettingsDefault.xml
        xpath: //algorithm[@description='PhotonClusterFormation']/ConeApproachMaxSeparation
```

The stage must name its `directory`: k4opt sets the value in the candidate's own copy of it,
`job/`, after copying and before k4run starts, and in nothing else: not in the directory itself
(CVMFS or not), nor in another candidate's copy. The job must read the file from where it runs,
as CLD's does; one that reads it by a path of its own (from where it was installed) reads the
original, and the stage fails ([below](#files-and-records)). A map key reaches what a Marlin
processor's `Parameters` hold (`MyDDMarlinPandora_10ns.Parameters[ECalMipThreshold]`); a file
target reaches what only the file holds (an algorithm's settings in Pandora's XML). Only values the
file holds can be set: Pandora takes many of its settings from defaults in its code, which no
file names; to vary one, give the job a directory of your own whose settings file writes it.

A reconstruction takes no `events`: it reconstructs every event of the simulation it reads, as many
as the study asks of the sample (an evaluator of the reconstruction gets those as
`request.events`, and the seed the simulation made them from as `request.seed`; `None` for a
simulation given as a file or supplied, which no seed k4opt knows made). Neither `events` nor
`seed` is written in a problem: they are a [study's](optimization.md#statistics-events-and-seed). `timeout` limits it as any stage ([Time limits](problem.md#time-limits)), the
copy of `directory` included.

### Random numbers

A reconstruction draws random numbers too: CLD's smears the hits of its trackers, and an overlay
picks the background events it adds. Marlin processors (CLD's, ILD's) derive the seed of each
event from its event and run numbers and the seed of Gaudi's random engine; k4FWCore's functional
algorithms from those and `UniqueIDGenSvc.Seed`. Neither seed is an argument of CLD's
reconstruction (`k4run CLDReconstruction.py --help` lists none), and the events of a replicate have
the numbers of the old ones. So k4opt gives every reconstruction a seed: its own, derived from the
study's seed, the sample's name and the stage ([seeds](optimization.md#statistics-events-and-seed)),
which k4opt's options file sets as both, and which the resolved options must show after the run
(a job that draws nothing through one of them shows it `// unused`, which is fine). Another study
seed, or a replicate, gives another one, so new events come with new random numbers. Checked on
CLD (nightly 2026-10-20): with the engine's seed changed the tracker hits are smeared otherwise
and the calorimeter hits, which no random number touches, stay the same. The dry run of a job
(below) is given a seed as well, so the options k4opt adds for it are tried before anything runs.

What k4opt does not seed: a seed property of one algorithm of its own (an overlay's
`RandomSeed`, say) is the job's, passed as any argument is when the problem writes it, and left
as it is by a replicate; and a job that sets `RndmGenSvc.Engine.Seeds` or `UniqueIDGenSvc.Seed` in
its own options files is overridden, since k4opt's file comes after them (the resolved options
show the stage's seed). CLD's reconstruction (CLDConfig, checked on the nightly of 2026-12-05)
sets no seed of its own: every random number it draws comes from the two k4opt sets.

## What k4opt sets, and checks

k4opt runs

    k4run <options files> <stage>/k4opt.opts.py --num-events=-1 --GeoSvc.detectors=<compact>
          --IOSvc.Input <simulation> --IOSvc.Output=<stage>/events.edm4hep.root <the job's arguments>

from the job's copy of its directory, with `--<geometry>=<compact>` or `--<input> <simulation>`
in place of the service where the stage names the job's own argument. k4opt's own options file
comes after the job's, so that it changes nothing the job set; it has Gaudi write the job's
resolved options (`JobOptionsSvc().DUMPFILE`) to `joboptions.txt`. It comes before the job's
arguments: a file after `--inputFiles a.root` would be read as one more input file.

- `--num-events=-1`: every event of the input. A job may set its own number of events
  (`CLDReconstruction.py` sets 3), which would otherwise reconstruct only some.
- the stage's seed: k4opt's options file sets `RndmGenSvc.Engine.Seeds` (of the engine type the
  job's `RndmGenSvc` names) and `UniqueIDGenSvc.Seed` to it.
- The arguments k4opt sets are refused in a problem, in both of k4run's spellings of a property
  (`GeoSvc.detectors` and `detectors.GeoSvc`): `num-events`, `n`, `evt-max`,
  `GeoSvc.detectors`, `IOSvc.Input`, `IOSvc.Output`, `ApplicationMgr.EvtMax`,
  `RndmGenSvc.Engine.Seeds`, `UniqueIDGenSvc.Seed`, every property of
  `JobOptionsSvc`, the argument `geometry` or `input` names, and k4run's own `dry-run`, `list`,
  `gdb`, `interactive`, `interactive-root` and `help`.
- After the job ran, its resolved options must show `GeoSvc.detectors` = the candidate's compact
  file, `IOSvc.Input` = the simulation, `IOSvc.Output` = the output and both seeds = the stage's, or the reconstruction fails with what the job used. CLD's reconstruction, for one, sets its geometry from its own
  `--compactFile`, whose default is CLD_o2_v07: a reconstruction that forgot `geometry:
  compactFile` would otherwise reconstruct the candidate's events on another detector without a
  word.
- The output must hold every event of the simulation (when the simulation was run or supplied
  for it), checked as for a simulation; an empty output fails.

## The dry run

The job's options files define its arguments, so k4opt keeps no table of them: whether the job
takes its arguments is the job's to say. A dry run is `k4run --dry-run` with the arguments the
reconstruction would get, from a copy of the job's directory, on the problem's own geometry and
an input of one empty event (which k4FWCore requires to exist; a multithreaded job reads its
first event): the job's options files run and k4run parses every argument, strictly; nothing is
reconstructed. The first dry run of a session writes the input, in about five seconds; each other
takes about a second, and a job asked once is not asked again.

- When a session opens, before anything is simulated, each reconstruction that runs is dry-run,
  configured as a candidate would configure it: a base candidate first, each parameter at the
  value a study holds, else the first end of the study's search domain, else its default; then
  each parameter that sets one of its options or a value in its files at each other value its
  domain is tried at (the other end of its range, every other of its values), one parameter at
  a time; a parameter that sets several options and values gives each the same value, as in any
  candidate. A problem evaluated alone has no domains, so its defaults are tried; where a
  parameter has no value to start from (no default), nothing is dry-run when the session opens,
  and each candidate's own dry run decides. Each is prepared in a copy as its run would be (its options files may read those
  files). A job that refuses an argument refuses the problem:

      samples.pi0_50gev.reconstruction: the job does not take its arguments: k4run: error:
      argument --cms: invalid choice: '250' (choose from 91, 160, 240, 365)

- The ends of a domain do not decide the values between them: an argument may take only a few
  choices (CLD's `--cms` takes 91, 160, 240 and 365, so a study's `range: [91, 365]` passes at
  both ends).
  So each candidate that sets an argument of a required reconstruction is dry-run as well, before
  anything of it is created, and one whose values the job does not take is **rejected**, as an
  evaluator's `check` rejects one (`rejected by pi0_50gev/reconstruction: ...`; an optimizer's
  FAIL trial marked rejected, and the study goes on). Search an argument of a few choices in a
  domain of `values`, whose every value is tried when the session opens.
- A candidate that sets only values in the job's files is not dry-run: candidates are prepared one
  after the other in the session's own process, so a dry run each would hold up every worker. What
  is guaranteed before anything runs: each value is where its target says, in the file the session
  identified, and the job's options files run with the ends of every search domain written in. A value
  between the ends that the job refuses, while its options files run or when its algorithms read
  their settings, which they do after any dry run, fails that candidate's reconstruction, and the
  study goes on.

## Files and records

The stage's directory, `samples/<sample>/reconstruction/`, holds the output
`events.edm4hep.root`, `k4run.stdout.log`, `k4run.stderr.log`, `k4run.json` (argument list,
directory, exit code, time limit, peak memory), `joboptions.txt` and `k4opt.opts.py`, and the
job's working directory `job/`, where whatever else the job writes stays (histograms,
`cdb.log`). The record of the stage keeps the argument list and, under `files`, the path, size
and SHA-256 of every file of `directory` (or of each options file) and of what `data` names, by
where the problem names it (`directory/PandoraSettingsCLD/PandoraSettingsDefault.xml`,
`data.dataFolder/capacitances_ecalBarrelFCCee_theta.root`). A link in a directory is
followed, as copying it does; a link to a directory it lies in (`loop -> .`) is refused when the
session opens, since neither its files nor a copy of it would end, and so is a link that leads
nowhere, which a copy cannot follow. The session identifies the same
files when it opens, so `verify_inputs` (before each candidate and before its record is
published) and a study's resume refuse another job: a file with other bytes, and a file that
appeared in `directory` or a `data` directory, or went, since the session opened. A file that
changes, appears or goes while k4run runs fails the reconstruction. The record's `environment.observed.k4run` is
the `k4run` that was started.

A reconstruction prepared with values in its files records them under `edits`, one for each, in
the order of the parameters' targets: the `file`, the `xpath`, where it landed (`location`, the
element's structural path, and the `attribute`, `null` for the element's text; the `line`), and
the value before and after (`old_value`, `new_value`); and under `edited`, by file, its size and
SHA-256 before (`source`, which must be the file `files` identifies) and as k4opt wrote it
(`prepared`), and whether the job `opened` it: `true`, `false`, or `null` where k4opt could not
tell (a run not observed at the `files` level, or not completely). The edited copy stays in
`job/`, to compare with the original:

```text
diff $CLDCONFIG/share/CLDConfig/PandoraSettingsCLD/PandoraSettingsDefault.xml \
     samples/pi0_50gev/reconstruction/job/PandoraSettingsCLD/PandoraSettingsDefault.xml
```

The copy is written whole by the XML library, so the diff shows, besides the values, whitespace
inside start tags and empty elements written anew (`<a type = "X"></a>` as `<a type="X"/>`); the
record names exactly what changed. A stage fails, saying why, if an edit cannot be made in the copy
(then k4run never starts, and the record has no `edits`), if the job changed a file k4opt prepared
for it while it ran (the record could not say what it read), or if, observed completely, the job
never opened a file it set values in: those values had no effect, and every candidate that differs
only in them would measure the same.

## From Python

```python
from pathlib import Path
from k4opt.k4run import dry_run, reconstruct

cld = Path("/cvmfs/.../share/CLDConfig")  # $CLDCONFIG/share/CLDConfig
options = {
    "options": "CLDReconstruction.py",
    "directory": str(cld),
    "geometry": "compactFile",
    "cms": 91,
    "truthTracking": True,
}
job = {"files": [cld / "CLDReconstruction.py"], "directory": cld, "options": options}
print(dry_run(compact=compact, workdir=Path("dry"), **job) or "takes its arguments")
run = reconstruct(compact=compact, input_file=simulated, workdir=Path("reco"), **job)
print(run.error or run.output)
```

`reconstruct` raises `K4runError` (a `k4opt.program.ProgramError`, as `DdsimError` is) for
options it cannot pass on, a `timeout` that is not a positive number of seconds or an existing
`workdir`, before anything is run. A `k4run` that cannot run or fails is reported in
`ReconstructionRun.error`: not found, not started, nonzero exit with the tail of its standard
error, killed when it ran longer than `timeout` seconds, no resolved options, a geometry, input
or output other than k4opt gave it, or no output file. It runs as ddsim does
([ddsim](ddsim.md)), in a process group of its own, with `started` and `die_with_parent`.
`properties` reads a `joboptions.txt`, `verify` checks one, `job_files` lists the files of a
directory as the record names them. `edits` (each a `k4opt.xmlio.Edit`: file, XPath, text) are
made in the copy by both `reconstruct` and `dry_run`; `ReconstructionRun.edits` and `.edited` say
how.

## Not yet

k4opt identifies what the stage names (`directory`, `options`, `data`); a file the job reads by a
path of its own (written in its options files, or taken from an environment variable) is read
unidentified, so name it under `data`. A flag of the job cannot be switched off (`false` is
refused, above), so a parameter cannot vary one on and off. A job that reads its input's
collections while it is configured may refuse the dry run's input of
one empty event, though it would take the simulation; the dry run then refuses the problem with
what the job said. Each candidate's reconstruction copies the job's directory (CLDConfig is
440 KB), which a job of many large files would make expensive. A reconstruction of part of the
events; a multithreaded job's threads counted against the
`--workers` (a Gaudi Hive job counts as one processor); a parameter with a unit that sets a
reconstruction option (the job decides the unit of what it reads); fetching a job's data files
(ALLEGRO's `--dataFolder`: give a local directory); LCIO outputs; branches, such as truth and
pattern-recognition tracking as two reconstructions of one simulation.
