# Add a study

A study answers one detector design question. It consists of:

| What | Where | Holds |
| --- | --- | --- |
| a problem | `problems/<detector>/<geometry version>/<name>.yaml` | the k4geo geometry, what is varied (with units), anything else changed in the geometry, and why (`geometry.changes`), the samples and the evaluators |
| the study | `studies/<detector>/<geometry version>/<name>/` | the study files (what is scanned or optimized, how many events, the seed) and a `README.md` |
| tests | `tests/` | tests of any new evaluator code |

Problem and study files follow the [k4Opt reference](../../reference/index.md).
Write them compactly, in flow style where a mapping fits on one line, as the existing studies do.
Study directories hold YAML and the README only: checks belong in evaluators the problem runs.
Give the problem a readable title too: a line in `titles.yaml`, with the problem's path.

## Geometries

Geometries come from [k4geo](https://github.com/key4hep/k4geo); never copy them here. Find the
values you can change with:

```bash
k4opt geometry inspect FCCee/ALLEGRO/compact/ALLEGRO_o1_v03/ALLEGRO_o1_v03.xml --filter InclinationAngle
```

Write what else changes with the parameters as
[`geometry.changes`](../../reference/problem.md#geometry-changes). Studio shows their titles and
descriptions to physicists who do not read the XML, so say for each:

- what changes in the detector, and why;
- what stays the same, and whether exactly or approximately. Give the range of the parameter for
  which a tolerance was checked;
- if it only affects what is recorded, not the detector.

When a design change needs a change in the detector construction code, propose it to k4geo.

## The README

[The Hub in k4Opt Studio](https://k4opt-dashboard.app.cern.ch/?hub&kind=study) shows the study's title, question and status
from the README, and links to the rest. Start it with its topics,
its title and its status:

```markdown
---
topics: [calorimetry, energy resolution, geometry]
---

# ALLEGRO ECAL barrel: energy resolution vs. absorber inclination

**Status:** technically validated at the nominal inclination; the scan has not been run.
```

Then, in sections:

1. **Question**: one paragraph, ending with the question itself. The Hub shows it.
2. **What is varied, what is kept fixed**: the design family the study explores, and everything
   that changes along with the parameter.
3. **What is measured**: the samples, the reconstruction and calibration, and exactly what the
   numbers are (for example "simulation level, no electronic noise").
4. **Checks done so far**: how the geometry, the evaluators and the chain were validated.
5. **Running**: the commands, how long it takes and how much disk it needs.
6. **Results**: a link to the published study in k4Opt Studio, and how to read its numbers: which
   differences are significant, which trials not to use. Do not copy the numbers, which another run
   changes. If it has not been run, say what remains.
7. **Open questions**, for the experts of the detector.

Mention earlier results the study relates to. Report unexpected results as they are; never adjust
the code to match an expected answer.

The [ALLEGRO absorber inclination study](https://github.com/key4hep/k4OptHub/blob/main/studies/allegro/o1_v03/ecal_plate_inclination/README.md)
is a complete example.

## Names and units

Use descriptive lower-case names: `ecal_plate_inclination`, `stochastic_term`,
`resolution_at_100gev`. Give every parameter and measurement a unit (`mm`, `deg`, `GeV`). Keep a
name for the same physical quantity across geometry versions, but compare results from different
versions only after checking that they are comparable.

## What not to commit

Simulated events and study outputs (`runs/`). Share results with `k4opt publish`
and link to them from the README.
