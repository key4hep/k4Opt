# Reproducibility

A detector optimization result is useful only if others can tell how it was obtained, and
obtain it again. k4Opt records this as a side effect of running, so no bookkeeping is left to the
physicist.

## What every result records

Each candidate's `summary.json` holds:

- the parameter values, and where each was written;
- the events and seed of every stage, and the exact command each stage ran;
- the evaluators' names, versions and a hash of their code;
- the geometry's fingerprint and every change made to it;
- the software: the Key4hep build, the system, and a hash of every environment variable that can
  change a result;
- the files each stage was observed to read, and those each evaluator opened, with their hashes;
- every measurement, with its unit and uncertainty, and how the candidate was judged.

A study records the problem, the study file and the software it was started with.

## The software

`k4opt software show` prints what the current shell runs on and an `id`: two shells with the same
id run on the same software. Key4hep nightlies reuse their paths: the `latest` nightly is a
different build every day. k4opt therefore identifies the software by what is there, not by its
path.

## Strict resume

A study resumes only with exactly what it was made with: the same problem and study content, the
same code, the same input files and the same software. `k4opt optimize` therefore runs a study from
[copies of your code](../guides/large-studies.md#keep-working-while-it-runs) and resumes it from
them: what you edit meanwhile takes effect in the next study. What is not copied, such as the
Key4hep stack and event files, must not have changed: a resume that would mix results of two setups
is refused, with what changed. To continue after a change, start a new study; use `--reuse` to keep
what still applies.

## Rerunning

The same study file on the same software runs every stage with the same seeds. A nightly build
is overwritten by a later one, so a study can be rerun exactly only while its build exists; its
record still says what it ran on. When publishing, `k4opt publish` collects what a rerun needs
beyond the stack (local code, input files), with your approval.
