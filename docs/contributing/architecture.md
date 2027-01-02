# Architecture

## Components

k4opt is organized in components, each a subpackage with its own public API (`__init__.py`),
errors, command group and tests. Imports go one way, which a unit test enforces:

```text
init, auth                           a new workspace, and a Kerberos ticket kept valid
geometry, ddsim, k4run, software     the tools: copies of a detector, programs, the software they run on
study, measurement, strategy ─ plan  what a study file and its classes say, and what follows from it
execution model ─ record             what the tasks of candidates are, and what they did
execution                            the simulations, reconstructions and measurements of candidates
run                                  a study from beginning to end, and the commands
hub                                  what k4OptHub holds, for k4Opt Studio
```

| Component | Responsibility |
| --- | --- |
| `init` | Write a new workspace with one small study (`k4opt init`). |
| `auth` | Keep a Kerberos ticket valid while a study runs (`k4opt auth`). |
| `geometry` | Find the constants of a DD4hep compact file and write a changed copy. |
| `ddsim`, `k4run` | Run one simulation or reconstruction, with protected options and logs. |
| `software` | Identify the software a program runs on, and observe the files it reads. |
| `study` | Read a study file: join what it includes, check every key and unit, and know where each value was written. |
| `measurement` | The class that measures: what it declares, receives and returns. |
| `strategy` | Propose the candidates of a search: Optuna, a grid, and the base of one's own. |
| `plan` | What a study comes down to: which class on which points, what is changed, which events and what cost (`k4opt explain`). `check` opens the detector and the files, and tries each reconstruction job, before anything runs (`k4opt check`). |
| `record` | What a candidate ran and measured (`summary.json`), written from the results of its tasks. |
| `execution` | Run the tasks of candidates on workers or as batch jobs, each once. Its model (`spec`, `stages`, `statistics`, `tasks`, `results`, `errors`, `candidate`, `contract`, `resolve`) uses nothing of the rest of the engine, and `record` uses it. `run` builds the model's `ProblemSpec` of a checked study (`run/spec.py`) and opens a session on it. |
| `run` | Run a study (`k4opt run`): its candidates, the keys of its results, and going on. |
| `hub` | Write what a k4OptHub checkout holds as one file for k4Opt Studio (`k4opt hub export`). |

Shared modules at the top level (`errors`, `fields`, `frozen`, `yamlio`, `xmlio`, `jsonio`,
`hashing`, `revision`, `workspace`, `usercode`, `credentials`, `program`, `terminal`, `edm4hep`,
`event_files`, `xrootd`) serve all components. A component uses another only through its public API or its non-underscore modules.
[k4Opt Studio](studio.md) (`studio/`) is not a component.

## Design decisions

**One file, one question.** Everything that decides a result is in the study file, or in a file it names. Where it runs
is not: that is an option of the command, or a profile.

**k4opt never guesses.** Two readings of a study are an error that shows both, at the line where it is written. A plan
can be read before anything runs (`k4opt explain`).

**Measurements are small classes, and none is built in.** What to measure is a decision of physics, and its code lives
with the physics: in a workspace or in k4OptHub. `k4opt init` writes a small one as the user's own file. There is no
registry.

**A stage runs once, and only once.** Every stage has a signature, the hash of everything it is made from. Equal
signatures share one output. This can never change a result, only the time it takes.

**Events have an identity.** Event *i* follows from the seed of the study, the gun or file, the `stream` and *i*, and
from nothing else: not from the name of a sample, the detector, or the order in which things run
(`k4opt/plan/inputs.py`).

**A result has a key, in parts.** It says what the result depends on: detector, processing, events, measurement, results
that were read, and software (`k4opt/run/keys.py`).

**A study goes on only as it was started.** The file, the classes, the input files and the software must be the same.
Mixing two setups in one study is refused.

**Observe, do not assume.** k4opt runs programs under `strace` to record which files each actually read. That is what
lets it say that one of them changed.

**Isolated attempts.** Each task runs in its own attempt directory, and `accepted.json` names the
attempt a record uses. The first outcome file written for an attempt is its outcome: the job's, or
the coordinator's note that it gave the attempt up. A late or duplicate execution can only fill a
directory nobody reads.

**A finished stage outlives its candidate.** Once a stage is accepted, `attempts/<id>.stage.json` keeps what it was made
from. A study that goes on finds the stage there and checks it (`k4opt/execution/_kept.py`, `_reuse.py`).

**A lost task is no result.** A task killed from outside, a job a batch system evicted, a node with other software: none
of these says anything about the detector. The task is tried again (`k4opt/execution/_drive.py`).

**One scheduler, any batch system.** k4opt decides what runs when. A batch system is a
`JobManager` with four bounded calls (submit, query, find by tag, remove,
`k4opt/execution/batch/__init__.py`); `BatchBackend` (`batch/_backend.py`) does the rest: intent kept before
submission, ambiguous submissions found by their attempt's tag and never resubmitted, submissions
the batch system refuses for now asked again as jobs end, stray jobs removed under the study's
lock. Jobs run in an environment made from a recipe and checked against
the study's software, with no value of the coordinator's environment sent (`k4opt/software/recipe.py`).
The fake batch system in `tests/support/batch.py` runs the real jobs with injected faults.
