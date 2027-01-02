# Read the results

## The table

The results of `studies/cell_size.yaml` are in `runs/cell_size/`, or where `--output` says. `results.csv` is a table
with one row for each value, for a spreadsheet or for pandas:

```text
candidate,cell_size [mm],outcome,seconds,measurement,particle,energy [GeV],...,metric,value,uncertainty,unit,entries,why
1,2.5,complete,...,shower,gamma,10,...,direction_error,0.3466,0.0062,mrad,915,
1,2.5,complete,...,shower,gamma,10,...,cells_hit,543.69,1.07,1,915,
2,5.1,complete,...,shower,gamma,10,...,direction_error,0.3612,0.0063,mrad,915,
```

<small>Some columns are left out here, and the numbers are shortened.</small>

```python
import pandas as pd

results = pd.read_csv("runs/cell_size/results.csv")
errors = results[results.metric == "direction_error"]
errors.plot(x="cell_size [mm]", y="value", yerr="uncertainty", marker="o")
```

| Column | Holds |
| --- | --- |
| `candidate` | The number of the candidate. Its files are in `candidates/`. |
| the parameters | Their values, with the unit in the title: of those the study wrote, the one in which the numbers read best. |
| `outcome` | How the candidate ended. |
| `meets constraints`, `best` | In a search, after `outcome`: whether the candidate meets all constraints (empty if that is not known; only if the search has constraints), and whether it is one of the best. |
| `seconds` | How long the candidate took. |
| `measurement`, `metric` | What was measured. |
| the axes | Energy, angle and so on, where the value was measured; `at energy` if a parameter is called `energy`. |
| `value`, `uncertainty`, `unit` | The value and one standard deviation. |
| `entries` | How many entries a mean or fraction was made of. |
| `why` | Why there is no value. |

A value that is missing is empty, never 0.

After a search, this lists the designs that meet all constraints, the one with the fewest channels first:

```python
results = pd.read_csv("runs/fewest_channels/results.csv")
complete = results[results.outcome == "complete"]
complete[complete.metric == "channels"].sort_values("value")
```

For your own scripts, `k4opt run STUDY --json` prints the results as JSON at the end. `results.jsonl` holds the same,
one line for each candidate, written as soon as it ends.

## How a candidate ends

| Outcome | Meaning | What you can do |
| --- | --- | --- |
| `complete` | Everything was measured. | |
| `infeasible` | In a search: everything was measured, and a constraint is not met. | Nothing: this is a result. |
| `inconclusive` | A measurement could not tell, for example with too few events. | Read `why`; use more events. |
| `invalid` | The detector is wrong: layers overlap, or a formula is beyond its limits. | Nothing: this is a result. |
| `failed` | Something went wrong: an error in a class, an option the reconstruction does not know, or `ddsim` stopped. | Read `why`. After fixing the class, or if the cause was elsewhere, use `--repeat-failed`. After changing the study, start again with another `--output`. |

In a search only what decides has to succeed: the measurements that the objectives and constraints read, and those that
read no events. If another one fails, the candidate is still `complete`. `invalid` counts wherever it is said.

What the machine breaks is no result: a simulation that was killed, or a batch job that was lost, runs again.

## What is recorded

Nothing has to be written down by hand. The directory of a study holds the study with all its files and classes,
the Key4hep build and the local software it ran on, and for every candidate the changed detector, the exact commands,
the logs and the events ([all files](../reference/outputs.md)).

Every result also has a **key**, which says what it depends on, in parts:

| Part | Changes with |
| --- | --- |
| `detector` | The compact file and everything it includes, and the constants that were changed. |
| `processing` | The options of the simulation and the reconstruction, and the files they read. |
| `events` | The particles or files, the seed and the number of events. |
| `measurement` | The code of the class, and its settings. |
| `results` | The results it reads. |
| `software` | The Key4hep build, k4opt and the Python packages. |

