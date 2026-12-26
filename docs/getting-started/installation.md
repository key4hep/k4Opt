# Installation

k4Opt runs inside the [Key4hep](https://key4hep.github.io/key4hep-doc/) software stack, which
provides Geant4, DD4hep, ddsim, the reconstruction and the detector geometries of
[k4geo](https://github.com/key4hep/k4geo). You need a Linux machine with CVMFS, such as lxplus.

## Set up

```bash
git clone https://github.com/key4hep/k4Opt.git
cd k4Opt
source setup.sh
```

`setup.sh` sets up the latest Key4hep nightly, creates a Python environment (`py-venv/`) on top
of it, and installs k4opt and Optuna there. It takes a minute the first time.

Check that it worked:

```bash
k4opt --version
```

```text
k4opt 0.1.0
```

**Source `setup.sh` in every new shell** before using `k4opt`. It is quick once the environment
exists.

## Which software

`setup.sh` uses the latest Key4hep nightly (the LCG view `devkey-head`). It is rebuilt every
night but Sunday, and each weekday's build is replaced a week later, so the software can change
from one week to the next. k4opt records the software of every run (`k4opt software show` prints
what the current shell runs on), and a study only resumes on the software it was started with.

To use another build, source it in a new shell before `setup.sh`. A weekday's nightly (`Mon` to
`Sat`):

```bash
source /cvmfs/sw-nightlies.hsf.org/key4hep/setup.sh -r Fri
source setup.sh
```

## Update

```bash
git pull
source setup.sh
```

A study started with `k4opt optimize` goes on with the version it was started with
([why](../guides/large-studies.md#keep-working-while-it-runs)). Do not update while a study runs that
was started from Python or on a batch profile with its own `environment`. A study that was
interrupted may not resume after an update: finish it first, or clone the new version into another
directory.

## Without CVMFS

Reading results, explaining studies and plotting work in any Python 3.13.4+ environment:

```bash
pip install -e ".[optimize,plot]"
```

Simulating candidates needs the Key4hep stack.

## Next steps

Run the [quickstart](quickstart.md).
