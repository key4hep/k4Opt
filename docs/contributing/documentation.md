# Documentation

These pages are built with [Zensical](https://zensical.org) from `docs/`, configured in
`mkdocs.yml`, and published to GitHub Pages from `main`.

## Build locally

```bash
pip install -r docs/requirements.txt
pip install --no-deps -e .
python scripts/hub_catalog.py   # the k4OptHub catalog, docs/hub/explore/
zensical serve        # http://localhost:8000, rebuilt on every change
zensical build --strict
```

The build needs no Key4hep stack. The k4OptHub section's guides live here, in `docs/hub/`; its
catalog is generated from the file k4OptHub publishes and is not committed. The docs workflow
generates it on every build, and builds daily.

## Where things go

| Section | Holds | Written as |
| --- | --- | --- |
| Getting started | the path from installation to a first result | a tutorial: do this, see that |
| Guides | how to do one task | a recipe around a runnable example |
| Concepts | why things are the way they are | explanation, through physics examples |
| Reference | every key, option and field | tables, complete and terse |
| Contributing | how to work on k4opt itself | for developers |

Each fact has one home. Link to it instead of repeating it.

## Examples are the source

Configurations shown in the docs are included from the example files, not pasted:

```markdown
--8<-- "examples/workspace/studies/quickstart.yaml"
```

Short inline fragments are fine when they illustrate one key. Numbers, timings, outputs and
figures shown in the docs come from real runs; say which stack and how many events they came from.
`scripts/docs_figure.py` draws a study's trials into the light and dark images of a page.

## Generated pages

`docs/reference/cli.md` is generated from the argument parser. After changing a command's help:

```bash
python scripts/cli_reference.py
```

### k4OptHub as one file

`k4opt hub export` writes what a k4OptHub checkout holds to `hub.json`. k4OptHub's CI runs it for
every change with the k4opt it pins, and publishes the file at
[key4hep.github.io/k4OptHub/hub.json](https://key4hep.github.io/k4OptHub/hub.json). The catalog here
and k4Opt Studio show that file. To see the catalog of your own checkout:

```bash
k4opt hub export ../k4OptHub --output hub.json
python scripts/hub_catalog.py hub.json
```

It loads the evaluators, as a study does, and reads the problems and studies. Nothing is simulated,
and only files that git tracks are read. The file (`k4opt.hub/1`) holds:

| Key | Holds |
| --- | --- |
| `hub`, `k4opt` | the k4OptHub commit it describes, whether the checkout was `modified`, and the k4opt commit k4OptHub pins |
| `labels` | the groups of labels, in the order they are shown |
| `files` | the SHA-256 of every file the entries are made of, and the text of the `.yaml`, `.py` and `.md` ones |
| `studies` | question, status and topics, and each configuration with its commands |
| `problems` | geometry, rules, parameters, samples, and each evaluator with its settings and its metrics |
| `samples` | what each sample file gives: what is fired, and which stages it writes (a problem's [`stages`](../reference/problem.md#stages) may add the rest) |
| `evaluators` | what each evaluator says it measures, where it applies, and what it declares |

- `null` means that the source does not say.
- `map` of a problem, a configuration and an evaluator is what Studio draws, as for recorded
  results. An evaluator is shown in the smallest problem that can use it.
- `namesMetrics` says that an evaluator has further metrics, which its settings name. Those of a
  problem are in the problem's `bindings`.
- `required` says that a problem should mark the evaluator `required: true`.
- `bySample` of a binding holds the collections and settings that only some of its samples have.
- These fail the export: a file that k4opt cannot read or load, two evaluators of one name,
  settings, collections or metrics that an evaluator does not declare, and a file that is used but
  not there or not tracked by git.

To add a field, in this order: write it here, update the k4opt that k4OptHub pins, then show it in
`scripts/hub_catalog.py` or Studio. Remove one in the reverse order.

## What is checked

`tests/unit/docs/` checks, without the Key4hep stack:

- every YAML block in the docs parses, and every `k4opt` command line parses;
- every example problem and study loads, and its objectives name declared metrics;
- every included file exists;
- the reference tables of the problem and study files list exactly the keys the code accepts;
- `cli.md` is current.

The `docs` CI job builds the site with `--strict`, which fails on broken internal links and
anchors. The nightly integration tests run the quickstart.

## Style

Write for a physicist who wants to answer a question, not for someone who wants to understand the
code. Start with what the reader wants to do, show the simplest working example first, keep
paragraphs short, and state units. Mark planned functionality as planned.
