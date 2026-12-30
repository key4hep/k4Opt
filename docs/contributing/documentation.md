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

The build needs no Key4hep stack.

## Where things go

| Section | Holds | Written as |
| --- | --- | --- |
| Getting started | the path from installation to a first result | a tutorial: do this, see that |
| Guides | how to do one task | a recipe around a runnable example |
| Reference | every key, option and field | tables, complete and terse |
| Contributing | how to work on k4opt itself | for developers |

Each fact has one home. Link to it instead of repeating it.

## Examples are the source

Configurations shown in the docs are included from the example files, not pasted:

```markdown
--8<-- "examples/workspace/studies/cell_size.yaml"
```

Short inline fragments are fine when they illustrate one key. Numbers, timings, outputs and
figures shown in the docs come from real runs; say how many events they came from.

## Generated pages

`docs/reference/cli.md` is generated from the argument parser. After changing a command's help:

```bash
python scripts/cli_reference.py
```

## What is checked

`tests/unit/docs/` checks, without the Key4hep stack:

- every `k4opt` command line in the docs parses;
- every YAML example is a part of a study that k4opt accepts;
- every class in the Python examples works as a measurement, and its test passes;
- every example study can be planned (`k4opt explain`);
- every included file exists;
- the tables of [Study file](../reference/study.md) list exactly the keys and units k4opt knows;
- `cli.md` is current.

The `docs` CI job builds the site with `--strict`, which fails on broken internal links and anchors.

## Style

Write for a physicist who wants to answer a question, not for someone who wants to understand the
code. Start with what the reader wants to do, show the simplest working example first, keep
paragraphs short, and state units. Mark planned functionality as planned.
