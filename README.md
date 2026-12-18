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
  📖 <a href="https://key4hep.github.io/k4Opt/">Read the docs</a> &nbsp;·&nbsp; 👉 <a href="https://k4opt-dashboard.app.cern.ch/">Open the dashboard</a> &nbsp;·&nbsp; 🧩 <a href="https://key4hep.github.io/k4Opt/hub/">Browse k4OptHub</a>
</p>

<br>

**k4Opt** answers detector design questions by simulation. Describe the question in two short
YAML files (what can vary in a [k4geo](https://github.com/key4hep/k4geo) detector, and how a
candidate is measured), and k4Opt builds every candidate geometry, simulates and reconstructs it
with the Key4hep tools, measures it with Python evaluators, and searches for the best trade-offs,
keeping a complete record of every result.

## Quickstart

On a machine with CVMFS, such as lxplus:

```bash
git clone https://github.com/key4hep/k4Opt.git && cd k4Opt
source setup.sh
k4opt optimize examples/workspace/studies/quickstart.yaml --workers 2 --output runs/quickstart
k4opt study show runs/quickstart
```

This simulates photons in the CLD calorimeter at two cell sizes and reports how each trades the
measured photon direction against the number of fired cells: a complete study in about three
minutes. [Continue with the getting-started guide](https://key4hep.github.io/k4Opt/getting-started/).

To start a study of your own, with a small working example to change:

```bash
k4opt init my-study
```

## Documentation

- [Getting started](https://key4hep.github.io/k4Opt/getting-started/): installation, a first
  study, and adapting it to your question.
- [Guides](https://key4hep.github.io/k4Opt/guides/): scans, geometry and reconstruction
  optimization, custom metrics, sharing results.
- [k4OptHub](https://key4hep.github.io/k4Opt/hub/): studies and reusable evaluators by
  physicists working on the FCC detector concepts, and how to contribute your own.
- [Reference](https://key4hep.github.io/k4Opt/reference/): every command, YAML key and API.

## Contributing

See [Contributing](https://key4hep.github.io/k4Opt/contributing/) for the development setup,
tests and architecture, and the [issue tracker](https://github.com/key4hep/k4Opt/issues) for
questions and ideas.

## License

MIT, see [LICENSE](LICENSE).

<p align="center"><sub>Created by <b>Joshua Falco Beirer</b> (CERN) · © CERN for the benefit of the <a href="https://fcc.web.cern.ch/">FCC project</a></sub></p>
