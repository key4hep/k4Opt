# Execution

`k4opt.execution` evaluates candidates of a problem end to end: an `EvaluationSession` loads a
problem file once, binds the evaluator implementations to it and evaluates each candidate into a
run directory of its own, where the candidate's geometry is materialized, each pipeline stage of
each sample runs once (ddsim) and each evaluation measures its sample, or the candidate. Its
tasks run in this process or in worker processes; what each candidate's evaluation found is
published as its `summary.json` ([record](record.md)). `k4opt evaluate` evaluates one candidate
from the command line. What an evaluator implements is the [evaluation contract](evaluation.md);
what is evaluated, the [problem](problem.md).

## `k4opt evaluate`

```bash
k4opt evaluate examples/workspace/studies/cld-pi0-check.yaml --output runs/cld-pi0-8mm
```

`k4opt evaluate` runs a study that searches nothing (a study file without `optimization`,
[optimization](optimization.md#one-candidate-k4opt-evaluate)): its one candidate, evaluated with
the study's statistics, the events of each sample and the seed every stage's derives from. A
problem file is refused: it says what a candidate is, not on how many events it is evaluated, nor
from which seed. The candidate is the values the study fixes, the problem's `default` of every
other parameter ([problem](problem.md#parameters); `default: geometry`, the value the geometry
holds), and `--param NAME=VALUE` for a parameter the study does not fix; one it fixes is refused,
never overridden, and one without a value from any of them must be given. A value need only be
one of its parameter: no search domain plays a part here. A study that optimizes is refused too:
`k4opt optimize` runs it.

Each binding of the problem's `evaluators` is measured by the class its entry names
(`implementation:`, a file of the problem's workspace or a module). `--evaluator
BINDING=FILE.py:Class` (or `BINDING=package.module:Class`, repeatable) gives the class of a
binding whose entry names none, a file relative to the current directory; one given for a binding
that names its own, or for no binding of the problem, is refused. The file is executed as
ordinary Python ([`load_evaluator`](evaluation.md#loading-an-evaluator)), so name only code you
trust.

The candidate is judged by nothing but its workflow: a study that searches nothing has no
objectives or constraints, so every evaluation is required, the candidate is `valid` when every
task succeeded, there are no diagnostics, and its record holds `criteria: null` and `assessment:
null`, with every measurement of every evaluation, and the `statistics` it was evaluated with.

`--input SAMPLE/STAGE=FILE` (repeatable) uses an existing file as the output of a stage of a
sample instead of running it, to try an evaluator on a simulation made earlier, say:
`--input pi0_50gev/simulation=runs/cld-pi0-8mm/samples/pi0_50gev/simulation/attempts/<attempt>/events.edm4hep.root`
(the earlier run's `summary.json` names the file: `samples.pi0_50gev.stages.simulation.outputs.events.path`).
The sample is always named, also in a problem with one. The stages of the sample only it would
need do not run either; the other samples run as the problem says. Its path, size and SHA-256
are recorded. A supplied simulation or reconstruction is never sliced: it must hold exactly as
many events as the study evaluates of the sample, or its stage fails, saying how many it holds
and the `events:` to give the study instead (`events_read` records what it holds). No seed is
claimed for it: its record's definition has none, and an evaluator reading it, or a stage made
from it, is given `seed: None`, as for a stage the problem gives as a `file:`. A supplied stage
that a parameter reaches (the simulation, when the parameters set the geometry, the gun or a
ddsim option) was not made from this candidate's values: the command says so, and `summary.json`
records `represents_candidate: false`, so such a run never counts as an evaluation of the
candidate. One that no parameter reaches (the simulation, when they set only evaluator settings)
is the same for every candidate, and the run represents the candidate: that says only that
nothing the candidate changes was replaced. k4opt identifies the file but cannot verify that it
is the output of the stage the problem defines; the command warns of that, and the record lists
it under `supplied`. Only a record with `supplied: []` is determined by the problem, the
candidate, its statistics and the identified files alone, which is why a study supplies none.

`--replicate N` evaluates the candidate on other events: every stage's seed is the `N`-th of the
stream the study's seed starts for it ([seeds](optimization.md#statistics-events-and-seed): the
same on every machine; `N = 0`, the default, is the study's own). `N` runs from 0 to 2³¹ − 2, and
no two replicates of a stage share their seed. The record holds `replicate: N`, and its stages
the seeds they ran with, which a reader checks against the record's statistics and `N`. Only a
problem whose samples make their events themselves, from random numbers k4opt seeds, has
replicates: a sample whose generation or simulation is given as a `file` (a HepMC file, say)
would see the same collisions again with another seed, so it is refused, as is a replicate with
`--input` and one of a problem that makes no events (one that measures the geometry alone). The
stages of two replicates never reuse each other's outputs (their seeds differ); those of one
replicate do. Every reconstruction draws its random numbers from its own seed, so on new events
they are new too ([k4run](k4run.md#random-numbers)).

`--dry-run`, instead of `--output`, checks the candidate as an evaluation checks it before it
simulates (its values, the options of every stage it runs and its files, every evaluator's
settings and `check()`) and shows what each parameter sets, below its value: each attribute of
the geometry, from its value now to the candidate's, each stage option in each sample, each
evaluator setting in each entry of its binding (by the samples the entry measures); then the
statistics, each stage with the events and the seed it would run with. No simulation runs and no
output is written, so it is the quick way to see what a candidate changes before an expensive
simulation. It does load the evaluators and calls their `check()`, and it does not show that the
simulation or the evaluation will succeed. In particular, k4opt checks how a ddsim option is
written, not that the installed ddsim knows it: a misspelt `physics.rangecuut` passes the dry
run, and ddsim refuses it when it starts, which fails the simulation. A reconstruction's job is
asked, though: opening the session dry-runs `k4run` with its arguments and a seed, so a misspelt
argument of the job refuses the problem before anything runs ([k4run](k4run.md#the-dry-run)).
For [`studies/cld-pi0-check.yaml`](../examples/workspace/studies/cld-pi0-check.yaml), with a
threshold of its own:

```text
$ k4opt evaluate examples/workspace/studies/cld-pi0-check.yaml \
    --param ecal_mip_threshold=1.0 --dry-run
Candidate

ecal_cell_size = 8.0 mm
  geometry: constants.ECal_cell_size (FCCee/CLD/compact/CLD_o2_v09/ECalBarrel_o2_v01_03.xml)
    5.1*mm -> 8.0*mm
  evaluator readout: cell_size
    the candidate: 8.0 mm
ecal_mip_threshold = 1.0
  reconstruction: MyDDMarlinPandora_10ns.Parameters[ECalMipThreshold]
    pi0_50gev: 1.0

Statistics

evaluation seed 1001, replicate 0
  pi0_50gev/simulation: 2000 events, seed 1968260769
  pi0_50gev/reconstruction: seed 973680465

Configuration validated: the candidate's values, the options of every stage it runs, and every evaluator's settings and check().
No simulation executed; no evaluation output created.
```

A candidate it refuses is refused with the message an evaluation would give, and the exit status
is 1; so is one an evaluator [rejects](#what-ends-a-candidate-and-what-stops-a-session), with
nothing created. `--workers` and `--observe` say how a candidate runs, so `--dry-run` refuses them
rather than ignore them. A dry run evaluates nothing, so it checks a problem whose evaluations have time limits
inline too.

`--observe files|libraries|none` says how closely each stage's program is watched
([software](software.md#what-each-stage-used)).

**Time limits** are part of the problem ([problem](problem.md#time-limits)): a stage or an
evaluation that runs longer than its `timeout` is stopped and fails, its logs kept, and the
candidate is `failed`. A simulation's limit kills `ddsim` (for a geometry on which Geant4
stalls): the stage fails with the tail of ddsim's standard error, its logs stay in
`samples/<sample>/simulation/`, and the limit is recorded with it
(`samples.<sample>.stages.simulation.timeout`, `null` without one). An evaluation's limit needs
worker processes, which can be stopped: inline, `k4opt evaluate` refuses to evaluate a problem
that limits its evaluations (`--workers 1` evaluates it in one worker).

`--workers N` runs the tasks in N worker processes, up to N at once: the simulations of
different samples, the evaluations of a simulation
([execution](#execution-inline-or-in-worker-processes)); a simulation on several
threads (`numberOfThreads`) holds as many workers' slots, and `--workers auto` takes as many
workers as the processors the command may use. It bounds the processors k4opt keeps busy, not
the memory each task takes: the command prints an estimate of what a task needs while it runs
(`memory:`), and each task's peak is in the summary. Memory goes with the tasks running at once
(at most N, fewer when simulations hold several slots), so choose N for the memory as much as
for the processors. The default, `inline`, runs them one after another in the command's own
process, the easiest to debug. It is not part of the problem, and `summary.json` records it as
provenance only (`environment.observed.execution`).

One study, one candidate, in an active Key4hep environment (`ddsim`, `podio`, `$K4GEO`); from
Python, `k4opt.optimization.evaluate(study, output, values=...)` does the same, and an
[`EvaluationSession`](#evaluating-candidates-evaluationsession) evaluates many candidates of a
problem, each with the statistics its request gives.
`--param NAME=VALUE` names a parameter of the study's problem and is repeated for each of
them; a number is read as written, exactly: `5` is the integer 5 and `5.0` the float, as a
study's choices are, so a trial of a study is evaluated again with the very values it had.
`--output` must not exist. Before anything is created, the candidate
(keys, types, the values its parameters take), the supplied inputs, the evaluators (each binding's
class, declaring the version the entry expects, if it expects one, and the stage it reads), the
settings and collections of each binding and the stages of each sample (see
[problem](problem.md#evaluators)) are validated; an error exits with status 1 and creates
nothing. A collection that ddsim is not expected to write for the geometry is printed as a
warning (`k4opt: warning: ...`, with the closest expected name) before anything runs, and so
are two bindings that measure the same twice on a sample and two samples written alike; the run
goes on ([why only a warning](evaluation.md#collections)). Then, in order:

1. the candidate becomes `Override`s (`6.0` with unit `mm` is written `6.0*mm`; units are limited
   to `um mm cm m mrad rad deg MeV GeV TeV`, expressions are not interpreted), and the geometry
   task materializes the geometry into `<output>/geometry` from the catalog that
   `load_problem()` discovered. Every task that writes files writes them in an
   [attempt](#attempts) of its own below its directory, `<output>/geometry/attempts/<attempt>`
   here, and so in the directories named below;
2. for each sample, in the order of the problem, the stages its evaluators or roles read are made
   available once each: a generation `file` is checked and hashed, and the `simulation` stage
   runs `ddsim` on that snapshot in `<output>/samples/<sample>/simulation`, and a
   `reconstruction` stage `k4run` on it and the simulation in
   `<output>/samples/<sample>/reconstruction` ([k4run](k4run.md)). Then each evaluator
   that measures the sample, in the order of the problem, reads the files of the sample's stages
   it needs and may write in `<output>/samples/<sample>/evaluators/<binding>`; last, each
   evaluator of the candidate runs in `<output>/evaluators/<binding>`; combined evaluators read
   their role inputs there. Each of
   these is a [task](evaluation.md#stages) that runs only when what it reads succeeded: if a
   stage fails or its output lacks events, the stage is `failed` and the evaluations that read
   it are `blocked`, not called; the others still are, those of the other samples too. An evaluator whose stage's file lacks a
   collection it declares, or holds it with another type, is `failed` without being called: the
   message lists what the file holds;
3. a candidate evaluated for criteria (a study's) is
   [assessed](record.md#assessment-objectives-limits-and-feasibility) against its objectives and
   constraints, and `<output>/summary.json` (`k4opt.run/1`) is written. Every path it holds of a file in `<output>` is relative to `<output>`, so the
   directory can be moved or archived
   ([details](evaluation.md#artifacts-and-the-files-of-a-run)):
   - `id`, the record's own identity (a UUID), and `run`, what it was made for: `null` for
     `k4opt evaluate`, a study and trial when an optimizer asks for it;
   - `problem`: the original path and name plus `definition`, the normalized problem loaded
     for this run (parameters with their types, choices, defaults and targets, samples, bindings);
   - `criteria`: the objectives and constraints it was judged by (`null` for a standalone
     evaluation), and `diagnosed`, whether the evaluations they do not read ran as diagnostics;
   - `status` and `message` of the candidate ([how they follow from its tasks'](#how-a-candidate-is-evaluated)),
     the `required` tasks that decide them (by label: `geometry`, `gamma_10gev/simulation`,
     `gamma_10gev/calo.photon`), the `diagnostics` that did not succeed (each with its `task`,
     `status` and `message`), the candidate and its key, whether the run
     `represents_candidate`, which stages were
     `supplied` with `--input` (`gamma_10gev/simulation`), and the `warnings` printed before the
     run;
   - `metrics`: every objective and constraint metric of its criteria (none without), named by its `evaluator` (a binding),
     `sample` (`null` for an evaluator of the candidate), `stage`, `metric` and `label`
     (`gamma_10gev/calo.photon/simulation/ecal_barrel.fired_cells`), and its value, unit and
     uncertainty, which are `null` unless that evaluation's result is `valid`;
   - `assessment` (`null` without criteria): the objective values in the criteria's order, each
     with its metric and direction, each bound of each constraint
     (`limits`, with the value, its margin to the limit and whether it is `satisfied`), and
     whether the candidate is `feasible` (`true`, `false`, or `null` when it is not assessed:
     not `valid`, or not made from the candidate);
   - `implementations`, the implementation of each binding, by binding in problem order (two
     bindings of one class say the same): the `name`, version and stage its class declares, its
     `class` (the `Class` of `FILE.py:Class`), its source identity (`source`: path, size and
     SHA-256 of the file defining its class, taken at import, the SHA-256 of each module it
     imports from beside it (`helpers`, checked before and after each candidate), whether they
     are the bytes `executed`, and the
     `revision` of the git checkout that tracks it;
     [details](evaluation.md#loading-an-evaluator)), the metrics it declares with their units
     (`metrics`, `null` if it declares none) and the names of the artifacts it declares
     (`artifacts`, `null` if it declares none), and its role declarations
     (`roles`, `null` if it declares none);
   - `samples`, each sample of the problem by its name, in problem order, with its `stages` and
     its `evaluations`:
     - `stages`, each once and in pipeline order: its `status` (`done`, `failed` or `blocked`)
       and `message`; the particle gun, or the size and SHA-256 of a given or supplied file; the
       exact `ddsim` command and exit code, the files its options name, with their hashes; the
       events found (`events_read`), its `directory` and the `attempt` it ran as (its files are
       in `<directory>/attempts/<attempt>`), its `outputs` (the EDM4hep file of a
       simulation that is `done`: its reference `gamma_10gev/simulation#events`, path, size and
       SHA-256, hashed when the stage ended), its `signature` (what it was made from,
       [docs/evaluation.md](evaluation.md#stage-signatures)), `logs` (`stdout`, `stderr`,
       `command`, `footprint`) and, for a stage that ran a program, what it used (`observed`,
       [docs/software.md](software.md#what-each-stage-used)), the tasks
       it `reads` (labeled `gamma_10gev/generation`, and `geometry`) and those it was
       `blocked_by`, and the time spent on it (`null` if it did not run);
     - `evaluations`, each binding that measures the sample by its name, in problem order: the
       `implementation` it binds, status, message, settings (`declared` as the problem wrote
       them, `used` as the evaluator received them, with defaults and quantities in the declared
       unit), the collection of each role, the tasks it `reads` (`geometry` and the sample's
       stages) and those it was `blocked_by`, its measurements with uncertainty, the artifacts it
       returned (each with its reference `gamma_10gev/calo.photon#histogram`, path, size and
       SHA-256, taken when it returned) and its provenance, the files it read beyond the stages
       (`data`, by the name the problem gives each: a file with its `path`, size and SHA-256, a
       directory with its `path` and the size and SHA-256 of each file in it, by its path there
       (`files`); as the session identified them, so a study checks each trial against its own;
       empty if it was not called), the `attempt` it ran as and its directory there (`workdir`,
       `null` if it was not called) and
       the time of its `evaluate()` call (`null` if it was not called);
   - `evaluations`: those of the bindings that measure the candidate, with `roles` mapping each
     input role to its ordered producer labels (empty for cost models), otherwise recorded
     the same way;
   - `geometry`: its `status` (always `done`: a geometry that cannot be made stops the run), the
     time spent making it, the geometry fingerprint and manifest, its `changes` (each attribute
     the candidate set: its `parameter`, `target`, `file`, `locator`, `attribute`, `old_value` and
     `new_value`), the parameters that set it (`varies`), the path and SHA-256 of each file its external
     references read (`externals`) and of each file only this candidate's values name
     (`candidate_externals`: a `ref` parameter choosing `${CAD}/other.stl`), the SHA-256 of each file
     below the geometry's root that only those values reach, as it was copied (`candidate_files`),
     the time of the
     whole evaluation, `run_dir`, where the run was made, and the environment (`observed`: the
     k4opt version, `k4opt_source` with the SHA-256 of k4opt's
     own Python files, taken before anything runs, and the commit and dirty flag of its git
     checkout (`null` when it is installed rather than checked out), `KEY4HEP_STACK` and `K4GEO`
     (those the session opened with, checked before each candidate), `programs` (the `ddsim`
     and `k4run` the stages that run ran, and no other: the executable the session found on
     `PATH` when it opened, where its links lead, with its size and SHA-256, and the
     `interpreter` its `#!` line names as `PATH` found it, `null` for a program that is no
     script; a program `null` was not found, and its stages fail; one found whose file or
     interpreter cannot be read keeps the session from opening) and
     `software` (the build of the stack, the system and the SHA-256 of every variable not known
     to be irrelevant, with their `id`: [software](software.md)).

The command prints the candidate's values, the evaluation seed and replicate, its status, each evaluation's status and metrics with their
uncertainty (a binding named beside the evaluator its class declares, and the sample it measures:
`photon_200kev (calo.photon 1) on gamma_10gev`), the events of each sample, the fingerprint and
the paths. For the 10 mm candidate of the [example study](evaluators.md#the-example-study)
(abridged, values rounded):

```text
candidate:   ecal_cell_size = 10.0 mm
statistics:  evaluation seed 42, replicate 0
status:      valid
evaluator:   calo.photon 1 on gamma_10gev: valid
metric:      simulation/ecal_barrel.angular_residual = 0.946 +- 0.034 [mrad]
events:      gamma_10gev: 1000 of 1000
```

The exit status is 0 for a `valid` candidate; otherwise the message (each task that is not
`done` or `valid`, with its status and reason) goes to stderr and the exit status is 1. A
candidate evaluated for a study's criteria (in a study, or through an `EvaluationSession` opened
with them) is judged as [the study](optimization.md#trials-and-their-outcomes) judges it: there
an evaluation that no objective, constraint or required evaluator reads is a diagnostic
([problem](problem.md#evaluators)), whose result never changes the candidate's status.

The summary is published only after it has been completely serialized and closed. A failed
write leaves no partial `summary.json`, and an existing file is never overwritten. Filesystem
failures while running a simulation or preparing an evaluator are recorded as failed outcomes;
an unwritable summary is reported as a run error with the run directory for diagnosis.

Several evaluators measure one candidate in the same run and share its simulation. For example,
next to the example evaluator, an evaluator of your own that needs no simulation, say a readout
cost computed from the cell size (`my_cost.py` and `readout_cost` are illustrative):

```yaml
# samples as in the example
evaluators:
  calo.photon:
    implementation: evaluators/calo_photon.py:CaloPhoton
    stage: simulation
    collections:
      hits: ECalBarrelCollection
    settings:
      threshold:
        value: 70
        unit: keV
  readout_cost: {}  # reads no stage; its class is given on the command line
```

```bash
k4opt evaluate check.yaml --evaluator readout_cost=my_cost.py:ReadoutCost \
  --param ecal_cell_size=10.0 --output runs/cost-10mm   # check.yaml: a study of problem.yaml
```

and a study may then weigh one against the other, `{evaluator: calo.photon, stage: simulation,
metric: ecal_barrel.angular_residual, direction: minimize}` and `{evaluator: readout_cost, stage:
analysis, metric: ecal.readout_cost, direction: minimize}`.

An evaluator that needs other events measures another sample of the same problem
([problem](problem.md#samples)); each sample is simulated once per candidate, on the one
geometry, with as many events as the study gives it and a seed of its own.

## Evaluating candidates: `EvaluationSession`

`k4opt.execution.EvaluationSession` evaluates candidates of one problem file,
each into a run directory of its own with a `summary.json`, exactly as `k4opt evaluate` does
for one ([evaluators](#k4opt-evaluate)). It knows no optimizer: a scan by hand, a
script and an optimization library call it the same way, with candidates given as values, each
with the statistics it is evaluated with (`k4opt.problem.Statistics`: the events of each sample
and the seed every stage's derives from, a study's). The session holds none: every request
says its own, so a caller may evaluate one candidate cheaply and another on more events in one
session (the stages of each are reused only where they ran alike).

```python
from k4opt.execution import EvaluationSession, Rejected
from k4opt.problem import Statistics

session = EvaluationSession.open("examples/workspace/problems/cld-ecal-granularity.yaml")
statistics = Statistics(seed=42, events={"gamma_10gev": 1000})
for size in (5.0, 7.0, 10.0):
    outcome = session.evaluate({"ecal_cell_size": size}, f"runs/scan/{size}mm", statistics)
    if isinstance(outcome, Rejected):  # an evaluator's check() rejected it: nothing was created
        print(size, outcome)
        continue
    print(size, outcome.candidate.status)
```

`EvaluationSession.open(problem, implementations=(), *, root=None, expect=None, judgings=(),
domains=None, fixed=None, inputs=None, workers="inline", observe="files")`: `implementations`
gives the class of each binding whose entry names none (`{binding: cls}`, or classes, each for the binding named
as the evaluator it declares); `root` the workspace root, found from the file without it;
`expect` the problem the caller read from the file before (a study's), which the file must still
say to the letter, in its order, checked before any of its code is imported;
`judgings` what the candidates are evaluated for (`Judging(criteria, diagnostics)` of
`k4opt.problem.plan`: a study's levels, the first the default of a request), and without them
each candidate is a standalone evaluation, every evaluation required; `domains` and `fixed` a
study's search domains and held values, at whose edges the reconstructions are dry-run when the
session opens; without `domains` the candidates may take any value, so a reconstruction a
parameter reaches is dry-run with each candidate's own values instead. `session.defaults` holds
the reference value of each parameter that has one (`default: geometry` read from the geometry),
`session.unsettled` why the geometry gives none to a parameter whose default is the geometry's,
`session.root` the workspace root, and `session.observe` the level its stages are observed at
(the one asked for, or the one it fell back to).

| Once, when the session opens | For every candidate, in `check()` and `evaluate()` |
| --- | --- |
| load the problem file (later edits to it do not reach the session) and discover the geometry; read each `default: geometry` | give each parameter the candidate leaves out its default, and check each value is one of its parameter |
| load the class of each binding its entry names, and bind the classes by what each declares, without creating any; check the stages of each sample they read and their settings and collections; decide who measures each metric the judgings name; dry-run each reconstruction at the domains' edges | build the request of each evaluation for this candidate and call its class's `check` with it, which may reject the candidate; check that each class still declares what it did |
| collect the warnings about collections ddsim is not expected to write, and about what is measured or simulated twice (`session.warnings`); list the diagnostics of a judging (`session.diagnostics(judging)`, and `session.notice(judging)` to tell whoever starts it; the first judging by default) | check that every file the stages read, what the geometry's external references read, `KEY4HEP_STACK`, `K4GEO` and k4opt's code are still what they were when the session opened, and that the directories a reconstruction reads hold the same files |
| record the size and SHA-256 of every file the stages read, by where the problem names it (a stage `file`, `samples.gamma_10gev.generation.file`; a file a ddsim option names; a file supplied with `inputs`, `supplied.gamma_10gev.simulation`; a file two samples read is hashed once and named for each), what the geometry's external references read ([`external_files`](geometry.md#fingerprint)), and each evaluator's source identity and declared metrics | `evaluate()` only: materialize the geometry, run the stages, create one instance of each evaluation's evaluator where it runs and call it, check again what the previous row checks, assess, write the summary |

No request or evaluator instance outlives the evaluation it was made for, so an evaluator's
`check()` and `evaluate()` always see that candidate's values, and nothing an instance keeps
reaches another candidate ([lifecycle](evaluation.md#lifecycle-a-class-and-an-instance-per-evaluation)).
`check(candidate, statistics)` creates and runs nothing: it raises for what `evaluate()` would refuse
before creating anything, and `CandidateRejected` for a candidate an evaluator rejects, where
`evaluate()` returns a [`Rejected`](#what-ends-a-candidate-and-what-stops-a-session). A file the stages read (named by the
problem or supplied) that changes during a session (other bytes under the same path, or removed)
stops the next candidate with a `RunError` before anything is created; `verify_inputs()` checks
it on its own. So does a change of what the geometry's external references read, of
`KEY4HEP_STACK` or `K4GEO`, of the [software](software.md) (a slot republished as much as any
variable not known to be irrelevant), of a program the stages run (the executable the session
found), or of k4opt's files: the candidates of a session run in the
environment it opened in, which every summary of the session records. A change while a candidate
runs raises the `RunError` after its stages and evaluators ran, and its directory keeps their
files but no `summary.json`: the record could not say which files or code it was made with. A
candidate whose values change a `ref` can name an external file the unmodified geometry does not
(`${CAD}/other.stl`): its summary records what that file reads (`candidate_externals`), which
must stay the same while the candidate runs and for every later candidate that names it; so must a
file below the geometry's root that only such a value reaches (`cad/other.stl`, recorded in
`candidate_files`). A resumed study, at every level of a nested one, holds its new candidates to
what its records read through both.
`evaluate(candidate, output, statistics, run=...)` records `run`, any JSON-compatible mapping,
as the summary's `run` (a study and trial, say; `null` for `k4opt evaluate`), and the
`statistics` (refused, before anything is created, if they do not fit the problem: a sample
without its events, one with events whose events are a file's, a missing seed). `identity()` returns what
the session evaluates with: the problem's path, workspace root, the files it was composed of and
its definition, the identities of the files the stages read, the `implementations` (the class,
the name, version and stage it declares, source and declared metrics of the evaluator of each
binding, by binding), the compact file,
source root and fingerprint of the unmodified geometry and what its external references read,
`KEY4HEP_STACK` and `K4GEO`, the `programs` and `software`, and k4opt's version, code
SHA-256 and checkout. Each program a stage runs is found on `PATH` once, when the session opens,
and every candidate runs that executable; `PATH` is compared with the rest of the
[software](software.md), so a change of it stops the session. The environment, the
programs and k4opt's identity are taken when the session opens, before anything runs, and every summary
of the session records the same k4opt identity, so an edit to the k4opt checkout during a long
run is not recorded as the code that ran (a hash cannot prove which code Python executed, only
narrow the gap). k4opt's code is hashed once per process, since Python runs the modules it
imported; a session does not open, and does not evaluate or record a candidate, once k4opt's
files have changed since then, because no hash would then say which code runs. A session
coordinates its candidates from one thread and is not thread-safe, whatever runs its tasks
([execution](#execution-inline-or-in-worker-processes)).

Whatever proposes candidates (a person, an optimizer) can hand them over one by one:

```python
from k4opt.execution import RunRequest

requests = (RunRequest({"ecal_cell_size": v}, f"runs/{v}mm", statistics) for v in (5.0, 7.0))
with session.evaluate_each(requests) as evaluations:
    for request, outcome in evaluations:  # a RunOutcome, a Rejected, or what stopped it
        ...
```

The next request is taken only once the candidates under way leave a slot idle, fewer
candidates are without an outcome than there are slots (under way, or ended but held until the
candidate whose output they reused is published), and every outcome that ended is given back
before it; `evaluate()` is one request through the same path. The second rule limits how many
candidates are proposed at once, not what runs: a stage that waits for its twin
([reuse](#stages-made-once-reuse)) leaves its slot to the other tasks under way, but takes in no
further candidate, whose stages would most likely wait too, proposed before anything was learnt.
With 4 workers and 4 candidates whose simulations are one, 3 slots may stay idle until it ends.
A request may carry a `replicate` (above) and the `judging` it is evaluated for, one the session
was opened with (a level of a [nested study](optimization.md#nested-studies)), whose criteria
judge it. A source that has nothing to give now, but may have
once a candidate under way ended (an optimizer that waits for results), gives `WAIT`
(`from k4opt.execution import WAIT`): it is asked again only once a candidate was given back,
and the evaluation raises `RunError` if none is under way, since none would end.
Close what `evaluate_each` returns (`with`): that stops whatever still runs, which leaving the
loop early does not by itself.

### Execution: inline or in worker processes

Each task of a candidate (its geometry, a stage of a sample, an evaluation) is described as plain
data (its planned task, the files it reads named relative to the candidate's run directory, an
evaluation's request) and done by one task program, wherever it runs; a scheduler decides from
what each task reads which tasks may start. `EvaluationSession.open(..., workers=...)` (`k4opt
evaluate --workers`, and [`k4opt optimize --workers`](optimization.md#trials-at-once---workers)
for the trials of a study) says where:

```python
with EvaluationSession.open(problem, workers=4) as session:  # stops its workers
    with session.evaluate_each(requests) as evaluations:
        for request, outcome in evaluations:  # in the order they end
            ...
```

- **`"inline"`** (the default of the library and of `k4opt evaluate`): every task runs in the
  session's own thread, one at a time, in plan order; nothing else is started. The evaluators
  are used as they are given, so a class defined in a script, a notebook or a test works. An
  evaluator that crashes the process (a segfault in native code, the kernel's OOM killer) takes
  the session with it, and nothing can stop one that never returns: a problem that limits its
  evaluations (`timeout`) is checked inline but not evaluated (`RunError`; `check_limits()`).
- **N workers** (`k4opt optimize` runs one by default): each task runs in a worker process of
  this machine, up to N at once, of one candidate (the simulations of its samples, the
  evaluations of a simulation) and of several (`evaluate_each`), the oldest candidate's first.
  A worker is started when a task finds none idle (one when the session opens, to check that it
  can work) and kept for the next tasks; `close()` (or leaving `with`) stops them, and a later
  evaluation starts new ones. A worker loads the evaluators again by their references, so they
  must come from `load_evaluator` (`FILE.py:Class` or `module:Class`) and be identified by the
  code that ran (`executed: true`, [details](evaluation.md#loading-an-evaluator)), since a worker
  that loads it from its source must run what the session did; one that was not is refused when
  the session opens (`RunError`), never evaluated inline instead. A
  worker refuses to start unless the evaluators, k4opt's code, `KEY4HEP_STACK`, `K4GEO` and the
  [software](software.md) are the session's, and names what differs. The session itself then only checks, assesses and writes the records, and it
  alone writes them. Even one worker isolates the session from its evaluators: a worker that
  dies fails only its task, until the same task has killed N + 1 workers in a row (below); with
  the one worker of `k4opt optimize`, a second death in a row stops the study.
- **Time limits** ([problem](problem.md#time-limits)): a worker whose task runs longer than its
  `timeout` is stopped (SIGTERM, then SIGKILL after a grace period, then the process groups of
  every program it started and its own) and replaced; the task fails, naming its limit, with its
  logs (`evaluator.log`, ddsim's) kept, and its slots are free again. A stage stops its own
  program at its limit, and its worker 30 s later if k4opt's own work around the program hangs.
  The geometry, k4opt's own work on files, has a fixed limit of 10 minutes; one that runs longer
  is a `failed` geometry (its candidate `failed`, recorded). A time limit reached is never
  counted as a worker's death: a candidate that runs out of time is the candidate's outcome.
  A process an evaluator starts in a session of its own (`setsid`) escapes the process groups
  that are killed.
- **What isolation does not cover.** Each evaluator class's `check` runs in the session's
  process, for every candidate, before anything of the candidate is created, without a time
  limit: that is what rejects a candidate early, and why `check` must stay an inexpensive check
  of the request. `__init__` and `evaluate()` and the stages are what runs in the workers. A
  kill of the session's own process (its OOM, `kill -9`) is not survived either:
  `k4opt optimize --resume` continues the study.
- **A worker is a processor.** A simulation that ddsim runs on several threads
  (`numberOfThreads: 4` in its stage) holds as many workers' slots while it runs, so
  `--workers 8` runs two such simulations at once, or one and four single-threaded tasks. One
  with more threads than there are workers holds them all and runs alone (the session warns,
  and says so if it has more threads than the processors this process may use, too). While such
  a simulation waits for its slots, later tasks that fit may start instead, at most N of them,
  so it never waits for ever; with only single-threaded tasks this never happens, and the order
  is that of one worker per task. Threads a library starts of its own (ROOT's implicit
  multi-threading, BLAS) are not counted.
- **`auto`** (`workers="auto"`, `--workers auto`) is the processors this process may use: its
  affinity (a Slurm allocation, `taskset`), at most the `cpu.max` quota of its cgroup v2 and of
  those above it (a container, a systemd unit with `CPUQuota`), rounded up. It knows nothing of
  other users: on lxplus it is every core of the node (256), which the node's other users share,
  so give a number there. An HTCondor job without CPU affinity gets the whole machine too: give
  `--workers $(request_cpus)`. More workers than usable processors are warned about.
- **N bounds what k4opt starts, not the memory.** Each record holds the peak memory of every task
  (above), and `k4opt evaluate` prints an estimate of what the task that needs most takes while
  it runs. Memory goes with the tasks running at once: N single-threaded simulations need about
  N times that, but simulations on 4 threads hold 4 slots each, so at most N/4 of them run, and
  each needs its memory once (its threads share it). Add the session's own process. Measure one
  candidate first, then choose N for the memory as much as for the processors, with some room,
  since it is an estimate; a shared machine (lxplus) is not yours alone. k4opt sets no memory
  limit of its own (a limit of address space breaks Geant4 and ROOT, which reserve far more
  than they use), but warns when N programs of the stack (ddsim, k4run) at about 2 GiB each
  (CLD's peak at 1.3 to 1.6 GiB) would not fit in the machine's memory, at most its cgroup's
  `memory.max`. A program the kernel kills for want of memory fails its stage with a message
  that names the signal ("was killed by SIGKILL (out of memory? ...)").
- **Records** are the same whatever runs the tasks: each task gets the same configuration
  (geometry, stage options and seeds, requests), each record holds its results in plan order
  with the same statuses, blocking and diagnostics, and deterministic evaluators measure the
  same. Every summary records how its tasks ran under `environment.observed.execution`
  (`{"backend": "inline"}`, or `{"backend": "process", "workers": 4}`), and each evaluation that
  ran in a worker its `log`; both are provenance, never part of what was evaluated or of any
  comparison of records.
- **Failures.** An exception of a task (an evaluator's, a contract error) stops its candidate,
  wherever it ran: it is raised as itself, with the worker's traceback as its cause, and the
  other tasks of the candidate are stopped; the other candidates go on. A worker that dies (a
  segfault, the kernel's OOM killer) fails only its task, naming the signal, and is replaced:
  the candidate is `failed` if that task was required, a diagnostic otherwise, and its record is
  written as for any failed task. The programs a worker started (ddsim) die with it. A worker
  that dies making the geometry, or whose task has killed N + 1 workers in a row (`fewer
  --workers?`), stops its candidate with a `RunError` instead.
- **Stopping.** Ctrl-C reaches only the session, which stops its workers (SIGTERM, then SIGKILL)
  and the simulations they run; a worker also dies when the session's process does (Linux), and
  nothing is published once the evaluations are closed.

- **Watching.** `evaluate_each(requests, activity=...)` calls `activity` in the session's thread
  whenever what runs changes, with an `Activity`: the `candidates` under way and the `busy` of
  the `capacity` slots, which only running tasks hold (`k4opt optimize` shows them in its
  progress bar).

A summary is published only after the references only a candidate's geometry names are checked
again against the candidates recorded meanwhile, so two candidates that ran at once never both
get a record that says they read different files.

**Measured** with `tests/benchmarks/parallel.py`, which runs one fixed set of candidates at
several numbers of workers and checks that every record says what the run with the fewest says
(all but how it ran). On the fake stack of the tests (8 candidates of two samples, each
simulation 2 s of processor time; lxplus, 2026-11-01, when one meant inline):

| workers | wall s | speedup | efficiency | processors busy | occupancy | records |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 35.4 | 1.00 | 100% | 0.98 | 99% | same |
| 2 | 18.9 | 1.88 | 94% | 1.92 | 95% | same |
| 4 | 10.1 | 3.51 | 88% | 3.69 | 88% | same |
| 8 | 5.7 | 6.26 | 78% | 6.93 | 79% | same |

What is lost goes to starting the workers (each imports k4opt, then podio when it first reads a
file) and to the few candidates at the end, when fewer tasks than workers are left. Run it with
`--stack real` on the CLD example for the numbers of real simulations, memory included.

**Beyond this machine.** Every task is described as plain data and done by one task program, and
a record verifies without the session that made it, so a batch system can later run tasks, or
whole candidates (each a session with its own workers on one batch node), without a change to the
problem, the evaluators or the records. Nothing of that exists yet. It would still need the
files moved to where the tasks run and back, the stack and the evaluators' code provided there
and checked, credentials on the batch nodes, and its own memory and processor requests.

### Attempts

Each time a task that writes files runs, it runs as an *attempt*, named by a random id, in a
directory of its own below the task's: the events of a simulation are in
`samples/gamma_10gev/simulation/attempts/<attempt>/events.edm4hep.root`. Beside that directory,
in `attempts/`, the attempt leaves:

- `<attempt>.claim`, made before anything of it runs: a second execution of the same attempt (a
  batch system that starts a job again) finds it and writes nothing;
- `<attempt>.outcome.json`, what the task ended with, as plain JSON: the evaluation, task and
  attempt it is of, its status and message, the files it made with their sizes and SHA-256, an
  evaluation's measurements, or the error it raised; written last, and never over another.

The session alone decides which attempt is the task's: it writes `accepted.json` in the task's
directory, naming the attempt, the SHA-256 of its outcome and the evaluation it ran for, and the
record names the same attempt (`attempt`) and only files inside it. It takes an outcome only if
it is of the very attempt it handed out, and only if every file it names is inside that attempt's
directory: the outcome of another candidate, or of another attempt of the same task, stops the
candidate. The tasks that read a task's files, the stages that reuse its output and every reader
of the record know of the accepted attempt alone. No attempt is moved, renamed or deleted: one
that was not accepted (that of a candidate an interruption stopped) stays where it is, and
nothing reads it.

One session at a time works on a run directory. It creates `<output>` itself, and holds
`<output>/owner.json` (its host and process) from before the first task is handed out until the
candidate's record is written or the candidate stopped; another session given the same directory
meanwhile is refused. A study that resumes a trial an interruption left without a record
evaluates it again in the same directory: the `accepted.json` the interrupted evaluation left are
removed first, so that each names an attempt of the new evaluation, or none for a task that did
not run. An `owner.json` is never taken over, as a study's `.lock` is not: one left by a session
that was killed stays, and the error says whose it is (and, on the same host, whether that
process still runs) and which file to remove once nothing works there any more. A session
removes only the `owner.json` it wrote. A directory inside the geometry's source tree is refused
for a resumed evaluation as for a new one.

A task's attempt holds only the task's own files: the session refuses an outcome that names a file
outside the attempt's directory, as written or where its links lead, and a record whose stage
outputs and logs, evaluation artifacts, logs and directory, or geometry files are not in the
attempt it names. A run directory below a symlinked directory (`/eos/user/...` through a link in
one's home) works as any other.

A job (`k4opt.execution._job`) sent SIGTERM, as a batch system evicts, cancels or times out a
job, stops its worker and every process its task started before it ends, and writes no outcome:
the session takes the attempt for one that never ended. "Every process" is every process in the
worker's process groups: a program a task starts in a session of its own (`setsid`,
`start_new_session=True`, a daemon) is not stopped, and an evaluator must not start one. A batch
backend will contain a job's whole process tree on its own.

An outcome holds all the session takes of its task, so an attempt can run in another process,
from the task's description alone, and leave the outcome a worker of the session would have
left. It must see the run directory on the same filesystem as the session, though, as it does on
one machine or on a shared filesystem: what a task observed of the files it made (their size,
times and inode, so that a later change is noticed without hashing them again) holds only on the
filesystem that observed it, and a geometry copied elsewhere, though byte for byte the same,
counts as changed. Running attempts where files are staged in and out needs portable identities
(SHA-256 and relative paths) in their place.

### Values in files of a stage

A parameter may set a value in an XML file of the directory a stage runs a private copy of: a
reconstruction's `directory` ([problem](problem.md#values-in-files-of-a-stage),
[k4run](k4run.md#values-in-the-jobs-files)). One problem,
[`problems/cld-pi0-pandora.yaml`](../examples/workspace/problems/cld-pi0-pandora.yaml), tunes
Pandora on a fixed detector:

```yaml
parameters:
  photon_cone_separation:
    type: continuous
    targets:
      reconstruction:
        file: PandoraSettingsCLD/PandoraSettingsDefault.xml
        xpath: //algorithm[@description='PhotonClusterFormation']/ConeApproachMaxSeparation
```

and its study,
[`studies/cld-pi0-pandora.yaml`](../examples/workspace/studies/cld-pi0-pandora.yaml), takes three
values of it on a grid (`photon_cone_separation: {values: [50.0, 250.0, 1000.0]}`, `strategy:
{name: grid}`):

```text
k4opt optimize examples/workspace/studies/cld-pi0-pandora.yaml --output runs/pandora
```

Its candidates differ only in the reconstruction, so they simulate once: the first trial's
simulation is reused by the others ([reuse](#stages-made-once-reuse)), and each reconstructs anew.

When the session opens, it finds each value, before anything runs: in the files of the directory
as the session identifies them (each read once, its size and SHA-256 those the session records),
each expression must land on one value of its own, and no two targets on one value. A file that
is not in the directory, is not XML, or holds the value nowhere or several times refuses the
session, naming the parameter, the sample, the stage, the file and the expression, and an
expression that selects several values is answered with one that selects each. Where each lies
is part of the study's [identity](optimization.md#resuming-a-study) (`edits`), with the value it
holds there; a resume after the file changed is refused, as for any file a stage reads.

For each candidate, the job's copy is made, checked to be the file the session identified, and
the values are set in it (every one located in the unchanged file before any is set), before the
program starts; the dry runs of the reconstruction prepare their copy the same way
([k4run](k4run.md#the-dry-run)). The stage's definition holds the values written (`edits`:
file, expression, text), and so does its [signature](evaluation.md#stage-signatures), with the
content of the original file: two candidates with other values never share a reconstruction, two
with the same values do, within a study and across studies, as any stage. Its record says where
each was set, what it replaced, the copy's identity before and after, and whether the program
opened it ([k4run](k4run.md#files-and-records)); the session checks it against what it found, and
a mismatch stops it. A value that cannot be set in the copy, a copy the job changed while it ran,
and a file the job never opened fail the stage (a failed candidate, recorded; the study goes on).
Neither reading a record nor publishing a study needs the job's directory: the record says all
there is to check.

### Stages made once: reuse

A stage is not run again when a stage with its
[signature](evaluation.md#stage-signatures) made its output already: the same definition (events,
seed, options as the candidate sets them), the same inputs (the geometry's content and the stages
it reads), the same files, programs, environment and k4opt code. The sample and the candidate
play no part, so the candidates of a study that vary only the reconstruction, or an evaluator's
setting, simulate once, and two samples defined alike simulate once. Every simulation has a
seed (k4opt requires one), so every candidate simulates the same events anyway, and ddsim makes
the same events from the same seed:
reusing an output changes nothing a candidate is evaluated with, only the time it takes.

What a session reuses:

- the outputs of its own stages that ended `done`, as soon as they ended; a stage whose
  signature is still running for another candidate (or sample) waits for it without holding a
  slot, which goes to any other task that is ready, then reuses its output, or runs itself if it
  did not succeed (the first of those waiting runs, the others wait for it in turn);
- the outputs of the stages the records it is given hold: `session.reuse(directories)` (a run
  directory, or a directory with runs at any depth: a study, and every level of a nested one,
  symlinks followed, each directory once; a `summary.json` of another program hides nothing),
  `k4opt evaluate --reuse DIR` and `k4opt optimize --reuse DIR`; a resumed study reuses the
  stages of its own trials, at every level: those its ledgers name, each checked to its record
  (`session.reuse(runs, resumed=True)` takes these run directories as they are, never searched),
  so that a link or a stray run in the study's directory is no trial of it. Each record is read once per session, and
  `reuse()` returns how many outputs it registered: none of them is hashed yet.

An output is reused only if its record holds its signature, whose SHA-256 is that of its
document, and its SHA-256; it is hashed when a stage would reuse it, and again before each later
use if its stat changed. One that changed or went is never reused: the next output recorded with
its signature is tried, and without one the stage runs. A record is written only once every task of its
candidate ended, so nothing half written is ever reused. The reusing stage's record says
`reused`: the record and stage that made the output, its run directory, its path there, its size
and SHA-256, and has the same `signature`, but no `outputs` or `logs` of its own (the record that
made it has them). The run directory, and the footprint of the stage that made the output, are
named relative to the reusing run when they are of the same study (`../trial-000003`), so a study
moved as a whole (to EOS, another disk) still resumes; those of another study keep their absolute
path, which marks them as not the study's own. A stage that reads another is signed by that
stage's signature and the size and SHA-256 of the output it read
([signatures](evaluation.md)), so what is reused was made from the very file the candidate's
upstream stage holds. The files of a reused stage's edits whose reading was not verified are named
too (`unverified`); a session that observes files reuses no such output, of its own candidates
or of another study's. A study whose own trials hold such edits does not resume at the `files`
level at all ([software](software.md#what-each-stage-used)). Nothing is copied: the output stays in the run that made it, and the tasks
that read it read it there, watched like a file of the candidate until it ends. A reused output
that is later deleted leaves the records that reused it as they are: they still say, by
signature and SHA-256, what they read.

Equal signatures mean the same software, local builds included. What lies outside it is the
stage's [footprint](software.md#what-each-stage-used)'s to vouch for, once per session, the first
time an output recorded by an earlier session would serve. From then on the session watches that
output's undeclared inputs as it watches those of its own stages, and a change stops it:

| An output of | Is reused if |
| --- | --- |
| this session | always; observation plays no part, so nested studies share as much at every level |
| the study a session resumes | its footprint holds, if it has one |
| anything else (`--reuse`) | its stage was observed completely at the `files` level, connected to no network, and its footprint, unaltered, holds |

An output that does not qualify is passed over as one that changed is, and the stage that runs
instead says why in its record (`not_reused`). The record of a stage reused from another study says
`by_footprint`, and `undeclared`, what it depends on. The full check of a footprint runs once per
output per session; what the stack and the system's package manager hold is taken not to change while
a session runs, as the build and the system are checked before each candidate. A path a recorded candidate's stage looked for in vain outside the stack and the software (a
`~/.rootmap`, an optional override) that exists now, or that it was refused and now grants what the
call asked (to read it, write it, both, or run it), stops the session as an undeclared input that changed does; so does a path a stage found without opening it (`stat`, `access`: a marker file) that is gone, or no longer grants what the call asked, whether the stage ran or its
output was reused. A resume is refused if an undeclared input the study's trials read changed since,
or a path one of them looked for would be found otherwise now (there, gone or refused), naming it: one study holds the trials of one set of inputs, as of one software. What a
stage of the study made itself (a cache) does not count, whatever it holds now: this lets caches
through and is no guarantee that every trial read the same of them. A stage that reused another
study's output is checked by that stage's footprint, so a study resumes while the outputs it reused
are there; a footprint gone or altered refuses the resume, since what it looked for cannot be
checked. Restore the file, or start a new study.

## What ends a candidate, and what stops a session

Everything that can go wrong with a candidate is one of four kinds, and each is reported the
same way by `EvaluationSession`, `k4opt evaluate` and `k4opt optimize`:

| Kind | What produces it | `EvaluationSession` | `k4opt evaluate` | A study |
| --- | --- | --- | --- | --- |
| **rejected** | the `check` of a required evaluation calls `cls.reject("...")` (`CandidateRejected`); a diagnostic's only keeps that diagnostic from running (`invalid`); or the job of a required reconstruction does not take an argument the candidate sets ([k4run](k4run.md#the-dry-run)) | `evaluate()` returns `Rejected(by, message)`; nothing is created | exit 1, nothing created | a FAIL trial marked `rejected`; it goes on |
| **failed** or **invalid** | a stage that fails or runs out of time; a worker that dies (an OOM kill, a crash), its geometry's included; an evaluation that runs out of time, ends with `self.fail()`/`self.invalid()`, or lacks a collection | a `RunOutcome` with that status and a `summary.json` | exit 1 | a FAIL trial with its record; it goes on |
| **contract or framework error** | an evaluator that raises anything else, a `check` that raises anything but `CandidateRejected`, `CandidateRejected` outside `check`, a result that breaks the contract, an `__init__` that raises, a geometry that cannot be materialized, the same task killing N + 1 workers in a row | the exception; no `summary.json` | exit 2 | the trial is FAIL with `k4opt.error`; the study **stops** |
| **provenance** | a file, the environment, k4opt's or an evaluator's code that changed since the session opened, a file a task made that changed, a geometry that is not the one the session resolved (`ProvenanceError`, a `RunError`) | the exception; no `summary.json` | exit 2 | the study **stops** |

A rejected candidate was not evaluated, so it has no record, no measurement and no status of an
evaluation. A failed or invalid one has its record, whose status says why, and never an
invented objective. An error or a provenance change means a bug, or a record that could not say
what was evaluated: nothing is recorded for that candidate, and an optimizer stops rather than
go on with what it cannot trust.

## How a candidate is evaluated

Evaluating a candidate ([`EvaluationSession`](#evaluating-candidates-evaluationsession)), k4opt
in order:

1. validates the candidate (`CandidateError` otherwise): one value per declared parameter,
   keyed by its name, a parameter it leaves out taking its default (one without a default must
   be given); continuous `int`/finite `float`; integer a real `int` (no `bool`, no rounding);
   categorical one of the choices by kind (strings need a string, booleans a boolean, numbers
   compare numerically). A study's search domains are the study's to check, before it hands a
   candidate over. Then it
   configures the candidate: each value written into every target of its parameter (the
   geometry's attributes as overrides, each sample's stages, each entry's settings), as a new
   configuration of this candidate alone, which nothing shared holds. A number a text
   target would round is refused here;
2. binds a class to each binding of `evaluators`, without creating any: the one its entry's
   `implementation` names, loaded from the problem's workspace, or the one given for it; each
   must declare the `version` its entry expects, if it expects one, and read the declared
   `stage` (`EvaluationContractError` otherwise, and for a binding without a class, a class
   given for a binding that names its own or for none, and a class whose declarations are not
   plain data or whose `check` is not a classmethod). Each evaluation is identified by its
   binding and the sample it measures (`gamma_10gev/calo.photon`); tasks, records, run
   directories and a study's objectives and constraints use that identity;
3. before anything runs, checks the stages of each sample the evaluators read and that each
   objective and constraint of the judgings names a metric its evaluation's evaluator declares,
   in the declared unit (see [problem](problem.md#evaluators); `EvaluationContractError`
   otherwise), then
   makes the request of each evaluation for the candidate (its settings and collections
   resolved) and calls its evaluator class's `check` with it, which may reject the candidate
   (nothing is then created, and the session gives a `Rejected`). A collection ddsim is not expected to
   write, two bindings that measure the same twice on a sample and two samples written alike are
   warnings, kept with the candidate;
4. runs the candidate's [tasks](evaluation.md#stages), each after the tasks it reads, in this order: the
   geometry (`inputs["geometry"]`, already prepared), then for each sample every stage its
   evaluators read, once each, and its evaluations in problem order, then the evaluations of the
   candidate. A stage whose file `inputs` supplies (`inputs["gamma_10gev/simulation"]`) is not
   run, and a stage the problem gives as a `file` is read; another runs in `workdir`. The output of
   the `simulation` stage, run or supplied, must hold exactly its `events` events (at least one
   when the problem gives the file), otherwise the stage fails ("incomplete simulation"); the
   number found is recorded as `events_read`;
5. calls each evaluator's `evaluate()` once with a request built from the validated candidate,
   its own `settings` (defaults filled in, quantities converted) and `collections`, the
   `events` and `seed` of the stage it reads of its sample and the files of the tasks it reads,
   in its own `workdir/samples/<sample>/evaluators/<binding>` (`workdir/evaluators/<binding>` for
   an evaluation of the candidate). An evaluation whose stage did not succeed is `blocked` instead,
   and one whose stage's file lacks a collection it declares (see
   [Collections](evaluation.md#collections)), or reads a file that changed after its task made it, is
   `failed`; neither is called. `EvaluationFailed` and
   `EvaluationInvalid` become a `failed` or `invalid` result; other exceptions of an evaluator
   propagate;
6. checks each result; a violation is an `EvaluationContractError`, an inconsistent evaluator
   rather than a violated constraint. A `valid` result must report every metric the objectives
   and constraints of the judgings name of its evaluation (extra metrics are fine) in the `unit` a constraint
   declares; and if the evaluator declares `metrics`, every
   measurement of one, whatever the status, must carry the declared unit. Each artifact must be
   a file in the evaluation's own directory and as the evaluator declares them; it is hashed then
   ([Artifacts](evaluation.md#artifacts-and-the-files-of-a-run)). Whether a value satisfies `min`/`max` is not
   judged here but by the session's
   [assessment](record.md#assessment-objectives-limits-and-feasibility).

The `CandidateRecord` holds the plan of its tasks and the result of each: the geometry, the
stages of each sample (each recorded once; `stage(name, sample)`) and one `EvaluationRecord` per
evaluation in plan order (`evaluations`, by label, `gamma_10gev/calo.photon` or `readout`;
`record(label)`; `records`), and the time of the whole evaluation. Like the records it holds, it cannot be changed once made.

Each task of the plan is *required* or a *diagnostic*. Evaluated for criteria, the required
tasks are the evaluations whose metrics an objective or a constraint names, those of a binding
marked `required: true` ([problem](problem.md#evaluators)), and every task these read,
transitively: the stages of their samples, the evaluations a required combined evaluator reads,
the geometry. Evaluated alone, without criteria, every task is required. Its `status` is the
candidate's, decided by the required tasks alone:

| Required tasks | Candidate | Meaning |
| --- | --- | --- |
| every stage `done`, every evaluation `valid` | `valid` | complete and usable; every objective and constraint, if any, has a value |
| at least one `failed` | `failed` | technically incomplete: a stage or an evaluator did not run to the end |
| none `failed`, at least one `invalid` (and what it blocked) | `invalid` | at least one evaluator found the result unusable |

`failed` outranks `invalid`, so an incomplete evaluation is never reported as a scientific
verdict. A required task is only ever blocked by another required one, so one that is blocked
without a failure was blocked by an `invalid` result: the candidate is `invalid`, and what read
that result was not run. Its `message` names every required task that failed or is invalid,
with its status and message, then the required tasks they blocked
(`gamma_10gev/simulation failed: ddsim exited with status 2 ...; blocked:
gamma_10gev/calo.photon`), so a mixed outcome shows both. Every sample a required evaluation
measures counts: one that fails makes the candidate `failed`, whatever the others measured.

A diagnostic runs and is recorded like any other task, but changes neither the status nor the
message. `diagnostics` holds the result of each diagnostic that did not succeed, in plan order;
the summary lists them (`task`, `status`, `message`) beside the `required` task labels. `value(MetricRef(evaluator, stage, metric,
sample))` gives an objective or constraint metric only from the `valid` result of the evaluation
it names: a missing value is never made up, and the diagnostics of an `invalid` result
never stand in for it.
The measurements of the other evaluations are kept whatever happened to one of them.

Every second is counted once: a stage's time (running it and checking its output) is recorded
with the stage, the geometry's with the geometry, an `EvaluationRecord`'s `elapsed_seconds` is
its own `evaluate()` call, and the `CandidateRecord`'s is the whole evaluation: every task and
the checks.

Each task that ran also records its peak memory, in bytes, as `peak_memory_bytes` (`null` for one
that did not run):

- `process`: the peak resident memory of the k4opt process that did the task's work (a worker
  process, or the session's own inline) while it did it, all it held included (Python,
  podio, ROOT, the evaluator). It is measured per task: the process's high-water mark is reset
  before each task (`/proc/self/clear_refs`, Linux), so a worker that is reused does not carry
  one task's peak into the next. It is reset before the evaluator's instance is created, so the
  instance's creation counts too, inline and in a worker alike. `null` where the system cannot
  reset it.
- `program`: for a stage that ran a program (ddsim), that program's peak, as the kernel kept it
  when it ended (`wait4`): the largest of ddsim's own and of each process it started and waited
  for (a wrapper script's child), each on its own, never their sum. `null` for every other task,
  and for a program that did not end by itself (killed at its time limit).

`peak_memory(summary)` reads them back, by task label, as `PeakMemory(process, program)`; its
`per_task` is both added: an **estimate** of what the task needs while it runs, however many
slots it holds (a simulation's threads share its memory), not a bound. The
two peaks need not come at once, which makes it high; a program that runs several processes at
once is counted by the largest of them, which makes it low (ddsim is one process, its Geant4
threads share its memory). A true bound of a process tree needs the kernel's accounting of a
cgroup, which k4opt does not set up. `k4opt evaluate` prints the task that needs most
(`memory:      1.93 GiB per task (estimate), for gamma_10gev/simulation (k4opt 312 MiB, ddsim
1.62 GiB)`). Like the times, they say how the candidate ran, never what was evaluated: no
comparison of records reads them.
