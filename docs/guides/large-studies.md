# Run large studies

## Know the cost first

```bash
k4opt explain studies/cell_size.yaml
```

prints how many simulations, reconstructions and events a study needs. Run it once with few events, to learn how
long an event takes and how much memory `ddsim` needs: set `events_per_point: 50` in a copy of the study.
This also shows what `k4opt check` cannot know: whether the events that the reconstruction writes hold what a class
reads.

For scale: a CLD simulation of 1,000 photons of 10 GeV took five minutes on one core of lxplus and needed 2.2 GB of
memory. About 45 s of it are the start of `ddsim`, whatever the number of events.

`k4opt run STUDY --max-events 100000` refuses a study that simulates more events than you meant.

## Use several cores

```bash
k4opt run studies/cell_size.yaml --workers 4
```

`--workers 4` runs up to four simulations, reconstructions or measurements at once. The results are the same for any
number, but a search goes another way: its strategy knows less when several candidates run at once. Each simulation
needs memory of its own, about 2.2 GB for CLD. `--workers auto` uses every core you may use; on a machine you share,
such as lxplus, give a number.

If one machine is not enough, the same study runs on [HTCondor](run-on-htcondor.md) or [Slurm](run-on-slurm.md):

```bash
k4opt run studies/cell_size.yaml --on condor --output /eos/user/j/jdoe/runs/cell_size
```

## Stop and go on

Ctrl-C stops a study. **The same command goes on with it**, also after a crash or in another shell. What is finished
is not repeated: each simulation, reconstruction and measurement is kept as soon as it ends.

- A study goes on only as it was started. If you changed the study file, a file it names or the software, k4opt says
  what changed, for example a variable of the environment, and gives the command that starts the changed study in a
  new `--output`. After a change of the study file or a file it names, that command takes over what is still the
  same with `--reuse`; after a change of the software nothing can be taken over. Only the `trials` of a search may
  change, to go on for longer.
- `--repeat-failed` measures again what failed, for example after a full disk.
- After you fix a class of measurements, or a module it imports, `--repeat-failed` measures every result of that
  class again, the complete ones too, and the study goes on with the fixed class. Simulations and reconstructions are
  taken over, so this is quick, unless an earlier run deleted their events with `--delete-events`: then they are
  simulated again. In a search, the candidates to confirm are chosen again, but the search keeps the trials it
  proposed, and where it stopped: for trials chosen with the fixed class, start a new study. Without
  `--repeat-failed`, k4opt refuses to go on and names this command. The fixed class runs with the files the study
  names as they are now, and every other file as the study was started with: a calibration file a class opens that
  you changed since is not used. Until all results of the class are measured again, `k4opt show` says so and
  `k4opt publish` refuses the study: run the same command again to finish.
- Five candidates in a row that fail stop a study, since the cause is then most likely not the detector.

If `k4opt` was killed, or its machine went down, it could not remove the file `.lock` in the results. The next start
then says which process on which machine was working on the study. Make sure that nothing does any more, and delete
the file.

## Limit the time of a stage

A simulation, reconstruction or measurement that may hang needs a time limit. Without one, a study waits for it
for ever:

```yaml
simulation: {timeout: 2 h}
reconstruction: {use: CLDReconstruction.py, timeout: 30 min}
measurements:
  shower: {use: classes.py:PhotonShower, with: {photons: photons}, timeout: 10 min}
```

A sample can give its own: `samples.NAME.simulation.timeout`. One that runs longer is stopped, and its candidate ends
as `failed`, with why: `ddsim ran longer than 2 h and was killed`. The study goes on with the next candidate.
`k4opt explain` shows the limits under Events and Measured. On a batch system, a job must be allowed to run 10 min
longer than the longest limit: k4opt leaves its job that time beyond the limit, and refuses a study whose jobs may not
run as long.

A limit changes no result. If it was too short, raise it in the study and run it again with `--repeat-failed`: only
what failed runs again.

## Keep working while it runs

