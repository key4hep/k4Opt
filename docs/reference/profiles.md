# Execution profiles

An execution profile says where the tasks of a study run and how. It is never part of a study:
the same study gives the same records on every profile. Use one with `--on NAME`
([Run on HTCondor](../guides/run-on-htcondor.md)).

Profiles are read from `$XDG_CONFIG_HOME/k4opt/profiles.yaml`, by default
`~/.config/k4opt/profiles.yaml`.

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
    retries: 2
    htcondor: {flavour: workday, directory: /afs/cern.ch/work/j/jdoe/k4opt-jobs}
  big:
    backend: local
    workers: 32
```

Two profiles exist without a file:

- `local`: this machine, with `--workers`. It cannot be redefined.
- `condor`: HTCondor, with everything below settled automatically. A profile named `condor` in
  the file replaces it.

## Local profiles

| Key | Meaning |
| --- | --- |
| `backend: local` | Tasks run on this machine. |
| `workers` | A number, `auto` or `inline`, as `--workers`. `--workers` overrides it. |

## HTCondor profiles

| Key | Meaning |
| --- | --- |
| `backend: htcondor` | Each task runs as one HTCondor job. |
| `jobs` | Jobs queued or running at once. `--jobs` overrides it. Built-in `condor`: 100. |
| `environment` | Shell commands that set up the software where a job runs, in order, starting from an empty environment. Each must succeed. Never put a password or token here. Left out: the Key4hep stack your shell has set up, then your Python packages (see below). |
| `resources.memory`, `resources.disk` | What each job asks for, with a unit: `MB`, `GB`, `TB` (powers of 1000) or `MiB`, `GiB`, `TiB` (powers of 1024). `disk` is the scratch space of the machine that runs the job. Default: what the batch system gives. |
| `retries` | How many times a task whose job was lost is run again. Default 2. |
| `poll` | Seconds between two looks at the jobs. Default 30. |
| `patience` | Seconds the scheduler may be unreachable before the jobs under way are given up and run again. Default 1800. |
| `staging` | How code and results reach a job: `shared`, a filesystem the batch machines share with this one. The only value for now. |
| `htcondor.directory` | A directory the scheduler can write and every machine reads, for job logs and the files k4opt gives its jobs; not on EOS. Left out: `~/.cache/k4opt/htcondor` in your home on the shared filesystem. |
| `htcondor.flavour` | How long a job may run, as a CERN job flavour: `espresso` (20 min), `microcentury` (1 h), `longlunch` (2 h), `workday` (8 h), `tomorrow` (1 day), `testmatch` (3 days), `nextweek` (1 week). |
| `htcondor.max_runtime` | Seconds a job may run, instead of a flavour. |
| `htcondor.schedd`, `htcondor.pool` | The scheduler and collector to use. Default: the machine's own. |
| `htcondor.python` | The Python that has HTCondor's bindings (`htcondor2`). Default `/usr/bin/python3`. |
| `htcondor.timeout` | Seconds one call to the scheduler may take. Default 60. |
| `htcondor.credential` | Whether each job is given your Kerberos credential (for AFS and EOS). Default `true`. |
| `htcondor.submit` | Further submit commands of your site: custom attributes (`+Name` or `MY.Name`), `accounting_group`, `accounting_group_user`, `requirements`. What a job runs, its files, transfers, retries and limits are set by k4opt and cannot be changed here. |

## How long a job may run, and how much memory it may use

Nothing in a study says either, so neither is assumed. The run time: `--runtime` (a duration
such as `20m`, `8h`, `2d`, or a flavour name), else the profile's `flavour` or `max_runtime`. The
memory: `--memory` (`8GB`), else the profile's `resources.memory`. Otherwise each is asked at the
terminal; without a terminal, the option is required.

A job that goes beyond either is stopped, and the study with it; the message says what it used
and the option to resume with. k4opt never raises either by itself. A resume may give other
values, since neither is part of the study.

## What is settled automatically

When a batch profile leaves it out, `k4opt optimize` and `k4opt evaluate` settle, print, and then
use:

| What | From |
| --- | --- |
| The stack | `source $KEY4HEP_STACK`: the build your shell has set up. |
| Your Python packages | A copy of the packages of the virtual environment that is active and of k4opt, put on `PYTHONPATH`. |
| `HOME` | Yours, if the batch machines see it. Otherwise your home on the shared filesystem (at CERN: `/afs/cern.ch/user/<initial>/<user>`). Set for k4opt and every job, also before the lines of a profile's own `environment` that do not set it, so that all of them read the same files from it. |
| The workspace | A copy of its files: in a git checkout, what git tracks and does not ignore; otherwise everything but caches, virtual environments and k4opt outputs. At most 1 GB. |

Both are copied wherever they are, so that you can edit them while a study runs. Copies go to
`.k4opt/snapshots/` in the directory that holds the output. Each is named by a hash
of its content, so identical code is stored once however many studies run it, and deleting that
directory removes them. A study records what it was started with in `launch.json` and resumes on
exactly that, also when it resumes with `--on local`.

## What `--on` checks and does

For an HTCondor profile, `k4opt optimize` and `k4opt evaluate`:

1. settle and print the above, and ask for the run time if nothing says it;
2. restart themselves in the environment that was printed (once);
3. refuse paths on a disk of this machine, an `htcondor.directory` on EOS, and a task whose
   `timeout` does not fit in the job's run time;
4. remove jobs an earlier session of the study left in any scheduler it used;
5. run one short job that checks the software and the study's directories on a batch machine;
6. submit the tasks.

A study directory holds `schedulers.json` (the schedulers the study submitted to, used to find
leftover jobs on a resume) and `launch.json`. Neither is part of the results.
