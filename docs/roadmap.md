# Roadmap

## Available today

- Studies in one YAML file: one detector, or a scan of its geometry, its simulation, its reconstruction and its
  measurements.
- Searches for the best detector, with several objectives and constraints, also with a strategy of your own, and with a
  reconstruction tuned for each geometry. The best candidates are measured again on new events.
- Particle guns at several energies and angles, and files of generated, simulated or reconstructed events.
- Measurements in Python, also over several samples and with calibrations of their own.
- Runs on one machine, on HTCondor and on Slurm, also in a container. A stopped study goes on.
- A complete record of every result, and `k4opt compare`, which says why two results differ.
- Results in the browser with [k4Opt Studio](https://k4opt-dashboard.app.cern.ch/), private or published with
  `k4opt publish`.

## Next

- **Results of one study used in another**, where everything they depend on is the same.
- **More of a study in Studio:** its map, the effects of its parameters, and the commands to run a candidate again.
- **A shared library** of studies and measurements in [k4OptHub](https://github.com/key4hep/k4OptHub).

## Directions

- Few events for all candidates, and more for the promising ones.
- Surrogate models trained on earlier studies.
- Optimization of several subsystems at the level of physics performance.

Ideas and discussion: [GitHub issues](https://github.com/key4hep/k4Opt/issues).
