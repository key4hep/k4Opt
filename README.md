<p align="center">
  <a href="https://key4hep.github.io/k4Opt/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="assets/k4opt-logo-dark.svg">
      <source media="(prefers-color-scheme: light)" srcset="assets/k4opt-logo-light.svg">
      <img alt="k4Opt — detector optimization for Key4hep" src="assets/k4opt-logo-light.svg" width="440">
    </picture>
  </a>
  <br><br>
  <b>Detector optimization studies on the Key4hep software stack</b><br>
  📖 <a href="https://key4hep.github.io/k4Opt/">Read the docs</a> &nbsp;·&nbsp; 👉 <a href="https://k4opt-dashboard.app.cern.ch/">Open k4Opt Studio</a> &nbsp;·&nbsp; 🧩 <a href="https://github.com/key4hep/k4OptHub">Browse k4OptHub</a>
</p>

<br>

**k4Opt** answers detector design questions by simulation. Describe the question in one YAML file: a
[k4geo](https://github.com/key4hep/k4geo) detector, the particles, what is measured and what can change. k4Opt builds
every candidate detector, simulates and reconstructs it with the Key4hep tools, measures it with your Python classes,
and keeps a complete record of every result.

## Quickstart

On a machine with CVMFS, such as lxplus:

```bash
git clone https://github.com/key4hep/k4Opt.git && cd k4Opt
source setup.sh
k4opt init ../my-study && cd ../my-study
k4opt run studies/example.yaml --workers 2
```

This makes a workspace with a small study and runs it: it shoots photons at the CLD calorimeter with two cell sizes, and
measures how well each sees where a photon went. It takes about two minutes.
[Continue with your first study](https://key4hep.github.io/k4Opt/getting-started/first-study/).

## Documentation

- [Getting started](https://key4hep.github.io/k4Opt/getting-started/): installation and a first study.
- [Guides](https://key4hep.github.io/k4Opt/guides/): study files, events, your own measurements, batch systems.
- [Reference](https://key4hep.github.io/k4Opt/reference/): every command, key and class.

## Contributing

See [Contributing](https://key4hep.github.io/k4Opt/contributing/) for the development setup,
tests and architecture, and the [issue tracker](https://github.com/key4hep/k4Opt/issues) for
questions and ideas.

## License

MIT, see [LICENSE](LICENSE).

<p align="center"><sub>Created by <b>Joshua Falco Beirer</b> (CERN) · © CERN for the benefit of the <a href="https://fcc.web.cern.ch/">FCC project</a></sub></p>