When a study starts, k4opt copies what it runs: your workspace, k4opt, your Python packages, and your own builds of
Key4hep packages, k4geo and CLDConfig. You can edit a class or rebuild a library meanwhile. The running study does not
notice.

The copies are in `.k4opt/snapshots/` beside the results. Studies with the same code share them. A study needs them to
go on. Delete them when your studies are finished.

Not everything is copied:

- **Files that Git ignores**, unless the study names them, such as with `{file: ...}`. The copy holds at most 1 GB:
  name large data by its absolute path.
- **Files outside the workspace**. Do not change them while the study runs. Events of existing files are copied once,
  into the results: see [below](#save-disk-space).
- **A few local builds** that only work where they are. k4opt names them as it starts.

[Execution profiles](../reference/profiles.md#what-is-settled-automatically) has the details.

## Save disk space

Simulated events need the most space: 1,000 photons of 10 GeV in CLD take 40 MB. To delete them as soon as everything that reads them has finished:

```bash
k4opt run studies/cell_size.yaml --delete-events
```

The results and the logs stay. If you raise the `trials` of a search later, events that its designs share are simulated
once more.

Events of existing files take space as well. The first candidate copies those that the study reads, all of them unless
`events_per_point` says how many. `k4opt explain` names them under Cost.

## Use what another study made

If you change a class or a threshold and start again with another `--output`, the events are the same. Name the study
that made them:

```bash
k4opt run studies/cell_size.yaml --output runs/cell_size_new_class --reuse runs/cell_size
```

A simulation or reconstruction of the other study is taken over where it was made from the same things: the same
detector, options, files, seed and number of events, on the same Key4hep build and with the same k4opt code that runs
simulations and reconstructions. Everything else runs. The measurements always run again, so their results come from
the class as it is now. `--reuse` can be given several times. The events taken over stay in the other study: keep it
as long as the new one, and do not run it with `--delete-events`, whose events cannot be taken over.

After an update of Key4hep, or of the k4opt code that runs simulations and reconstructions, nothing is taken over. To
measure the events of an older study all the same, name its files as a sample:

```yaml
samples:
  photons:
    simulated: runs/cell_size/candidates/000001/samples/photons/simulation/attempts/8d1727d7f40702e5/events.edm4hep.root
```

`results.jsonl` names these files under `events`. Each point becomes a sample of its own, with what the class asks
for, such as `at: {energy: 10 GeV}`. The geometry has to be the one they were simulated in.

## Run in the background

On lxplus, start long studies inside `tmux`, through `systemd-run`: a `tmux` started on its own ends when you log
out.

```bash
loginctl enable-linger    # once: what you start may outlive your login
systemd-run --scope --user tmux -L k4opt new -s my-study
```

To come back to the study, log in to the same machine and run:

```bash
tmux -L k4opt attach -t my-study
```

## Keep your Kerberos ticket valid

A study that uses EOS or AFS, or submits to HTCondor at CERN, needs a valid Kerberos ticket for as long as it runs. A
ticket lasts one day, or up to five if it can be renewed. To keep it valid for longer, run once, on lxplus:

```bash
k4opt auth setup
```

It asks for your CERN password and keeps a key made from it (a *keytab*) in `~/.config/k4opt/kerberos`, readable by
you alone. The password itself is not kept. From then on, `k4opt run` renews its ticket and says so as it starts:

```text
  ✔ Kerberos ticket of jdoe@CERN.CH, renewed automatically
```

- **Your password changed:** run `k4opt auth setup` again. Running studies pick up the new key.
- **Check that it works:** `k4opt auth status`.
- **Stop using it:** `k4opt auth disable` removes the key.
- **You have a keytab already**, or your site is not CERN: `k4opt auth setup --keytab FILE`. k4opt keeps a copy of
  the whole file, so give it one that holds only your own account.

Keep the key as safe as your password: whoever reads it can act as you until your password changes. If that may have
happened, change your password, then run `k4opt auth setup` again.
