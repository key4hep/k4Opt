---
title: k4OptHub
---

![k4OptHub](https://raw.githubusercontent.com/key4hep/k4OptHub/main/assets/k4opthub-logo-light.svg#only-light){ width="360" }
![k4OptHub](https://raw.githubusercontent.com/key4hep/k4OptHub/main/assets/k4opthub-logo-dark.svg#only-dark){ width="360" }

# Studies and components to build on

[k4OptHub](https://github.com/key4hep/k4OptHub) is the shared repository of detector design
studies done with k4Opt, and of the reusable components they are built from: evaluators that
measure physics performance, particle samples and detector problems. Each study asks one
question, such as how the energy resolution of a calorimeter changes with its absorber geometry,
and holds everything needed to answer it again, with its assumptions, validation and results.

!!! note "Which k4opt"

    k4OptHub runs with the k4opt version its `setup.sh` installs, pinned in its `requirements.txt`
    and shown at the bottom of [Explore](explore/index.md). This documentation describes the latest
    k4opt. The commands on the k4OptHub pages are checked against the pinned version; where the
    reference pages describe something newer, the pinned version is what a study runs with.

## Find something

- [The Hub in k4Opt Studio](https://k4opt-dashboard.app.cern.ch/?hub): search everything, see how it works, and
  copy what you need.
- [Explore the studies](explore/index.md), by scientific question, detector and topic.
- [Evaluators](explore/evaluators.md) and [samples](explore/samples.md) to use in a study of
  your own.

## Run a study

On a machine with CVMFS, such as lxplus:

```bash
git clone https://github.com/key4hep/k4OptHub.git && cd k4OptHub
source setup.sh
k4opt explain studies/allegro/o1_v03/ecal_plate_inclination/scan.yaml
```

[Run a study](run-a-study.md) explains the rest; [Adapt a study](adapt-a-study.md) and
[Reuse components](reuse-components.md) turn it into your own.

## Contribute

Studies, measurements and corrections are welcome, from bachelor students to detector experts.
[Your first contribution](contribute/first-contribution.md) walks through it.
