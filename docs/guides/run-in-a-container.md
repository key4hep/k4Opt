# Run in a container

Key4hep runs on AlmaLinux 9 and 10 and on Ubuntu. On a machine with another system (a cluster
running SLES, say), `source setup.sh` stops with Key4hep's "Unsupported OS". k4opt can then run
Key4hep in a container for you: you start k4opt on the machine itself, and every simulation,
reconstruction and evaluation runs in the container you name. You never enter the container or
set Key4hep up yourself.

This works for studies on one machine and for Slurm and HTCondor jobs. The container is started by
a command you give: Apptainer (Singularity), Shifter, podman-hpc, or a script of your own that runs
a program in your container.

## Get an image

Key4hep's AlmaLinux 9 image, `ghcr.io/key4hep/key4hep-images/alma9`, has everything a study needs.
Fetch it once, with Apptainer:

```bash
apptainer build el9.sif docker://ghcr.io/key4hep/key4hep-images/alma9:latest
```

or with Shifter, where the second command prints the image's ID, for the container command below:

```bash
shifterimg pull docker:ghcr.io/key4hep/key4hep-images/alma9:latest
shifterimg lookup docker:ghcr.io/key4hep/key4hep-images/alma9:latest
```

To use another image, see [what it needs](#use-another-image).

## Set k4opt up on the machine

In your k4Opt checkout, on the machine itself (outside any container):

```bash
source setup.sh --host --container "apptainer exec -B /cvmfs /path/to/el9.sif"
```

This needs no Key4hep on the machine. It sets up k4opt for this machine, then sets Key4hep up once
in the container to check that your container command works and the image has what a study needs,
and prints a profile to start from. `--container` is optional: leave it out to only set k4opt up.

In a new shell, run `source setup.sh --host` again. Nothing is downloaded twice.

## Write a profile

In `~/.config/k4opt/profiles.yaml`:

```yaml
schema_version: k4opt.profiles/v1alpha1
profiles:
  el9:
    backend: local
    workers: 8
    container: apptainer exec -B /cvmfs /path/to/el9.sif
```

`container` is the command that runs a program in your container, as you would type it before
the program. Some examples:

| Runtime | `container:` |
| --- | --- |
| Apptainer | `apptainer exec -B /cvmfs /path/to/el9.sif` |
| Shifter | `shifter --image=id:ID --module=cvmfs` |
| A script of yours | `/home/me/bin/run-in-el9` |

With Shifter, give the image by its ID, not its name: Shifter looks a name up each time a container
starts, and every job starts one.

k4opt runs the command as it is written, without a shell: write paths out (no `$SCRATCH`, no
`~`).

The container must see:

- **`/cvmfs`**, with `sw-nightlies.hsf.org` and `sft-nightlies.cern.ch` for the nightly builds, or
  `sw.hsf.org` for the stable releases.
- **The same paths as the machine** for your k4Opt checkout, your workspace and the study's output.
  Apptainer mounts your home and the current directory by default; add others with `-B`.
- **The machine's `/tmp`**, if the study uses EOS or AFS: k4opt hands your Kerberos ticket over
  there. Apptainer mounts it by default.

### Use another image

An image of your own needs:

- **The system libraries Key4hep is built for**: those of CERN's `HEP_OSlibs` package. Many
  AlmaLinux 9 images lack some of them. k4opt checks before it starts a study, and names the
  library that is missing.
- **`strace`**, for k4opt to see which files each stage reads. Without it, other studies cannot
  reuse the simulations, and a study whose parameters set values in files needs
  `--observe libraries` (or `none`): k4opt then cannot tell whether a stage read those files, nor,
  when you resume the study, whether one that a stage read has changed.
- **`/usr/bin/python3`**, any version from 3.6.

## Run Slurm jobs in a container

A Slurm profile takes the same `container:`. Each job then runs in the container on its compute
node, and k4opt, started on the login node, submits them with the login node's Slurm:

```yaml
    hpc:
      backend: slurm
      jobs: 20
      container: apptainer exec -B /cvmfs /path/to/el9.sif
      slurm: {account: myproject, partition: cpu}
```

Run it as any Slurm study ([Run on Slurm](run-on-slurm.md)). Nothing of Slurm has to be inside the
container.

- The container's program (`apptainer`) must be on the compute nodes too, at the same path as
  on the login node: the first job checks it before the study's.
- Keep k4opt running on the login node for the whole study, as for any Slurm study: inside
  `tmux`. If it is killed, `--resume` removes the jobs left behind.

## Run HTCondor jobs in a container

An HTCondor profile takes `container:` in the same way. Start k4opt on the submit node; nothing of
HTCondor has to be inside the container.

```yaml
    condor-el9:
      backend: htcondor
      jobs: 50
      container: apptainer exec -B /cvmfs,/eos,/afs /path/to/el9.sif
      htcondor: {flavour: workday, submit: {requirements: 'HasSingularity'}}
```

- The jobs ask HTCondor for a machine of the same architecture only: the container brings its
  own system. Say what else a machine needs to run your container in `htcondor.submit`'s
  `requirements` (the attribute your site advertises for it); the first job checks a machine
  before the study's.
- Each job is given its Kerberos ticket by HTCondor, and the container must see it there to reach
  EOS and AFS. Run one candidate before a study to find out:
  `k4opt evaluate STUDY --on condor-el9 --output DIR`.

## Choose the Key4hep build

Without `software:`, a profile with a container runs Key4hep's current nightly build. To pick
another:

```yaml
    software: {key4hep: nightly, slot: Fri}      # the Friday build (Mon to Sat, or latest)
    software: {key4hep: "2026-04-08"}            # a stable release, by its date
```

k4opt needs Python 3.13.4 or later, which the stable releases have from 2026-04-08 on. A release
has its own version of the detector geometries: one that your problem names may not be in it.

k4opt sets the build up with Key4hep's own setup, which lists the builds there are if yours is not
one of them. A build that cannot run k4opt is refused before anything runs.

`software:` also works without a container, on a machine where Key4hep runs, and for batch
profiles: k4opt sets the build up itself, so you can start it without sourcing Key4hep first (after
`source setup.sh --host`).

The build is set up from an empty environment: variables you set in your shell are not passed on.
For software of your own, give `environment:` instead of `software:`, with the commands that set
everything up, k4opt included ([Execution profiles](../reference/profiles.md#software-and-container)).

## Run the study

```bash
k4opt optimize STUDY --on el9 --output runs/my-study
k4opt evaluate STUDY --on el9 --output runs/one-candidate
```

k4opt says where it runs before it starts:

```text
Running in a container (profile el9)
  container  apptainer exec -B /cvmfs /path/to/el9.sif
  software   Key4hep nightly
```

Everything else is as on a machine where you set Key4hep up by hand: the same progress, the same
records. Each record notes the container it was made in. Results do not depend on it: studies run
through profiles with the same `software:`, with or without a container, can
[reuse](../concepts/reuse.md) each other's simulations.

This is for the command line. From Python, `optimize(..., on="el9")` refuses a profile with a
container or `software:`, since Python already runs on the software it was started with.

Ctrl-C stops the study as it does outside a container. If the container does not stop, a second
Ctrl-C tells it to stop, and a third (or 30 seconds later) kills it.

The nightly is rebuilt every week: for a study you will resume later, name a release (or a
weekday's slot) in the profile, so that the resume sets up the same build.

## Pin the container image

k4opt records the build of Key4hep, the system inside the container (its release and glibc) and
every program a stage ran, and refuses to mix them within a study. It does not see what else an
image tag stands for: an image rebuilt under the same tag with other system libraries looks the
same to it. Prefer an image that does not change (a `.sif` file, an image by its ID or digest).
