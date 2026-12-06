# Evaluation contract

`k4opt.evaluation` defines how anything that measures a candidate (a simulation, a
reconstruction, an analysis, a cost model) talks to k4opt: **one evaluator, one request, one
result**. This is the contract only: it does not run anything, look an evaluator up by the name in
`problem.yaml` or persist results: candidates are evaluated by [execution](execution.md), whose
records [record](record.md) reads back. Example evaluators are in [evaluators.md](evaluators.md);
k4opt ships no evaluators of its own. An evaluator can be
written and tested without Key4hep and without a problem file.

## Writing an evaluator

```python
from k4opt.evaluation import Collection, Evaluator, Quantity


class CellCount(Evaluator):
    name = "demo.cell_count"  # counterpart of a name in the problem's evaluators
    version = "1"  # counterpart of that entry's version
    stage = "simulation"  # the pipeline stage it reads, as that entry says too (optional)
    collections = {"hits": Collection("SimCalorimeterHit")}  # read from that stage (optional)
    settings = {"threshold": Quantity("GeV"), "min_cells": 1}  # that entry's settings (optional)
    metrics = {"ecal.cells": "1"}  # metric -> unit; classified under `stage` (optional)

    def evaluate(self, request):
        threshold = request.settings["threshold"]  # a float in GeV
        cells = [
            len({hit.getCellID() for hit in event.hits if hit.getEnergy() >= threshold})
            for event in self.events(request)
        ]
        if max(cells) < request.settings["min_cells"]:
            self.invalid("too few cells")  # also: self.fail("...")
        return {"ecal.cells": cells}  # a list: its mean with the standard error; a number: itself
```

Its entry in the problem, under the binding the problem calls it by:

```yaml
evaluators:
  cells:
    implementation: evaluators/cell_count.py:CellCount  # relative to the workspace root
    stage: simulation
    collections:
      hits: ECalBarrelCollection
    settings:
      threshold:
        value: 70
        unit: keV
```

Everything but `name`, `version` and `evaluate` is optional, and `Evaluator` is only a
convenience: any class with those three members is an evaluator (the structural contract is
`EvaluatorProtocol`). There is no decorator or registry, and no `SimulationEvaluator` or
`AnalysisEvaluator`: those are scientific domains, not different calling conventions. `name`
and `version` identify the evaluator's measurement contract, and the record keeps them with the
class for each binding that uses it; they are labels, not a lookup mechanism (the problem finds
the class by its `implementation`, and may state the `version` it expects). The
*documentation* of an evaluator version defines what each of its metrics means: selection,
estimator, units, uncertainty convention.

What the optional parts do:

