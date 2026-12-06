# Optimization: `k4opt optimize` and `k4opt study`

`k4opt optimize` runs a **study** of a problem: a [study file](#study-files) names its problem
and says what to optimize of it, and how. A *strategy* proposes candidates. Each one is
evaluated exactly as [`k4opt evaluate`](execution.md#k4opt-evaluate) evaluates one, into a
trial directory of the study. The study keeps each trial in its own *ledger*, as that trial's
`summary.json` holds it, read back from disk and checked, and only then tells the strategy. The
default strategy is [Optuna](https://optuna.org)'s TPE sampler; `strategy: {name: grid}` runs
every point of the study's finite search domains instead
([strategies](#strategies-optunas-tpe-and-the-grid)), and `strategy: {implementation:
FILE.py:Class}` [a strategy of your own](#a-strategy-of-your-own). k4opt is built around none of
them: the problem file, the evaluators, the run records, the ledger and everything that reads a
study back know nothing of Optuna, and only one module of this component
(`k4opt/optimization/_optuna.py`) imports it. A study keeps everything it was made with in
`study.json`, and it resumes only with exactly that. `k4opt study` reads a study back, to
inspect and export its results ([below](#inspecting-and-exporting-a-study)), whatever proposed
its candidates.

```bash
k4opt optimize examples/workspace/studies/cld-ecal-granularity.yaml --output runs/cld-ecal-study
```

It prints what the study will do, each trial as it ends, and the study at the end (the values here
are illustrative):

```text
Search ECAL cell size: 30 trials by Angular residual (minimize) and Fired cells (minimize)
at most, if every stage succeeds: simulation 30 · calo.photon 30
trial 0:   valid    feasible    ecal_cell_size=9.79789  gamma_10gev/calo.photon/simulation/ecal_barrel.angular_residual=0.948  gamma_10gev/calo.photon/simulation/ecal_barrel.fired_cells=227
trial 1:   failed   simulation failed: ddsim exited with status 1 (...); blocked: calo.photon  trial-000001/summary.json
...
study:    cld-ecal-granularity-3f9c2a1b, 2 objective(s), 0 limit(s), runs/cld-ecal-study/study.json
trials:   30: 28 valid (28 feasible, 0 infeasible), 1 invalid, 1 failed
pareto:   0, 4, 7, 12, 19
```

A parameter value is shown to 6 significant digits; the trial's record holds all of them. Every
text from the study or its evaluators (names, values, paths, messages, warnings) is printed with
its control characters escaped (`\x1b`, `\n`), so each trial stays one line and nothing an
evaluator reports can change the terminal. On a terminal the lines are colored, and a progress
bar stays under them while the study runs:

```text
⠹ ━━━━━━━━━━━━━━━━━━╸─────────────────────   46%  14/30 trials  1:07:12 elapsed  ~1:16:48 left  4:48/trial  10 feasible  2 infeasible  2 failed
```

It shows the trials asked for that have ended, the time since the study began, the time left,
with several workers the trials running and the slots they hold (`4 running  8/8
slots`), the time a trial takes and how the trials ended; on a narrow terminal the last of these
go first. A trial takes the time since the study began divided by the trials that ended: how
often one ends, which holds when several end together. The time left is that of the trials
still to run, less the time since the last one ended, so it counts down between the ends of
trials. It is an estimate: it assumes the trials to come take as long as those so far. When the study ends, the bar is left in place and marked `✔`, or `✘` when it was stopped;
a study that stops before any of its new trials ended (one that cannot start) leaves only its
error.
Piped or written to a file, the output is the plain lines above, as in a log; `NO_COLOR=1` turns
color off.

| Option | Meaning |
| --- | --- |
| `STUDY` | the study file; the paths inside it are relative to its [workspace root](problem.md#workspaces-and-composed-files), never to the current directory |
| `--trials N` | how many trials the study has in all once the run ends, every trial counting whatever its outcome, interrupted ones too; default: the study file's `trials`, or a grid's every point. A grid with fewer points left ends earlier |
| `--output DIR` | the study directory: new or empty for a new study, the study's own with `--resume` |
| `--evaluator BINDING=FILE.py:Class` | the class of an evaluator binding whose entry in the problem names no `implementation`, as for `k4opt evaluate` (repeatable) |
| `--resume` | continue the study in `DIR` (see [Resuming](#resuming-a-study)) with the same study: its problem, files, code, optimization and strategy (a seed the study file leaves out is the one drawn) |
| `--workers N\|auto\|inline` | run the tasks in N worker processes, up to N at once, of one trial and of several; a simulation on several threads holds as many; `auto`: as many as the processors this process may use ([Trials at once](#trials-at-once---workers)). Default 1: one trial after another, each task in turn in one worker, so that an evaluator that crashes or is killed for its memory fails only its trial; if it does so twice in a row (N + 1 worker deaths), the study stops ([execution](execution.md#execution-inline-or-in-worker-processes)), as it would for any task that cannot run. `inline`: in this process, to debug, where such a crash ends the study (`--resume` continues it). Not part of the study: a resume may give another one |
| `--observe files\|libraries\|none` | how closely each stage's program is watched ([software](software.md#what-each-stage-used)). Default `files`: under `strace`, which another study needs to reuse an output. Not part of the study, but a study whose trials hold values set in files that were not shown to be read does not resume at `files` ([software](software.md#what-each-stage-used)) |

The exit status is 0 once every trial asked for has ended, even if candidates were `invalid` or
`failed`. It is 1 if the study cannot start or resume, a trial stops it, or it is interrupted,
and 2 for a usage error. Optuna is not part of the Key4hep stack: `setup.sh` installs the
version pinned in `requirements.txt`, and `pip install 'k4opt[optimize]'` installs it elsewhere.
Only a study of its strategy needs it, to run or resume; a grid study, reading any study back,
publishing and drawing it work without it, as does everything else in k4opt.

Time limits are the problem's (`timeout`, [problem](problem.md#time-limits)), so they are part of
the study: a trial one of whose stages or evaluations runs longer is `failed`,
and the study goes on. A problem that limits its evaluations needs worker processes, which the
default of one worker provides; `--workers inline` refuses it before anything is created.

## Study files

A study file (`k4opt.study/v1alpha1`) names its problem and says what is done with it: how many
events of each sample every candidate is evaluated on and from which seed, which parameters are
searched, each in a search domain, which are held, by what the candidates are judged, by which
strategy, and how many trials a run goes to. The problem says what can be evaluated and how it is
measured ([problem](problem.md)); it is the same whichever study evaluates it, with whatever
budget, so one problem serves many studies, and every stage two of them would run alike is
[reused](#trials-at-once---workers):

```yaml
schema_version: k4opt.study/v1alpha1
problem: problems/cld-pi0.yaml          # relative to the workspace root, or absolute
fixed: {ecal_mip_threshold: 0.5}        # optional; held for every trial
seed: 42                                # the evaluation seed: every stage's seed derives from it
events: {pi0_50gev: 200}                # how many events of each sample a candidate is evaluated on
optimization:
  parameters:                           # what the study searches, each in its domain
    ecal_cell_size: {range: [2.5, 30.0]}
  objectives:
    - {evaluator: readout, stage: geometry, metric: ecal_barrel.channels, direction: minimize}
  constraints:                          # optional
    - {evaluator: pi0, stage: reconstruction, metric: pi0.resolved, min: 0.7}
  strategy: {name: optuna, seed: 42}
  trials: 20                            # the total a run goes to
```

([`studies/cld-pi0-cost.yaml`](../examples/workspace/studies/cld-pi0-cost.yaml); the other
studies of [`problems/cld-pi0.yaml`](../examples/workspace/problems/cld-pi0.yaml) in
[`examples/workspace/studies/`](../examples/workspace/studies/) search it broadly or narrowly, for
the photons or for the cost, on a grid, by a strategy of one's own, or nested.)

| Key | Required | Meaning |
| --- | --- | --- |
| `schema_version` | yes | `k4opt.study/v1alpha1` |
| `name` | no | the study's name, the file name when not given; it names the study directory's study (`<name>-<8 hex>`) |
| `problem` | yes | the problem file: a path relative to the study's workspace root, of the same workspace, or an absolute path, of the workspace it is in (it then means what it means loaded alone) |
| `fixed` | no | values held for every trial, by parameter; each a value of its parameter |
| `seed` | if a stage that runs draws random numbers (ddsim, k4run) | the evaluation seed, a non-negative integer: every stage's seed derives from it ([below](#statistics-events-and-seed)) |
| `events` | for each sample that simulates its events | how many events of each sample every candidate is evaluated on, by sample: `{gamma_10gev: 1000, gamma_50gev: 500}` |
| `optimization` | no | the top level: `parameters`, `objectives` (required), `constraints`, `strategy`, `trials`, and `inner` for a [nested study](#nested-studies). Without it, the study evaluates [one candidate](#one-candidate-k4opt-evaluate) |

**Search domains.** `optimization.parameters` maps each parameter the level searches to its
domain: `range: [low, high]` (both included) for a continuous or integer parameter, or
`values: [...]`, a finite set of any parameter's values. For a categorical parameter they are
its choices or a subset of them, and `{}` searches all of them; for a number, a finite set is
the representation it is searched through, which changes nothing of the problem: a continuous
parameter searched at `values: [2.5, 5.1, 10.0]` is still continuous. A `range` is two finite
numbers with `low < high` (integers for an integer parameter). Every value of a domain must be a
value of its parameter, and is checked where the parameter sends it, when the study is read: as
a double exactly where a destination reads one, and as an option its stage's executor takes, at
both ends of an interval and at every value of a set ([problem](problem.md#parameters)). A domain
is the study's search space, distinct from a constraint on a measurement.

**The value of every parameter.** A parameter is searched by one level, held by `fixed`, or else
takes the problem's `default`; one with none of them is refused, naming it, and so is one both
searched and fixed. The values a study holds, defaults included, are its *fixed* values, each
checked as a search domain is, before anything runs: it must be one its parameter can be written
as wherever it goes (a particle gun's energy above zero, a double exactly where one is read).
They are recorded in `study.json` as numbers (a `default: geometry` read from the geometry when
the study starts):
the study does not change when the problem's default does, it refuses to resume. Say a value in
`fixed` to make that explicit.

**Criteria.** `objectives` (one or more, a Pareto front of several) and `constraints` name
metrics of the problem's evaluations, as [problem](problem.md#objectives-and-constraints)
describes. They are the top level's; a level below picks its best trial by an `objective` of its
own ([nested studies](#nested-studies)), and the constraints apply at every level.

**Strategy.** `strategy` is `{name: optuna}` (the default when it is left out at the top),
`{name: grid}`, or `{implementation: FILE.py:Class, settings: {...}}` (a file of the workspace,
or `package.module:Class`), [a strategy of your own](#a-strategy-of-your-own), whose `settings`
are its keyword arguments (they may come from a file of their own, `settings: !include
strategies/compass.yaml`; k4opt's strategies take none). A strategy that draws random numbers
(Optuna, one of your own) takes a `seed` in [0, 2**32), beside its name: one is drawn and
recorded without it; a grid takes none. Each level states a strategy of its own, or none: a
level below the top then takes the one of the level above it whole, its settings and seed
included ([nested studies](#each-level-its-strategy)).

**Seeds.** A strategy's seeds and the evaluation seed are kept apart: one says which candidates
are proposed, the other which events they are evaluated on, and changing the strategy (its kind,
seed or settings) changes no event. Of a strategy, three are told apart: the *seed a study file
gives* a level's strategy; the *seed drawn* for a level that draws random numbers and gives none
(`drawn: true` in `study.json`); and the *seed of each study* of a level, derived from its
level's and the trial numbers that lead to it from the top (each study of a nested level draws
other random numbers; the same study file gives the same seeds again), which Optuna's sampler is
seeded from and a strategy of your own is given (`context.seed`). The *evaluation seed* is the
study's top-level `seed`, from which each stage's is derived (below).

### Statistics: events and seed

How many events of each sample a candidate is evaluated on (`events`) and the seed of their
random numbers (`seed`) are the study's *statistics*: a problem holds neither, so the same
problem is searched on few events and a candidate of it checked on many, and two studies of
other budgets are studies of one problem. Every sample whose events a simulation makes (ddsim)
needs its number, and one whose simulation is a `file:` takes none (its events are the file's);
an unknown sample, a missing one, a number that is not a positive integer and a missing seed are
refused when the study is read, each saying where. A study gives every sample its statistics:
one that wants fewer samples names another problem, which the same fragments compose
([workspaces](problem.md#workspaces-and-composed-files)).

**Each stage's seed** is derived from the study's seed, the sample's name and the stage's type:
the first 8 bytes of the SHA-256 of `["k4opt.seed", seed, sample, stage]` modulo the prime
2³¹ − 1, plus one, so every seed lies in [1, 2³¹ − 1] (what ddsim draws itself when given none,
what Gaudi's random engine and `UniqueIDGenSvc` take, and never 0). A replicate (the same
candidate on other events, [below](#nested-studies)) adds `replicate × K` to it before the
modulo, `K` not a multiple of the prime: the replicates of one stage never share a seed. What
this does and does not promise:

- the same study seed, sample, stage and replicate give the same seed on every machine, whatever
  the study is called or where it is, whichever strategy proposed the candidate, however many
  workers run it and in which order;
- the seeds of two samples or stages differ with high probability, not by construction (a 64-bit
  digest reduced to 31 bits), and nothing checks it;
- distinct seeds start distinct pseudorandom streams; their statistical independence is the
  generator's, not something k4opt proves;
- every candidate of a study is evaluated with the same seeds (common random numbers), but two
  candidates whose geometry or options draw their random numbers otherwise do not see identical
  events; renaming a sample changes its events.

ddsim's seed is the gun's too, since the gun is fired inside it; an event file (HepMC) has none
of its own. Every reconstruction is given its seed ([k4run](k4run.md#random-numbers)). Each
stage's definition in a record holds the events and the seed it ran with, its signature with it,
so a stage of another study with the same statistics is [reused](#trials-at-once---workers), and
one with other statistics is not; the record also holds the requested `statistics`, which a
reader checks the stages against ([record](record.md)).

### One candidate: `k4opt evaluate`

A study without `optimization` searches nothing: it evaluates one candidate, the values it
fixes, the problem's defaults for the rest, with its statistics (`k4opt evaluate STUDY`,
[execution](execution.md#k4opt-evaluate)). It is the way to check a candidate a search found
on more events, or on other ones:

```yaml
schema_version: k4opt.study/v1alpha1
problem: problems/cld-pi0.yaml
fixed: {ecal_cell_size: 8.0}            # the threshold: the problem's default
seed: 1001                              # other events than the searches' (seed 42)
events: {pi0_50gev: 2000}               # ten times as many
```

([`studies/cld-pi0-check.yaml`](../examples/workspace/studies/cld-pi0-check.yaml), of the problem
the searches of `studies/cld-pi0-*.yaml` run on 200 events.) `k4opt optimize` refuses such a
study, and `k4opt evaluate` one that optimizes; `k4opt explain` says what either does.

**Trials.** `trials` at the top is the total a run goes to: every trial number counts, also one
that was interrupted, so a resume of a study that has its total only finishes what an interrupted
session left. `--trials N` (or `optimize(trials=)`) overrides it; a grid without either runs every
point; another strategy needs one or the other when the run starts. The top budget is no part of
the study: a resume may give another.

A study file is composed as a problem is (`!include`, `!join`) in its workspace, and reading it
reads its problem without its geometry: `k4opt explain STUDY` needs no Key4hep, and nothing is
imported. `study.json` records the study's statistics (`statistics`: its seed and the events of
each sample, part of its identity), its configuration (`optimization`: the fixed values, the
objectives and constraints, each level's domains and strategy and, below the top, its budget and
objective)
and the files the study and its problem were composed of (`sources`, by their names in their
workspaces, with sizes and SHA-256).

## Strategies: Optuna's TPE and the grid

A strategy proposes values for the parameters a study searches, and is told how each trial
ended. It does nothing else: k4opt checks each proposal, evaluates it, keeps the trial and its
record, decides when to ask for the next one, and reads the study back. Two strategies come with
k4opt, and you can write [your own](#a-strategy-of-your-own); a study records which one it runs
with under `strategy` in `study.json`, and each level of a [nested
optimization](#each-level-its-strategy) runs a strategy of its own, for its own parameters.

**`optuna`**, the default: Optuna's TPE sampler ([below](#optunas-tpe-sampler)). It learns from
every trial that ended, so what it proposes depends on the results and, with several
[workers](#trials-at-once---workers), on the order trials end in.

**`grid`**: every combination of the values of the searched parameters' finite domains, one
after another, the last parameter varying fastest. It learns nothing, so the same grid proposes
the same candidates in the same order whatever the trials measure, how many run at once and how
often the study is resumed. Scan the cell size and the Pandora threshold of
[`studies/cld-pi0-grid.yaml`](../examples/workspace/studies/cld-pi0-grid.yaml):

```yaml
optimization:
  parameters:
    ecal_cell_size: {values: [2.5, 5.1, 7.5, 10.0]}
    ecal_mip_threshold: {values: [0.1, 0.5, 1.0]}
  objectives: [...]
  strategy: {name: grid}
```

Before anything runs, it prints the grid under the outline (`grid: 12 points: ecal_cell_size
2.5, 5.1, 7.5, 10.0; ecal_mip_threshold 0.1, 0.5, 1.0`; a grid per level for a nested study).

| Domain | The grid takes |
| --- | --- |
| `values` | each value as the study gives it, in its order: `5` stays the integer it is, and `5.0` the float (as `--param x=5` and `--param x=5.0` of `k4opt evaluate` give them) |
| integer `range` | every integer of the range |
| categorical `{}` | every choice of the parameter, in the declared order |
| continuous `range` | nothing: refused when the study is read, since it holds no finite set; give `values` |

A grid of more than 10 000 points for one study (an integer parameter of a wide range taken
whole, say) is refused before anything is made, its size computed from the domains' lengths
without making a value: each point is a candidate to evaluate. The points are made one at a time,
by their index.

A run goes to its total of trials (`trials`, `--trials`), or to every point without one: a resume
goes on from the next point, never proposes one twice, and a point whose trial was interrupted is
spent, not proposed again. Once its last point is proposed, the study is *exhausted*, whether or
not more trials were asked for: the run ends once its trials ended, `k4opt study show` says so,
and the JSON form holds `"exhausted": true`. At an inner level of a nested study, each study runs
the level's `trials` points of its grid at most, and ends when it is exhausted, with fewer.

`study.json` records the grid as `{"name": "grid", "values": {...}, "points": N}`: the values of
every parameter the study and the levels below it search, and how many points the study's own
grid has; a resume takes it from there, and refuses one that is not the grid the study's domains
make, or not the one the study was made with: the study's ledger commits to it
([below](#how-a-study-is-kept-the-ledger-and-its-strategy)).

### Optuna's TPE sampler

**Parameters.** Each searched parameter becomes one distribution of its search domain, named by
the parameter's name:

| Domain | Searched as | Refused when the study is made |
| --- | --- | --- |
| continuous `range: [low, high]` | uniformly in the range, both ends included; no log scale, no step | an end that is not exactly a float (`10**400`, `2**53 + 1`), or a width that is not finite |
| integer `range: [low, high]` | every integer of the range | an end beyond 2**53 in magnitude: the sampler draws integers through floats |
| `values` (categorical, or a finite set of numbers) | one of the values, as the study gives them (string, boolean or number; a whole number stays the integer it is, never rounded to a float) | nothing |

A proposed candidate is checked against the study's domains, then as any other candidate is.
Its values are written into the geometry as they are, with nothing rounded or snapped
(`9.797885082295046*mm`).

**Held parameters.** A parameter the study does not search has one value for every trial,
whatever the strategy: the study's `fixed`, or the problem's default. It searches only the
others, and every trial's record holds the complete candidate. Tune an evaluator's settings for
one geometry, say: with the geometry held, the study simulates once and every trial reuses that
simulation. The held values are part of the study's *scope* (below): a resume needs the same, and
a value that is not one of its parameter, an unknown parameter, or a parameter both searched and
fixed is refused before anything is created.

**Objectives.** A strategy is told each objective's value, in the study's order (each with its
`direction`, which the study and `study.json` record). One objective and several take the same
path. Each is named by its label,
`sample/evaluator/stage/metric`, with the sample and the binding that measures it
(`gamma_10gev/calo.photon/simulation/ecal_barrel.fired_cells`; `evaluator/stage/metric` for an
evaluator of the candidate; a `%` or `/` within a part is percent-escaped, so two objectives
never share a label). The values are those of the run's
[assessment](record.md#assessment-objectives-limits-and-feasibility): that evaluation's
measurement, as a float. A value that no float holds exactly (an integer beyond 2**53) stops
the study rather than being told as another value.

**Constraints.** Each bound of a constraint is a *limit*, named by its metric's label and its
bound, `sample/evaluator/stage/metric:bound`
(`gamma_10gev/calo.photon/simulation/ecal_barrel.angular_residual:max`). For each limit a
strategy is told its *normalized margin*: the physical margin (`value - max`, `min - value`, in
the metric's unit) divided by the constraint's [`scale`](problem.md#constraints), a
dimensionless number that is zero or below when the limit is satisfied. It is computed exactly
and rounded once, so its sign is always the physical verdict's (a violation too small for a
float is the smallest positive float, never 0); one too large for a float stops the study.
The record keeps both the physical and the normalized margin. A limit is judged on the central value of the
measurement, and its uncertainty is recorded but does not decide. An infeasible candidate is a
complete trial with its real objective values, but it is left out of the Pareto front.

Optuna's TPE handles constraints by ranking infeasible trials by the sum of their positive
values. While feasible trials are scarce (early in a study, or under tight limits), the least
infeasible trials join the "good" trials the sampler learns from. So constraints steer the
search toward feasibility, but they do not guarantee it. With limits on several metrics, the
scales make that sum add like with like: a violation of 2 mrad on a scale of 0.2 mrad weighs as
much as one of 10⁷ channels on a scale of 10⁶. The study must give them then; with one metric,
only one of its limits can be violated at a time, and its scale (1 by default) changes nothing.

**The sampler.** Optuna's `TPESampler`, made explicitly with its seed, 10 startup trials and
the constant liar, all recorded under `strategy` in `study.json`, so that a change of Optuna's
defaults cannot change a study. It proposes at random until 10 trials have values, and TPE
models the trials from then on. The constant liar matters only for
[trials at once](#trials-at-once---workers): a trial still running counts as one that ended
badly, so the sampler does not propose its neighborhood again before it knows the result.

**Optuna keeps nothing on disk.** When a study opens, its sampler is made in memory from the
study's [ledger](#how-a-study-is-kept-the-ledger-and-its-strategy): every trial, in number
order, as Optuna would hold it (with its values and constraint values, as a failure, or still
running), then seeded for the session. TPE learns from the trials alone, so it proposes what a
sampler that held the study all along would, and an interruption anywhere loses nothing of it.
Samplers that also keep state of their own (CMA-ES, NSGA-II keep theirs in Optuna's trial
attributes) would restart that state on a resume; none of them can be chosen yet.

## A strategy of your own

Any Python class with three methods can propose a study's candidates: a hand-written rule, a
wrapper around SciPy or a Bayesian optimizer, or an agent that asks a language model. k4opt does
all the rest as for its own strategies: it checks each proposal against the study's domains,
evaluates it, keeps the trial, decides when to ask, resumes the study and reads it back. The
strategy proposes candidates; it changes nothing of how they are judged, the study's objectives
and constraints.

[`examples/workspace/strategies/compass.py`](../examples/workspace/strategies/compass.py) is a
complete one, compass
search: it measures the middle of the domain, then all its neighbors one step away at once,
moves to the best of them if it improves, and halves the step otherwise. With `resolution` and
`prefer` it also weighs a measurement other than its objective: angular residuals within 0.05
mrad of each other count as equal, and among them fewer fired cells win, read from what each
trial [measured](#what-a-strategy-is-told-of-a-trial).

A study names it, with its settings
([`studies/cld-pi0-compass.yaml`](../examples/workspace/studies/cld-pi0-compass.yaml)):

```yaml
optimization:
  parameters:
    ecal_cell_size: {range: [2.5, 10.0]}
    ecal_mip_threshold: {range: [0.1, 4.0]}
  objectives: [...]
  strategy:
    implementation: strategies/compass.py:CompassSearch   # relative to the workspace root
    settings: !include strategies/compass.yaml            # or a mapping written here
  trials: 20
```

```bash
k4opt optimize examples/workspace/studies/cld-pi0-compass.yaml --workers 2 \
  --output runs/cld-pi0-compass
```

or from Python, `optimize("examples/workspace/studies/cld-pi0-compass.yaml",
"runs/cld-pi0-compass", workers=2)`.

### The class

```python
from k4opt.optimization import EXHAUSTED, WAITING, Answer, Feedback, Proposal, StudyContext


class MyStrategy:
    def __init__(self, study: StudyContext, *, step: float = 0.25):  # its settings, by name
        ...

    def propose(self, trial: int) -> Proposal | Answer:  # decide
        return Proposal({"ecal_cell_size": 5.0}, {"why": "the middle"})  # or WAITING, EXHAUSTED

    def proposed(self, trial: int, proposal: Proposal) -> None:  # remember what was kept
        ...

    def tell(self, trial: int, feedback: Feedback) -> None:  # learn how a trial ended
        ...
```

A study loads it when it runs, as `load_strategy("FILE.py:Class")` (or
`"package.module:Class"`) does, and identifies it as
[an evaluator is loaded](evaluation.md#loading-an-evaluator): the file is executed as ordinary
Python, so name only code you trust. Reading or explaining the study imports nothing. It is
made for the study as `Class(study, **settings)` and must say what it needs of the settings by its keyword arguments: one it does not take refuses the
study before anything is created. An optional `exhausted` attribute says, after each proposal and
each trial it was told, that it will never propose again (a search that ended with its last
result is kept so, whether or not more trials were asked for); answering `EXHAUSTED` says the same
when it is asked.

What it is given, `StudyContext`, read-only:

| Field | |
| --- | --- |
| `study` | the study's id, the same whenever it opens: to name what the strategy keeps elsewhere |
| `seed` | the study's seed, in [0, 2**32): derived from the level's `seed` (the study file's, or one drawn) and the trial numbers that lead to the study from the top, so that each study of a level draws other random numbers and the same study file gives the same ones again |
| `parameters` | the parameters it searches, in problem order, as the problem declares them: `name`, `kind` (`continuous`, `integer`, `categorical`), a categorical one's `choices`, `unit`, `title`, `targets` |
| `domains` | the search domain of each, by name: a `Domain` with `range` (low, high) or `values`, what the study searches; a proposal outside it is malformed |
| `fixed` | the values every trial has: those the study holds, the problem's defaults of the others and, below the top, those of the trial it was started for |
| `objectives` | the objectives, each with its `label`, `direction` and `title`, in the order of `Feedback.values` |
| `constraints`, `limits` | the constraints, and the name of each of their limits (`label:min`, `label:max`), as `Feedback.constraints` names them |

### What a strategy is told of a trial

`tell(trial, feedback)` gets a `Feedback`:

| Field | |
| --- | --- |
| `status` | `valid`, `invalid`, `failed`, `rejected`, `malformed`, `interrupted`, `error` or `unscored` ([Trials and their outcomes](#trials-and-their-outcomes)) |
| `values` | the objective values of a valid trial, floats, in the order of `study.objectives`; `None` for any other |
| `constraints`, `feasible` | the normalized margin of each limit (zero or below when satisfied) and whether all are satisfied, of a valid trial; nothing for any other |
| `result` | the trial as `load_results` reads it back (a `TrialResult`, without the study of a level below): its candidate, the assessment of its record, its tasks and their measurements (below) |
| `record`, `message` | the trial's `summary.json`, which `result` holds checked, so that a strategy need not read it; and why a trial without values ended as it did |

`feedback.result` holds everything the trial's record says, checked as the study checked the
record ([`CheckedRecord`](record.md#reading-a-record-back-checkedrecord-and-its-tasks)), never
a value no evaluation produced:

```python
def tell(self, trial, feedback):
    result = feedback.result
    for ref, m in result.measurements.items():  # every valid evaluation's, named or not
        ref.label, ref.sample, ref.evaluator, ref.stage, ref.metric, m.value, m.unit, m.uncertainty
    hits = result.measurement("gamma_10gev/calo.photon/simulation/ecal_barrel.fired_cells")
    if hits is None:  # not measured, or not by a valid evaluation: never 0
        ...
    for objective in result.assessment.objectives or ():  # a valid trial's, in the study's order
        objective.label, objective.direction, objective.value, objective.unit, objective.uncertainty
    for limit in result.assessment.limits if result.assessment else ():
        limit.name, limit.limit, limit.value, limit.margin, limit.normalized, limit.satisfied
    for label, task in result.tasks.items():  # gamma_10gev/simulation, gamma_10gev/calo.photon
        task.status, task.required, task.message, task.elapsed_seconds, task.memory
        task.measurements  # an evaluation's own, whatever its status
```

- **`measurements`** are those of the trial's `valid` evaluations, by `MetricRef`: its
  `label` is `[sample/]evaluator/stage/metric` (`gamma_10gev/calo.photon/simulation/...`, or
  `significance/analysis/expected_significance` for a combined evaluator of the candidate), so
  the same metric of two samples or two bindings is two measurements. They are the objectives,
  the constrained metrics and every other metric the evaluators returned: a strategy can learn
  from a hit count, a containment or an efficiency the study does not name.
- **Objectives and constraints** are measurements the study names and judges: `values`,
  `constraints` and `feasible` for a valid trial, and in `result.assessment` each objective with
  its direction, unit and uncertainty, each limit with its bound, the value judged, its margin
  in the metric's unit and in units of its scale (`normalized`, what `constraints` holds). A
  measurement is never an objective value unless the study names it, and its presence never
  makes a trial valid or feasible.
- **`tasks`** are each task of the record, by label, in plan order: `status` (`done`, `failed`,
  `blocked` for the geometry and a stage; `valid`, `invalid`, `failed`, `blocked` for an
  evaluation), `required` (`False`: a [diagnostic](#trials-and-their-outcomes)), `message`, the
  recorded `elapsed_seconds` and peak `memory` (`process`, `program`, in bytes; `None` where none
  is recorded), `reused` for a stage that took another's output, and an evaluation's own
  `measurements` as it returned them. `result.stage_seconds` and `result.diagnostics` are read
  from them.
- **A missing value is absent.** A metric not measured is not in `measurements`, an
  uncertainty not given is `None`, a time or memory not recorded is `None`: none of them is 0.

What each kind of trial holds:

| The trial | `tasks` | `measurements` | `assessment` | `values` |
| --- | --- | --- | --- | --- |
| `valid`, feasible or not | every task | every valid evaluation's, its diagnostics' included | objectives, judged limits, `feasible` | yes |
| `invalid` or `failed` | every task, with how each ended | those of the evaluations that were valid; what an invalid or failed one still returned is in its task only | limits unjudged, no objectives | none |
| `rejected`, `malformed`, `interrupted`, `unscored`, `error` | none: there is no record | none | none | none |

**The same, whenever it is told.** What a strategy is told of a trial is read from the record the
ledger names, its SHA-256 checked, and from nothing else: no evaluator, artifact, environment or
memory of the session. Told live, told again when the study opens (a replay-only strategy), told
after the state a checkpointing strategy committed, or read back by `load_results`, it is the same
trial, also when trials end out of order with several workers; the ledger holds no measurement,
only which record each trial has.

### Decide in `propose`, remember in `proposed` and `tell`

A strategy is told every proposal the ledger kept (`proposed`, with the values as the ledger holds
them) and how each trial ended (`tell`), in the order the ledger kept them: with several
[workers](#trials-at-once---workers), trials end in another order than their numbers. Whenever a
study opens, a resume included, a strategy that keeps no state of its own (a *replay-only* one)
is made anew and told every proposal and ending its ledger holds, in the order they were written:
the very calls a strategy that ran all along got.
`propose` is never called for a trial the ledger holds. So a strategy that decides in `propose`,
and changes its state only in `proposed` and `tell`, goes on after an interruption exactly where it
was.

What it decides that it could not decide again from those calls (a random draw, a model's answer,
a whole batch it asked for at once) belongs in the note of its proposal, a JSON object the ledger
keeps with the trial and gives back to `proposed`. A strategy that draws at random can also derive
a seed from `context.seed` and the trial's number. The values and the note together may take 64 KiB
of JSON; a transcript belongs in a file of the strategy's own, which the note names by its SHA-256.
k4opt cannot check this rule: a strategy that decides in `tell`, or that asks a remote model again,
proposes otherwise after a resume than an uninterrupted run would have, while the ledger and the
records stay right. A strategy whose state those calls cannot make again hands it to the study
instead ([below](#a-strategy-that-keeps-a-state-of-its-own-checkpoint-and-restore)). k4opt cannot
make a remote model answer the same twice: what a study can reproduce is its recorded proposals.

To propose a batch, propose several trials and answer `WAITING` until enough of them ended; k4opt
asks only when a slot is idle, so a batch larger than `--workers` waits for slots. `propose` runs
in k4opt's own process: a slow one (a model's answer) leaves slots idle meanwhile.

A proposal of values that are no candidate of the study (a parameter it does not search, one
missing, a value of another kind or outside its domain) is a `malformed` trial: nothing is
evaluated, the ledger keeps the values as given, the strategy is told it proposed them, then that
the trial is malformed, and the study goes on. A proposal the ledger cannot keep as given is no
trial: not a `Proposal` (nor `WAITING` or `EXHAUSTED`), values or a note that are no plain JSON
object (NaN, an object), more than 64 KiB of them, or something that looks like a credential. It
stops the study, as an exception of the strategy does; trials under way end as interrupted, or
kept with their record, and `--resume` goes on.

Once something stops the study (an exception of the strategy, a trial that breaks the evaluation
contract, Ctrl-C or SIGTERM, perhaps halfway through a call of the strategy), the strategy is
told nothing more and none of its state is committed: the trials still under way are kept in the
ledger, with their records or as interrupted, and the next session tells the strategy of them.

### A strategy that keeps a state of its own: `checkpoint` and `restore`

Some strategies cannot be made again from the calls they were told: one that draws from a random
number generator of its own as it proposes, adapts a model, keeps an agent's memory, or asks a
remote model to digest each result (asked again, it answers otherwise). Such a strategy hands its
state to the study by having two more methods:

```python
class MyStatefulStrategy:
    ...  # __init__, propose, proposed and tell as for any strategy

    def checkpoint(self):
        # all it needs to go on, as plain JSON; no side effects
        version, internal, gauss = self.rng.getstate()
        return {"rng": [version, list(internal), gauss], "center": self.center}

    def restore(self, state):
        # called once, on the strategy just made for the study, before any other call
        version, internal, gauss = state["rng"]
        self.rng.setstate((version, tuple(internal), gauss))
        self.center = state["center"]
```

[`examples/workspace/strategies/evolution.py`](../examples/workspace/strategies/evolution.py) is a complete one, a
(1+1) evolution strategy (one offspring at a time: with more workers, the others wait) whose
generator advances as it proposes, by draws its proposals do not show. A class with one of the two
methods and not the other is refused as it is loaded.

**What the study does with it.** k4opt asks for the state after every call it makes of the
strategy and commits it through the ledger:

- with each decision (a proposal, malformed or not, and that it is exhausted): the state the
  strategy had when it decided, after `propose` returned and before it is told the proposal was
  kept. The state is written to a file and synced first, then the ledger's line that keeps the
  decision names it by its SHA-256: no decision is ever kept without the state that made it;
- after every other call that returned, `proposed` and `tell` (and `propose` answering
  `WAITING`, if that changed the state): a `state` line of the ledger, before anything else
  happens, so that what the strategy was told is never told again.

A resume makes the strategy (`Class(context, **settings)`), gives it the state committed last
(`restore`), then tells it only what the ledger holds after that state, one event after another,
committing the state after each: the call it had made but not committed when the study stopped,
the trials the study kept as it stopped (told nothing then), and those the resume itself ends.
A resume stopped as it tells them tells the next only what it did not take. `propose` is never
asked again for a trial the ledger holds.

| | k4opt guarantees | k4opt does not guarantee |
| --- | --- | --- |
| the committed state | the strategy gets exactly the state committed last (its bytes checked by SHA-256), or the resume is refused, saying why; never an older one, never one no line names, never replay in its place | that `checkpoint` holds everything the strategy needs: that is the strategy's |
| what it is told after a stop | every observation after the committed state, in the order the ledger holds them, none left out, each once more at most. A state is committed per event of the ledger: the event under way, or taken but not committed, when the study (or a resume) stopped is told again, one call (`proposed` or `tell`), or for a malformed proposal both (`proposed` then `tell`, one event); what the study kept as it stopped is told for the first time | — |
| a call made again | — | that it does what it did the first time: a `tell` that asks a remote model, or draws at random, may come to another state; that state rests on the committed one and the ledger's events, not on what was lost. What a call does outside (an API call, its cost) happens again: nothing is done exactly once |
| future proposals | a deterministic strategy, given the same history, proposes what an uninterrupted one would | anything of a strategy that is not deterministic: restoring an agent's memory does not make a remote model answer the same. A study reproduces the evaluation of the candidates it recorded, not its strategy's future choices |

The state is the strategy's own: what it holds, and in which form, is its choice, and k4opt
compares no round trip of it. k4opt checks that it is plain JSON (keys that are text, no NaN, at
most 1 000 000 values, 64 levels deep), at most 16 MiB of it, and that it holds nothing that looks
like a credential, as it checks a proposal's note; a state that fails, or a `checkpoint` that
raises, stops the study before the decision it would go with is kept. `checkpoint` (and
`exhausted`) must change nothing and be quick: they are asked after every call. Keep the state to
what the strategy needs to go on; a transcript belongs in files of the strategy's own.

**Where it is kept.** In the study directory, `strategy/<sha256>.json`, readable by its owner
alone (on AFS, the directory's access list decides instead); only the state committed last is
kept. `strategy/` is k4opt's: put nothing there (k4opt removes only the files it writes there).
Each state file, and the directory's entry, is synced to disk before a line names it; a filesystem
that cannot sync a directory at all is no error, but any other failure (an I/O error, a full disk)
stops the study, and no line names the state, nor is the one committed before removed. It is the study's private copy: `k4opt study`, `load_results`, the JSON form, the dashboard
and a publication never read or publish it, and need neither it nor the strategy's code. Like a
note, it is checked for credentials only as far as patterns and key names go: a key that is
encoded, split, or under an innocent name passes, and a false alarm stops the study, so a
strategy must keep its credentials out of its state itself.

A state that is gone, holds other bytes than its SHA-256, is not a state file, or that `restore`
cannot take refuses the resume before the session writes anything (a line a killed process cut
short is removed, as by any session); the study cannot be made from the ledger alone, so it is
not. A strategy that fails as it is told what came after the state stops the resume after the
session began and ended the trials it found running; those lines are true whatever the strategy
does, what it took before it failed is committed, and the next resume tells it the rest.

### Settings, files and credentials

What a strategy is given has three roles, which a study records differently:

| | Example | Recorded |
| --- | --- | --- |
| settings | a model's name, a temperature, a batch size, a step, a seed | as they are, under `strategy.settings` in `study.json`, published with the study |
| files | a prompt template the settings name | by bytes and SHA-256 under `strategy.files`; the class names those settings in a `files` attribute (`files = ("prompt",)`), each must be given (`null` for no file: a file a default would read is identified by nothing), and the class is given each as an absolute path |
| credentials | an API key | nowhere |

The settings are the study's `strategy.settings`, a mapping by name (written in the study, or
`!include`d from a file of the workspace), and a file a setting names is relative to the study's
workspace root (without a `..` component), or absolute or under `~` for one elsewhere; an
environment variable is not read. The files and the strategy's code are checked
again after each call whose outcome the study keeps: a proposal, a trial it was told (it may read
its prompt then), an answer that it is exhausted. One that changed stops the study, and nothing
the strategy decided from it is kept: neither the proposal nor that its search ended.

A credential belongs where the strategy runs, not in its settings: read it from an environment
variable, or from a file the strategy opens itself. Settings that look like they hold one (an
`api_key: sk-...`, a token) are refused before anything is created, by the rule
[`k4opt publish`](publication.md) applies, since a study whose `study.json` holds one could never
be published; so is a note that looks like it holds one. An environment variable named as a
credential (`ANTHROPIC_API_KEY`, `HF_TOKEN`) is no part of [what a study runs
on](software.md#the-variables), so a key rotated between two sessions does not refuse a resume.

### What a study records, and resuming it

`study.json` records a strategy of one's own as

```json
{"name": "custom", "class": "CompassSearch",
 "source": {"bytes": 5657, "sha256": "c7a2db40...", "helpers": {}, "executed": true, "revision": null},
 "settings": {"step": 0.25, "min_step": 0.02}, "files": {}, "seed": 2961853316}
```

its class, the source it was loaded from as an evaluator's is identified (the file's bytes and the
local modules it imports, and the commit of its checkout), its settings, its files and the study's
seed, without where any of them is (and its level, in `optimization`, the same with the level's
seed and whether it was drawn); the [ledger](#how-a-study-is-kept-the-ledger-and-its-strategy) commits to
it. The study keeps a private copy of the code and the files, with where they were, in its
[`software/`](software.md) directory. A resume runs the class the study file names, with the
settings it gives: k4opt never runs code because a `study.json` names it. It is refused, saying
what differs, for another class, another file or module it imports, other settings, another
file's content or another seed; the strategy's checkout at another commit only warns. `k4opt
study`, `load_results`, the JSON form and the dashboard need none of it.

A strategy of one's own runs any level of a [nested study](#each-level-its-strategy): yours for
the geometry and a grid below it, say, or Optuna for the geometry and yours below. Each study of
its level gets an instance of its own, made with the level's settings and the study's own
`context.seed`, and, if it keeps a state, its own `strategy/` directory in its study directory.

## What a study will do: `k4opt explain`

`k4opt explain STUDY` prints what a new run of the study does, as the run itself does before it
starts, with the same `--trials`. It reads the study and its problem alone, so it needs neither
evaluators nor Key4hep: nothing runs, nothing is imported or written, and the geometry is not
read, so a geometry target that does not resolve is noticed only when the study starts. The
levels of a [nested study](#nested-studies) read as loops, each with its budget and what picks
its best trial, and the last line says at most how many times each stage and each evaluation
runs, over all samples and levels:

```bash
k4opt explain examples/workspace/studies/cld-pi0-nested.yaml
```

```text
For each ECAL cell size (8 trials):
  tune Pandora ECAL hit threshold: 12 trials maximizing π⁰ photons resolved
  evaluate the best again on new events (replicate 1)
compare them by π⁰ photons resolved (maximize) and Readout channels (minimize)
at most, if every stage succeeds: simulation 16 · reconstruction 104 · pi0 104 · readout 8
```

`k4opt explain PROBLEM` prints what evaluating one candidate of a problem runs: each parameter
with its default, and each task with the parameters it varies with:

```text
Evaluate a candidate of cld-pi0:
  ECAL cell size: continuous mm, default: the geometry's value
  Pandora ECAL hit threshold: continuous, default 0.5
  runs pi0_50gev/simulation (varies with ecal_cell_size)
  runs pi0_50gev/reconstruction (varies with ecal_cell_size and ecal_mip_threshold)
  runs pi0_50gev/pi0 (varies with ecal_cell_size and ecal_mip_threshold)
  runs readout (varies with ecal_cell_size)
```

An evaluation runs for every trial. A stage runs only for what it is made from, since trials reuse it
otherwise: once for each trial down to the deepest level whose parameters reach it, on the events of
its level, and each study of a level proposes values of its own. Values repeated, a stage reused from
an earlier study and trials that end early all lower the count. A stage that fails raises it: the
next trial that needs it tries it again, so a simulation that always fails runs in every trial that
shares it. The count is no time either: each candidate that sets an argument of a reconstruction is
also checked by a `k4run --dry-run` first, about half a second each, one after another.
A parameter of an inner level that reaches the simulation gets a warning: each trial of that level
then simulates anew, which is rarely what a level below the geometry is meant for.

## Trials and their outcomes

| The trial | Status | The strategy is told | Values | Constraint values |
| --- | --- | --- | --- | --- |
| a `valid` record, every limit satisfied | `valid`, feasible | `valid` | the objectives | all zero or below |
| a `valid` record, a limit violated | `valid`, infeasible | `valid` | the objectives | at least one above zero |
| an `invalid` record | `invalid` | `invalid` | none | none |
| a `failed` record | `failed` | `failed` | none | none |
| a required evaluation's `check` rejected the candidate, or a required reconstruction's job does not take the arguments it sets; no record, no directory | `rejected` | `rejected` | none | none |
| the strategy's proposal is no candidate of the study: values of other parameters, a value missing, of another type or outside its domain; nothing evaluated | `malformed` | `malformed` | none | none |
| ended without a record | `interrupted` | `interrupted` | none | none |
| the trial stopped the study | `error` | (the study stops) | none | none |

An invalid, failed, rejected or malformed trial never gets made-up values (0, infinity) or
constraint values. TPE takes every trial without values as a failure, which it ignores, so a
region that is always invalid or rejected can be proposed again. Treating invalidity as a
constraint would be a scientific choice, and it is not made.

An invalid or failed trial still has its record: a strategy is told what its valid evaluations
measured, and in its tasks what an invalid or failed one returned with its status
([What a strategy is told of a trial](#what-a-strategy-is-told-of-a-trial)), without any of it
becoming an objective value.

A rejected trial has no record: nothing of its candidate was created. What the study keeps of it
is in its ledger: the required evaluation whose `check` rejected it (`gamma_10gev/calo.photon`),
or the required reconstruction whose job refused an argument a parameter sets
(`pi0_50gev/reconstruction`), and why; a study read back holds exactly that or refuses the
trial: a rejection by a diagnostic, or with a trial directory, is not one k4opt made.

A **malformed** proposal is a fault of the strategy, not a finding about a candidate: k4opt
checks every proposal before anything of it is made, keeps it as a trial with the reason
(`the strategy proposed a value outside the study's domain: ecal_cell_size: 40.0 is outside the
range [2.5, 20.0]`), tells the strategy, and goes on. It counts among the trials, has no
directory, and its candidate holds only the values the study fixes. Neither built-in strategy
proposes one; a strategy of another kind can.

The record's status is decided by its required evaluations: those an objective or constraint
of the study reads, those marked `required: true`, and what they read
([problem](problem.md#evaluators)). A diagnostic that fails, is invalid or is blocked leaves a
`valid` trial with its values; the study lists the diagnostics when it starts, the
trial's line ends with `(1 diagnostic did not succeed)`, and `study trial` shows each one.

**The study goes on** after a `rejected`, `invalid` or `failed` candidate, also after many in a
row: a failure can be a legitimate finding (ddsim refusing an overlapping geometry, say). So does
a stage or an evaluation stopped at its time limit, and a geometry whose worker died or ran out
of time; without a `timeout`, a candidate on which Geant4 stalls, or an evaluator that never
returns, holds up an unattended study until it is stopped. Each trial is printed as it ends, so
a broken environment shows at once.

**The trial is an `error`, and the study stops,** when
([the kinds](execution.md#what-ends-a-candidate-and-what-stops-a-session)):

- an evaluator's `check()` raises anything but `CandidateRejected` (`cls.reject`), or anything
  else is wrong before its evaluation starts;
- a file the problem names, a file the geometry's external references read, the environment or
  k4opt's code changed since the study's session opened, also while the trial ran;
- a result breaks the evaluation contract (a `valid` result without a metric an objective or a
  constraint names of it, a wrong unit), or an evaluator raises anything but `EvaluationFailed` or `EvaluationInvalid`;
- the record does not hold up when it is read back (below);
- a value cannot be held by a float;
- the strategy fails to propose or to take a result: this also stops a study outside a trial,
  as an `OptimizationError`, while a bug of k4opt propagates as itself;
- writing the ledger fails: then nothing more is written, and the trial, as any other under way,
  is left running for `--resume` to settle ([below](#interruptions-the-lock-and-recovery)).

Each evaluator's settings and collections are checked once, when the study opens and before
any file is created, so a mistake in them costs no trial. They need no candidate, so an
evaluator's own `check()` is only ever asked about candidates a strategy proposes, and what it
rejects is a finding about that candidate.

**The study keeps, and the strategy is told, what the record holds.** After each evaluation,
`summary.json` is read back from disk and checked:

- it was made for this study and trial;
- its candidate is the trial's, type and value, evaluated with the study's statistics (its seed
  and the events of each sample: a record valid on its own, made with more events or another
  seed, is no trial of the study), on the replicate the trial asked for (0, or the next for the
  best of an inner study evaluated again); each stage's definition holds the events and the seed
  those make it;
- its evaluators, [software](software.md), k4opt code, input files and the files the geometry's
  external references read are the study's;
- a file that only candidates name (a `ref` parameter choosing `${CAD}/other.stl`), which the
  study cannot know beforehand, reads as it did for every earlier trial that named it, in this
  session or an earlier one;
- it was made from the candidate alone (no supplied stage);
- its assessment holds up when recomputed from its raw measurements
  ([`CheckedRecord.from_summary`](record.md#assessment-objectives-limits-and-feasibility)).

Only then does the ledger keep the trial with its record, and only then is the strategy told.
This is also how a resume finishes a trial that an interrupted session left with a record, so a
recovered trial is kept exactly as a live one would have been.

## Trials at once: `--workers`

`--workers N` (`optimize(..., workers=N)`) runs the tasks in N worker processes of this machine,
up to N at once: the geometries, simulations and evaluations of one trial and of several, as
[`k4opt evaluate --workers`](execution.md#execution-inline-or-in-worker-processes) runs them.
`k4opt optimize` runs one worker by default, `optimize()` inline unless told otherwise (its
evaluators may be classes of a script or a notebook). A simulation on several threads
(`numberOfThreads`) holds as many slots, and `--workers auto` takes as many workers as the
processors this process may use (on lxplus: the whole node, so give a
number there). N bounds the processors k4opt keeps busy, not the memory: evaluate one candidate
with `k4opt evaluate` first, which prints an estimate of what a task needs while it runs, and
choose N so that the tasks that can run at once fit, with some room, and the study's own process
too: N single-threaded simulations need N times that, simulations on T threads hold T slots each,
so only N/T of them run, each with its memory once. Every trial's record holds the peak memory of
each of its tasks.

```bash
k4opt optimize examples/workspace/studies/cld-ecal-granularity.yaml --trials 32 --workers 8 \
  --output runs/cld-ecal-study
```

- **The strategy is asked for a candidate only when a slot would otherwise be idle**, and only
  after every trial that ended was kept and told. So at most N trials run at once, and fewer when the
  trials under way have tasks enough for every slot. A trial whose simulation waits for the same
  simulation of another holds no slot, but still counts among the N, and so does one that ended
  but is held until the record of the trial whose output it reused is written: the strategy is
  not asked for trials that would only wait too, nor for more trials than N it has no answer of.
  A strategy may also answer that it waits for a trial under way to end before it proposes
  again (one that proposes in batches, say); that holds no slot either.
- **Each trial is told as it ends**, in the order the trials end, after the same checks of its
  record as with one worker; its line is printed then.
- **Every trial keeps its own directory and record**, and a record is the same whatever N
  (only `environment.observed.execution` says how its tasks ran). `--workers` is not part of the
  study: a study may be resumed with any N.
- **A trial that stops the study** ([above](#trials-and-their-outcomes)) stops the trials still
  running too: their simulations and evaluations are killed, their directories kept as they
  are, and each is ended as `interrupted`, in number order.
- **Each trial is kept once and told once.** The ledger holds how a trial ended before the
  strategy hears of it; a strategy that fails as it is told stops the study, with the trial
  kept, and is told nothing more in that session; the next session makes the strategy anew
  from the ledger (or from the state it committed, telling it again only the call it did not
  commit).

**Reproducibility.** A grid proposes the same candidates whatever N. With Optuna and one worker
(or inline), a seed proposes the same candidates as ever. With more, what the sampler proposes
depends on which trials have ended when it is asked, so two runs of one seed take different
paths; and the trials still running when the tenth completes were proposed at random too, so up
to N - 1 more than with one worker. Each trial still records its candidate, what its strategy
noted of it (Optuna's session seed, the grid's point) and its record, and the records of a
candidate are the same whatever N: the simulation seed is each sample's own.

**Stages made once.** A trial does not run a stage again whose output a stage with the same
signature made already, in this session or in an earlier trial of the study (a resume reuses the
study's own trials, at every level of a nested one), or in the runs and studies `--reuse DIR`
names (repeatable; a directory is searched for runs at any depth): a study that
varies only the reconstruction, or only evaluators' settings, simulates once. The trial's record
says where the reused output comes from ([reuse](execution.md#stages-made-once-reuse)). Neither
the reuse nor `--reuse` is part of the study: a reused stage is the stage that would have run.

## The study directory

```text
runs/cld-ecal-study/
├── study.json        what the study is made with, written once (k4opt.study/1)
├── trials.jsonl      the ledger: every trial and how it ended, one event per line
├── .lock             while a process works on the study: its host, process and start time
├── strategy/         the state a strategy of one's own committed last, private (its own state)
├── trial-000000/     what k4opt evaluate writes: geometry/, samples/, each task in its attempts/
│   └── summary.json  the record; "run": {"study": <study id>, "trial": 0}
└── trial-000001/ ...
```

Nothing in a trial directory is ever rewritten or reused, and nothing is deleted: every trial
keeps its geometry and its EDM4hep file.

`study.json` holds:

- the study's `id`, creation time and `name` (`<study name>-<8 hex>`, its whole id for a study
  below the top);
- the problem's path, its workspace root, the files it was composed of, and its normalized
  definition;
- `optimization`: the study's configuration, the values it holds (defaults included), its
  objectives and constraints, each level's parameters with their search domains and, below the
  top, the level's budget and objective; `sources`, each file the study and its problem were
  composed of, by its name in its workspace, with its size and SHA-256; `workspaces`, where the
  study's and the problem's roots are (locations, never compared);
- the path, size and SHA-256 of every file the problem names, by where it names it
  (`samples.<sample>.<stage>.file`, `samples.<sample>.simulation.<option>` for a file a ddsim
  option names);
- `implementations`: the evaluator of each binding of the problem, by binding (bindings that
  share a class repeat its entry): the name and version it declares, its `class`, the stage it
  reads, its source identity, declared metrics and declared artifacts and roles; two classes that
  declare the same name and version stay two entries;
- the compact file, source root and fingerprint of the unmodified geometry, and the path and
  SHA-256 of each file its external references read (`${DD4hepINSTALL}/...`, `${K4GEO}/...`,
  absolute paths);
- `edits`, if a parameter sets values in files of a stage: where each lies, as the session found
  it ([execution](execution.md#values-in-files-of-a-stage));
- `KEY4HEP_STACK` and `K4GEO`;
- `programs`: each program of the stack a stage that runs starts (`ddsim`, `k4run`; not that of
  a stage given as a file), as the executable the session found on `PATH` when it opened, where
  its links lead, with its size and SHA-256, and the `interpreter` its `#!` line names as `PATH`
  found it (`null` for a program that is no script); `null` for a program not found;
- `software`: what it runs on, the build of the stack, the system and the SHA-256 of every
  variable not known to be irrelevant, with their `id` ([software](software.md));
- k4opt's version, the SHA-256 of its code and its git checkout;
- the `identity` digest;
- `scope`: what the study searches (`searched`, the parameters its strategy proposes), the
  values it `fixed` for every trial, the `level` and `replicate` of its trials' records, and the
  trial of another study it was started for (`parent`; [nested studies](#nested-studies));
- `strategy`: what proposes its candidates. For `optuna`, its version, the sampler with its
  seed and settings, and the searched parameters' distributions; for `grid`, the values of each
  parameter it searches, and how many points its grid has; for a strategy of one's own, its
  class, source, settings, files and seed. It is the one the strategy of its level
  (`optimization`, each level's `strategy`) gives the study, with the study's own seed.

Combined objectives use `binding/stage/metric` without a sample prefix. Two combined bindings
reporting the same metric have separate objective columns. `study show` and `study trial`
include the role wiring. Changing sample properties, role wiring or declared role requirements
refuses resume, just as changing evaluator settings does. A failed or invalid upstream input
blocks the combined evaluation; when an objective or constraint reads it, the candidate is
`failed` or `invalid`, with no partial objective vector.

`study.json` is one of three representations of a study. `StudySpec` is what a run uses, with
where its problem, its workspaces and its files are; `study.json` records the study's definition
and identity, as a resume compares them (without titles), and where it was made; the
[JSON form](#export-formats), what a publication holds, is `study.json` without any location:
no path of the problem, its files or its implementations, no workspace, and each source by its
name in its workspace.

## Nested studies

A nested study is for when the best setting of some parameters depends on others. For each ECAL
cell size, say, the reconstruction is tuned anew, and the cell sizes are then compared each at
its best ([`studies/cld-pi0-nested.yaml`](../examples/workspace/studies/cld-pi0-nested.yaml)):

```yaml
optimization:
  parameters:
    ecal_cell_size: {range: [2.5, 10.0]}     # the top level searches these
  objectives: [...]
  strategy: {name: optuna, seed: 42}
  trials: 8
  inner:                                      # for each of its trials, a study of these:
    parameters:
      ecal_mip_threshold: {values: [0.1, 0.5, 1.0, 2.0, 4.0]}
    objective: pi0.resolved                   # what picks its best trial
    strategy: {name: grid}                    # every threshold: no trials needed
```

Each searched parameter is listed in the `parameters` of exactly one level, with its domain.
`inner` holds the next level down, and may hold another `inner` in turn. Without `inner`, the
study is flat: one level searches its parameters.

| Key | Where | Meaning |
| --- | --- | --- |
| `parameters` | every level | The parameters the level searches, each in its domain; the levels above fix theirs. |
| `trials` | every level; required below the top, but for a grid | How many trials each study of the level runs before its best is chosen. It changes what the level above measures (the best of 20 is not the best of 200), so it is part of the study's configuration. A grid without it runs every point; with it, at most so many. The top level's is the run's total, which `--trials` overrides. |
| `objective` | inner levels | Picks the best (feasible) trial of each study of the level: an objective of the study, by its metric or its label, or any metric an evaluator of the problem measures, as a mapping with `sample`, `evaluator`, `stage`, `metric` and `direction`, as an objective has. It may be left out when the study has one objective, which then picks. |
| `strategy` | every level | What proposes the candidates of the studies of the level ([below](#each-level-its-strategy)); left out, the level above's. |

### Each level its strategy

Each level states its strategy, or takes the one of the level above it whole: its name or
implementation, its settings and its seed. A strategy a level states replaces the one above
entirely: settings of two strategies are never merged. Levels differ in cost and in what they
search, so they may well want different methods: Optuna for a geometry, each candidate of which
is a Geant4 simulation, and a grid for the reconstruction settings, each of which reconstructs
the same simulated events again. Any combination works, a strategy of your own at any level
included, and `k4opt explain` names each level's strategy and budget:

```text
grid of level 1: 5 points: ecal_mip_threshold 0.1, 0.5, 1.0, 2.0, 4.0
For each ECAL cell size (8 trials of optuna, seed 42):
  tune Pandora ECAL hit threshold: grid of 5 points maximizing π⁰ photons resolved
```

Each study of a level, one for each trial of the level above, runs an instance of the level's
strategy of its own, made for it with its own context: its parameters and domains, the values the
levels above give it, its criteria, its id and its seed. Its seed is derived from the level's and
the trial numbers that lead to it from the top (`scope.path`), so that no two studies of a run
draw the same random numbers, and the same study file and seeds give the same seeds again; a level
that inherits Optuna from the one above seeds each of its studies from the parent's seed and the
trial's number. A strategy never learns how the level below chose its candidate: it proposes its
own parameters and is told how its trial ended, the selected candidate's record on new events.

`study.json` records each level's strategy under `optimization` (its kind and its method:
Optuna's version, sampler and seed; a strategy of your own's class, source, settings, files and
seed; and whether its seed was `drawn` and its declaration `inherited`), the same in every study
of the tree, and each study its own under `strategy`. A resume compares each level's method, not
how it was stated: a seed left out is the one recorded, stating the inherited strategy anew is the
same, and another kind, Optuna version, class, source, settings, file or seed at any level refuses
it before anything runs. A reader checks that each study ran the strategy its level gives it,
without Optuna or the strategy's code.

**What judges a candidate at each level.** The top level is judged by the study's `objectives`
(one or several: a Pareto front) and `constraints`; an inner level by its `objective` and the
study's `constraints`. A metric only an inner level names stays out of the top level's front:
tune the tracking for its efficiency, say, and compare detectors on their sensitivity and cost.
Every evaluation measures whatever any level names of it; which evaluations are required (decide
the candidate's status) follows from the level's own criteria.

**What runs at each level.** At the top, every evaluation runs, and those its criteria do not read
are diagnostics, recorded but deciding nothing. At a level below, only what its criteria and the
evaluators marked `required: true` read runs, with the stages they read: its studies run many
trials each, and an expensive analysis only the top level reads would otherwise run in every one
of them. In the ECAL study, say, the readout cost only the top level compares is not computed in
the inner trials, while the reconstruction the threshold reaches is, in each of them, on a
simulation made once per geometry, every other trial reusing it. An evaluation runs as a whole:
one that measures both a cheap metric an inner level reads and an expensive one only the top
reads runs whole at the inner level too, so split such work into two evaluators to keep the
expensive part at the top.

**New events.** The best trial of each inner study is evaluated once more on new events (another
replicate of each stage's seed, [above](#statistics-events-and-seed)) before its level above is
told it, since the best of many trials on the same events looks better than it is. So every
sample must make its events itself, from random numbers k4opt seeds: a problem with a stage
given as a `file` (HepMC generation, a given simulation) is refused for a study with `inner`
levels, since another seed of the same generated or simulated events is no new physics events.
Every reconstruction draws its own random numbers from a seed of the study's
([k4run](k4run.md#random-numbers)), so on the new events they are new too. The statistics are the
study's at every level: the inner trials, and the trial each selects evaluated again, are
evaluated on as many events of each sample.

**One methodology among others.** A hierarchy of levels, each tuning its own parameters for the
level above, is one way of searching a problem that k4opt supports, not an assumption the rest of
k4opt makes: a problem knows nothing of levels, a flat study has one, and a strategy may search
all parameters at once, or in another order, without a change to the problem or to how a
candidate is evaluated and recorded. The strategy of a level changes how candidates are proposed,
never how one is evaluated: the stages of a candidate, their signatures and their reuse are the
same whatever searches it.

The study runs as a tree of studies, in one session, with the same `k4opt optimize` (the top
level's total is the run's). For each trial of a level, a study of the level below searches its
parameters with the trial's values fixed, with the strategy of its level, seeded for it. Once it
ran its `trials` (a grid without them: every point), or its strategy is exhausted, its best
feasible trial by its `objective` (the
lowest number among equals) is *selected*, and that candidate is evaluated once more, on new events
(its seeds derived: [replicate](execution.md#k4opt-evaluate) = the levels below), for the level's
own criteria. That record is the trial's: its objectives and limits are judged on those new events,
so a selection that is infeasible there makes the trial infeasible.

```text
runs/nested/
├── study.json, trials.jsonl
├── trial-000002/summary.json      trial 2's record: the selected candidate, on new events
└── inner/
    └── trial-000002/              the study trial 2 stands for, laid out as any study
        ├── study.json             scope: level 1, the values of the level above, parent
        ├── trials.jsonl           its own ledger
        └── trial-000007/summary.json
```

- A study whose level below has **no feasible trial** leaves its trial `unscored`: no record and
  no value, the strategy told so, and its message says why (`no feasible trial among 20: 3
  invalid, 17 infeasible`).
- The trials of all open studies run side by side on the session's workers
  ([`--workers`](#trials-at-once---workers)): a study of the level below is asked first, a new trial
  of the level above only when no open study has a candidate. Their stages are reused as any
  stages are: a geometry the trials of a study share is simulated once. A study of a level below
  whose trials share a stage (one none of the parameters it or a level below searches reaches,
  for any of those levels' evaluations) asks for one trial first, and for the others once that
  ended: they would only wait for the shared stage, taking places among the N trials under way
  that other studies could use, and would be proposed knowing nothing. Meanwhile the workers go
  to the other studies, so the geometries of as many top trials as there are workers are
  simulated at once; a worker nothing else would use takes a further trial of a study held back
  all the same. A resumed study is held back again until one of its new trials ended (what its
  trials share may be gone). This decides when trials are proposed, so it changes what a
  learning strategy proposes, never how a candidate is evaluated.
- **Interrupted** at any point, the run goes on with `--resume`, from what is stored. Before
  anything new runs, it reads the tree as `load_results` does, and refuses one that does not hold
  up. A trial of a level above stays running, its study of the level below is resumed (a
  resume to as many trials as the top study has adds no new trial of the top), its selection is
  made or checked again, and a selection that no longer is the
  study's best stops the run. What an interrupted evaluation of the new events left in a trial
  directory stays there: the new evaluation runs each task in a new
  [attempt](execution.md#attempts) beside it, and its record names those alone. A study of a level
  below is resumed
  through its top study alone, whose lock covers the tree.
- `load_results` reads the tree: `trial.inner` is the study of the level below, `trial.selected` the
  trial chosen and the values it adds, each link checked (the study was started for this trial,
  with its values and the strategy its level gives it, seeded for its path; it ran all its
  trials or its strategy
  was exhausted, the selected trial is its
  best by its records, and the
  trial's candidate is those values with that trial's). The JSON form holds the
  inner studies. `k4opt study show` lists them; `k4opt study show DIR/inner/trial-000002` shows one.

The new events keep a level from being judged by the luck of its own tuning, but the top level
still chooses among its values: the best of them is optimistic in turn. `k4opt evaluate --replicate
N` of the winner (`N` above the number of inner levels) gives an independent check.

## Resuming a study

`k4opt optimize STUDY --resume --output DIR [--trials N]` goes on with the study in `DIR` until
it has `N` trials in all (the study file's `trials` without `--trials`), every trial number
counting, interrupted ones too: a resume to as many as it has only finishes what an interrupted
session left. A study resumes only with what it was made with, compared by content and never by
location. Moving the workspace, the problem directory, an evaluator file, the k4geo tree or the
study directory itself is fine: a trial's record names the files of its run directory relative
to it ([Artifacts and the files of a run](evaluation.md#artifacts-and-the-files-of-a-run)).

| Part | Compared: must be equal | Recorded only |
| --- | --- | --- |
| problem | its definition (parameters with their types, choices, defaults and targets, samples, bindings and settings), but not its `name` or titles | the path of the file, its workspace root and the files it was composed of |
| study | its statistics (`statistics`: the seed and the events of each sample, part of the identity); its configuration: the values held (defaults included), the objectives and constraints with their scales, each level's parameters with their domains and, below the top, its budget and objective; not its titles, nor the top's total | the files it was composed of, its workspace root |
| files the problem names | size and SHA-256 of each | their paths |
| evaluators | the implementation of each binding: its `class`, the name and version it declares, SHA-256 of the source file (one without a hash, or whose hash is not known to be of the code that runs, `executed: false`, cannot make a study) and of the modules it imports from beside it (`helpers`), the metrics it declares with their units and the artifacts it declares (read from its class, where an evaluator declares them) | path, the reference it was loaded by, whether the bytes were `executed`, the git revision (a change warns) |
| geometry | the fingerprint of the unmodified geometry, which covers every reachable file below its root, the attribute each geometry target of the parameters resolves to (its file below the root, locator, attribute and unmodified value; every trial's record must change exactly those) and the SHA-256 of each file its external references read (`null` for one that names no file) | compact path, source root, the paths the external references resolve to, `K4GEO` |
| values in files of a stage | where each value a parameter sets in a file of a stage lies (`edits`: parameter, sample, stage, file relative to the directory, expression, location, attribute, line, value; every trial's record must set exactly those); the files themselves are among the files the problem names | |
| software | its `id` (the build of the stack, the system and every variable not known to be irrelevant: [software](software.md)), its build and its system; every trial's record must have run on the same | `KEY4HEP_STACK` |
| programs | each program the stages run (`ddsim`, `k4run`): the path of its executable, where its links lead (a release of the stack is told apart by its path), its size and SHA-256, and its interpreter; every trial's record must have run the same | |
| k4opt | the SHA-256 of its code | version, git commit |
| strategy | each level's method (`optimization`): its kind; for Optuna, its exact version, the sampler and its settings and the level's seed; for one of your own, its class, source, settings, files and seed; and the study's own (`strategy`): for Optuna also the distributions, for the grid its values and points, and that it is the one the study's ledger committed to when the study was made | whether a level's seed was drawn and its strategy inherited; the revision of a strategy of your own's checkout (a warning) |

The `identity` digest covers the compared column only, but for the programs, which are compared
apart, so that a refusal names the program that differs. Both
ddsim and k4run are Python scripts: the same script with another `PYTHONPATH` (a local build
layered over the release) runs other code, so any difference in the software refuses a resume,
naming the variable or the build. **Resume a study the way it was started**: a login shell and a
bare service unit differ in dozens of variables, and each refusal names them. A resume is refused,
with what changed, for any difference in it. It is also refused for a study file whose strategy
of any level is not the recorded one: it must name the same strategy (`optuna` when the top names
none, the level above's when a level below names none) and give the same settings and seed; a seed
it leaves out is the one recorded, drawn or given, and a grid's values are its domains, compared
with them. It is refused for a recorded strategy
(sampler, seed, startup trials, distributions; a grid's values; the class, source, settings and
files of one of its own) other than the one this k4opt would run the study with, and for a
directory that holds no `study.json`; using a study directory without `--resume` is refused too.
So changing a domain, an objective, a constraint or a held value makes another study: run it
into another directory, where it reuses the first one's stages with `--reuse`.

A changed Optuna version (for a study of its strategy) and changed k4opt code have no override:
install the recorded Optuna version, and run a long campaign from a k4opt checkout of its own.
A resume only warns when an evaluator's git checkout is at another commit or has other
uncommitted changes: the evaluator's file and the modules it imports are unchanged (a change of
either refuses the resume), but other files beside them, such as data it reads, may not be.

Within a session, the files the problem names, the files the geometry's external references
read, `KEY4HEP_STACK`, `K4GEO`, the software, the programs and k4opt's code are checked before each
candidate and again after it ran, before its record is written; the geometry's own files are checked by its
materialization. A change while a candidate runs leaves its directory without a
`summary.json`, and the trial stops the study.

**Seeds.** With Optuna, each session samples with a seed derived from the study's seed (its
level's, derived for it: [each level its strategy](#each-level-its-strategy)) and the number of
trials already in the study. Otherwise a resumed session would replay the first
session's random proposals (with Optuna, the same seed repeats them). What this does not
guarantee:

- TPE can still propose an earlier candidate, which is likely for integer and categorical
  parameters. It is evaluated again as a new trial with a record of its own, which spends
  budget but corrupts nothing, since the simulation seed repeats its result;
- an interrupted study does not follow the path an uninterrupted one would have taken.

Each trial records the seed of its session, and the same history, seed and Optuna version give
the same proposals again. A grid needs no seed: it goes on from its next point.

## Interruptions, the lock and recovery

**Ctrl-C and SIGTERM** (`systemctl --user stop`, a batch system ending a job) stop the study
cleanly. Each running trial is `interrupted`, or is kept with its record if one was published
just before (the strategy is told of them by the next session, not this one); ddsim is killed, with any process it started, and so are the worker processes; the
lock is removed; the command exits 1 and says how to resume. A study killed outright (SIGKILL)
takes its worker processes with it (Linux), and a resume ends the trials it left running.
Wherever an interruption falls, even within a write to the ledger, the study stays readable and
resumable: each trial reads as what it ended as, or as `running` until a resume ends it.

**The lock.** `.lock` is created exclusively when a process starts working on a study, and
removed when it ends, so two processes never work on one study. A lock that a killed process
(SIGKILL, a crashed node) left behind is never taken over. The error names its host, process
and start time and, on the same host, whether that process still runs. Once nothing works on
the study any more, remove the file named and resume.

**Recovery.** Under the lock, before anything is written, a resume reads every trial of the
study as `load_results` reads it, and refuses a study that does not hold up: a record that is
gone or was changed (other bytes than its ledger names), one not made for its trial, a ledger
that does not hold together (below), or a `trial-*` directory that no trial names. Then it
begins its session in the ledger and ends the trials a session left running:

- a trial without a directory, or whose directory has no `summary.json`, is `interrupted`; its
  directory is left as it is and never rerun or reused;
- a trial with a `summary.json` is kept with that record, after the same checks as a live one;
  a record that does not hold up makes the resume refuse.

A study whose setup a killed process cut short, before its ledger was made, is set up by the
resume. Recovered trials are printed first, marked `(recovered)`; they count toward the study's
total, as every trial does, and interrupted trials are not retried automatically (a grid's
interrupted point is spent). Only then is the strategy told every trial as it now stands. A
strategy that [keeps a state of its own](#a-strategy-that-keeps-a-state-of-its-own-checkpoint-and-restore)
is made and given the state it committed last before the session writes anything, and told only
what came after it; one whose state is gone or changed refuses the resume, changing nothing.

## How a study is kept: the ledger and its strategy

A study owns its trials; its strategy only proposes.

| | Owned by | Kept |
| --- | --- | --- |
| what a study is made with, its scope, its strategy's settings | the study | `study.json`, written once |
| which trials there are, what was proposed for each, how each ended, which trial of a level below each selected | the study | its ledger, `trials.jsonl` |
| what each trial measured: candidate, assessment, provenance, diagnostics | the evaluation | `trial-NNNNNN/summary.json`, named in the ledger by id and SHA-256 |
| what a strategy learnt (Optuna's model of the trials) | the strategy | nothing on disk: made anew from the ledger whenever the study opens |
| the state a strategy of one's own keeps (`checkpoint`) | the strategy | `strategy/<sha256>.json`, private, named by the ledger line that committed it; only the last |
| the outputs a trial's stages made, and where reused ones come from | the evaluation | the trial's directory and record |

**The ledger** is `trials.jsonl` in the study directory, one JSON object per line, each an
*event* numbered by `seq`: `study` (the first line, naming the study and committing to the
strategy it was made with by the SHA-256 of what `study.json` records under `strategy`; a study
whose `study.json` records another one is refused, read back or resumed; and `states`, whether
that strategy keeps a state of its own), `session` (a session
opened the study), `proposed` (trial `N` with the values its strategy proposed, checked, and
what the strategy noted of them), `malformed` (a proposal that is no candidate, with the values
it gave, as given, and why),
`selected` (the trial of the study below that a trial selected), one ending of a trial
(`recorded` with the status, id and SHA-256 of its record; `rejected`, by what and why;
`unscored`; `interrupted`; `error`, why), `exhausted` (the strategy has nothing more to
propose, kept as soon as it says so: right after its last proposal, or when asked for one) and
`state` (the state a strategy that keeps one has once it took what it was told). The strategy's
decisions, `proposed`, `malformed` and `exhausted`, each name the state it decided in by its
SHA-256 (`state`), or hold `null` for a strategy that keeps none; the last line that names a state
is the one a resume gives it. Only the process that holds the lock writes it, only by appending a whole line, synced
to disk before anything else happens, and every event is checked as a reader checks it before it
is written. A line is written once it ends in a newline: a line a killed process cut short is
the last one and was never written, so a reader leaves it out and the next session removes it.
A write that fails may or may not have reached the disk, so nothing more is written after it:
the next session settles what was being written from what is on disk. A trial a later session
ends is `recovered`. Trials are numbered from 0, in order, and the `seq` of a trial's proposal
and of its ending say in which order trials were proposed and ended, which their numbers do not
when several run at once; a trial is proposed once and ends once; a ledger that holds anything else (a line that is not the next event, a trial ended
twice, a gap, another study's first line) is refused, by `load_results` and by a resume alike.

**The order of writes.** A trial goes through these steps, each of which an interruption can be
the last:

1. the strategy proposes (nothing is kept); a strategy that keeps a state has it written and
   synced;
2. the ledger keeps the proposal, checked, with the state it was made in: the trial is running;
   the strategy is told it was kept, and commits the state it then has;
3. the candidate is evaluated into its directory;
4. its `summary.json` is published, whole;
5. the record is read back and checked, and the ledger keeps the trial with it;
6. the strategy is told how it ended, and commits the state it then has.

Stopped after 1, the next session proposes again; after 2 or 3, the trial is `interrupted`;
after 4, the next session keeps it with its record as a live one would have been kept; after 5
or 6, it is kept, and the next session's strategy learns it from the ledger. No trial is lost,
kept twice, or told a value its record does not hold, and no strategy is told what the ledger
does not hold: a strategy keeps nothing of its own to fall out of step with the ledger, and the
state one of its own keeps is what the ledger committed, never ahead of it. A
strategy that fails as it is told (6) stops the study with the trial kept, and is told nothing
more until a resume makes it again; a nested trial's
selection is kept before its selected candidate is evaluated again, and checked again on every
resume.

**The strategy boundary.** A strategy is asked for a proposal for trial `N` when the study has a
slot for it and answers with values for the parameters the study searches (and a small note,
recorded with the trial), with *waiting* (nothing until a trial under way ended) or with
*exhausted*, and may say after each proposal whether it is exhausted. It is told each proposal
the ledger kept (*proposed*: the values as the ledger holds them, also those of a malformed one)
and how each trial ended (*tell*): the trial's status, and for a valid one its objective values,
the normalized margin of each limit and its feasibility, all from the checked record, the trial
as `load_results` reads it back, and where the record is. When a study opens, a replay-only
strategy is made anew and told every proposal and ending the ledger holds, in the order they were
written (by `seq`): the very calls a strategy that ran all along got, also when trials ended in
another order than their numbers; one that keeps a state of its own is given the state it
committed last and told only the events after it. A proposal the ledger cannot keep as given (no proposal at all, values or a
note that are no plain JSON object, more than 64 KiB of them, or something that looks like a
credential) is no trial: it stops the study, and `--resume` goes on. A strategy executes nothing,
changes no objective or limit, and keeps no trial; k4opt checks every proposal against the
parameters' domains before anything is made of it.

## Inspecting and exporting a study

`k4opt study` reads a study back as its ledger and records hold it. Nothing is evaluated,
created, locked, recovered or written, so it can read a study while a session works on it, a
copy of the study directory, or a study long after it ran: the problem file, the evaluators, the
geometry, the Key4hep stack and the strategy it was made with (Optuna, too) need not exist any
more. What the study optimizes comes from `study.json`, which trials there are and how each
ended from its ledger, and every value from the trials' `summary.json`.

```bash
k4opt study show runs/cld-ecal-study
k4opt study trial runs/cld-ecal-study 12
k4opt study export runs/cld-ecal-study --format csv --output results.csv
k4opt study export runs/cld-ecal-study --format json --output results.json
```

`show` prints what the study optimizes, how its trials ended, and the trials on the Pareto front
with their values to 6 significant digits (the values here are illustrative). It names no single
"best" trial: with several objectives, the front is the answer.

```text
study:      cld-ecal-granularity-3f9c2a1b, created 2026-10-30T12:00:00+00:00
id:         3f9c2a1b-5d0e-4f43-9a52-77c1d2e0b6a4
directory:  /home/me/runs/cld-ecal-study
strategy:   optuna 5.0.0, TPESampler, seed 42
parameters: ecal_cell_size  continuous [2.5, 20.0] mm  (geometry constants.ECal_cell_size)
objectives: gamma_10gev/calo.photon/simulation/ecal_barrel.angular_residual  minimize  (mrad)
            gamma_10gev/calo.photon/simulation/ecal_barrel.fired_cells  minimize  (1)
limits:     none
trials:     30: 28 valid (28 feasible, 0 infeasible), 1 invalid, 1 failed
pareto:     0, 4, 7
            trial 0:  ecal_cell_size=9.79789 mm  gamma_10gev/calo.photon/simulation/ecal_barrel.angular_residual=0.948 mrad  gamma_10gev/calo.photon/simulation/ecal_barrel.fired_cells=227 1
            ...
```

`trial` prints one trial, chosen by its number, with every value as recorded: its status, its
candidate with units, each objective with its uncertainty and unit, each limit with the value it
judges, its bound, its margin and whether it is satisfied, the wall-clock time of the whole
evaluation and of each stage that ran, its record (path, id, SHA-256), the message of an
invalid, failed or error trial, and each diagnostic that did not succeed, with its status and
message. Every text from the study (names, units, paths, ids, messages)
is shown with its control characters escaped (`\x1b`), so neither a colored log in a message
nor anything else a study holds can change the terminal. Times are those the record
holds; nothing is estimated.

| The trial | Status | What is shown |
| --- | --- | --- |
| a valid record, every limit satisfied | `valid`, feasible | objectives, limits with margins |
| a valid record, a limit violated | `valid`, infeasible | the same; never on the front |
| an invalid or failed record | `invalid`, `failed` | no objective values; limits not assessed; its message |
| rejected by an evaluator's `check` | `rejected` | nothing measured, no record; the evaluation that rejected it and why |
| a proposal that is no candidate of the study | `malformed` | nothing measured, no record; why, and the values the study fixes |
| ended without a record | `interrupted` | nothing measured |
| stopped the study | `error` | nothing measured; why it stopped. A record it may have left is not read |
| running in the ledger | `running` | nothing measured or checked; a record already on disk is not read: the study has not kept it yet, a resume will |

A running trial is being evaluated, or was left by a session that was killed; the resume closes
it. Counts cover every trial of the study, from all its sessions, recovered ones included.

**What is checked.** `study.json` must be `k4opt.study/1`, and its identity digest that of its
parts, so an edited problem definition is refused. Its ledger must be the study's and hold
together ([the ledger](#how-a-study-is-kept-the-ledger-and-its-strategy)): every trial proposed
once, in order, with values of the parameters the study searches, each in its domain, ended once.
Every trial the ledger keeps with a record must still have it, with the bytes whose SHA-256 the
ledger names and the id it names, made for this trial of this study with its candidate,
evaluators, software, k4opt code and files, with the status the ledger holds, and its assessment
must recompute from its raw measurements
([`CheckedRecord.from_summary`](record.md#assessment-objectives-limits-and-feasibility)). A
rejection must be by a task that can reject, and nothing of a rejected or malformed candidate may
exist. A record that is missing or does not hold up, a ledger that does not hold together, or a
study that was never set up makes the read fail, with the trial and file named: nothing is
skipped, repaired or recomputed with other code. A read checks the records, not the files they
name: it never opens a trial's events, artifacts or geometry, so it says that each record is the
one the ledger names and holds up, not that those files still exist or still hold what the
record says they held. A `trial-*` directory that no trial names is a warning. Warnings go to
stderr.

**The Pareto front** holds the feasible valid trials that no other one dominates: at least as
good in every objective, in its direction, and better in one. Trials with equal values all stay.
The recorded values are compared and their uncertainties play no part, so the front is the one
Optuna would report for the trials, whatever proposed them.

**The ledger is only read.** A line a session is writing as the study is read, not yet whole,
is not read; nothing is locked or written.

### Export formats

`export` writes the data alone: to standard output, or to `--output FILE`. The file must be new
(an existing one is never replaced) and outside the study directory (refused there, also through
a symlink); it is written whole, so a failure leaves no partial file. The same study gives the
same bytes every time. Values are as recorded: a missing value is empty in CSV and `null` in
JSON, never 0 or NaN, and a float keeps all its digits.

**CSV**: one row per trial, by number, with columns that only the study and its problem decide:

| Column | Holds |
| --- | --- |
| `study` | the study's id |
| `trial` | the trial's number |
| `status` | `valid`, `invalid`, `failed`, `rejected`, `malformed`, `unscored`, `interrupted`, `error` or `running` |
| `feasible` | `true` or `false` for a valid trial, empty otherwise |
| `pareto`, `recovered` | `true` for a trial on the front, for one a resume finished |
| `parameter:<reference>` | the candidate's value (its unit is the problem's) |
| `objective:<sample>/<evaluator>/<stage>/<metric>`, `…:unit`, `…:uncertainty` | the measured value, its unit, its uncertainty (without `<sample>/` for an evaluator of the candidate) |
| `limit:<sample>/<evaluator>/<stage>/<metric>:<bound>:value`, `…:margin`, `…:normalized`, `…:satisfied` | the value judged, its margin (zero or below when satisfied), the margin in units of the constraint's scale (what the strategy was told), the verdict |
| `elapsed_seconds`, `stage:<sample>/<stage>:elapsed_seconds` | the recorded wall-clock time of the evaluation, and of each stage of each sample that ran (`stage:gamma_10gev/simulation:elapsed_seconds`) |
| `record`, `record_sha256`, `record_path` | the record's id, SHA-256 and path in the study |
| `message` | why the trial is invalid, failed or an error |
| `diagnostics` | how many of its diagnostics did not succeed; empty without a record |

The columns are those the study and its problem decide; what else the evaluators measured,
which their code decides, is in the JSON export (each trial's `tasks`).

In a column name, a `%`, `/`, `:` or control character within a name from the problem (a
parameter reference, a stage or metric name) is percent-escaped (`%25`, `%2F`, `%3A`, `%1B`), so
each column names one thing and the header holds nothing a terminal would run:
`objective:e/analysis/count%3Aunit` is the value of the metric `count:unit` of the evaluator
`e`, and `objective:e/analysis/count:unit` the unit of `count`. Split such a name at its `/`
and unescape each part (`urllib.parse.unquote`) to get the sample (when there are four parts),
evaluator, stage and metric back; the last two are always stage and metric.
Booleans are `true` and `false`; control characters in text are escaped (`\x1b`), tab and
newline kept in quoted cells. The CSV cannot tell a categorical `""` or `"1"` from an empty cell
or the number 1: the JSON export is the typed one.

**JSON** (`k4opt.study-results/1`): the whole study, typed, and without any location, so it can
leave the machine: what a [publication](publication.md) holds is exactly these bytes. `study` is
`study.json` without its locations: the problem file's path, the paths of the files it names, of
the evaluators' files and of the files the geometry's external references resolve to, the
geometry's source root, `K4GEO`, the paths of the programs of the stack and of their interpreters
(each kept by size and SHA-256) are left out, and so is anything else not on the list in
`k4opt/optimization/_study.py` (`PORTABLE`). Locations are no part of a study's identity, so its
`identity` digest still holds. The study directory and the read warnings are not part of it
either (warnings go to stderr).

```json
{
  "format": "k4opt.study-results/1",
  "study": {"schema": "k4opt.study/1", "id": "3f9c2a1b-...", "name": "cld-ecal-granularity-3f9c2a1b", "problem": {"definition": {}}, "strategy": {}},
  "outcomes": {"feasible": 28, "infeasible": 0, "invalid": 1, "failed": 1, "rejected": 0, "malformed": 0, "unscored": 0, "interrupted": 0, "error": 0, "running": 0},
  "exhausted": false,
  "pareto": [0, 4, 7],
  "trials": [
    {
      "number": 0,
      "status": "valid",
      "outcome": "feasible",
      "recovered": false,
      "candidate": {"ecal_cell_size": 9.797885082295046},
      "assessment": {"feasible": true, "objectives": [], "limits": []},
      "elapsed_seconds": 291.3,
      "message": null,
      "tasks": {
        "geometry": {"status": "done", "required": true, "message": null, "elapsed_seconds": 2.1, "peak_memory_bytes": {"process": 210000000, "program": null}, "reused": false, "measurements": []},
        "gamma_10gev/simulation": {"status": "done", "required": true, "message": null, "elapsed_seconds": 280.2, "peak_memory_bytes": {"process": 95000000, "program": 1400000000}, "reused": false, "measurements": []},
        "gamma_10gev/calo.photon": {"status": "valid", "required": true, "message": null, "elapsed_seconds": 6.0, "peak_memory_bytes": {"process": 180000000, "program": null}, "reused": false, "measurements": [{"stage": "simulation", "metric": "ecal_barrel.angular_residual", "value": 3.1, "unit": "mrad", "uncertainty": 0.06}]}
      },
      "record": {"id": "7a2aca36-...", "sha256": "a22d51..."},
      "pareto": true
    }
  ]
}
```

A trial's `assessment` is the one its `summary.json` holds (`null` without a record): each
objective as `stage`, `metric`, `value`, `unit` and `uncertainty`, and each limit as `stage`,
`metric`, `bound`, `limit`, `unit`, `value`, `uncertainty`, `margin`, `scale`, `normalized` and
`satisfied`. Its `tasks` are those of the record, by label (in plan order; a reader may give them
in any order): each with its `status`, whether it is `required` (a diagnostic is not), its
`message`, its recorded `elapsed_seconds` and `peak_memory_bytes`, whether it `reused` another
stage's output, and an evaluation's own `measurements`, whatever its status: every metric it
returned, not only those the objectives and constraints name, also of an invalid or failed
evaluation. A trial without a record has none. `record` identifies the trial's `summary.json` by its id and SHA-256; the record
itself stays in the study directory, at `trial-NNNNNN/summary.json` (`NNNNNN` the trial's
number). A trial without a record holds the values the study fixes and those its strategy
proposed (none of a malformed proposal), and a trial with a record every parameter. `exhausted`
says whether the strategy had nothing more to propose. Messages are as the records and the
ledger hold them: an evaluator that writes a path into its message puts it into the export.

`StudyResults.from_dict` reads the JSON form back, without Optuna:

```python
import json
from pathlib import Path

from k4opt.optimization import StudyResults

study = StudyResults.from_dict(json.loads(Path("results.json").read_text()))
```

It checks what the form holds with the code that checks a record, and never more than a record is
checked, so that whatever `load_results` reads back also reads back from its JSON form. What does
not hold up raises `OptimizationError`.

| Checked | `load_results` (the records) | `StudyResults.from_dict` (the JSON form) |
| --- | --- | --- |
| the identity digest of `study.json`, its strategy and build | yes | yes |
| each record is the one the ledger names (id, SHA-256), made for this study and trial, with its stack, code and files | yes | no: the form holds no record, only its id and SHA-256 |
| the candidate: types, domains, fixed values | yes, and its key and configuration | yes |
| stage definitions, settings, collections, roles, signatures, file hashes, what each task reads, where a reused output came from | yes | no |
| the tasks are those of the plan of the trial's level, each `required` as the plan says; a reused one is a stage that is `done` | yes | yes (any order of their keys) |
| each task is `blocked` exactly when a task it reads did not succeed, by those, with that message | yes | yes |
| a diagnostic whose `check()` declined the candidate measured nothing | yes | no: the form holds no work directory |
| measurements: finite, each metric once, none of a blocked task, a stage or the geometry; declared units; a valid evaluation carries what the problem and the roles reading it need; constraint units | yes | yes, against the declarations `study.json` keeps |
| the trial's status and message, from its required tasks | yes | yes |
| the assessment, judged again from the measurements | yes | yes (a study's trials represent their candidates) |
| times and peak memories well formed, none of a blocked task, time 0 and no peak memory of a reused stage | yes | yes |
| outcome counts, Pareto front, the link to the study of each trial's level below | yes | yes |

So the JSON form holds together and is judged as k4opt judges, but only the study directory
shows that its measurements were made as they say; `load_results` checks each record in full before
any of it is exported.

## Python API

```python
from k4opt.optimization import load_study, optimize

study = load_study("examples/workspace/studies/cld-ecal-granularity.yaml")  # a StudySpec
study.problem, study.objectives, study.constraints, study.fixed, study.strategy
study.levels[0].parameters  # {"ecal_cell_size": Domain(range=(2.5, 20.0))}

report = optimize(
    study,  # or the study file's path
    "runs/cld-ecal-study",
    trials=30,  # the total; the study's own without it
    # implementations={"calo.photon": cls}: a class for a binding that names none
    workers=4,  # worker processes, tasks at once; "inline" by default
    warn=print,  # each warning
    progress=print,  # each TrialResult as its trial ends, the recovered ones of a resume first
)
report.pareto  # the trial numbers on the Pareto front of the feasible valid trials
report.trials  # each TrialResult, as load_results reads it back (below)
```

`load_study` reads a study file, composed in its workspace, with its problem (read, not
resolved: no Key4hep is needed), and imports nothing; `parse_study(data, root=...)` reads an
in-memory study document, whose references are relative to `root`, as a program that makes
studies does. `optimize` returns the study as
[`load_results`](#inspecting-and-exporting-a-study) would read it once its trials ended, and
gives `progress` each trial as that reads it: one interpretation of a trial, live and later.
`resume=True` continues a study with the strategy it was made with, which the study must state
again.

`optimize` raises `OptimizationError` (a `K4OptError`) when a study cannot start, resume or go
on, and `KeyboardInterrupt` after a clean stop on Ctrl-C or SIGTERM. Underneath it is an
[`EvaluationSession`](execution.md#evaluating-candidates-evaluationsession), which anything that
proposes candidates can drive the same way.

`load_results` reads a study back, as `k4opt study` does:

```python
from k4opt.optimization import load_results

study = load_results("runs/cld-ecal-study")
study.name, study.id, study.created, study.directory
study.problem  # the ProblemSpec of study.json: parameters (kind, choices, unit, default)
study.study  # the study as study.json records it: domains, objectives (direction), constraints
study.outcomes  # how many trials ended how: feasible, infeasible, invalid, failed, ...
study.pareto  # the numbers of the feasible valid trials on the Pareto front

trial = study.trial(12)  # by its number
trial.status, trial.outcome, trial.candidate, trial.message, trial.recovered
for m in trial.assessment.objectives:  # None for a trial without a valid result
    print(m.stage, m.metric, m.value, m.unit, m.uncertainty)
trial.assessment.limits  # each Limit: value, limit, margin, scale, normalized, satisfied
trial.measurements  # every measurement of its valid evaluations, by MetricRef
trial.measurement("gamma_10gev/calo.photon/simulation/ecal_barrel.fired_cells")  # or None
trial.tasks  # each task of its record, by label: status, time, memory, its own measurements
trial.elapsed_seconds, trial.stage_seconds  # recorded times, stages by label
trial.diagnostics  # the tasks that are not required and did not succeed
trial.record, trial.sha256, study.record_path(trial)  # the summary.json it was read from

data = study.to_dict()  # the JSON form, plain data without locations; study.to_json() as text
StudyResults.from_dict(data)  # read back, checked (above)
```

`StudyResults` and `TrialResult` are a snapshot: immutable, detached from the study directory,
and free of any strategy's types; `study.exhausted` says whether its strategy had nothing more to
propose; `study.document` is `study.json` as a read-only mapping (without its locations
for a study read from its JSON form, whose `directory` is `None`), and `study.scope` what it
searches, the values it fixes and the criteria its trials are judged by. `optimize` returns the
same. `load_results` raises `OptimizationError` for anything it cannot read or does not trust
(above), and needs no strategy: Optuna is needed only to run or resume a study of its strategy.

### Trade-offs against a reference trial: `trade_offs`

Of the trials on a front, which to choose is a matter of what one gives for what. `trade_offs`
asks the feasible trials of a study which meet a rule for each objective against a reference
trial:

```python
from k4opt.optimization import Rule, trade_offs

found = trade_offs(
    study,
    12,  # the reference trial: one with objective values
    [
        Rule("gamma_10gev/calo.photon/simulation/ecal_barrel.angular_residual", "worsen", 0.05),
        Rule("gamma_10gev/calo.photon/simulation/ecal_barrel.fired_cells", "improve", 0.10),
    ],
)
found.matches  # the feasible trials (but trial 12) at most 5 % worse and at least 10 % better
found.change[37]  # each objective of trial 37 less the reference's, in its unit
found.excludes  # how many trials each rule excludes: which is the hardest to meet
```

| Rule | Asks |
| --- | --- |
| `Rule(label, "improve", amount)` | better than the reference by at least `amount` |
| `Rule(label, "worsen", amount)` | worse by at most `amount` |
| `Rule(label, "keep")` | not worse |
| no rule | anything |

Better and worse follow each objective's direction. An amount is a share of the reference's
value (`0.05`: 5 %), or with `relative=False` in the objective's unit, which a reference value
of zero needs. By default a difference within the uncertainty of the two values (each trial's,
added in quadrature) counts as none: a trial must improve beyond its uncertainty to improve at
all, and worsening within it is no worsening, so that a trade-off is not decided by noise;
`within_uncertainty=False` compares the values as they are.

Adding the uncertainties in quadrature takes the two values to be independent. Trials may share
simulated events (those that vary only the reconstruction read the same file) or a random seed
(the study's), so their measurements can be correlated, and the uncertainty of their difference
(σ² = σ²<sub>A</sub> + σ²<sub>B</sub> − 2ρσ<sub>A</sub>σ<sub>B</sub>) can then be smaller
(ρ > 0) or larger (ρ < 0) than the sum says. The same seed need not give the same events either,
once a geometry changes how the simulation draws its random numbers. k4opt does not estimate the
correlation: the comparison is an approximation for looking through results, not a significance
test. It refuses (`OptimizationError`) a
reference without objective values, an objective the study does not have, two rules on one, and
a negative amount. It decides nothing of the study: it is a question asked of its results, which
the [dashboard](dashboard.md) asks in its Trade-offs tab.

## Not done

Retrying interrupted trials (an interrupted trial of a grid is not tried again: an inner grid
then selects among the points that ran), reusing the record of a candidate proposed twice, a
warm start from `k4opt evaluate` records, other Optuna samplers and sampler options (those that
keep state of their own, CMA-ES and NSGA-II, would keep it as a strategy of one's own does,
which TPE, made from the ledger alone, does not need), sharing a budget between levels,
conditional search spaces, inner levels with several objectives or
constraints of their own, letting the trials under way finish when a strategy fails, a
typed view of a record's
other measurements for a strategy, grids of evenly spaced points or of physical units, a characteristic `scale` per constraint, treating invalid candidates as
infeasible, trials on other machines (a batch system), overrides for changed software, comparing
studies, exporting an evaluator's other measurements (each row names its record, which holds
them), and a memory limit of k4opt's own. None of them is blocked by the design: records have
ids, the ledger names them, studies reference them, and neither the session nor the ledger
knows a strategy.
