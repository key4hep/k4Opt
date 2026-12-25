# Execution profiles

An execution profile says where the tasks of a study run and how. It is never part of a study:
on every profile, a study evaluates the same candidates on the same events with the same software.
Between machines with different processors, the last digits of a number may differ. Use one with
`--on NAME`
([Run on HTCondor](../guides/run-on-htcondor.md), [Run on Slurm](../guides/run-on-slurm.md)).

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
  perlmutter:
    backend: slurm
    jobs: 50
    runtime: 4h
    resources: {memory: 4GB}
    slurm: {account: m1234, qos: shared, constraint: cpu}
  big:
    backend: local
    workers: 32
```

Three profiles exist without a file:

- `local`: this machine, with `--workers`. It cannot be redefined.
- `condor`: HTCondor, with everything below settled automatically. A profile named `condor` in
  the file replaces it.
- `slurm`: Slurm, the same way: the cluster's default partition and account. A profile named
  `slurm` in the file replaces it.

## Software and container

Every profile may say which Key4hep build its tasks run on, and the container they run in. k4opt
then sets the build up itself: nothing of Key4hep has to be set up, or even run, in the shell you
start k4opt from ([Run in a container](../guides/run-in-a-container.md)).

| Key | Meaning |
| --- | --- |
| `software` | `{key4hep: nightly}`: Key4hep's current nightly build; `{key4hep: nightly, slot: Fri}`: a weekday's build (`Mon` to `Sat`, or `latest`); `{key4hep: "2026-04-08"}`: a stable release by its date; `current`: the software of the shell k4opt is started in. Default: `current`, or `{key4hep: nightly}` with a `container`. Key4hep's own setup is given the choice, and says if there is no such build. |
| `container` | The command that runs a program in your container, as you would type it before the program: `apptainer exec -B /cvmfs /images/el9.sif`, `shifter --image=id:ID --module=cvmfs`, or a script of yours. A string or a list of words. It is run as it is written, without a shell: no `$VARIABLE` or `~`, write paths out. |

A profile names its software either with `software` or with `environment` (the commands that set
it up), never both.

## Local profiles

| Key | Meaning |
| --- | --- |
| `backend: local` | Tasks run on this machine. |
| `workers` | A number, `auto` or `inline`, as `--workers`. `--workers` overrides it. |
| `software`, `container` | As above: the tasks run on that build, in that container. |
| `environment` | Shell commands that set up the software, as for a batch profile: an alternative to `software` for software of your own. |

## Batch profiles

These keys are those of every batch profile, HTCondor's and Slurm's alike.

| Key | Meaning |
| --- | --- |
| `backend` | `htcondor` or `slurm`: each task runs as one job of that batch system. |
| `jobs` | Jobs queued or running at once. `--jobs` overrides it. Built-in profiles: 100. |
| `environment` | Shell commands that set up the software where a job runs, in order, starting from an empty environment. Each must succeed. Never put a password or token here. Left out: the Key4hep stack your shell has set up, then your Python packages (see below). |
| `resources.memory`, `resources.disk` | What each job asks for, with a unit: `MB`, `GB`, `TB` (powers of 1000) or `MiB`, `GiB`, `TiB` (powers of 1024). `disk` is the scratch space of the machine that runs the job. Default: what the batch system gives. |
| `retries` | How many times a task whose job was lost is run again. Default 2. |
| `poll` | Seconds between two looks at the jobs. Default 30. |
| `patience` | Seconds the scheduler may be unreachable before the jobs under way are given up and run again. Default 1800. |
| `staging` | How code and results reach a job: `shared`, a filesystem the batch machines share with this one (the only value). |
| `runtime` | How long one job may run: a duration such as `20m`, `8h`, `2d`. `--runtime` overrides it. |

The settings of the batch system itself are in a section named after it: `htcondor:` on an
HTCondor profile, `slurm:` on a Slurm profile, and refused on any other.

## HTCondor profiles

| Key | Meaning |
| --- | --- |
| `htcondor.directory` | A directory the scheduler can write and every machine reads, for job logs and the files k4opt gives its jobs; not on EOS. Left out: `~/.cache/k4opt/htcondor` in your home on the shared filesystem. |
| `htcondor.flavour` | How long a job may run, as a CERN job flavour: `espresso` (20 min), `microcentury` (1 h), `longlunch` (2 h), `workday` (8 h), `tomorrow` (1 day), `testmatch` (3 days), `nextweek` (1 week). |
| `htcondor.max_runtime` | Seconds a job may run, instead of a flavour. |
| `htcondor.runtime_attribute` | The job attribute your site reads the run time from, in seconds. Default `MaxRuntime`, as at CERN; at DESY, `RequestRuntime`. HTCondor itself stops a job that runs longer, at every site. |
| `htcondor.schedd`, `htcondor.pool` | The scheduler and collector to use. Default: the machine's own. |
| `htcondor.python` | The Python that has HTCondor's bindings (`htcondor2`). Left out: the first that has them of the Python running k4opt, `python3` on your `PATH`, and `/usr/bin/python3` (at CERN, the system's). |
| `htcondor.timeout` | Seconds one call to the scheduler may take. Default 60. |
| `htcondor.credential` | Whether each job is given your Kerberos credential (for AFS and EOS). Default `true`. |
| `htcondor.submit` | Further submit commands of your site: custom attributes (`+Name` or `MY.Name`), `accounting_group`, `accounting_group_user`, `requirements`. What a job runs, its files, transfers, retries and limits are set by k4opt and cannot be changed here. |

## Slurm profiles

| Key | Meaning |
| --- | --- |
| `slurm.account`, `slurm.partition`, `slurm.qos`, `slurm.constraint`, `slurm.licenses`, `slurm.reservation` | Given to `sbatch` as its options of these names, as they are written: what your site requires. Left out: the cluster's defaults. k4opt never guesses an allocation. |
| `slurm.cluster` | The cluster of a site with several (`sbatch -M`). Default: the one Slurm's commands reach. |
| `slurm.directory` | Where Slurm writes what it keeps of each job, and the files k4opt gives its jobs; a directory every node reads. Left out: `~/.cache/k4opt/slurm` in your home on the shared filesystem. |
| `slurm.commands` | The directory of Slurm's commands. Default: where the shell k4opt is started in finds `sbatch`. |
| `slurm.timeout` | Seconds one of Slurm's commands may take. Default 60. |

Each job asks for one node (`--nodes=1 --ntasks=1`), the processors its task keeps busy
(`--cpus-per-task`), the memory (`--mem`) and run time (`--time`) chosen, rounded up to whole
MiB and minutes, and is never requeued by Slurm (`--no-requeue`: a task Slurm stopped runs as a
new attempt). It is given nothing of the environment it was submitted from (`--export=NIL`, from
Slurm 23.02.3; before, only the few variables k4opt gives Slurm's commands, no credential). A
profile's `resources.disk` is asked for as `--tmp`.

k4opt runs `sbatch`, `squeue`, `sacct`, `scancel` and `scontrol show config`, needs Slurm's
accounting (`sacct`), and looks at the queue once per `poll` (one `squeue`, and one `sacct` for
the jobs that left it).

## How long a job may run, and how much memory it may use

Nothing in a study says either, so neither is assumed. The run time: `--runtime` (a duration
such as `20m`, `8h`, `2d`, or a flavour name), else the profile's `runtime`, else its
`htcondor.flavour` or `htcondor.max_runtime`. The memory: `--memory` (`8GB`), else the profile's
`resources.memory`. Otherwise each is asked at the terminal; without a terminal, the option is
required.

A job that goes beyond either is stopped, and the study with it; the message says what it used
and the option to resume with. k4opt never raises either by itself. A resume may give other
values, since neither is part of the study. A study resumed on another kind of batch system keeps how long
a job may run (an HTCondor flavour, in its duration); where nothing says it, it is asked for.

## What is settled automatically

`k4opt optimize` and `k4opt evaluate` settle what a study runs on when it starts, on this machine as
on a batch profile that leaves it out:

| What | From |
| --- | --- |
| The environment | The variables of the shell you start k4opt in, so that every job runs what you would run there. |
| Your Python code | Copies of k4opt, of the packages in your virtual environment and in `~/.local`, of the local directories on `PYTHONPATH`, and of the programs the packages installed. Python finds them in the same order as in your shell. |
| Your builds of Key4hep packages | Copies of the installations `k4_local_repo` put in front of the stack, and of your own k4geo and CLDConfig (`K4GEO`, `CLDCONFIG`). Every variable that led to a build leads to its copy. |
| `HOME` | Yours. For batch jobs, if the batch machines see it. Otherwise your home on the shared filesystem (at CERN: `/afs/cern.ch/user/<initial>/<user>`). Set for k4opt and every job, also before the lines of a profile's own `environment` that do not set it, so that all of them read the same files from it. A study started on this machine with a home the batch machines do not see resumes on this machine only. |
| The workspace | A copy of its files: in a git checkout, also of a directory inside it, what git tracks and does not ignore, with submodules and other repositories in it; otherwise everything but caches, virtual environments and k4opt outputs. Files named like credentials (`.env`, `.netrc`, `*.pem`, `*.key`, …) are left out, and k4opt says so. At most 1 GB. |

You can edit, update, rebuild or delete what was copied while a study runs. Copies go to
`.k4opt/snapshots/` in the directory that holds the output. Each is named by a hash
of its content, so identical code is stored once however many studies run it, and deleting that
directory removes them.

A directory on `PYTHONPATH` is copied with the files beside its modules, which they may read, but
without `node_modules`, caches and k4opt outputs. The first copy of your packages to EOS takes about
a minute for 1,500 files. So keep only code in such a directory.

**Your builds.** Before the study starts, k4opt checks that the copied programs and libraries load
what the originals do. If a build has to stay where it is and uses another of your builds, that one
stays too. Of your own k4geo or CLDConfig, the files Git ignores and build directories are left out.
A problem may name its geometry by the absolute path in your k4geo: the study reads it from the copy.

**Not copied, and checked.** These stay where they are. k4opt names them as it starts and says why a
build could not be copied. Batch machines must see them, and a change stops the study until it is
undone:

- a build whose copy might still use the original: one that contains the path of its own files, or
  links to its build directory, or has a file you cannot read;
- a library directory you added to `LD_LIBRARY_PATH` by hand, and other local software that
  `CMAKE_PREFIX_PATH` does not name;
- a k4geo or CLDConfig of your own with links to files elsewhere;
- a Python directory of more than 50,000 files, or with more than 1 GB of data beside its modules;
- a package installed with `pip install -e` whose copy Python might not use: one built with
  meson-python or scikit-build-core, a namespace package, or one of hatchling's `dev-mode-exact`.

**Not passed on:**

- credentials: variables named like one (`HF_TOKEN`), which a study on this machine takes from the
  shell you start or resume it in, and those whose value looks like one, which k4opt names;
- what belongs to the login, the terminal, or a batch job or container you start k4opt in
  (`SSH_*`, `DISPLAY`, `SLURM_*`, `APPTAINER_*`), and functions defined in the shell;
- directories on `PATH` that the batch machines do not see, which k4opt lists.

**Resuming.** A study keeps what it was started with in `launch.json` and resumes on exactly that, from
any shell, on this machine or on a batch system, wherever it was started. The values of the variables are not in the study, which others may
read. They are in a file only you can read, in `~/.config/k4opt/environments/`. A study can therefore
be resumed only by the user who started it, and only while that file and the copies exist. Without
them, start a new study with `--reuse`.

## What `--on` checks and does

For a batch profile, `k4opt optimize` and `k4opt evaluate`:

1. check that jobs can be submitted from here (HTCondor's bindings and your Kerberos ticket;
   Slurm's commands and accounting), before anything is asked;
2. settle and print the above, and ask for the run time and memory if nothing says them; on
   Slurm, check that it would take such a job (`sbatch --test-only`);
3. restart themselves in the environment that was printed (once);
4. refuse paths on a disk of this machine, an `htcondor.directory` on EOS, and a task whose
   `timeout` does not fit in the job's run time;
5. remove jobs an earlier session of the study left in any scheduler it used;
6. run one short job that checks the software and the study's directories on a batch machine;
7. submit the tasks.

A study directory holds `schedulers.json` (the schedulers the study submitted to, used to find
leftover jobs on a resume) and `launch.json`. Neither is part of the results.
