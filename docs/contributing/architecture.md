# Architecture

## Components

k4opt is organized in components, each a subpackage with its own public API (`__init__.py`),
errors, command group and tests. Imports go one way, which a unit test enforces:

```text
geometry, ddsim, k4run, software, evaluation      the tools: geometry copies, programs, the evaluator contract
        └─ problem ─ record ─ execution ─ optimization ─┬─ publication ─ hub
                                                        └─ visualization
```

| Component | Responsibility |
| --- | --- |
| `init` | Write a new workspace with one small study (`k4opt init`). |
| `auth` | Keep a Kerberos ticket valid while a study runs (`k4opt auth`). |
| `geometry` | Find the addressable values of a DD4hep compact geometry and write a candidate's copy. |
| `ddsim`, `k4run` | Run one simulation or reconstruction, with protected options and logs. |
| `software` | Identify the software a stage runs on, and observe the files it reads. |
| `evaluation` | What an evaluator is: its inputs, settings, metrics, description and results; reading EDM4hep. |
| `study` | Read the study files of version 1: join them, check their keys, and know where each value was written. No command uses it yet. |
| `measurement` | The class a measurement of version 1 is made from, and what it declares. No command uses it yet. |
| `plan` | What a study of version 1 comes down to: how often its measurements are made and on which points, what its parameters change, which events it needs and what it costs. `check` opens the detector and the files it names, before anything runs. No command uses it yet. |
| `problem` | Read and validate problem files; plan a candidate's tasks. |
| `record` | A candidate's `summary.json`: written, read back and checked. |
| `execution` | Evaluate candidates: schedule tasks on workers, reuse stages, write records. |
| `optimization` | Studies: strategies, the ledger, resume, nested levels, reading results back. |
| `publication` | Portable snapshots of studies, and reading them back. |
| `visualization` | Plotly figures of studies. |
| `hub` | What Studio shows of k4OptHub, as one file. |

Shared modules at the top level (`errors`, `fields`, `frozen`, `yamlio`, `xmlio`, `jsonio`,
`hashing`, `revision`, `workspace`, `usercode`, `credentials`, `program`, `terminal`) serve all
components. A component uses another only through its public API
or its non-underscore modules. [k4Opt Studio](studio.md) (`studio/`) is not a component:
it shows what they export.

## Design decisions

**A problem is not a study.** What can be varied and how it is measured (the problem) is separate
from what is searched, on which events and by which criteria (the study). One problem serves many
studies, and their results compare.

**Evaluators are small classes, and none is built in.** A class holds what the measurement needs, and
its words are in a Markdown file beside it, so that editing them changes no result. There is no
registry. What to measure is a physics decision, and its code lives with the physics: in a
workspace or in k4OptHub. `k4opt init` writes a small one into a new workspace, as the user's
own file.

**A stage runs once, and only once.** Every stage has a signature, the hash of everything it is
made from. Equal signatures share one output, within a study, across a resume, and across studies
with `--reuse`. Reuse can never change a result, only the time it takes.

**Records are the truth.** Every candidate's `summary.json` is read back from disk and checked
before a study keeps it; a study's ledger (`trials.jsonl`) names each record by its hash.
Everything that reads a study back (`k4opt study`, publication, the figures, a strategy's
feedback) reads these records, never memory of the run.

**Resume only what is identical.** A study resumes only with the same problem, study, code, input
files and software. Mixing setups within one study is refused rather than silently allowed.

**Observe, do not assume.** k4opt runs stages under `strace` (`--observe files`) to record which
files each actually read. That is what lets a record say what a rerun needs, and what lets a stage
of another study be reused safely.

**Isolated attempts.** Each task runs in its own attempt directory, and `accepted.json` names the
attempt a record uses. The first outcome file written for an attempt is its outcome: the job's, or
the coordinator's note that it gave the attempt up. A late or duplicate execution can only fill a
directory nobody reads.

**A finished stage outlives its candidate.** Once the coordinator has accepted a stage, and checked
that what its signature says still holds, it writes `attempts/<id>.stage.json` (never changed or
removed). A resume, `--reuse` and the next evaluation of a lost candidate find the stage there and
check it as they check a recorded one; see `k4opt/execution/_kept.py` and `_reuse.py`.

**A lost evaluation is no result.** A task killed from outside, a job a batch system evicted or
lost, a node with other software: none of these says anything about the candidate. The coordinator
retries the task as a new attempt (`Backend.retries`), and if that is not enough the trial stays
running and is evaluated again under its number. Strategies and budgets only ever see results;
see `k4opt/execution/_drive.py` and `k4opt/optimization/_tree.py`.

**One scheduler, any batch system.** k4opt decides what runs when. A batch system is a
`JobManager` with four bounded calls (submit, query, find by tag, remove,
`k4opt/execution/batch/__init__.py`); `BatchBackend` (`batch/_backend.py`) does the rest: intent kept before
submission, ambiguous submissions found by their attempt's tag and never resubmitted, submissions
the batch system refuses for now asked again as jobs end, stray jobs removed under the study's
lock. Jobs run in an environment made from a recipe and checked against
the study's software, with no value of the coordinator's environment sent (`k4opt/software/recipe.py`).
The fake batch system in `tests/support/batch.py` runs the real jobs with injected faults.

**Optional dependencies stay optional.** Only one module imports Optuna; reading, publishing and
plotting studies work without it, and without the Key4hep stack.
