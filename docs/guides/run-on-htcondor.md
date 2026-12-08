# Run on HTCondor

`k4opt optimize` and `k4opt evaluate` can run every simulation, reconstruction and evaluation as
an HTCondor job. The study is still steered from the machine where you start it, and its records
are the same as on one machine: where a task ran is noted, and nothing else changes.

```bash
k4opt optimize STUDY --on condor --output /eos/user/j/jdoe/runs/my-study
```

`condor` is the name of an *execution profile*: a few lines that say how jobs are submitted and
how the software is set up where they run.

## Before you start

Jobs run on other machines, and read and write the same paths as the machine you start from.

- **Everything the study uses is on a shared filesystem** (EOS or AFS): the checkout of your
  workspace, its Python environment, k4opt itself, and the output directory. A directory on a
  local disk (`/tmp`, a local `/home`) is refused when the study starts.
- **One small directory on AFS** for what HTCondor writes about each job. CERN's schedulers do
  not write job logs to EOS.
- **The study fits between two updates of the software.** A study stops when its software
  changes; a nightly stack changes when it is rebuilt.

## Write a profile

Profiles live in `~/.config/k4opt/profiles.yaml`:

```yaml
schema_version: k4opt.profiles/v1alpha1
profiles:
  condor:
    backend: htcondor
    jobs: 60
    environment:
      - source /cvmfs/sw-nightlies.hsf.org/key4hep/setup.sh
      - source /eos/user/j/jdoe/my-workspace/py-venv/bin/activate
    resources: {memory: 4GB, disk: 10GB}
    htcondor:
      flavour: workday
      directory: /afs/cern.ch/work/j/jdoe/k4opt-jobs
```

`environment`
:   The commands you would type in a new shell to set up the software, in order. Every job runs
    them in an empty environment, so nothing of your login shell reaches a job. A job refuses to
    run if what they set up is not the software the study started with.

`jobs`
:   How many jobs are queued or running at once. `--jobs N` overrides it.

`resources`
:   Memory and scratch disk each job asks for. A job that HTCondor stops for memory is run once
    more with twice as much; if that is not enough, the study stops and tells you to raise it.

`htcondor.flavour`
:   How long a job may run: `espresso` (20 min), `microcentury` (1 h), `longlunch` (2 h),
    `workday` (8 h), `tomorrow` (1 day), `testmatch` (3 days), `nextweek` (1 week). Choose one
    that holds your longest simulation. A job that runs out of time stops the study, which you
    resume after choosing a longer flavour.

`htcondor.directory`
:   The directory on AFS for job logs and the files k4opt gives its jobs. It stays small.

All keys are listed in the [profiles reference](../reference/profiles.md).

## Start the study

Start it inside `tmux` or `screen`: the command has to keep running until the study ends.

```bash
tmux new -s my-study
k4opt optimize STUDY --on condor --output /eos/user/j/jdoe/runs/my-study
```

With `--on`, k4opt first restarts itself in the environment the profile sets up, so that the
command and its jobs run on the same software whatever your shell holds. It then:

1. checks that the paths it uses are on a shared filesystem, and that every task with a `timeout`
   fits in the flavour;
2. submits one short job that checks, on a machine of the batch system, that the software can be
   set up there and that the study's directories can be read and written;
3. submits the tasks, at most `jobs` at once.

While it runs, the progress line shows the trials and the jobs:

```
⠹ ━━━━━━━━━━━━╺━━━━━━━  40%  2/5 trials  12:40 elapsed  3 trials running  jobs: 12 queued, 9 running
```

Waiting in the queue is not a failure: a study waits as long as HTCondor takes to start its jobs.

One candidate runs the same way, which is a good first test of a profile:

```bash
k4opt evaluate STUDY --on condor --output /eos/user/j/jdoe/runs/one-candidate
```

## Interrupt and resume

Ctrl-C stops the study and removes its jobs before the command ends. Resume it with the same
command and `--resume`:

```bash
k4opt optimize STUDY --on condor --resume --output /eos/user/j/jdoe/runs/my-study
```

If the command was killed or its machine went down, its jobs may still be in the queue. The next
`--resume` removes them before it submits anything, also when you resume on another profile or
without one. What a removed job had not finished is run again; nothing is counted twice.

## When something goes wrong

A job that is lost to the batch system (evicted, held, removed, a machine that failed) is run
again, up to `retries` times, and says nothing about the candidate. The record of a trial lists
every job that was lost for it.

| Message | What to do |
| --- | --- |
| `... lies on ..., a disk of this machine that the batch system's machines do not see` | Move the checkout, the Python environment or the output to EOS or AFS. |
| `the environment of profile ... cannot be set up here: line N of the recipe failed` | Line N of `environment` fails in an empty shell. Try the lines in `env -i bash --noprofile --norc`. |
| `... gives a python that cannot run k4opt` | Add the line that activates the Python environment k4opt is installed in. |
| `jobs cannot run on HOST ...` | The check job found a problem on a batch machine: a path it cannot read or write, or other software. The message names it and the job's log. |
| `... may run for N s (its timeout) ... but a job of the execution profile may run for M s` | Choose a longer `flavour`. |
| `... ran longer than the batch system allows` | The same, for a task without a `timeout`. Resume after changing the profile. |
| `... went beyond its memory ...; give the execution profile more memory` | Raise `resources.memory`, then resume. |
| `the study submitted jobs to ..., which cannot be reached from here` | Resume from a machine that reaches that scheduler, or remove the jobs with the `condor_rm` command the message prints. |

Each job writes its log beside its task, in the trial's directory
(`.../attempts/<id>.log`); what HTCondor itself wrote about a job is in
`<htcondor.directory>/jobs/`.
