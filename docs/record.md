# Record

`k4opt.record` is what the evaluation of a candidate found, as its run record `summary.json`
(schema `k4opt.run/1`) holds it: the result of each task of the candidate's plan, the
candidate's status and message derived from its required tasks, its measurements, the criteria
it was judged by (a study's objectives and constraints, or none for a standalone evaluation) and
its assessment against them. A session writes it once all the
candidate's tasks ended ([execution](execution.md)); nothing else writes it, and it is never
changed afterwards.

```python
import json
from pathlib import Path

from k4opt.problem import load_problem
from k4opt.record import CheckedRecord, peak_memory

summary = json.loads(Path("runs/7mm/summary.json").read_text())
record = CheckedRecord.from_summary(load_problem("problem.yaml"), summary)
summary["criteria"]  # what it was judged by: objectives and constraints, or None (standalone)
summary["statistics"]  # what it was evaluated with: {"seed": 42, "events": {"gamma_10gev": 1000}}
record.assessment.feasible  # True, False or None (not assessed); record.assessment is None
# for a standalone evaluation
record.measurements  # every measurement of each valid evaluation, by MetricRef
record.tasks["gamma_10gev/simulation"].elapsed_seconds  # each task, as it ended
peak_memory(summary)  # by task label, PeakMemory(process, program)
```

**A record is checked before anything trusts it.** `CheckedRecord.from_summary(spec, summary)`
checks the record against its problem: its form, that it was made for this problem and
candidate, with the `statistics` it records (the events of each sample and the seed every
stage's derives from, a study's: they must fit the problem, and each stage's definition holds
the events and the seed they make it, or none for a stage the caller supplied) and the seeds of
its `replicate` (0, or the replicate of the candidate it was evaluated on, see
[execution](execution.md); a record that claims a replicate of a supplied stage, which no live
session makes, is refused); and judged by the `criteria` it records, a study's
at the level of a [nested study](optimization.md#nested-studies) it was evaluated for, or `null`
for a standalone evaluation, with `diagnosed` saying whether the other evaluations ran as
diagnostics: together they decide its required tasks, its `metrics` and its assessment), what
each binding's implementation declared and each binding gave it, each task's part against
the plan the problem gives (what it reads, whether and by what it is blocked, the files it made,
named relative to the run directory in its own directory), and the candidate's status, message,
required tasks, diagnostics and metrics recomputed from them; then it recomputes the assessment
from the measurements. What the implementations declared and returned is checked with the same
rules, and the same words, a live session uses (`k4opt.problem.contract`), so a record holds up
only where a live evaluation would have accepted it. It reads the record alone: neither the
evaluators nor any file the record names is needed, and none of `k4opt.execution` is imported. A
record that does not hold up raises `RecordError`, which says which part is at fault.

## Reading a record back: `CheckedRecord` and its tasks

`CheckedRecord.from_summary(spec, summary)` is the one reading of a record: what a study keeps
of each trial, what its strategy is told and what `load_results` reads back
([optimization](optimization.md)) all come from it.

| `CheckedRecord` | |
| --- | --- |
| `status`, `message` | the candidate's, from its required tasks |
| `represents_candidate` | `False` when a required stage a parameter reaches was supplied (`--input`): the record is then no evaluation of its candidate, and its `assessment.feasible` is `None` whatever its status |
| `assessment` | recomputed from the measurements by its criteria ([below](#assessment-objectives-limits-and-feasibility)); `None` without criteria |
| `tasks` | each task of its plan as it is read back (`RecordedTask`), by label, in plan order |
| `elapsed_seconds` | the wall time of the whole evaluation |
| `measurements` | every measurement of each `valid` evaluation, by `MetricRef` |
| `diagnostics` | the tasks that are not required and did not succeed, in plan order |

A `RecordedTask` is one task as the record holds it, checked:

| `RecordedTask` | |
| --- | --- |
| `id` | the task: its `kind` (`geometry`, `stage`, `evaluator`), `name`, `sample` and `label` (`gamma_10gev/simulation`, `gamma_10gev/calo.photon`, `readout`) |
| `status` | `done`, `failed` or `blocked` for the geometry and a stage; `valid`, `invalid`, `failed` or `blocked` for an evaluation |
| `required` | whether the candidate's status is decided by it; otherwise it is a diagnostic |
| `message` | why it did not succeed (`not run: gamma_10gev/simulation failed` for a blocked one) |
| `elapsed_seconds`, `memory` | the wall time and peak memory (`PeakMemory`: `process`, `program`, in bytes) it records; `None` where it records none, never 0. A `blocked` task never ran, so it has neither |
| `reused` | a stage whose output another stage with its signature made: it is `done`, ran nothing (time 0) and has no peak memory |
| `measurements` | an evaluation's own `Measurement`s (`stage`, `metric`, `value`, `unit`, `uncertainty`), as it returned them, whatever its status |

**Values set in files of a stage.** A stage whose candidate sets values in its files
([problem](problem.md#values-in-files-of-a-stage)) holds them in its `definition` (`edits`: file,
expression, text), and, once its job was prepared with all of them, says how in `edits` (each
value's `location`, `attribute`, `line`, `old_value`, `new_value`) and `edited` (each file's
`source` and `prepared` size and SHA-256, and whether its program `opened` it)
([k4run](k4run.md#files-and-records)). What the record says of them is checked as far as the
record alone can:

| The stage | `edits` and `edited` |
| --- | --- |
| `done`, ran | both, one edit for each of the definition's, in its order, of its file and expression, to its text; no value set twice; each edited file's `source` the file the stage's `files` identifies, which `files` must hold (and the signature signs); `opened` `true`, or `null` where not known (`false` fails a stage) |
| `failed` | none, if it failed before its job was prepared (the copy, or an edit, could not be made), or both, complete and as checked as a `done` stage's, if it failed after |
| `blocked`, reused or given as a file | neither: it prepared nothing (a reused stage's record names the record that did) |

Where each value lies in its file and what it held there need the file, which a record is read
without: the session that made the record checked them against what it found when it opened, and
a study checks every trial's against its identity (`edits`), so reading a record or a published
study needs neither the job's directory nor its copy.

**Measurements, objectives and constraints.** A measurement is anything an evaluation returned;
an objective or a constraint is a measurement a study's criteria name. Measurements are separate
from assessments: other criteria judge the same measurements otherwise, and invalidate none. `measurements` holds those of
the `valid` evaluations alone, by `MetricRef` (`[sample/]evaluator/stage/metric`), objectives,
constraints and every other metric alike, also in a candidate that is `invalid` or `failed`
because of another task, and of a valid diagnostic. What an `invalid` or `failed` evaluation
still returned is recorded, its declared units checked, but it is only in its task, next to its
status: like an objective value, it never stands for a measurement of the candidate. A metric
that was not measured is absent, an uncertainty that was not given is `None`: neither is 0.

## Assessment: objectives, limits and feasibility

Each outcome evaluated for criteria carries an `Assessment` of the candidate, also written to the
summary under `assessment`; one evaluated without criteria (`k4opt evaluate`) has none, and its
summary holds `"criteria": null` and `"assessment": null`:

| Evaluation | `objectives` | `limits` | `feasible` |
| --- | --- | --- | --- |
| `valid`, no constraints | the measurement of each objective, in the criteria's order | none | `true` |
| `valid`, every limit satisfied | as above | each with `value`, `margin`, `scale`, `normalized`, `satisfied` | `true` |
| `valid`, a limit violated | as above | as above | `false` |
| `invalid` or `failed` | `null`, never a partial vector | each listed with its `scale`, `value`, `margin`, `normalized` and `satisfied` `null` | `null`: not assessed |
| a required supplied stage (`--input`) that a parameter reaches | as measured | as measured | `null` |

Each objective value (`ObjectiveValue`) and each limit names its metric: `evaluator`, `sample`
(`None` for an evaluator of the candidate), `stage`, `metric` and their `label`,
`sample/evaluator/stage/metric`. A limit is one bound of a constraint
(`gamma_10gev/calo.photon/simulation/ecal_barrel.angular_residual:max`), judged on
the central value of the measurement: `max` is satisfied when the value is at most the limit,
`min` when it is at least the limit, and equality satisfies both. The uncertainty is recorded
next to the value but does not decide. `margin` is `value - max` or `min - value` in the
metric's unit, zero or below when the limit is satisfied. `scale` is the constraint's
characteristic size of the metric ([problem](problem.md#constraints); 1 where it gives none),
and `normalized` the margin in units of it, `margin / scale`: dimensionless, what an optimizer
is told. Both are computed exactly and rounded once to the nearest float, so their sign is
always that of the comparison (a value nearer zero than any float is the smallest float of its
sign, never zero), and each is `null` if it does not fit in a float (the verdict stays exact). An infeasible candidate is a complete evaluation with real
objective values; it is only outside the limits.

`CheckedRecord.from_summary(spec, summary)` recomputes the assessment of a `summary.json` as read
back: which tasks are required, from the problem and the criteria the record holds; the
candidate's status and message from its
required tasks', and its diagnostics from the others; each objective and constraint value from
the own measurements of the evaluation it names. The record's `implementations` must be one for
each binding of the problem, by binding, each with the `name` and `class` of its implementation
and the version and stage the problem expects; its `samples` the problem's, each with the
evaluations of the bindings that measure it, and its `evaluations` those of the bindings that
measure the candidate, each of the evaluator the problem binds it to, with the `settings` (as `declared`) and `collections` the
problem gives it. What the candidate configures follows from the problem and the candidate
alone, so the record is checked against it: each stage's `definition` (the stage as the
candidate configures it, with the options its parameters set), each evaluation's
`settings.declared` (the problem's settings with what the parameters set), and the geometry's
`changes`, one per geometry target, in the problem's order (for a geometry that was made), each
naming its `parameter`,
the canonical `target` it names and the `new_value` the candidate gives it, each of
an attribute (`file`, `locator`, `attribute`) of its own. Where that attribute is and its
`old_value` need the geometry, which a record is read without: a session checks them as each
geometry is made, and a study against the attributes it resolved when it started. Each task
holds `varies`, the parameters whose values reach it (those that set it, and those that reach
what it reads), which must be those the problem gives. The geometry is `done`, with its
`compact`, `manifest`, `changes` and what its external references read, or `failed` with a
`message` and none of those, when its worker died or ran out of time before it was made: every
task that reads it is then `blocked` by it, and the candidate is `failed`. It checks again what a live evaluation enforces: each value of the candidate is
one of its parameter and `candidate_key` is its key, an `invalid` or `failed` evaluator gives a
message, each measurement of a metric its evaluator declares carries the declared unit, a
binding whose evaluator declares metrics declares those named of it, and a constraint that
declares a unit is in the unit of its metric. Each file a task made is named by its reference
and by a path relative to the run directory, in the task's own directory: the output of a stage
that ran and is `done`, with `sha256` `null`, and the artifacts of an evaluation, each with its
SHA-256, those its evaluator declares and, for a `valid` one, every one of them. An evaluation
that was called names the data its binding reads (`data`): each name the problem gives, with an
absolute `path` and a size and SHA-256 (both `null` for a file that could not be read), or, for a
directory, those of each file in it by a plain path relative to it; one that was not called
names none. Each time it
records is a number of seconds and each peak memory a number of bytes: none of a blocked task
or of a diagnostic whose `check()` declined the candidate, and a time of 0 and no peak memory of a
stage that reused an output. It raises
`RecordError` if the record is malformed or breaks one of those rules, was made for another
problem (its definition differs, other than in `name`), or if its `status`, `message`,
`required`, `diagnostics`, `represents_candidate`, `metrics` or `assessment` disagree with that
recomputation, so any reader can check a record before
trusting it. `represents_candidate` says only that no required stage a parameter reaches was
supplied; a supplied file is identified, not verified to be the stage the problem defines, so a
record with `supplied` other than `[]` is never fully determined by its problem and candidate.
