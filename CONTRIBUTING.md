# Contributing to k4opt

k4opt is a detector optimization framework for Key4hep. It is organized by
**component**: each component is a subpackage with its own public API, errors,
CLI command group, docs page and tests: `geometry`, `ddsim`, `k4run`, `software`, `evaluation`,
`problem`,
`record`, `execution`, `optimization`, `publication` and `visualization`, each depending only on
those before it (`problem` <- `record` <- `execution` <- `optimization` <- `publication`,
`visualization`). The Streamlit dashboard is no component: it lives in `dashboard/` and uses
`publication` and `visualization` like any user.

    k4opt/
      __init__.py      version + K4OptError, nothing else
      errors.py        error base classes shared by all components
      frozen.py        immutable copies of JSON-like data, shared by components that store it
      yamlio.py        strict YAML loading, shared by components that read YAML files
      xmlio.py         secure XML parsing, and values of XML files set by XPath in a private copy
      jsonio.py        atomic publication of complete files: never over another, or replacing one whole
      hashing.py       files by content: each version of a file hashed once per process
      revision.py      git revisions and the identity of k4opt's own code, for provenance
      terminal.py      colors and widths of terminal output, shared by the command lines
      cli.py           the `k4opt` command; each component adds a command group
      <component>/     public API in __init__.py; errors.py, cli.py (register()), ...
    dashboard/         the Streamlit app, its container and pinned requirements
    openshift/         the dashboard's deployment on CERN OpenShift
    tests/
      unit/<component>/          no Key4hep stack needed
      integration/<component>/   need the stack ($K4GEO) and are skipped without it
      fixtures/<component>/      small realistic inputs
      support/                   helpers shared by tests
    docs/<component>.md          reference documentation of a component
    examples/standalone/         one problem, its study and its evaluator, side by side
    examples/workspace/          a workspace (.k4opt-root): problems, fragments, studies, code

Rules of thumb:

- Components share the top-level modules (`k4opt.errors`, `k4opt.frozen`,
  `k4opt.yamlio`, `k4opt.xmlio`, `k4opt.jsonio`, `k4opt.hashing`, `k4opt.revision`, `k4opt.terminal`). A component uses
  another through its public API (`k4opt.<component>`) or, inside k4opt, through that
  component's modules without a leading underscore (`k4opt.problem.plan`), never through its
  `_private` modules; imports go one way only (a unit test checks it).
- Users import from the component (`from k4opt.geometry import GeometrySource`),
  never from its private modules.
- The CLI is a thin wrapper over the library; it holds no logic.
- Keep the user-facing configuration as small as possible; ask whether a physicist
  describing an optimization problem needs a knob before adding one.
- Spelling is US English (enforced by codespell). Line length 100.
- `source setup.sh` sets up the Key4hep stack, a venv and the pre-commit hooks;
  `pre-commit run --all-files` must pass, as must `mypy` (strict), `pytest`.

## k4opt and k4OptHub

Scientific contributions (problems of real detectors, physics samples, evaluators that measure
physics, studies and their results) belong in [k4OptHub](https://github.com/key4hep/k4OptHub),
which depends on k4opt. k4opt's own examples, tests and documentation never depend on k4OptHub:
keep them small, self-contained and labeled as demonstrations. A limitation a k4OptHub study
runs into is fixed here in general terms, with a test of its own on k4opt's fixtures.

## Before you push

```bash
source setup.sh                     # Key4hep stack, venv, editable install, git hooks
pre-commit run --all-files          # ruff, mypy (strict), codespell, shellcheck, actionlint, ...
python -m pytest -p xdist -n auto tests/unit   # every core; add tests/integration with $K4GEO
```

CI runs the tests in the Key4hep container with `.github/scripts/pytest-in-key4hep.sh`: the unit
tests in one job, the integration tests in shards (`integration (1/6)`, ...) on runners of their own,
split by `pytest-split` so that each takes about as long, by the durations in
`tests/integration/durations.json`. A test it has no duration for still runs, counted as an average
one. When the shards drift apart (each job prints its slowest tests), measure them again as CI runs
them, on two workers:

```bash
python -m pytest -p xdist -p pytest_split.plugin -n 2 tests/integration \
  --store-durations --durations-path=tests/integration/durations.json
```

The visualization and dashboard tests need Plotly and Streamlit, which the Key4hep stack lacks, and
are skipped without them (the studies they show are grid studies, which need no Optuna); CI runs
them in its `dashboard` job, which
also type-checks `dashboard/` and builds and probes its container (see `docs/dashboard.md`):

```bash
pip install -r dashboard/requirements.txt && pip install --no-deps -e .
python -m pytest -p xdist -n auto tests/unit/publication tests/unit/visualization tests/unit/dashboard
```
