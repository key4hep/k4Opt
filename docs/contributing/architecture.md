# Architecture

## Components

k4opt is organized in components, each a subpackage with its own public API (`__init__.py`),
errors, command group and tests. Imports go one way, which a unit test enforces:

```text
geometry, ddsim, k4run, software, evaluation      the tools: geometry copies, programs, the evaluator contract
        └─ problem ─ record ─ execution ─ optimization ─┬─ publication
                                                        └─ visualization
```

| Component | Responsibility |
| --- | --- |
| `geometry` | Find the addressable values of a DD4hep compact geometry and write a candidate's copy. |
| `ddsim`, `k4run` | Run one simulation or reconstruction, with protected options and logs. |
| `software` | Identify the software a stage runs on, and observe the files it reads. |
| `evaluation` | The evaluator contract: requests, results, measurements, reading EDM4hep. |
| `problem` | Read and validate problem files; plan a candidate's tasks. |
| `record` | A candidate's `summary.json`: written, read back and checked. |
| `execution` | Evaluate candidates: schedule tasks on workers, reuse stages, write records. |
| `optimization` | Studies: strategies, the ledger, resume, nested levels, reading results back. |
| `publication` | Portable snapshots of studies, and reading them back. |
| `visualization` | Plotly figures of studies. |

Shared modules at the top level (`errors`, `yamlio`, `xmlio`, `jsonio`, `hashing`, `revision`,
`program`, `terminal`) serve all components. A component uses another only through its public API
or its non-underscore modules. The dashboard (`dashboard/`) is not a component: it reads
publications like any user.

## Design decisions

**A problem is not a study.** What can be varied and how it is measured (the problem) is separate
from what is searched, on which events and by which criteria (the study). One problem serves many
studies, and their results compare.

**Evaluators are plain classes, and k4opt ships none.** There is no registry and no base class
requirement. What to measure is a physics decision, and its code lives with the physics: in a
workspace or in k4OptHub.

**A stage runs once, and only once.** Every stage has a signature, the hash of everything it is
made from. Equal signatures share one output, within a study, across a resume, and across studies
with `--reuse`. Reuse can never change a result, only the time it takes.

**Records are the truth.** Every candidate's `summary.json` is read back from disk and checked
before a study keeps it; a study's ledger (`trials.jsonl`) names each record by its hash.
Everything that reads a study back (`k4opt study`, publication, the dashboard, a strategy's
feedback) reads these records, never memory of the run.

**Resume only what is identical.** A study resumes only with the same problem, study, code, input
files and software. Mixing setups within one study is refused rather than silently allowed.

**Observe, do not assume.** k4opt runs stages under `strace` (`--observe files`) to record which
files each actually read. That is what lets a record say what a rerun needs, and what lets a stage
of another study be reused safely.

**Isolated attempts.** Each task runs in its own attempt directory, and `accepted.json` names the
attempt a record uses. This keeps retries and future batch execution from overwriting each other's
files.

**Optional dependencies stay optional.** Only one module imports Optuna; reading, publishing and
plotting studies work without it, and without the Key4hep stack.
