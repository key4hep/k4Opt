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

A tagged Key4hep release never changes, so a study can be set up again on it later
(`ls /cvmfs/sw.hsf.org/key4hep/releases` lists them):

```bash
source /cvmfs/sw.hsf.org/key4hep/setup.sh -r 2026-04-08
source setup.sh
```

A release holds the software of its date: 2026-04-08 has CLD up to `CLD_o2_v08`, not the
`CLD_o2_v09` of the examples, and no Optuna (a grid or a strategy of your own still runs).

## Without CVMFS

Reading results, explaining studies and plotting work in any Python 3.13.4+ environment:

```bash
pip install -e ".[optimize,plot]"
```

Simulating candidates needs the Key4hep stack.

## Next steps

Run the [quickstart](quickstart.md).