- `stage = "simulation"`: the framework makes that stage of each sample the evaluator measures
  available as the problem's `samples` say (runs it, or takes its file) and passes its file as
  `request.inputs["simulation"]`, along with the files of the stages before it; the evaluator is
  called once per sample, each time with one sample's files, events and seed, and never builds a
  command, starts a tool or handles its failures; a stage that several evaluators read runs once
  (see [Stages](#stages)). The evaluator's entry in the problem states the same `stage`, so the
  problem file shows what each evaluator reads; a mismatch is an error before anything runs.
  Without `stage` the evaluator reads no stage and needs none: a cost model, say, works from the
  candidate's parameters alone.
- `collections`: the EDM4hep collections it reads from the file of its stage, by role, each a
  `Collection` with the type of its elements (`"SimCalorimeterHit"`, the `edm4hep::` prefix is
  implied), or of links between two of them, EDM4hep's associations
  (`"Link<ReconstructedParticle,MCParticle>"`, podio's `podio::Link<...>`, whose elements have
  `getFrom()`, `getTo()` and `getWeight()`: a reconstruction's truth matching). The problem's entry names the collection of each role (`hits: ECalBarrelCollection`);
  a role with a `default` (`Collection("MCParticle", default="MCParticles")`) needs no name,
  though the problem may give another. A role is a Python identifier. `self.events(request)`
  yields each event of the file with its collections as attributes (`event.hits`), all read from
  that same event, so they belong together (see [Reading EDM4hep files](#reading-edm4hep-files)).
  An unknown or missing role is an `EvaluationContractError` before anything runs; how a missing
  collection is reported is described under [Collections](#collections).
- `settings`: a mapping of key to a type (`str`, `int`, `float`, `bool`, `list`, `dict`) for a
  required setting, to a default value for an optional one (`"min_cells": 1` is an optional
  `int`), or to a `Quantity(unit)` for a number with a unit. The problem writes a quantity as
  `value` and `unit`, in any unit of the same dimension (energy: `eV`, `keV`, `MeV`, `GeV`, `TeV`;
  length: `um`, `mm`, `cm`, `m`), and the evaluator receives a float in the declared unit,
  converted exactly by a power of ten, then rounded once to the nearest float (`70` `keV` is the
  float `70e-6` in `GeV`); a value whose float would be infinite, or zero or subnormal although
  it is not zero, is refused rather than handed on changed. A bare number is refused, so the
  unit is always written; `Quantity("GeV", default=70e-6)` is optional, its
  default in the declared unit. Unknown keys, missing required keys, wrong types, a blank
  required `str` and a quantity without a unit of its dimension are an
  `EvaluationContractError`, raised before anything is created or run (a `bool` is not an `int`,
  an `int` is a `float`). The request an evaluator gets carries the defaults and the converted
  quantities, so `request.settings` (and the record) show the settings that were used, next to
  those the problem wrote; a `dict` arrives as a read-only mapping and a `list` as a tuple.
  A parameter of the problem can target a declared setting (`targets: {evaluators:
  {calo.photon: threshold}}`), and only a declared one, of a kind its values fit: a `Quantity`
  takes numbers with a unit of its dimension, a `float` numbers without a unit, an `int`
  integers, a `str` or a `bool` its own; a `list` or a `dict`, none ([problem](problem.md#parameters)).
  That is how an evaluator receives a candidate's values: under its own names, in its own units.
  Settings and collection resolution always run, and so does the check of the settings against
  what the evaluator declares (`check_settings`): when a session opens, before any candidate,
  since they need none.
- `check`: a **classmethod**, `@classmethod def check(cls, request)`, asked about the request
  each evaluation of a candidate would get, once, before anything of the candidate is created or
  run. It is the evaluator's rules beyond its declared settings, and has two ways out:

  ```python
  from k4opt.evaluation import EvaluationContractError, Evaluator, Quantity


  class EcalChannels(Evaluator):
      name, version = "ecal.channels", "1"
      settings = {"layers": int, "cell_size": Quantity("mm")}
      metrics = {("geometry", "ecal_barrel.channels"): "1"}

      @classmethod
      def check(cls, request):
          super().check(request)  # the declared settings
          if request.settings["layers"] <= 0:  # the problem's mistake: every candidate has it
              raise EvaluationContractError("layers must be positive")
          if request.settings["cell_size"] > 20:  # this candidate's: it cannot be evaluated
              cls.reject(f"cells of {request.settings['cell_size']} mm cannot be read out")
  ```

  `cls.reject("...")` (it raises `CandidateRejected`) **rejects the candidate**: nothing of it is
  created or run, `k4opt evaluate` says so and exits 1, and an optimizer records the trial as
  `rejected` and goes on with the next candidate. Use it for a requirement the evaluator states
  on its own request that a candidate can break. Only an evaluation the candidate's status
  depends on can veto it ([required](problem.md#evaluators)): a diagnostic whose `check` rejects
  the candidate is not run and is recorded `invalid` ("not run: its check() rejected the
  candidate (...)"), and the candidate is evaluated as without it. Anything else `check` raises stops the
  evaluation as a misuse (and stops a study): an `EvaluationContractError` for settings no
  candidate could work with, say. `self.fail()` and `self.invalid()` have no place there, since
  nothing has run that could fail or be unusable: in `check` they are a contract error saying so.
  Raised from `__init__` or `evaluate()`, `CandidateRejected` is a contract error too: once a
  candidate runs, an unusable result is `self.invalid("...")`, recorded as `invalid`.

  `check` is called with no instance, in the session's own process, and **without a time
  limit**, so keep it to inexpensive checks of the request alone (its settings, collections,
  events, seed and sample properties): no files, no geometry, no physics, no network. Work that
  needs any of that belongs in `evaluate()`, which runs isolated (with workers) and time-limited
  ([Time limits](#time-limits)). A `check` that is not a classmethod is refused when the session
  opens.
- `metrics`: lets a session reject an unsupported objective of a study before anything runs, and
  holds every returned measurement of those metrics to the declared unit, so one metric identity
  never carries two units. An objective names the binding that measures it, so two evaluators
  may declare metrics of the same name, and an evaluator that declares none is checked when its
  result arrives. A metric of another stage is written `("analysis", "rms")`;
  declaring one metric twice (`"rms"` and `("simulation", "rms")`) is an error, and so is a unit
  that is not a nonblank string (`"1"` for a dimensionless metric). Both are checked before
  anything runs.
- `metrics_for`: an optional classmethod, `@classmethod def metrics_for(cls, settings)`, for
  metrics whose names depend on the settings (a resolution at each energy a setting lists, a
  quantity a setting names): it returns more `{metric: unit}`, declared for each binding from its
  settings (defaults included; for an entry of several samples with settings of their own, from
  each), and a study may judge by them like by any declared metric, on the samples whose
  settings declare them. It must not declare a metric `metrics` declares, nor one metric with two
  units; a metric has one unit in every evaluation of a binding, and the record holds each
  binding's metrics. An empty mapping declares no metric (an objective on one is refused).

  **The names and units must not depend on what a parameter varies.** A parameter may set a
  setting that `metrics_for` reads only if every value gives the same metrics: a candidate whose
  settings would change a metric's name or unit is refused before anything of it runs, since a
  metric must mean one thing, in one unit, in every record of a study.

  ```python
  settings = {"energies": [10.0, 45.6, 100.0]}


  @classmethod
  def metrics_for(cls, settings):
      return {
          ("analysis", f"resolution_at_{e:g}gev".replace(".", "p")): "%" for e in settings["energies"]
      }
  ```
- `artifacts`: the files a `valid` result returns besides its measurements, each name with what
  the file holds (`{"histogram": "shower widths, JSON {edges, counts}"}`). A `valid` result must
  return every one, and no result another; an evaluator that declares none may return any (see
  [Artifacts and the files of a run](#artifacts-and-the-files-of-a-run)).
- the return value: a mapping of metric to a number or to per-event numbers (a list, a numpy
  array, ...; `Measurement.from_values`) becomes a `valid` result, with the unit from `metrics`.
  A metric is written `"name"` (classified under `stage`) or as a pair `(stage, name)`. Return an
  `EvaluationResult` for artifacts, provenance or diagnostics. An empty list is an
  `EvaluationContractError`, since it may be a bug: an evaluator that found nothing to measure
  says so with `self.invalid("...")`, which is a scientific verdict.

The long form needs no base class and no shorthand:

```python
from k4opt.evaluation import EvaluationRequest, EvaluationResult, Measurement


class CellCount:
    name = "demo.cell_count"
    version = "1"

    def evaluate(self, request: EvaluationRequest) -> EvaluationResult:
        size = request.settings["cell_size"]  # the problem sets it, from a parameter say
        if not isinstance(size, float):
            return EvaluationResult.failed("cell_size must be a float")
        return EvaluationResult.valid(
            [Measurement("analysis", "ecal.cells", 1000.0 / size**2, unit="1", uncertainty=0.5)]
        )
```

## Writing a combined evaluator

A combined evaluator measures a candidate using results from several samples. It declares
`roles` instead of a `stage`; the problem wires each role to a per-sample binding or a stage.
For example, this evaluator reads histograms produced by `calo.shower_shape`:

```python
from k4opt.evaluation import Evaluator, Role


class Separation(Evaluator):
    name, version = "calo.separation", "1"
    roles = {
        "signal": Role(artifacts=("histogram",)),
        "background": Role(artifacts=("histogram",)),
    }
    settings = {"signal_efficiency": float}
    metrics = {("analysis", "background_rejection"): "1"}

    def evaluate(self, request):
        (signal,) = request.roles["signal"]
        (background,) = request.roles["background"]
        # Read signal.artifacts["histogram"].path and background's histogram,
        # calculate rejection, then return an EvaluationResult or metric mapping.
```

The complete [Separation example](../examples/workspace/evaluators/separation.py) implements this
calculation; [the runnable problem](../examples/workspace/problems/cld-ecal-pi0-rejection.yaml) supplies
photon and pi0 gun samples. See [its definitions and limits](evaluators.md#photonpi0-example).

`Role(metrics=(("analysis", "yield"),), artifacts=("histogram",))` requires each input's
producer to declare that metric and artifact. A valid upstream evaluation must return them.
`Role(many=True, ...)` accepts one or more inputs; otherwise a role takes exactly one. Either
way, `request.roles[name]` is a tuple of `RoleInput`. Role names are Python identifiers, not
keywords or names starting with `_`. Every declared role must be wired, with no extras.

Each `RoleInput` exposes:

- `sample`, `binding` (or `stage` for a stage input), and `label` (`sample/binding`);
- `measurements`, with `measurement(stage, metric)` for lookup;
- `artifacts`, named `Artifact` objects with an absolute `path`, logical `ref`, byte count and
  SHA-256 when hashed;
- `events`, `seed`, the sample's opaque `properties`, the producer's resolved `settings` and
  its result `provenance`.

A `Role(stage="simulation")` takes a stage file directly. Its input has
`artifacts["simulation"]`, with reference `sample/simulation#events` and its SHA-256: a stage's
output is hashed when the stage ends, and files supplied by the caller or named in the problem
carry the input hash.
There are no collection helpers for stage roles yet; read these files with podio yourself.

Session opening checks wiring, cardinality, settings and declarations before creating files.
`check(request)` receives candidate values and settings, with **empty roles**: upstream data
does not exist yet. `evaluate(request)` runs only after every input succeeds; failed, invalid
or blocked inputs block it. Independent evaluations still run. One upstream task may feed
several roles or combined evaluators, and it executes only once. A fresh evaluator instance
is created for every evaluation of every candidate. Candidate-level evaluators cannot be role
inputs yet, so combined evaluators cannot be chained.

Records store each role's ordered input labels, and store upstream measurements and artifacts
once at their producer. `CheckedRecord.from_summary` rechecks the wiring, required metrics and
blocking against the problem and recorded declarations. Studies compare role declarations,
wiring and sample properties when resuming.

Normalization and statistics belong entirely to evaluators. The test-only
[`ToySignificance`](../tests/support/toy_significance.py) demonstrates a single-bin Asimov
significance using cross sections from sample properties and generated/selected sums of
weights. It converts luminosity from ab⁻¹ to fb⁻¹ itself. This toy has no systematics, shape
information or correlations, and rejects nonpositive generated weight sums and background.
The framework preserves signed measurements and covariance artifacts without interpreting
them. A real sensitivity analysis needs suitable event files, reconstruction and a statistical
model; the toy is a data-flow test.

## Request

`EvaluationRequest` is immutable and every field is optional:

| Field | Meaning |
| --- | --- |
| `settings` | the evaluator-defined `settings` of its entry in `evaluators`, with what the candidate's parameters set in them (a parameter sets only a setting the evaluator declares, [problem](problem.md#parameters)), the declared defaults and each quantity as a float in its declared unit; nested data, copied and read-only |
| `collections` | role to the name of the collection it reads: the one the problem's entry names, or the declared default |
| `inputs` | role name to local `Path` of an already prepared artifact: the main output of each stage it reads, by stage (`inputs["simulation"]`, an EDM4hep file), and the compact XML snapshot as `inputs["geometry"]`. The evaluator documents the roles it accepts |
| `workdir` | where the evaluator may write, and where its artifacts must be. `k4opt evaluate` gives each evaluation its own, the directory of the [attempt](execution.md#attempts) it runs as below `<output>/samples/<sample>/evaluators/<binding>` (`<output>/evaluators/<binding>` for one of the candidate), created for the call; the request never creates or checks it |
| `properties` | immutable JSON mapping from the measured sample, or empty for a candidate-level evaluator; k4opt records it without interpreting it |
| `roles` | immutable mapping of role name to tuples of `RoleInput`; empty during `check()` and for evaluators without roles |
| `data` | immutable mapping of name to absolute `Path`: the files the problem names for the binding to read beyond the stages (its `data`), identified when the session opened and watched since; read a calibration or a model from here, never from a path of the evaluator's own |
| `events`, `seed` | those of the stage the evaluator reads, where that stage has them (a ddsim simulation), or of the simulation a reconstruction reconstructs every event of; `None` otherwise. `events` is positive |

The request holds no `ProblemSpec`, geometry or stage object; the framework builds it from
those. Nor does it hold the candidate's parameter values: an evaluator reads what the problem
binds to its declared settings, so what it measures depends on no parameter's name, every value
it reads is checked against what it declares, and the record says which parameters reach it.

## Result

`EvaluationResult` is what `evaluate` returns:

| Field | Meaning |
| --- | --- |
| `status` | a `Status`, a `StrEnum` whose values are `"valid"`, `"invalid"`, `"failed"` and `"blocked"`. `valid`: ran, result scientifically usable. `invalid`: ran, but the result is not usable (the evaluator's own checks failed). `failed`: the execution failed. `blocked` is k4opt's alone, for an evaluator it did not call because something it reads did not succeed; an evaluator that returns it breaks the contract |
| `measurements` | tuple of `Measurement`, mixing stages if needed. Independent of the status: an `invalid` result may keep diagnostic values (they are never objectives), and a `valid` one may have none if it only produced artifacts; a problem that asks for a metric still requires it from a `valid` result |
| `artifacts` | name to local output `Path`, possibly empty. A name starts with a letter or digit and holds only letters, digits, `.`, `_` and `-`, since it is part of the artifact's reference (`gamma_10gev/calo.photon#histogram`). Existence is not checked at construction; k4opt checks each file and hashes it when the evaluation returns |
| `message` | explanation; required for `invalid`, `failed` and `blocked` |
| `provenance` | optional JSON-compatible metadata the evaluator chose to supply |

A `Measurement` is `stage`, `metric`, a finite `value` (booleans, NaN and infinity are
rejected), an optional descriptive `unit` (never converted) and an optional symmetric,
nonnegative `uncertainty`. A numpy number is stored as the Python `int` or `float` it stands
for, here and in `provenance`. An omitted uncertainty means *not provided*, not zero. Each
`(stage, metric)` occurs once per result. A missing measurement is absent, never `0`, `inf` or
a fake success.

`Measurement.from_values(stage, metric, values, unit)` averages per-event values: the value
is their unweighted mean and the uncertainty the standard error of the mean, `s / sqrt(N)` with
`s` the sample standard deviation (`ddof=1`); a single value has no uncertainty. Every value
counts once, so events with weights (signed ones included) need the evaluator's own weighted
estimate. Statistical uncertainty only: it says nothing about systematic effects.

Every measurement a result returns is recorded, whatever its status, and read back with it
([`CheckedRecord`](record.md#reading-a-record-back-checkedrecord-and-its-tasks)). A study gives
its strategy those of the `valid` evaluations as the trial's `measurements`, by
`[sample/]evaluator/stage/metric`, whether or not an objective or a constraint names them; those
of an `invalid` or `failed` result stay with its task and status
([optimization](optimization.md#what-a-strategy-is-told-of-a-trial)). A metric that only helps a
strategy decide needs no objective: returning it is enough.

Build a result with the constructor that matches the outcome:

```python
EvaluationResult.valid([Measurement(...)], artifacts=..., provenance=...)
EvaluationResult.invalid("no hits in any event", [Measurement(...)], provenance=...)
EvaluationResult.failed("ddsim exited with status 1", artifacts=...)
```

`invalid` and `failed` require a message, so an unusable result always says why.
`EvaluationResult(status, ...)` stays available and checks the same thing.

An evaluator can also stop at the first problem by raising `EvaluationInvalid("...")` or
`EvaluationFailed("...")`. `k4opt` turns the exception into the matching result with the text as
its message; anything else an evaluator raises propagates. The exceptions carry no
measurements: build the result by hand to keep diagnostics.

### Artifacts and the files of a run

An evaluator writes its files in `request.workdir` and returns those it wants recorded as
`artifacts`:

```python
class ShowerShape(Evaluator):
    name, version, stage = "calo.shower_shape", "1", "simulation"
    collections = {"hits": Collection("SimCalorimeterHit")}
    metrics = {"ecal_barrel.halo_fraction": "1"}
    artifacts = {"histogram": "halo fraction per event, JSON {edges, counts}"}

    def evaluate(self, request):
        fractions = [...]
        path = request.workdir / "histogram.json"
        path.write_text(json.dumps({"edges": edges, "counts": counts}))
        return EvaluationResult.valid(
            [Measurement.from_values("simulation", "ecal_barrel.halo_fraction", fractions, "1")],
            artifacts={"histogram": path},
        )
```

When the evaluation returns, k4opt checks each artifact, whatever the status: it is a file in
the evaluation's own directory (a link is followed, so one that leads out of the directory is
refused), it is declared if the evaluator declares `artifacts`, and a `valid` result returns
every declared one. A violation is an `EvaluationContractError`. Each artifact is then hashed,
once, and recorded as an `Artifact`: its reference `<task>#<name>`
(`gamma_10gev/calo.shower_shape#histogram`), which stays the same wherever the run directory is
moved, its path, its size and its SHA-256.

The output of a stage that ran is recorded the same way (`gamma_10gev/simulation#events`), hashed
once, when the stage ends: a fraction of a second for the EDM4hep file of a few hundred CLD events
(47 MiB), against minutes of simulation, so a record can later prove that an output is the file
the stage made. Each stage that ran also records its *signature*: what it was made from, as one
document, and that document's SHA-256 (see [Stage signatures](#stage-signatures)). While the
candidate runs, each file a task made is watched by its
size, times and inode, kept in memory and never recorded: a task whose input file changed after
it was made fails without running, one whose input changes while it runs fails with what it
returned kept as diagnostics, and if any file a task made changed by the end of the candidate,
no `summary.json` is written. The files of the candidate's geometry are watched the same way,
as a whole: every simulation and every evaluation reads the geometry, so a file of the snapshot
that changes, goes or is added fails the tasks that read it after the change, and leaves no record
(the fingerprint describes the snapshot as materialized; the samples simulated after an edit would
not have the geometry it describes). A hashed file whose stat changed is hashed again, and only
other bytes count as a change. A file rewritten with the same size within one tick of the kernel's
clock (milliseconds) keeps its stat, so it is not told apart.

Every path a record holds of a file in its run directory is relative to that directory
(`samples/gamma_10gev/simulation/attempts/<attempt>/events.edm4hep.root`); the directory is recorded once, as
`run_dir`, where it was made. A record, or a study of them, therefore stays true when it is moved
or archived: its files are found relative to the `summary.json` that names them. Files outside
the run directory (a generation file of the problem, a supplied one, the geometry's source) keep
their absolute path with their SHA-256, and the `argv` of a stage is the command exactly as it
ran.

### Reading EDM4hep files

`self.events(request)` is `read_events` on the file of the stage in `stage`, with the declared
`collections` under the names the request gives them. `read_events(path, {role: (collection,
value_type)})` yields an `Event` per event (podio frame) of an EDM4hep file, in file order, whose
attributes are the roles: each the list of that collection's elements in this event. All the
collections of an `Event` come from the same frame, so they belong to the same physics event.
Nothing is matched up across files: `request.read(stage, collection, value_type)` reads one
collection of any stage's file, and two collections read that way are not known to be aligned
event by event. `read_collection(path, collection, value_type)` is the one-collection form,
`available_collections(path)` lists the collections of a file without reading any,
`collection_types(path, names)` gives the element types of the named ones (podio unpacks a
collection when it is read, so only those are), and `count_events(path)` counts the events.

`podio` comes from the Key4hep stack and is imported only when a file is opened, so
`k4opt.evaluation` imports without it. A file that cannot be opened, a missing `events` category
or collection, an element type other than `value_type` (`"SimCalorimeterHit"` means
`"edm4hep::SimCalorimeterHit"`) and every exception of the C++ reader are an `EvaluationFailed`:
a collection is never silently read as empty. An existing but empty collection is yielded like
any other.

Violations raise `EvaluationContractError` (a `K4OptError`) when the object is built.

### Collections

What an evaluator declares in `collections` is checked in three ways, and only what is
demonstrably wrong blocks a run:

| Case | When | Outcome |
| --- | --- | --- |
| A declaration that cannot be read: a role that is no Python identifier, a type that is no type name, collections without a `stage`; a role the problem's entry names but the evaluator does not declare, or one without a name; collections from a stage without an EDM4hep file: a generation run by the gun, which ddsim fires, or given (or supplied) as a file podio cannot read, such as HepMC; podio reads `.root` and `.sio` | before anything runs; no Key4hep stack needed | `EvaluationContractError` |
| A name ddsim is not expected to write | before anything runs | a warning with the closest expected name ("did you mean 'ECalBarrelCollection'?"); the run goes on |
| A collection missing from the stage's actual file, or holding another type | after the stage, before the evaluator is called | that evaluator is `failed`, with the collections the file holds; it is not called. Only the collections it declares are read, so one it does not read (of a datamodel without a dictionary, say) cannot fail it |

The expectation comes from the unmodified geometry: one collection per `<readout>` (and
`<hits_collection>`) named in its XML, a `<readout>Contributions` collection next to each, and
`MCParticles` and `EventHeader`. For CLD_o2_v09 it is exactly what ddsim writes. It is not a
guarantee: the type of a sensitive detector is set in C++ detector code, and DDG4 actions may
define collections of their own, so it only warns. The file is authoritative. `invalid` stays a
scientific verdict that only the evaluator gives: an evaluator that treats an absent collection
as a scientific outcome does not declare it, reads it with `request.read` and calls
`self.invalid`.

## Stage classifies, it does not prescribe

`stage` is a free descriptive string next to `metric`, as in the problem file. It is not a
workflow instruction, and the set of stages is not enumerated. One evaluator may report
`simulation` and `analysis` metrics together.

## Stages

The stages of the pipeline are made available by the framework, not by an evaluator. Each sample
of the problem says how its stages are made: each is run by an `executor` or given as a `file`
(see [problem](problem.md#samples)). A stage turns the stages before it (and the candidate's
geometry) into a file, and an evaluator whose `stage` names it reads that file from
`request.inputs`. Each stage of a sample runs at most once per candidate, however many evaluators
read it, so several evaluators share one expensive simulation, and an evaluator can be tested
with a small fixture file and no Key4hep stack. The samples share nothing but the candidate's
geometry: each is simulated on its own, and an evaluator that measures two samples is called
twice, once with each sample's files.

| Stage | Reads | Executor | Given as `file:` | Provides |
| --- | --- | --- | --- | --- |
| `generation` | | `gun`: a particle gun, fired by `ddsim`, so no file of its own | an event file (HepMC, ...), checked and hashed | `inputs["generation"]` for a file; nothing for a gun |
| `simulation` | `generation`, the candidate geometry | `ddsim`, with the stage's `events`, `seed` and ddsim options (those parameters set included) | not when a parameter reaches it: that file was not simulated from the candidate's values | `inputs["simulation"]`, an EDM4hep file |
| `reconstruction` | every event of `simulation`, the candidate geometry | `k4run`, a Gaudi job (CLD's reconstruction, say) with the job's arguments ([k4run](k4run.md)) | not when a parameter reaches it | `inputs["reconstruction"]`, an EDM4hep file, and `inputs["simulation"]` |

An evaluator names only the last stage it reads; the stages that stage reads are made available
first, and it gets the files of all of them (an evaluator that reads the reconstruction gets the
simulation file too). It does not get the files of stages that only other
evaluators need, so its request does not depend on which other evaluators the problem has.
An analysis stage will follow the same pattern. Pipeline stages are steps; the `stage`
of a metric only classifies it, so an evaluator may report `analysis` metrics without an analysis
stage. A stage has named outputs; `inputs[stage]` is its main one (`events`), and its other files
(logs, the command) are its logs.

A stage asks only for what it uses: `simulation` needs `inputs["geometry"]` and a `workdir`,
`generation` neither, and an evaluator that reads none runs no stage at all.

The work of a candidate is a set of **tasks**, each run at most once: the candidate's
`geometry`, every stage of each sample that its evaluators read (`gamma_10gev/simulation`), and
every **evaluation**: an evaluator on one of its samples (`gamma_10gev/calo.photon`), or on the
candidate (`readout`), for one that reads no stage. Each task names the tasks it reads, and
nothing else orders it: a stage that runs reads the stages of its sample before it (and the
geometry, if it is made from it). Every evaluation reads the geometry. A per-sample evaluation
also reads its stage and that stage's inputs; a combined evaluation reads the producers named
by its roles.
Each writes in a directory of its own (`samples/<sample>/simulation/`,
`samples/<sample>/evaluators/<binding>/`, `evaluators/<binding>/` for one of the candidate), in
the [attempt](execution.md#attempts) it runs as. A
task runs only when every task it reads succeeded (a stage is `done`, an evaluation `valid`);
otherwise it is **`blocked`** and not run, so the order in which the tasks run never changes a
result. A stage that fails (a file it cannot read, the tool missing, a nonzero exit, no output,
an output without the requested events) is `failed` with its message; every task that reads it
is `blocked`, an evaluation too, without being called ("not run: gamma_10gev/simulation
failed"). A task is blocked by the tasks that failed, not by the blocked ones between them.
Tasks that do not depend on it, the other samples' among them, still run and keep their results.

An `inputs[stage]` supplied by the caller for a stage of a sample (`k4opt evaluate --input
gamma_10gev/simulation=FILE`) replaces running that stage and the ones of the sample only it
needs, and it is authoritative: a supplied `generation`
file is simulated even if the problem describes a particle gun. The record identifies it (the
path, size and SHA-256 under `provided`; a file that could not be hashed carries only its path,
so a verified input is distinguishable from one identified by its name) and lists it as
`supplied`. A supplied stage that a parameter reaches (a simulation, when the parameters set
the geometry, the gun or a ddsim option) was not made from the candidate: if a required
evaluation reads it, the candidate record says so, `represents_candidate = False`, and must
never count as an evaluation of that candidate, whatever its status. One that only diagnostics
read leaves the record representative, and so does one no parameter reaches; that claims only
that nothing the candidate changes was replaced, not that the file is the output of the stage
the problem defines, which k4opt cannot verify (the record lists it under `supplied`). A file the problem gives (`file:`) or the caller supplies is hashed once
per file version, not once per candidate: a file is told apart by size, mtime, ctime and inode,
so one rewritten within a few milliseconds of being hashed is not, and files are assumed stable
while a campaign runs.

The stages are recorded once per candidate, under their sample, apart from the evaluators'
results: what ran (the
command, exit code and time limit), what was given or supplied, the files a ddsim option names (with their
hashes), the events found, its status (`done`, `failed`, `blocked`) and message, the tasks it
reads and those that blocked it, its `directory`, its `outputs` (the main output of a stage that
ran and is `done`, [hashed](#artifacts-and-the-files-of-a-run)), its
[`signature`](#stage-signatures) and `logs`, and the time spent on it. An
evaluator's result holds only what it returned, so its artifact and provenance names cannot
clash with the stages'. The stages take their conditions from their sample, never from an
evaluator, its time limit included: a stage that runs a program (ddsim) longer than its
`timeout` (or the problem's) has the program killed and fails, its logs kept. Stages are internal for now: what each stage type is in
`k4opt.problem.stages`, how one runs in `k4opt.execution._stages`.

### Stage signatures

Each stage that ran records its `signature`: `{"sha256": …, "document": …}`, the document
saying what the stage was made from and the SHA-256 of that document written as canonical JSON
(`k4opt.record.signature`):

| Key | What |
| --- | --- |
| `stage` | the stage type (`simulation`) |
| `definition` | the stage as its candidate configures it: executor, `events`, `seed`, every option with the values parameters set, the values they set in its files (`edits`: file, expression and the text written), a path as the problem writes it, but a reconstruction's `directory` as `<its files>`: the job runs from a copy of it, which `files` signs; not its `timeout` |
| `reads` | what it read, by name: `geometry` as its fingerprint and the content of what its external references read (no paths); a stage that ran as its signature's SHA-256; a stage given as a file as that file's size and SHA-256 |
| `files` | each file the problem names for it (`physics.pdgfile`, a reconstruction's job and data files), by key, as its size and SHA-256 |
| `program` | the executable it ran (`ddsim`, `k4run`): its size and SHA-256, not its path (the record's `environment.observed.programs` has that), and the `interpreter` its `#!` line names as `PATH` found it (path, size and SHA-256; `null` for a program that is no script); `null` for a stage that runs none |
| `software` | the `id` of the [software](software.md) it ran on: the build of the stack, the system and every variable not known to be irrelevant |
| `k4opt` | the SHA-256 of k4opt's code |

What does not change what a stage makes is left out: the sample it belongs to, the candidate, its
time limit, the workers, where its program is. A copy of a file in which parameters set values is
not signed itself: it is made from what is (the original's content, the edits and k4opt's code),
and a stage is looked up by its signature before its job is prepared; its record says the copy's
size and SHA-256. A reconstruction's job runs from a copy in the
stage's own directory, so where its `directory` is never reaches it: the same files elsewhere
(another checkout, a variable that points elsewhere) make the same signature. Any other path is
given to the program as the problem writes it (relative to the problem file, or through a
variable), so a problem moved with its files keeps its signatures, and the same file named
otherwise makes another one. Two stages with equal signatures were made from the same things,
which for a deterministic program means the same events: ddsim makes the same events from the
same seed (on one thread in the same order, on several in any order; an integration test checks
it on CLD). That is not taken on trust where it matters: a stage names each stage it reads by
that stage's signature *and* the size and SHA-256 of the very file it read, so an output made
again otherwise (a program that is not deterministic, a file removed and made anew) gives what
reads it another signature, and it runs again rather than reuse what was made from the first
file. A stage that makes no file (a particle gun) is named by its signature alone. A record is read back only if each stage's signature is what the record itself says the stage was
made from, and its SHA-256 that of its document. A stage given as a file, and one that never ran
(`blocked`), has no signature.

## Loading an evaluator

`load_evaluator("path/to/file.py:Class")` (or `"package.module:Class"`) imports the file or
module and returns the class, after checking that it is a class with an `evaluate` method;
`EvaluatorLoadError` otherwise. It creates no instance: k4opt creates one for every evaluation
([Lifecycle](#lifecycle-a-class-and-an-instance-per-evaluation)). This is what a session uses
for a binding's `implementation` (a file relative to the problem's workspace root) and
`k4opt evaluate --evaluator BINDING=FILE.py:Class`. The file is executed as ordinary Python:
name only evaluators you trust. Reading, explaining or resolving a problem executes none. Like
`python file.py`, its
directory is put on `sys.path` (and stays there), so an evaluator can import helper modules next
to it, at the top of the file or inside a method. Python caches modules by name for the whole
process, so a second evaluator file that imports a helper `metrics` from its own directory would
get the first one's: `load_evaluator` refuses it, naming both files. Evaluators in one directory
share their helpers; evaluators in different directories need helpers of different names or,
better, packages of their own (`package.module:Class`). A file is executed once per process:
loading it again gives the same class, and raises `EvaluatorLoadError` if the file or a helper
it imports changed since; load it in a new process then. It is not a
registry: a problem names the file or module of each binding's class itself. Loading and identifying are those of any class of the user's code
(`k4opt.usercode`), which a strategy of one's own shares.

`k4opt.usercode.source_of(cls)` reports the path, size and SHA-256 of the file that defines an
evaluator class (for `FILE.py:Class`, that file, also when it imports the class from a helper
and perhaps changes it: the helper is among its `helpers`), taken when `load_evaluator` imports
it, and whether those are the bytes Python
`executed`. They are (`executed: true`): `load_evaluator` imports the file from the bytes of its
source and hashes the bytes it compiled, never a cached `.pyc`, which an edit that keeps size
and timestamp leaves stale. For `package.module:Class` it finds the module, the packages it is
in and their local modules as Python's path finder would on `sys.path`, and imports them the
same way; only a module that is no source file there (one another import finder provides, such
as some editable installs, or a module in a ZIP archive) is imported by Python itself: read
right after the import (`executed: false`), or not identified by a hash at all when it is no
file on disk. Plain evaluation accepts such an identity; a study refuses it. The class keeps that identity if its file is later edited or
removed. A class whose module was imported before `load_evaluator`, or reloaded since
(`importlib.reload`), carries only its path: hashing the current file would not establish which
code Python executed. `reference` is what loads the class again: `FILE.py:Class` with the
file's absolute path, or `package.module:Class` as given; `null` for a class `load_evaluator`
did not load. It is provenance only: a study compares the SHA-256, not where the file is.
`helpers` holds the SHA-256 of each module the file imports from beside it, directly or through
one another, by its path relative to the file's directory. For `package.module:Class` they are
the modules of the same top-level package (and of the reference's) that it imports, together
with the package `__init__.py` files Python runs to reach the class and the module the
reference names, relative to the directory the package is in; a top-level `module:Class`
counts the modules beside it, as a file does, unless it is installed (in `site-packages` or the
standard library). They are found in the source, so an import inside a method counts as one at
the top; a module imported by name at run time (`importlib.import_module`) and a data file the
evaluator reads are not. Helpers are imported from their source too, so their hashes are those
of the code that runs; they are otherwise imported as Python imports a source file, so a
package's resources (`importlib.resources`, `pkgutil.get_data`) read as usual. Which file a
helper is, Python's path finder decides on the current `sys.path` (a package before a module of
its name, an earlier path entry before a later one), and k4opt never imports another file than
it would: its source finder comes right after any import hook installed before Python's path
finder, a helper beside the evaluator that Python would take from elsewhere (another file, or an
import hook's module) refuses the load, one imported by another hook from the same file makes
the identity `executed: false`, and a session stops if one is imported from another file
later. Loading is refused for a helper that
Python imported before and whose file changed since (it keeps running the old module), for one
that something imported before `load_evaluator` read it, and for one that code loaded
before imports by the same name from elsewhere, also only inside a method. A session checks
before and after each candidate that every helper still holds what it did when the evaluator
was loaded, so that one imported inside a method cannot run other code than the record says,
that the module its reference names was not reloaded (`importlib.reload` executes it again in
place, and the class's methods read its new globals), and that its class is still identified
as then: loading, in the same process, another file that
imports the same class and may change it identifies the class by that file and stops the
session.
To label those, `revision` holds the commit and dirty flag of the git checkout
that tracks the file, taken at the same time: an edited file of that checkout shows as
`dirty: true`. It is `null` for a file that no checkout tracks (outside one, or new or ignored
in it).

## Lifecycle: a class, and an instance per evaluation

k4opt is given evaluator classes, not instances: a problem's `implementation:`,
`EvaluationSession.open(problem, {"cells": CellCount})`, `optimize(study, output,
implementations={"cells": CellCount})` and `k4opt evaluate --evaluator cells=FILE.py:CellCount`
all name or take the class. A function that builds an instance, or an instance, is refused: it could set
up the evaluator in ways its class's source, which the records identify as the code that ran,
does not say. An evaluation goes through four steps, each where it belongs:

1. **Declarations, from the class.** When a session opens, k4opt reads what the class declares
   (`name`, `version`, `stage`, `settings`, `collections`, `metrics`, `artifacts`, `roles`) and
   binds it to the bindings of `evaluators` it implements. Nothing is created and none of the
   class's code runs: each declaration must be plain data on the class (a string, a mapping,
   `None`); a property or another descriptor, whose value only code could give, is refused, as
   is a `check` that is not a classmethod and a class without an `evaluate()` of its own (one
   that only inherits the abstract one of `Evaluator`; `check_class`). What the class declares is copied all
   through, and the records name it as the code that ran.
2. **The candidate's request, checked.** For each evaluation of a candidate, k4opt makes the
   request and calls the class's [`check`](#writing-an-evaluator) once with it, in the session's
   own process, before anything of the candidate is created; `cls.reject(...)` there rejects the
   candidate. It also checks that the class still declares what it did when the session bound
   it: an evaluator that changed a nested default of its class (`self.settings["cuts"]["min"] =
   ...`) is caught before the next candidate is created.
3. **One instance, where the evaluation runs.** Right before `evaluate()`, k4opt creates **one**
   new instance (`__init__` without arguments), in the process that evaluates: a worker process,
   or the session's own. Its creation counts toward the evaluation's time, its peak memory and
   its [time limit](#time-limits), and with workers what `__init__` prints goes to
   `evaluator.log`. An instance that sets a declaration of its own (`self.metrics = ...`) is
   refused: declare on the class. A constructor that raises is an `EvaluationContractError`.
4. **Evaluate.** `evaluate()` is called once on that instance, which is then dropped. Nothing
   an evaluator keeps on `self` reaches another sample, binding or candidate.

So `__init__` runs once per evaluation and never in the session's process when workers
evaluate. Setup that is expensive and the same for every candidate (a model file, a lookup
table) belongs in a module-level cache of the evaluator's own (`functools.cache`): it lives as
long as the process that evaluates, which with workers serves many evaluations.

With workers ([execution](execution.md#execution-inline-or-in-worker-processes)), `evaluate()` runs
in a worker process, which loads the evaluator again by its reference (`FILE.py:Class` or
`module:Class`): give classes [`load_evaluator`](#loading-an-evaluator) loaded, not ones
defined in the script that runs the session. The worker checks that the class declares what the
session's did. What `__init__` and `evaluate()` print goes to `evaluator.log` in the
evaluation's own directory, which the summary names (`log`); the evaluator writes only in
`request.workdir` and shares nothing with the process that started the session.

## Time limits

A problem may limit how long each evaluation takes (`timeout:` on its entry in `evaluators`, or
the problem's `timeout:` for every evaluation and stage without one of its own;
[problem](problem.md#time-limits)). An evaluation that takes longer, its instance's creation
included, is stopped with the worker process that runs it (SIGTERM, then SIGKILL, and every
process it started), fails with what it printed kept in `evaluator.log`, and its candidate is
`failed`; the worker is replaced. "Every process it started" means every process in the worker's
process groups: a program an evaluator starts keeps its group by default, and is stopped with it.
One started in a session of its own (`start_new_session=True`, `setsid`, a daemon) is out of
k4opt's reach and keeps running: an evaluator must not start one. The same holds when a job is
cancelled ([execution](execution.md#attempts)). Only a worker process can be stopped so: a session that
evaluates inline refuses to evaluate a problem that limits its evaluations (it still checks
candidates, `k4opt evaluate --dry-run`). `check` has no time limit (it runs in the session's
own process), which is why it must stay an inexpensive check of the request.

## Problem, evaluator, record

- **Problem** (`k4opt.problem`): the declared parameters and what each sets, the samples and the
  evaluator bindings; a **study** (`k4opt.optimization`) adds the search domains and the
  requested objective and constraint metrics.
- **Evaluator**: user-written code that accepts an `EvaluationRequest` and returns an
  `EvaluationResult`; the documentation of its version defines what its metrics mean.
- **`EvaluationRecord`**: the request and result of **one evaluator's attempt** at one
  candidate, on one sample or on the candidate, plus what the framework observed. It holds only that evaluator's own work; the
  stages it read are recorded once for the candidate.

| `EvaluationRecord` field | Source |
| --- | --- |
| `request` | the object the evaluator received |
| `result` | what the evaluator returned, or the result that stands for it when it was not called: `blocked` when a stage it reads did not succeed, `failed` when its stage's file lacks a collection it declares |
| `evaluator_name`, `evaluator_version` | the evaluator object that ran, checked against the problem before the call |
| `candidate_key` | framework-computed, see below |
| `elapsed_seconds` | wall-clock time of the single `evaluate()` call alone (`time.perf_counter()`), `None` if it was not called; not CPU time, memory or an estimate. The stages it read are timed once, with the stages |

`result.provenance` is **evaluator-supplied**; the record's identity and elapsed time, and the
record of the stages, are **framework-observed** (the executed `ddsim` command and exit code,
the hashes of given files, the events found). `k4opt evaluate` also records the k4opt version
with the SHA-256 of k4opt's own Python files and its git checkout, the active stack
(`KEY4HEP_STACK`, `K4GEO`, the `ddsim` and `k4run` that ran, with their SHA-256, and the
[software](software.md) it ran on) and each evaluator's source identity as
described above. That identifies the evaluator's own code, not the modules it imports;
`name` and `version` remain labels.

`candidate_key` is a tuple with one `(reference, kind, tag, value)` entry per parameter, in the
problem's parameter order. It is problem-aware: `True`, `1` and `1.0` are not interchangeable
by Python equality here, so a categorical boolean, a categorical string `"1"` and a numeric `1`
stay distinct, while continuous `1`, `1.0` and `-0.0`/`0.0` (or numeric choices `1` and `1.0`)
agree. Numbers are written as exact decimal text, so huge integers are never forced through
`float`. The key is scoped to one problem definition; it is not a cross-problem hash, a
geometry fingerprint or a complete evaluation-cache key.

## Deliberately deferred

An evaluator registry or lookup by name (evaluators are named on the command line), chained
combined evaluators, branches of the stages, validating
metric names, an analysis stage, hashing stage outputs, a store of artifacts, execution cost, retries, execution on other machines (a
batch system), fingerprints and caching,
persisting or serializing the `EvaluationRecord` apart from `summary.json`, and aggregation,
significance or constraints judged with their uncertainty.
