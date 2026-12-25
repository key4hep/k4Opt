# Run on Slurm

`k4opt optimize` and `k4opt evaluate` can run every simulation, reconstruction and evaluation as
a Slurm job. The study is still steered from the machine where you start it (a login node), and
its records are the same as on one machine: where a task ran is noted, and nothing else changes.
The same study runs unchanged on your laptop, on HTCondor and on Slurm.

```bash
k4opt optimize STUDY --on slurm --runtime 1h --memory 4GB --jobs 4 --output $SCRATCH/runs/my-study
k4opt evaluate STUDY --on slurm --runtime 1h --memory 4GB --output $SCRATCH/runs/one-candidate
```

## What you need

- **A login node of the cluster**, where `sbatch`, `squeue`, `sacct` and `scancel` work.
- **Slurm's accounting** (`sacct`): k4opt reads from it how each job ended once it left the
  queue. A cluster without it is refused before anything is submitted.
- **The Key4hep stack set up in your shell**, as for a local study (from CVMFS, where the
  cluster mounts it on its compute nodes).
- **An output directory on a filesystem the compute nodes share** with the login node, such as
  a scratch filesystem. Jobs read and write the study there; a directory on a local disk of the
  login node (`/tmp`) is refused.
- **A place where the command can keep running** for as long as the study does (see
  [Start the study](#start-the-study)).

Your checkout can stay where it is. k4opt copies what the study runs (the workspace's files and
your Python packages) next to the output, in `.k4opt/snapshots`, and runs from the copy, so you
can keep editing your checkout while the study runs.

## Check your setup first

Before a real study, run one candidate of your study with short limits:

```bash
k4opt evaluate STUDY --on slurm --runtime 30m --memory 4GB --output $SCRATCH/k4opt-check
```

Before anything is copied or submitted, k4opt checks that Slurm's commands answer, that its
accounting can be read, and that Slurm would take a job of the profile (`sbatch --test-only`).
It then submits one short job that checks, on a compute node, that the software can be set up
there and that the study's directories can be read and written, and only then the tasks.

If your cluster refuses something k4opt asks for, please
[open an issue](https://github.com/key4hep/k4Opt/issues) with the message.

## Start the study

The command steers the study: it submits the jobs, waits for them and keeps the records. It has
to keep running until the study ends, also after you log out. On a login node, start it in
`tmux` or `screen`. A study that runs for days is better started where long-running processes
are allowed: at NERSC, a job of the `workflow` QOS (on request) started with `scrontab`. The
command itself needs little: it computes nothing, and looks at the queue every 30 s (`poll` in a
[profile](#write-a-profile)).

k4opt asks how long one job may run and how much memory it may use, unless `--runtime` and
`--memory` (or a profile) say it; without a terminal, both options are required. A job that
needs more of either is stopped, and the study with it, with a message that says what to give:
resume with more, for example `--resume --memory 9GB`. Neither is part of the study, so a
resume may change them; nothing is raised behind your back.

It then prints what it will use, before anything is submitted:

```
Running on Slurm (profile perlmutter, from ~/.config/k4opt/profiles.yaml)
  jobs       up to 50 at once, at most 4 h and 4 GB each (--jobs, --runtime, --memory)
  output     /pscratch/sd/j/jdoe/runs/my-study  (results, and each task's log)
  software   Key4hep devkey-head/Tue/x86_64-el9-gcc16-opt
             k4opt and your Python packages (5120 files, 95 MB), copied
             the 187 environment variables of your shell
  k4opt      ~/k4Opt (commit 1a2b3c4)
  code       ~/my-workspace (214 files, 1 MB), copied
  copies     /pscratch/sd/j/jdoe/runs/.k4opt/snapshots
  slurm      account m1234, qos shared, constraint cpu  (the profile's slurm: settings)
  job logs   ~/.cache/k4opt/slurm  (what Slurm writes of each job)
```

**Read the `software` lines.** Every job runs in the environment of the shell you started k4opt
from: the same Key4hep build, your Python packages and their programs, and the variables you
exported, such as `LD_LIBRARY_PATH` or a constant your evaluator reads.

- Your own builds of Key4hep packages (`k4_local_repo`), and your own k4geo and CLDConfig, are
  marked `(yours, copied)`: you can change and rebuild them while the study runs.
- Local software marked `(not copied: do not change it)`, or listed with the variable that leads to
  it, is used where it is. Put it on a filesystem the compute nodes see. Changing it stops the study.
- A variable that names a credential, or whose value looks like one, does not reach the jobs.

[What k4opt copies and what it does not](../reference/profiles.md#what-is-settled-automatically)
has the details.

Each task runs as one Slurm job. It asks for the processors the task keeps busy and the memory and
run time you chose, and never for a whole node unless your profile's QOS gives one. Nothing of your
shell's environment reaches a job: a `SBATCH_*` variable you set has no effect. `squeue --me` lists
the jobs;
`squeue --me -o "%i %T %k"` adds the comment k4opt gives each, the study's output name and the
task.

## Interrupt and resume

Ctrl-C stops the study and cancels its jobs before the command ends. Resume it with the same
command and `--resume`:

```bash
k4opt optimize STUDY --on slurm --resume --output $SCRATCH/runs/my-study
```

A resumed study runs on what it was started with: the same environment and the same copy of the
code. `--runtime`, `--memory` and `--jobs` may be different on a resume, and so may the profile:
`--on local` runs the rest of the study on this machine, with the environment it was started
with.

If the command was killed or its machine went down, its jobs may still be queued or running. The
next `--resume` finds them in the queue, however long ago they were submitted, and cancels them
before it submits anything, also when you resume on another profile or with `--on local`. No other
job of yours is touched. What a cancelled job had not finished is run again; nothing is counted
twice.

## Write a profile

The built-in `slurm` profile submits to the cluster's default partition and account, which is
enough on many clusters. Where a site requires more (an account, a QOS, a constraint), say it in
a profile in `~/.config/k4opt/profiles.yaml`. k4opt never guesses an allocation.

```yaml
schema_version: k4opt.profiles/v1alpha1
profiles:
  mycluster:
    backend: slurm
    jobs: 20
    runtime: 4h
    resources: {memory: 4GB}
    slurm: {account: myproject, partition: cpu}
```

Every key is listed in the [profiles reference](../reference/profiles.md#slurm-profiles).

### Perlmutter (NERSC), CPU nodes

A profile to start from. Put in your own project, and compare the limits with NERSC's current
documentation:

```yaml
schema_version: k4opt.profiles/v1alpha1
profiles:
  perlmutter:
    backend: slurm
    container: shifter --image=id:ID --module=cvmfs
    jobs: 50
    runtime: 4h
    poll: 120                     # NERSC asks that the queue is not looked at too often
    resources: {memory: 4GB}
    slurm: {account: m1234, qos: shared, constraint: cpu, licenses: cvmfs}
```

- `container`: Perlmutter runs SLES, which Key4hep does not run on, so the jobs run in a Shifter
  container. On the login node, fetch Key4hep's image and print its ID, which takes the place of
  `ID` here and in the profile:

    ```bash
    shifterimg pull docker:ghcr.io/key4hep/key4hep-images/alma9:latest
    shifterimg lookup docker:ghcr.io/key4hep/key4hep-images/alma9:latest
    ```

    Then set k4opt up, which checks that the container works
    ([Run in a container](run-in-a-container.md)):

    ```bash
    source setup.sh --host --container "shifter --image=id:ID --module=cvmfs"
    ```

- `constraint: cpu` is required on Perlmutter: a job without a constraint is refused.
- `account`: your NERSC project. Give it always: a default set in Iris does not apply to every
  job.
- `qos: shared` lets several small jobs share a node, and charges each for the cores it is
  given rather than for whole nodes. Memory there comes with cores (about 1.9 GB per Slurm CPU,
  two of which make one physical core), so `--memory 8GB` is charged as about two cores. Jobs
  may run up to 48 h. The `regular` QOS gives each job whole nodes, which a single simulation
  rarely needs.
- Put the output on `$SCRATCH`. The study's small files in `~/.cache/k4opt/slurm` are read from
  the global home, which compute nodes mount.
- `licenses: cvmfs` holds jobs back while CVMFS is not available on the compute nodes, instead of
  starting them to fail.

## When something goes wrong

A job that is lost to Slurm (preempted, cancelled by someone, a node that failed) is run again,
up to `retries` times, and says nothing about the candidate. The record of a trial lists every
job that was lost for it, with the node it ran on and its log.

A job that Slurm does not take is not lost. If your account has as many jobs in the queue as it
may have, k4opt says so and submits the others as jobs end, so `--jobs` may be larger than that
limit. If Slurm will never take the job (an account or a QOS that does not exist, a run time or
memory beyond a limit), the study stops, and a resume goes on once the profile is corrected.

| Message | What to do |
| --- | --- |
| `Slurm's sbatch is not found here` | Start k4opt on a login node of the cluster, or name where Slurm's commands are in a profile (`slurm: {commands: /path/to/slurm/bin}`). |
| `Slurm's squeue is not in DIR, where the profile says Slurm's commands are` | The profile's `commands` must name a directory that holds all of Slurm's commands (`sbatch`, `squeue`, `sacct`, `scancel`, `scontrol`): k4opt takes none of them from elsewhere, which could be another cluster's. |
| `Slurm's accounting cannot be read here` | The cluster runs no accounting (`sacct`), which k4opt needs; ask the site, or run on one machine. |
| `Slurm would not take a job of this profile: ...` | Slurm's own reason follows: an account, partition, QOS or constraint it does not know, or a run time or memory beyond what they allow. Change the profile or the options. |
| `Slurm takes no more jobs of yours for now (...)` | Nothing: the other jobs are submitted as jobs end. |
| `... and has taken none for 1800 s with no other job of this study under way` | Slurm did not say which limit the job is beyond. If you have many other jobs in the queue, resume once they ended; otherwise correct the profile, or `--runtime` and `--memory`, and resume. |
| `jobs wait in the queue (REASON)` | Slurm's own reason why jobs do not start, when it is not just their turn. `Licenses` or `QOSMaxJobsPerUserLimit` pass; `AccountNotAllowed` does not: stop the study (Ctrl-C), correct the profile and resume. The [reasons are listed by Slurm](https://slurm.schedmd.com/job_reason_codes.html). |
| `Slurm refused the job (...)` | Slurm's own reason is in the brackets. Correct the account, partition, QOS or constraint in the profile, or `--runtime` and `--memory`, and resume. |
| `jobs cannot run on HOST ...` | The check job found a problem on a compute node: a path it cannot read or write, or other software. The message names it and the job's log. |
| `... went beyond its memory (used 6.0 GB of 4.0 GB ...)` | A program of the job ran out of memory. Run the command it gives, with more `--memory`. |
| `... ran longer than the batch system allows` | Resume with a longer `--runtime`. |
| `the queue lists jobs whose names cannot be read in full` | Something cuts job names in `squeue`'s answer (a site wrapper): k4opt does not guess which jobs are its own. Ask the site. |

Each job writes its log beside its task, in the trial's directory (`.../attempts/<id>.log`);
what Slurm itself wrote about a job is in `~/.cache/k4opt/slurm/jobs/`.
