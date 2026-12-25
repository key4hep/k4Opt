# Run on HTCondor

`k4opt optimize` and `k4opt evaluate` can run every simulation, reconstruction and evaluation as
an HTCondor job. The study is still steered from the machine where you start it, and its records
are the same as on one machine: where a task ran is noted, and nothing else changes.

```bash
k4opt optimize STUDY --on condor --output /eos/user/j/jdoe/runs/my-study
```

Nothing has to be set up first: start it from your checkout, in the shell you would run the
study in locally.

## What you need

- **The Key4hep stack set up in your shell**, as for a local study.
- **A valid Kerberos ticket**: run `kinit`, or `k4opt auth setup` once and for all
  ([how](large-studies.md#keep-your-kerberos-ticket-valid)).
- **An output directory on EOS or AFS.** Jobs run on other machines and write their results
  there; a directory on a local disk (`/tmp`, a local `/home`) is refused.
- **The study must fit between two updates of the software.** A study stops when its software
  changes, and a nightly stack changes when it is rebuilt.

Your checkout can stay where it is, on any disk. k4opt copies what the study runs (the
workspace's files, your Python packages and your own builds of Key4hep packages) next to the output,
in `.k4opt/snapshots`, and runs from the copy. You can keep editing your checkout while the study
runs. Files that did not change since an earlier study are not copied again.

The programs your Python packages installed are copied too. Packages installed with `pip install -e`
are copied where possible. Those of a few build tools (meson-python, for example) have to stay where
they are: put them on EOS or AFS, or install them without `-e`.

## Check your setup first

Before a real study, run the small check study of k4Opt's example workspace, from a k4Opt
checkout. It takes every step a study takes on HTCondor (the copy of the code, the job that
checks where jobs run, the geometry and the simulations as jobs, the results back) on three CLD
ECAL cell sizes with 50 photons each:

```bash
kinit
k4opt optimize examples/workspace/studies/htcondor-check.yaml --on condor --runtime 20m --memory 4GB --output /eos/user/j/jdoe/k4opt-runs/htcondor-check
```

Each job runs for about a minute and ddsim stays under 2 GB, so the check takes as long as
HTCondor's queue makes it. It ends with three valid trials. To check that a stopped study goes
on where it was, press Ctrl-C while its jobs run (`condor_q` then shows none of them left), and
give the same command with `--resume`.

## Start the study

The command has to keep running until the study ends, also after you log out. On lxplus, start
`tmux` through `systemd-run`: a `tmux` started on its own is ended when you log out.

```bash
k4opt auth setup                                   # once: keeps your Kerberos ticket valid
loginctl enable-linger                             # once: what you start may outlive your login
systemd-run --scope --user tmux -L k4opt new -s my-study
k4opt optimize STUDY --on condor --output /eos/user/j/jdoe/runs/my-study
```

`-L k4opt` starts a `tmux` apart from one you may have running, which could end with your login.
To come back to the study, log in to the same machine and run `tmux -L k4opt attach -t my-study`.

The study needs a valid Kerberos ticket for as long as it runs, to reach EOS and AFS and to submit
jobs. `k4opt auth setup` [keeps it valid](large-studies.md#keep-your-kerberos-ticket-valid),
however long the study runs. Without it, run `kinit` before you start the study, and again after
each login to that machine: the ticket lasts up to five days at CERN, and k4opt warns you a day
before it ends.

k4opt asks two questions, because nothing in a study says them:

```
  ? How long may one job run?
    A simulation or evaluation that needs longer is stopped,
    and the study with it.

      1   20 min   espresso
      2   1 h      microcentury
      3   2 h      longlunch
      4   8 h      workday
      5   1 day    tomorrow
      6   3 days   testmatch
      7   1 week   nextweek

  > Pick 1-7, or type a duration such as 6h: 4
  ✔ each job may run for 8 h   next time: --runtime 8h
```

and, the same way, how much memory one job may use (2, 4, 8, 16 or 32 GB, or a size you type).
Choose a time that holds your longest simulation and a memory that holds your largest; a shorter
or smaller limit usually starts sooner. `--runtime 8h --memory 8GB` answers both on the command
line, which a script needs.

A job that needs more of either is stopped, and the study with it, with a message that says how
much it used and what to give: resume with more, for example `--resume --memory 9GB`. Neither is
part of the study, so a resume may change them; nothing is raised behind your back.

It then prints what it will use, before anything is submitted:

```
Running on HTCondor (profile condor, built in)
  jobs       up to 100 at once, at most 8 h and 8 GB each (--jobs, --runtime, --memory)
  output     /eos/user/j/jdoe/runs/my-study  (results, and each task's log)
  software   Key4hep devkey-head/Tue/x86_64-el9-gcc16-opt
             k4opt and your Python packages (5120 files, 95 MB), copied
             ~/k4geo/install  (yours, copied)
             ~/k4geo  (yours, copied)
             the 187 environment variables of your shell
  k4opt      ~/k4Opt (commit 1a2b3c4)
  code       ~/my-workspace (214 files, 1 MB), copied
  copies     /eos/user/j/jdoe/runs/.k4opt/snapshots
  job logs   /afs/cern.ch/user/j/jdoe/.cache/k4opt/htcondor  (what HTCondor writes of each job)
```

**Read the `software` lines.** Every job runs in the environment of the shell you started k4opt
from: the same Key4hep build, your Python packages and their programs, and the variables you
exported, such as `LD_LIBRARY_PATH` or a constant your evaluator reads.

- Your own builds of Key4hep packages (`k4_local_repo`), and your own k4geo and CLDConfig, are
  marked `(yours, copied)`: you can change and rebuild them while the study runs.
- Local software marked `(not copied: do not change it)`, or listed with the variable that leads to
  it, is used where it is. Put it on EOS or AFS. Changing it stops the study.
- A variable that names a credential, or whose value looks like one, does not reach the jobs.

[What k4opt copies and what it does not](../reference/profiles.md#what-is-settled-automatically)
has the details.

k4opt then submits one short job that checks, on a machine of the batch system, that the software
can be set up there and that the study's directories can be read and written. The tasks follow, at
most 100 at once (`--jobs N` to change).

While it runs, the progress line shows the trials and the jobs:

```
⠹ ━━━━━━━━━━━━╺━━━━━━━  40%  2/5 trials  12:40 elapsed  3 trials running  jobs: 12 queued, 9 running
```

Waiting in the queue is not a failure: a study waits as long as HTCondor takes to start its jobs.

One candidate runs the same way, which is a good first test:

```bash
k4opt evaluate STUDY --on condor --output /eos/user/j/jdoe/runs/one-candidate
```

## Interrupt and resume

Ctrl-C stops the study and removes its jobs before the command ends. Resume it with the same
command and `--resume`:

```bash
k4opt optimize STUDY --on condor --resume --output /eos/user/j/jdoe/runs/my-study
```

A resumed study runs on what it was started with: the same environment and, if the code was
copied, the same copy. The stack does not have to be set up in the shell you resume from. If you
changed your checkout meanwhile, k4opt says how many files differ and does not use them; start a
new study for changed code. The run time, the memory and the scratch disk are not part of the
study: `--runtime`, `--memory` and the profile's `resources: disk` may be different on a resume. So
may the profile: `--on` another HTCondor profile submits the jobs where that profile says, and
`--on local` runs the rest of the study on this machine, still with the environment and the copy
the study was started with.

If the command was killed or its machine went down, its jobs may still be in the queue. The next
`--resume` removes them before it submits anything, also when you resume on another profile or
without one. What a removed job had not finished is run again; nothing is counted twice.

## Write a profile

A profile is only needed when the automatic settings do not fit: the jobs need other software than
your shell, your site is not CERN, or you want other defaults. Profiles live in
`~/.config/k4opt/profiles.yaml`; one named `condor` replaces the built-in one.

```yaml
schema_version: k4opt.profiles/v1alpha1
profiles:
  condor:
    backend: htcondor
    jobs: 60
    environment:
      - source /cvmfs/sw-nightlies.hsf.org/key4hep/setup.sh
      - cd /eos/user/j/jdoe/k4geo && k4_local_repo
      - source /eos/user/j/jdoe/my-workspace/py-venv/bin/activate
    resources: {memory: 4GB, disk: 10GB}
    htcondor: {flavour: workday}
```

`environment`
:   The commands you would type in a new shell to set up the software, in order. With your own
    `environment`, nothing of your shell is used and your Python packages are not copied: the lines
    must set them up from a filesystem the batch machines see.

`resources`
:   Memory and scratch disk each job asks for, so that the memory is not asked for.

`htcondor.flavour`
:   How long a job may run, as a CERN job flavour, so that it is not asked for.

Every key can be left out, and all are listed in the
[profiles reference](../reference/profiles.md).

## When something goes wrong

A job that is lost to the batch system (evicted, held, removed, a machine that failed) is run
again, up to `retries` times, and says nothing about the candidate. The record of a trial lists
every job that was lost for it, with the machine it ran on and its log.

| Message | What to do |
| --- | --- |
| `... give an --output on a filesystem they see` | Choose an output directory on EOS or AFS. |
| `say how long one job may run: --runtime ...` | There is no terminal to ask at (a script): add `--runtime 8h`. |
| `no Key4hep stack is set up in this shell` | Source the stack first, as for a local study. |
| `the workspace holds ... GB, more than ... k4opt copies` | Keep data outside the workspace, on EOS, and name it by its absolute path. |
| `... lies on ..., a disk of this machine that the batch system's machines do not see` | A file your problem names by absolute path is on a local disk: move it to EOS or AFS. |
| `the environment of profile ... cannot be set up here: line N of the recipe failed` | Line N of `environment` fails in an empty shell. Try the lines in `env -i bash --noprofile --norc`. |
| `... gives a python that cannot run k4opt` | Add the line that activates the Python environment k4opt is installed in. |
| `jobs cannot run on HOST ...` | The check job found a problem on a batch machine: a path it cannot read or write, or other software. The message names it and the job's log. |
| `... may run for N s (its timeout) ... but a job of the execution profile may run for M s` | Choose a longer `flavour`. |
| `... ran longer than the batch system allows` | The same, for a task without a `timeout`. Resume after changing the profile. |
| `... went beyond its memory (used 6.0 GB of 3.0 GB ...); give every job more: k4opt optimize --resume --memory 9GB` | Run the command it gives. |
| `the study submitted jobs to ..., which cannot be reached from here` | Resume from a machine that reaches that scheduler, or remove the jobs with the `condor_rm` command the message prints. |

Each job writes its log beside its task, in the trial's directory
(`.../attempts/<id>.log`); what HTCondor itself wrote about a job is in
`<htcondor.directory>/jobs/`.
