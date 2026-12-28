# Getting help

## Ask k4opt

Every command explains itself:

```bash
k4opt --help
k4opt optimize --help
```

Before running a study, `k4opt explain` says what it will do and how many simulations it runs at
most. `k4opt optimize STUDY --dry-run` then checks that it can start here: its geometry, evaluators,
settings and software. For a single candidate, `k4opt evaluate STUDY --dry-run` shows what each
stage would be run with. Neither runs anything.

## When something fails

- A trial that is `failed` or `invalid` has a message: `k4opt study trial DIR N` shows it.
- Each stage keeps its logs in the trial directory, for example
  `trial-000003/samples/gamma_10gev/simulation/attempts/<id>/ddsim.stderr.log`.
- An error in your own evaluator or strategy stops the study. The message gives the file and line,
  and the full traceback of an evaluator is in the `evaluator.log` it names, or in the terminal if it
  names none (`k4opt evaluate` without `--workers`).
- An interrupted study continues with `k4opt optimize STUDY --resume --output DIR`.
- Error messages name the file and key that caused them. `k4opt problem resolve PROBLEM` shows a
  problem as k4opt reads it.

## Ask people

- Questions, problems and ideas: [GitHub issues](https://github.com/key4hep/k4Opt/issues).
- Questions about a shared study or evaluator: the
  [k4OptHub issues](https://github.com/key4hep/k4OptHub/issues).
- The Key4hep stack itself: the [Key4hep documentation](https://key4hep.github.io/key4hep-doc/).

When reporting a problem, include the command, the error, and the output of
`k4opt software show`.
