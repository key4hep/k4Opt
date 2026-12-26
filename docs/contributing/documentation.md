# Documentation

These pages are built with [Zensical](https://zensical.org) from `docs/`, configured in
`mkdocs.yml`, and published to GitHub Pages from `main`.

## Build locally

```bash
pip install -r docs/requirements.txt
pip install -e .
git clone https://github.com/key4hep/k4OptHub.git ../k4OptHub
python scripts/hub_catalog.py --hub ../k4OptHub   # the k4OptHub catalog
zensical serve        # http://localhost:8000, rebuilt on every change
zensical build --strict
```

The build needs no Key4hep stack. The k4OptHub section's guides live here, in `docs/hub/`; its
catalog is generated from a k4OptHub checkout and is not committed. The docs workflow generates it
from k4OptHub's `main` on every build, and builds daily.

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

### The k4OptHub catalog

`scripts/hub_catalog.py` writes two things from the files git tracks in a k4OptHub checkout:

- the pages in `docs/hub/explore/`;
- `docs/hub/hub.json`, the same content for k4Opt Studio, published as
  [`hub/hub.json`](https://key4hep.github.io/k4Opt/hub/hub.json).

Problems, samples and studies are read with k4opt, evaluators from their source: nothing of
k4OptHub is imported or run. `hub.json` (`k4opt.hub/1`) holds:

| Key | Holds |
| --- | --- |
| `hub`, `k4opt` | the k4OptHub commit it describes, whether the checkout was `modified`, and the k4opt commit k4OptHub pins |
| `files` | the SHA-256 of every file the entries are made of, and their text |
| `studies` | question, status and topics, and each configuration with its commands |
| `problems` | geometry, rules, parameters, samples, and each evaluator with what the problem gives it |
| `samples` | what each sample file fires, and which stages run |
| `evaluators` | what each evaluator says it measures, where it applies, and what it declares |

- `null` means that the source does not say.
- `map` of a problem, a configuration and an evaluator is what Studio draws, as `k4opt` makes it for
  recorded results. An evaluator is shown in the smallest problem that can use it.
- `incomplete` lists what an evaluator declares in a way that only running it could tell, such as
  metrics named by its settings.
- `error` says why this k4opt cannot read a file. k4OptHub pins a k4opt that may be older, so this
  is a warning. The files must load with the pinned k4opt, which the k4OptHub tests check.
- Two evaluators of one name, or a reference to a file that is not there, fail the build.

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
