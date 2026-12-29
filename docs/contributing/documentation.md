# Documentation

These pages are built with [Zensical](https://zensical.org) from `docs/`, configured in
`mkdocs.yml`, and published to GitHub Pages from `main`.

## Build locally

```bash
pip install -r docs/requirements.txt
pip install --no-deps -e .
zensical serve        # http://localhost:8000, rebuilt on every change
zensical build --strict
```

The build needs no Key4hep stack. The guides to k4OptHub live here, in `docs/hub/`. What k4OptHub
holds is shown in k4Opt Studio alone.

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
[key4hep.github.io/k4OptHub/hub.json](https://key4hep.github.io/k4OptHub/hub.json). k4Opt
Studio shows that file. To write it from your own checkout:

```bash
k4opt hub export ../k4OptHub --output hub.json
```

It loads the evaluators, as a study does, and reads the problems and studies. Nothing is simulated,
and only files that git tracks are read. The file (`k4opt.hub/1`) holds:

| Key | Holds |
| --- | --- |
| `hub`, `k4opt` | the k4OptHub commit it describes, whether the checkout was `modified`, and the k4opt commit k4OptHub pins |
| `labels` | the groups of labels, in the order they are shown |
| `files` | the SHA-256 of every file the entries are made of, and the text of the `.yaml`, `.py` and `.md` ones |
| `studies` | question, status and topics, and each configuration with its commands, and for each level its strategy and the files that its settings name (`strategyFiles`) |
| `problems` | geometry file, parameters, samples, and each evaluator with its settings and its metrics |
| `samples` | what the problems simulate: each gun or file of events once, with a title, what varies in it (`settings`; one without values is set by a parameter), and the YAML that makes it. A scan is one entry |
| `evaluators` | each evaluator class (`FILE.py:Class`) but those whose name begins with `_`, a `name` that a problem may give it, what `k4opt evaluator show --json` prints of it, and what its [Markdown file](../reference/evaluator-api.md#description) (`page`) says of it; a mistake in that file stops the export |

- `null` means that the source does not say.
- `map` of a problem, a configuration and an evaluator is what Studio draws, as for recorded
  results. An evaluator is shown in the smallest problem that can use it.
- `added` is the day the entry's file was first committed, also under an earlier name; for a study,
  that of its first configuration, and for samples that of the first problem. A file that was deleted
  counts from its return. It is `null` for a file that is not committed yet and for a checkout without its whole history (`git clone --depth`).
- Samples are the same if their guns are written with the same values and units, or if they read the
  same path, whatever they are called and whichever way they are simulated. `samples` of a problem says
  what it calls them, and the physics list.
- `files` of a problem lists every file it is made of, with those of its evaluators. `files` of a
  configuration lists what it adds to its problem's: the study file, what that includes, and the
  code of its own strategies. Being in such a list does not mean that an entry is used directly.
- What uses an entry is not said twice: it follows from `problem` of a configuration, and from `samples` and
  `bindings` of a problem.
- `namesMetrics` says that an evaluator has further metrics, which its settings name; `metricPatterns` has
  the words for them, such as `resolution_at_*`. Those of a problem are in the problem's `bindings`.
- `required` says that a problem should mark the evaluator `required: true`.
- These fail the export: a file that k4opt cannot read or load,
  settings, collections or metrics that an evaluator does not declare, and a file that is used but
  not there or not tracked by git.

To add a field, in this order: write it here, update the k4opt that k4OptHub pins, then show it in
Studio. Remove one in the reverse order.

## What is checked

`tests/unit/docs/` checks, without the Key4hep stack:

- every YAML block in the docs parses, and every `k4opt` command line parses;
- every example problem and study loads, and its objectives name declared metrics;
- k4opt accepts every evaluator in the Python examples, and the example of a test passes;
- every included file exists;
- the reference tables of the problem and study files list exactly the keys the code accepts;
- `cli.md` is current.

The `docs` CI job builds the site with `--strict`, which fails on broken internal links and
anchors. The nightly integration tests run the quickstart.

## Style

Write for a physicist who wants to answer a question, not for someone who wants to understand the
code. Start with what the reader wants to do, show the simplest working example first, keep
paragraphs short, and state units. Mark planned functionality as planned.
