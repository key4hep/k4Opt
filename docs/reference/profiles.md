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

The profile `local` always exists and cannot be redefined: this machine, with `--workers`.

## Local profiles

| Key | Meaning |
| --- | --- |
| `backend: local` | Tasks run on this machine. |
| `workers` | A number, `auto` or `inline`, as `--workers`. `--workers` overrides it. |

## HTCondor profiles

| Key | Meaning |
| --- | --- |
| `backend: htcondor` | Each task runs as one HTCondor job. |
| `jobs` | Jobs queued or running at once. `--jobs` overrides it; one of the two is required. |
| `environment` | Required. Shell commands that set up the software where a job runs, in order, starting from an empty environment. Each must succeed. Never put a password or token here. |
| `resources.memory`, `resources.disk` | What each job asks for, with a unit: `MB`, `GB`, `TB` (powers of 1000) or `MiB`, `GiB`, `TiB` (powers of 1024). `disk` is the scratch space of the machine that runs the job. Default: what the batch system gives. |
| `retries` | How many times a task whose job was lost is run again. Default 2. |
| `poll` | Seconds between two looks at the jobs. Default 30. |
| `patience` | Seconds the scheduler may be unreachable before the jobs under way are given up and run again. Default 1800. |
| `htcondor.directory` | Required. A directory the scheduler can write and every machine reads, for job logs and the files k4opt gives its jobs; not on EOS. |
| `htcondor.flavour` | CERN job flavour: `espresso`, `microcentury`, `longlunch`, `workday`, `tomorrow`, `testmatch`, `nextweek`. |
| `htcondor.max_runtime` | Seconds a job may run, instead of a flavour. |
| `htcondor.schedd`, `htcondor.pool` | The scheduler and collector to use. Default: the machine's own. |
| `htcondor.python` | The Python that has HTCondor's bindings (`htcondor2`). Default `/usr/bin/python3`. |
| `htcondor.timeout` | Seconds one call to the scheduler may take. Default 60. |
| `htcondor.credential` | Whether each job is given your Kerberos credential (for AFS and EOS). Default `true`. |
| `htcondor.submit` | Further submit commands of your site: custom attributes (`+Name` or `MY.Name`), `accounting_group`, `accounting_group_user`, `requirements`. What a job runs, its files, transfers, retries and limits are set by k4opt and cannot be changed here. |

## What `--on` checks and does

For an HTCondor profile, `k4opt optimize` and `k4opt evaluate`:

1. restart themselves in the environment the profile's `environment` sets up (once);
2. refuse paths on a disk of this machine, an `htcondor.directory` on EOS, and a task whose
   `timeout` does not fit in the job's run time;
3. remove jobs an earlier session of the study left in any scheduler it used;
4. run one short job that checks the software and the study's directories on a batch machine;
5. submit the tasks.

A study directory holds `schedulers.json`, the schedulers the study submitted to. It is used to
find leftover jobs on a resume and is not part of the results.
