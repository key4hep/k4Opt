# Getting help

## Ask k4opt

```bash
k4opt --help
k4opt run --help
```

`k4opt explain STUDY` says what a study does, and `k4opt check STUDY` whether it can run here. Neither simulates
anything.

## When something fails

- **A mistake in the study** is reported with its file and line before anything runs.
- **A candidate failed:** the line k4opt prints, and the column `why` in `results.csv`, say what happened. The logs of
  `ddsim` and `k4run` are in `candidates/<number>/samples/` beside the results.
- **The study stopped**, or you stopped it: give the same command again, and it goes on.
- **Candidates failed for a reason that is gone**, such as a full disk: give the same command with `--repeat-failed`.

## Ask people

- Questions, problems and ideas: [GitHub issues](https://github.com/key4hep/k4Opt/issues). Include the command, the
  error, and the output of `k4opt software show`.
- Key4hep itself: its [documentation](https://key4hep.github.io/key4hep-doc/).
