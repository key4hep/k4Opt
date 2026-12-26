# Run large studies

## Know the cost before you start

```bash
k4opt explain examples/workspace/studies/cld-pi0-grid.yaml
```

`explain` prints how many simulations, reconstructions and evaluations a study runs at most and
how many events it simulates. Then run **one candidate** with the study's events to learn the
time and memory of each stage:

```bash
k4opt evaluate examples/workspace/studies/cld-pi0-check.yaml --output runs/one-candidate
```

Its `summary.json` holds the elapsed time and peak memory of every stage; in a study,
`k4opt study trial DIR N` prints the times.

For scale: a CLD simulation of 1000 photons of 10 GeV took about 6.5 minutes on one core, of
which about 3 minutes are Geant4 starting up (Key4hep nightly of 2026-12-04, lxplus).

## Use several cores

```bash
k4opt optimize STUDY --workers 16 --output runs/my-study
```

`--workers N` runs up to N tasks at once: simulations, reconstructions and evaluations of one or
several trials. It limits processes, not memory: choose N so that N simulations fit in memory.
A CLD simulation needed about 3 GB; `k4opt evaluate` prints an estimate per task.
`--workers auto` uses every core the process may use; on a shared machine such as lxplus, give a
number. A simulation with `numberOfThreads: T` holds T workers.
`--workers inline` runs every task in the k4opt process itself, one after another: for
debugging, where a crash of an evaluator ends the study.

With a grid, more workers change nothing but the time. With Optuna, the next candidate is chosen
from the trials that have ended, so more workers make the search less informed at the start and
the proposals depend on the order in which trials end.

## Simulate once

k4opt never runs a stage twice if an identical one already ran: in the same study, a candidate
that differs only in the reconstruction or in evaluator settings reuses the simulation.
`--reuse DIR` extends this to earlier runs and studies:

```bash
k4opt optimize examples/workspace/studies/cld-pi0-focused.yaml --reuse runs/cld-pi0-explore --output runs/cld-pi0-focused
```

A stage is reused only if everything it was made from is identical: definition, inputs, geometry,
events, seed, files, programs and software. See [Reuse](../concepts/reuse.md).

## Resume

A study that was interrupted (Ctrl-C, a closed session, a crash) continues where it stopped. The
trials that had no result yet are evaluated again, with the same values and events, before any new
one. Simulations and reconstructions they had finished are
[reused](../concepts/reuse.md#what-survives-an-interruption), not run again:

```bash
k4opt optimize STUDY --resume --output runs/my-study
k4opt optimize STUDY --resume --trials 60 --output runs/my-study   # also: run to 60 trials in all
```

While a study runs, the file `.lock` in its directory names the machine and the process that work
on it. A k4opt that was killed (`kill -9`, out of memory, a machine that went down) leaves the file
behind, and `--resume` then says whose it is. Make sure that nothing works on the study any more,
remove the file, and resume, on that machine or on another. To stop a study you have no terminal
for, run `kill <pid>` on that machine with the process in `.lock`: it ends as with Ctrl-C.

A study resumes on what it was started with, from any shell: its own copies of your files and
Python packages, and the environment of the shell you started it in. To run changed code, start a
new study, and use `--reuse` to keep what still applies.

A candidate that may hang needs a `timeout` in the problem: otherwise it is evaluated again after
every resume, since stopping it is no verdict on it.

## Keep working while it runs

`k4opt optimize` and `k4opt evaluate` first copy your workspace, k4opt, your Python packages, your
own builds of Key4hep packages (`k4_local_repo`), and your own k4geo and CLDConfig (`K4GEO`,
`CLDCONFIG`), then run from the copies. So you can edit an evaluator, install a package, rebuild a
library or switch the Git branch while a study runs. It does not notice, and your change takes effect in the next study you start.

The copies are in `.k4opt/snapshots/` beside the output. Studies with the same code share them. The
first copy takes seconds on a local disk and a few minutes on EOS. A study can resume, its trials can
be checked, and `--reuse` can use its simulations, only while its copies are there. Delete the
directory once you need none of these. A study that reused simulations of another also needs the
other's copies to resume. A file that an evaluator writes beside its own code goes into the copy,
where later trials find it too.

Not everything is copied:

- **Files that Git ignores**, such as large data files. Name them in the problem by their absolute
  path. They are read where they are.
- **Input files outside the workspace**, such as event files. They can be too large to copy.
  Changing one stops the study.
- **The software of a batch profile with its own `environment`**. Only your workspace is copied.
  Changing k4opt, a package or a build that the study uses stops it.
- **A few local builds**, whose copy might still use the original. k4opt names them as it starts.
  Changing one stops the study, so install a rebuild into another directory while it runs.
- **Credentials.** A variable such as `HF_TOKEN` stays set, but k4opt never writes it down.

[What k4opt copies and what it does not](../reference/profiles.md#what-is-settled-automatically)
has the details. A study you start from Python (`k4opt.optimization.optimize`) runs in that Python,
without copies: do not change its code or packages until it has ended.

## Run in the background

On lxplus, run long studies inside `tmux`, started through `systemd-run` so that it survives your
logout (a `tmux` started on its own is ended with your session):

```bash
loginctl enable-linger    # once: what you start may outlive your login
systemd-run --scope --user tmux -L k4opt new -s my-study
```

`-L k4opt` starts a `tmux` apart from one you may have running, which could end with your login.
To come back to the study, log in to the same machine and run:

```bash
tmux -L k4opt attach -t my-study
```

## Keep your Kerberos ticket valid

A study that uses EOS or AFS, or submits to HTCondor at CERN, needs a valid Kerberos ticket for as
long as it runs. A ticket lasts one day, or up to five if it can be renewed. To keep it valid for
longer, run once, on lxplus:

```bash
k4opt auth setup
```

It asks for your CERN password and keeps a key made from it (a *keytab*) in
`~/.config/k4opt/kerberos`, readable by you alone; the password itself is not kept. From then on
every `k4opt optimize` and `k4opt evaluate` renews its ticket, however long it runs, and says so as
it starts:

```
  ✔ Kerberos ticket of jdoe@CERN.CH, renewed automatically
```

- **Your password changed:** run `k4opt auth setup` again. Running studies pick up the new key.
- **Check that it works:** `k4opt auth status`.
- **Stop using it:** `k4opt auth disable` removes the key.
- **You have a keytab already**, or your site is not CERN: `k4opt auth setup --keytab FILE`.
  k4opt keeps a copy of the whole file, so give it one that holds only your own account.

Keep the key as safe as your password: whoever reads it can act as you until your password changes.
If that may have happened, change your password, then run `k4opt auth setup` again.

To keep a study running after you log out, you also need `tmux`, as [above](#run-in-the-background).

## Disk space

Put the output on a disk with enough space: each trial of the
[first study](../getting-started/first-study.md) (1000 photons of 10 GeV in CLD) takes about
40 MB, and nothing in a study directory is deleted.

## Time limits

`timeout` (seconds) in a problem limits every stage and evaluation; a stage or evaluator can set
its own. A candidate that exceeds it ends as `failed`, and the study goes on. An evaluation that
cannot be stopped, since it waits for a filesystem that does not respond, is tried again instead.
Time limits need worker processes.

## Use a batch system

When one machine is not enough, the same study runs its tasks as jobs of a batch system,
HTCondor or Slurm:

```bash
k4opt optimize STUDY --on condor --output /eos/user/j/jdoe/runs/my-study
k4opt optimize STUDY --on slurm --output $SCRATCH/runs/my-study
```

See [Run on HTCondor](run-on-htcondor.md) and [Run on Slurm](run-on-slurm.md).
