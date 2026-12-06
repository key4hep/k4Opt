# Problems and studies

A k4Opt study is described by two files, because a design question and what is done with it
change at different speeds.

The **problem** describes what can be varied and how a candidate is measured:

- the detector geometry it starts from;
- the **parameters** that vary between candidates, and where each value goes;
- the **samples**: the events a candidate is measured on, and how they are simulated and
  reconstructed;
- the **evaluators**: what is measured on them.

The **study** says what to do with a problem:

- how many **events** of each sample, and the **seed**;
- which parameters are searched, and in which **domain**; the others are fixed;
- the **objectives** and **constraints** a candidate is judged by;
- the **strategy** that proposes candidates, and how many **trials**.

One problem serves many studies: a quick scan on few events, a careful optimization, a check of
the winner on new events, a study of a different trade-off. They all measure candidates the same
way, so their results compare, and stages they have in common are [reused](reuse.md).

```text
problem ── what can vary, how it is measured
   │
   ├── study: scan 4 cell sizes, 1000 photons, minimize residual and cell count
   ├── study: optimize cell size in [2.5, 20] mm, 30 trials
   └── study: one candidate, 8 mm, 10 000 photons, other seed
```

## Candidates and trials

A **candidate** is one set of parameter values: one detector design. Evaluating it builds its
geometry, runs the stages of every sample, and calls every evaluator. A **trial** is one
candidate of a study, numbered in the order proposed, with how it ended: `valid` (feasible or
not), `invalid`, `failed`, and a few others ([Statuses](../reference/statuses.md)).

## The workspace

Problems, studies, evaluators and shared fragments live in a **workspace**: a directory marked by
an empty `.k4opt-root` file. Every path in these files is relative to it, so they can be moved
together and shared as a unit, as [k4OptHub](../hub/index.md) does.