If two results differ, `k4opt compare` says which parts differ: these are the reasons there can be. It compares two
candidates, of one study or of two, each named by the directory of its results and its number. Here the cell size of
6 mm of the [tuned search](search.md#tune-each-design), as it was measured again for the outer search, and as it was
tried inside:

```bash
k4opt compare runs/tuned_cells:2 runs/tuned_cells/inner/000002:1
```

For each result it says which parts differ, and puts the values of both side by side, `first | second`, point by
point: `-` where one has no value at that point. Above them it says what the two candidates were measured with that
differs:

| Line | What differs |
| --- | --- |
| `values:` | A parameter, with both values. |
| `study:` | A place in the study file, with both values. |
| `class:` | The file of a class, or a file it imports. |
| `file:` | A file that the study names. |
| `software:` | The Key4hep build, k4opt, a package with both versions, local code, or an environment variable. |

All but `values:` appear only for candidates of two studies.

A part is there only if the result depends on it. Titles, the order of the candidates and the machine are in none. Names
are in none either, except where a class is given them, to tell its samples or its values apart.

## Look at a study in the terminal

`k4opt show` reads the directory of a study and says how it stands. It needs neither Key4hep nor the classes of the
study, so it also works on a laptop that the directory was copied to, and while the study still runs:

```bash
k4opt show runs/fewest_channels
```

```text
study:      fewest_channels, a search (optuna), started 2026-12-30T15:51:11+00:00
title:      How few readout channels does the barrel of the CLD ECAL need to see where a photon went?
candidates: 20 of 20 ended: 12 complete, 8 infeasible
best:       candidate 17  cell_size=11.0536 mm  readout.channels=1.95476e+07
again:      candidate 17  readout.channels=1.95476e+07  shower.direction_error=0.4733 ± 0.0040 mrad, 6.7 σ within max 0.5 mrad
to finish:  nothing
files:      runs/fewest_channels/results.csv
            runs/fewest_channels/results.json
            runs/fewest_channels/candidates
            runs/fewest_channels/confirm/results.csv
k4opt show runs/fewest_channels:N shows one of the candidates
```

`to finish` counts the candidates and confirmations that are still missing; the same `k4opt run` goes on with them. A
search without `trials` ends when its strategy has nothing more to propose; until then how many are left is not known.
Failed candidates are listed with their numbers, and `running` says which process works on the study now.

For a scan, `values` lists the candidates with their values and what was measured, as `k4opt run` does at the end. A
metric with up to three values has a column for each, named by where it was measured; one with more says how many it
has. The first 20 candidates are listed; `results.csv` has all.

`k4opt show runs/fewest_channels:17` shows one candidate:

| Line | Holds |
| --- | --- |
| `values`, `outcome` | Its values, how it ended and why. |
| `same as` | In a search: the earlier candidate with the same values, whose results it has. |
| `objectives`, `limits` | In a search: what decides. |
| `measured` | Every value with its uncertainty, unit and where it was measured, and each measurement that gave none, with why. |
| `tasks` | Each simulation, reconstruction and measurement: how it ended, how long it took, or which candidate's it took over. |
| `inside` | With a search inside each candidate: which of its candidates was the best. |
| `again` | Its confirmation on new events. |
| `time` | How long it took to run, in seconds. |
| `files` | Its directory, its record `summary.json`, the changed detector and the event files. |

A candidate of a search inside one is named by its directory, `runs/tuned_cells/inner/000002:3`, and a confirmation by
`runs/fewest_channels/confirm:17`. With `--json`, both print data for your own scripts; paths start at the directory of
the study, which `directory` gives; a stage taken over from another study has an absolute path.

## Look at it in k4Opt Studio

`results.json` beside the results holds all of a study in one file. Open it in
[k4Opt Studio](https://k4opt-dashboard.app.cern.ch/) with "Open a file…": it stays in your browser and goes to no
server. Studio plots any two values against each other, lists the candidates, and shows what each measured, what was
tried inside it and what it was measured again as. Its Study view draws the map of the study: the detector, each sample
and its simulation and reconstruction, each measurement, what each parameter changes, and what decides, with how each
task went for the candidate you select.

To show studies to others, publish them into a directory that the web server of Studio serves. Each needs a `title`
and a `description` in its study file, which the list of studies shows:

```bash
k4opt publish runs/cell_size runs/fewest_channels --to /path/served/by/studio
```

It says what it published of each study:

```text
published runs/cell_size: cell_size
  candidates: N complete, N failed, ...
  snapshot:   studies/STUDY/snapshots/SHA256.json
  sheet:      studies/STUDY/software/SHA256.json
  files:      none; --files, --artifact or --file publish some
  commands:   to run each candidate again
  rerun:      needs the study file, the measurement classes of the study
  Studio:     in the catalog of /path/served/by/studio, as ?study=STUDY
```

`STUDY` is the id of the study and `SHA256` the start of the SHA-256 of the file. `unchanged` after the snapshot
means that the results were published before. `withheld:` lines name what was not published, and why. The study's
link in Studio is the address of Studio followed by what `as` says.

Each study becomes a snapshot named by its content, and an entry of the catalog that the list of studies shows. Beside
the snapshot is a file with the commands to run each candidate again and the detector and job files k4opt changed. A
study published again adds a snapshot if its results changed; links to the old one keep showing what they showed.

Beside it is also its software sheet, which Studio shows under **Provenance**: the Key4hep build, the k4opt version
and commit, the Python packages installed beside Key4hep, local builds and code that ran before the stack, and whether
the study can be run again from what is public, or what else that needs.

### Publish files with a study

Nothing but the results is published unless you ask for it:

| Option | Publishes |
| --- | --- |
| `--files` | The study's own files: the study file, the files it names, its measurement classes and the files they import, its detector files unless Key4hep holds them, and the files the detector reads outside `/cvmfs` and the public EOS, such as a field map. |
| `--artifact NAME` | The files that measurement `NAME` writes (`Artifact`), in every candidate; `NAME.FILE` for one of them. |
| `--file PATH` | This file with each study, also one outside it. |
| `--include-large` | More than 10 MB of files with a study. Each file is read whole to be checked: a 1 GB file takes about 4 minutes and a little more than 1 GB of memory. |

```bash
k4opt publish runs/cell_size --to /path/served/by/studio --files --artifact resolution.histogram
```

The files are the copies the study kept when it ran, so a file edited since is published as it was. Studio lists
them under **Provenance**, with those of the study also under **Run this trial yourself**, each to download. A
measurement's file that leads outside the study, such as a link to your home directory, is left out; name it with
`--file` if you mean it.

### What is never published

- Text that looks like it holds a secret (a token, a key, a password, or any value under a key such as
  `password:` or `api_key:`) in why a candidate failed or in a message of a program is published as a note
  saying so. A file that looks like it holds one is not published. Both are named in the software sheet and
  under `withheld:` in what `k4opt publish` prints.
- A secret anywhere else, such as in a setting of the study, stops the publication: remove it, then publish.
- Paths of your machine are cut to their last part: `/home/you/space/m.py:16` becomes `…/m.py:16`, and a home
  directory such as `/afs/cern.ch/user/y/you` becomes `…/home`, also in addresses such as
  `root://you@eosuser.cern.ch//eos/user/y/you/x.root` (which becomes `root://eosuser.cern.ch/…/x.root`) or
  `https://eosuser.cern.ch//eos/...`, and your account name becomes `home`, also before `@`, except in the
  title, description and authors, so that an email address you give there stays as it is. Paths in `/cvmfs`,
  `/eos/experiment` and `/eos/opendata` stay as they are, also as addresses such as
  `root://eospublic.cern.ch//eos/experiment/...`, unless `..` leads out of them. If cutting makes two
  values of a parameter the same (`…/v1/map.txt` and `…/v2/map.txt` both become `…/map.txt`),
  `k4opt publish` stops: give the files different names. Files you approve are published as they are;
  `k4opt publish` names the paths of your machine it finds in their first 4 MB, and the
  detector and job files k4opt changed that it leaves out of the commands for such paths. A step whose
  command names such a path has no command.

### Correct the title after the run

The title, description, authors and topics, and the titles of parameters, can change after a study ran. Edit the
study file and run it again with the same `--output`: they are taken over, and only what the study still misses is
measured. Then publish again.

## Run a candidate again by hand

Under **Run this trial yourself** in a candidate's details, Studio shows the `ddsim` and `k4run` commands of each
sample point, with the same seeds and settings, to run without k4opt in a new folder. For a published study it is one
command to paste: it sets up the Key4hep build of the run, copies the detector from that build, downloads the files
k4opt changed and checks their SHA-256, then simulates and reconstructs. In a `results.json` opened from disk the
changed files are downloads, and a `sha256sum --check` command checks them.

A file of your own that the reconstruction read, such as the job's steering file `reco.py`, keeps the name you gave it
in the study: copy it into the folder. The steps are then shown one by one, and its SHA-256 is checked.

A command is left out, with the reason, if a file k4opt wrote or changed for it differs from the run's or is gone, if
a file of your own changed since the run, if it names a path of your machine outside the study, or if the detector or
the job's directory is not of the Key4hep build. A file of your own that is not there, as when you publish on another
machine, is checked when the command is run.

The commands take at most 16 MiB of `results.json`. Beyond that the texts of the files k4opt changed are left out
first, and the values it changed in each are named, to set by hand; if that is still too large, the commands are left
out. `k4opt run` and `k4opt publish` say which. The results depend also on the software: a nightly build may have been
replaced since.

## Parameter effects

The tab **Parameter effects** in Studio shows how each objective, or in a scan each measured value, changes with one
parameter, and with each pair of them, averaged over all the other parameters that varied. It is there when more than one
parameter varied.

- **Exact averages**: every combination was measured, as in a scan or a grid search. Each average is the mean of the
  measurements, at every value measured. The band around a curve holds the middle 68% of the values as the other
  parameters change (all of them, for fewer than seven): a wide band means that they matter.
- **Predicted averages**: only some combinations were measured, as in most searches or a scan with missing candidates.
  A model fitted to the candidates predicts the rest, and the averages are shown only where it predicts candidates it
  was not fitted to well, at up to 32 values of a range along a curve and 16 along a surface. Regions with few
  candidates nearby are marked as weakly supported.
- **Predicted, limited evidence**: the model is weak, or few candidates support it. Use it to choose what to measure
  next, not to rule out designs.
- **Measurements only**: no averages, with the reason, such as too few combinations measured, or a file that would
  be too large to open with them.

`k4opt run` computes them at the end of a run and stores them in the study's `results.json`. `k4opt publish` computes
them if the study's `results.json` does not hold them for these candidates. Predicted averages need scikit-learn;
without it, `k4opt run` and `k4opt publish` warn, and only complete grids have averages:

```bash
pip install scikit-learn
```

A study that `k4opt run` still works on is refused. One that was stopped is published as far as it got, with a warning
that it has not ended. The small plot of a search shows its objectives. That of a scan shows its first measured value:
against the parameter it varies if it varies one, as dots of the value alone if it varies several.

## Repeat a study

The same study file on the same software shoots the same particles again. Two things to know:

- A study only goes on with the software it was started with, and Key4hep's nightly builds are replaced after a week.
  Finish it within that week, or start again on the new build with another `--output`. If the software changed,
  k4opt says what differs and gives the command for this, `k4opt run STUDY --output NEW`.
- If you fixed a class, `k4opt run STUDY --repeat-failed` measures all of its results again with the fixed class. The
  simulations and reconstructions are used again, unless their events were deleted with `--delete-events`, and the
  study records the new class.
- For an independent check of a result, use another `seed`. A value that was picked because it was the best of many is
  on average a little too good.

To measure one design on its own, for example a candidate that was not the best, or a value you want to try once, copy
the study file and give each parameter its value with `value:` instead of varying it; leave out `scan` or `optimize`.
For new events, change `seed`, or `skip` for events read from files, and run the copy with its own `--output`. The best
candidates of a search are measured again on new events by [`confirm`](search.md#measure-the-best-again).
