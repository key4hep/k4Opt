# Study file

A study file (`schema_version: k4opt.study/v1alpha1`) names a [problem](problem.md) and says what
to do with it: the events and seed every candidate is evaluated with, which parameters are
searched and in which domain, by which criteria the candidates are judged, and by which strategy.

```yaml title="examples/workspace/studies/cld-ecal-cell-size-scan.yaml"
--8<-- "examples/workspace/studies/cld-ecal-cell-size-scan.yaml:6:"
```

`k4opt explain STUDY` prints what a study will do and how many tasks it runs at most, without
running anything and without the Key4hep stack.

## Top level

| Key | Required | Meaning |
| --- | --- | --- |
| `schema_version` | yes | `k4opt.study/v1alpha1` |
| `name` | no | A label; the file name when omitted. |
| `title` | yes | The question or subject in one line, at most 200 characters. |
| `description` | yes | One to three sentences on what the study asks. |
| `topics` | yes | One or more keywords, such as `[calorimetry, particle flow]`. |
| `authors` | no | A list of names, without e-mail addresses. |
| `problem` | yes | The problem file, relative to the [workspace root](workspaces.md), or absolute. |
| `fixed` | no | Parameter → value held for every candidate. |
| `seed` | when a stage draws random numbers | The evaluation seed, a non-negative integer. Each stage's seed is derived from it, the sample's particle gun or file, and the stage. |
| `events` | if samples are simulated | How many events every candidate is evaluated on: one number for every sample (`events: 2000`), or a number for each (`{photons: 2000, pions: 500}`). For a sample with [`values`](executors.md#several-values), its name stands for all of them, and you can give one its own number: `{photons: 2000, photons_100gev: 500}`. |
| `optimization` | no | What to search ([below](#optimization)). Without it, the study is a single candidate, run with `k4opt evaluate`. |
| `check` | no | Written by [`k4opt study check`](../guides/nested-optimization.md): the replicate to evaluate, and what it must be measured by. |

`title`, `description`, `topics` and `authors` are published with the study. They never change
what a study is: one with another title resumes as before, and keeps the texts it was started with.

Every parameter of the problem is searched, held in `fixed`, or takes the problem's `default`.

## `optimization`

| Key | Required | Meaning |
| --- | --- | --- |
| `parameters` | yes | Parameter → search domain ([below](#search-domains)). |
| `objectives` | yes | One or more [objectives](#objectives). Several give a Pareto front. |
| `constraints` | no | [Limits](#constraints) a feasible candidate must satisfy. |
| `strategy` | no | What proposes candidates ([below](#strategy)). Default: Optuna. |
| `trials` | for Optuna and custom strategies | How many trials a run goes to. `--trials` overrides it. A grid runs every point by default. Optuna stops earlier once it has tried every combination of finite domains. |
| `inner` | no | A [nested level](#nested-levels). |

### Search domains

| Domain | For | Meaning |
| --- | --- | --- |
| `{range: [low, high]}` | continuous, integer | Every value from `low` to `high`, both included. |
| `{values: [a, b, ...]}` | any | These values only. Optuna searches numbers in order, so give a number with a few steps to a continuous or integer parameter, not a categorical one. |
| `{}` | categorical | All choices. |

A grid needs finite domains: give a continuous parameter `values`, not a `range`. Domains are
checked against what each target accepts before anything runs.

### Objectives

| Key | Required | Meaning |
| --- | --- | --- |
| `metric` | yes | The metric, as the evaluator names it (`ecal_barrel.angular_residual`). |
| `direction` | yes | `minimize` or `maximize`. |
| `evaluator` | if ambiguous | The evaluator's name in the problem. |
| `sample` | if ambiguous | The sample it is measured on. Omitted for evaluators that measure the whole candidate. |
| `title` | no | What figures and Studio show. |

The order of objectives is not a priority, and objectives are not weighted or combined.

### Constraints

The same keys as an objective except `direction`, plus:

| Key | Meaning |
| --- | --- |
| `min`, `max` | Inclusive limits; at least one. |
| `unit` | The unit of the limits, which must be the metric's: k4opt converts nothing. Always give it: limits without one are taken in the metric's unit. |
| `scale` | A characteristic size of the metric, in the unit of its limits. Required for every constraint once two or more metrics are constrained: it sets how violations of different metrics are weighed against each other. |

A constraint is judged on the measured central value; its uncertainty does not enter. A
candidate that violates a limit is *infeasible* and never on the Pareto front.

### Strategy

| Form | Meaning |
| --- | --- |
| `{name: optuna, seed: N}` | Optuna's TPE sampler (the default). Without `seed`, one is drawn and recorded. |
| `{name: grid}` | Every combination of the finite domains, in order. |
| `{implementation: FILE.py:Class, settings: {...}, seed: N}` | A [strategy of your own](strategy-api.md). |

The strategy's seed decides which candidates are proposed; the study's `seed` decides which
events they are evaluated on. Changing one never changes the other.

### Nested levels

`inner` defines a level that is run, as a study of its own, for every trial of the level above.
See [Nested optimization](../guides/nested-optimization.md).

| Key | Required | Meaning |
| --- | --- | --- |
| `parameters` | yes | The parameters this level searches. Each searched parameter belongs to exactly one level. |
| `objective` | with several objectives | What picks the best trial of each inner study: an objective's label or metric, or a full objective mapping. |
| `trials` | except for a grid | Trials per inner study. |
| `strategy` | no | The level's strategy; the level above's when omitted. |
| `inner` | no | A further level. |

The best trial of every inner study is evaluated again on independent events before it is reported up,
so that the selection does not profit from the fluctuations it was selected on. Of a
[generation file](executors.md#event-file-generation) or
[existing events](executors.md#existing-events-simulation-reconstruction), these are the next ones, so
the files must hold `events` for each level.

## Single-candidate studies

A study without `optimization` evaluates one candidate, typically a result of a search checked on
more or different events:

```yaml title="examples/workspace/studies/cld-pi0-check.yaml"
--8<-- "examples/workspace/studies/cld-pi0-check.yaml"
```

```bash
k4opt evaluate examples/workspace/studies/cld-pi0-check.yaml --output runs/cld-pi0-8mm
```

## Composing files

Study files support `!include` and `!join` like problem files ([Workspaces and
includes](workspaces.md)).
