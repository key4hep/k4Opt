# Validation

## Before you push

```bash
source setup.sh
pre-commit run --all-files
python -m pytest tests
k4opt hub export --output generated/hub.json   # what the catalog and k4opt Studio will show
```

The tests read every problem and study as k4opt would run them: the schema, the composed files,
the evaluators they name, and that every objective and constraint names a metric its evaluator
declares. They need no simulation. Once merged, a study appears in the
[catalog](../explore/index.md) within a day: it is built from the study's README and what the
evaluators declare.

## What CI checks

| When | What |
| --- | --- |
| every pull request | formatting and spelling; every problem and study; the evaluator tests; every study README has what the catalog shows (topics, title, status, question) |
| every pull request | the catalog generated from your branch, and the documentation site built with it; the commands of the k4OptHub pages checked against the pinned k4opt |
| every night, and by hand | also the slow statistical checks, and the tests that build geometries and simulate (`stack`) |

Run the nightly checks on your branch with `gh workflow run ci.yml --ref <branch>`.

## Before asking for review

- The study runs end to end at low statistics on the current Key4hep build.
- Every geometry it builds is checked: overlaps, IDs within the readout, what the rules of
  `geometry.set` produce at the extremes of the scanned range.
- The README states the validation done, with the numbers.
