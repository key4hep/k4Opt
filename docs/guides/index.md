# Guides

**Describe the question**

- [Write a study file](study-file.md): the detector, what can change, and which values to try.
- [Choose the events](samples.md): particle guns, several energies and angles, files you already have, how many
  events.
- [Simulation and reconstruction](simulation-and-reconstruction.md): options of `ddsim`, a `k4run` job, your own
  builds.

**Measure**

- [Write a measurement](measurements.md): a Python class that turns events into numbers with uncertainties.
- [Combine several samples](several-samples.md): a fit over energies, a calibration, backgrounds.
- [Search for the best design](search.md): objectives, constraints, and an optimizer that chooses the values.
- [Statistical precision](precision.md): what an uncertainty means, candidates that share events, when more events
  help.
- [Read the results](results.md): the table, what each result records, and what happens if something fails.

**Run**

- [Run large studies](large-studies.md): cost, several cores, stopping and going on.
- [Run on HTCondor](run-on-htcondor.md), [on Slurm](run-on-slurm.md) or [in a container](run-in-a-container.md).
