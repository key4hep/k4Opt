# Roadmap

k4Opt aims to make detector optimization accessible, reproducible and collaborative: from single
studies by one physicist towards shared infrastructure for data-driven detector design across
detector concepts and groups. This page separates what exists from what is being built and from
longer-term directions. Directions are not commitments; their shape depends on what the studies
done with k4Opt teach.

## Available today

- Problems and studies in YAML, with parameters bound to geometry values, simulation and
  reconstruction options, reconstruction XML files and evaluator settings.
- Simulation with ddsim and Gaudi reconstruction with k4run, run once per candidate and reused
  across candidates and studies.
- Evaluators in Python, including combined evaluators over several samples.
- Grid scans, Optuna, custom strategies; several objectives, constraints, nested optimization of
  geometry and reconstruction.
- Parallel execution on one machine; strict resume.
- Complete records of every result, publication, and [k4Opt Studio](https://k4opt-dashboard.app.cern.ch/)
  to look at them in the browser.
- Shared studies and components in [k4OptHub](hub/index.md).

## In progress

**Distributed execution.** A study can run its simulations, reconstructions and evaluations as
[HTCondor](guides/run-on-htcondor.md) or [Slurm](guides/run-on-slurm.md) jobs, steered from one
place and recorded as on one machine. Next: studies that keep running after you log out, other
batch systems, and splitting a large simulation into parallel parts.

## Directions

**Spending simulation where it matters.** Multi-fidelity studies that screen candidates on few
events and refine the promising ones; adaptive event counts per candidate; systematic variations
as part of the evaluation.

**Learning across studies.** Reusing evaluations between studies and groups through a shared,
searchable archive of results; comparing studies; surrogate models and active learning trained on
earlier evaluations.

**Larger design questions.** Joint optimization of several subsystems, and of geometry together
with reconstruction, at the level of physics performance (efficiencies, resolutions, sensitivities)
rather than single-detector quantities.

**Easier study construction.** Assistance in turning a design question into a problem and study,
and a visual editor for studies (k4Opt Studio).

**Coordinated campaigns.** Optimization campaigns shared across detector concepts and groups, built
from reviewed, reusable components.

Progress and discussion: [GitHub issues](https://github.com/key4hep/k4Opt/issues).
