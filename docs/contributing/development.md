# Development

## Set up

```bash
git clone https://github.com/key4hep/k4Opt.git
cd k4Opt
source setup.sh
```

`setup.sh` installs k4opt in editable mode, the development tools, and the pre-commit hooks, which
run on every `git commit`. Without CVMFS, `pip install -e ".[dev]"` in a Python 3.13.4+ environment
is enough for the unit tests.

## Test

```bash
python -m pytest -p xdist -n auto tests/unit          # no Key4hep stack needed
python -m pytest -p xdist -n auto tests/integration   # needs the stack ($K4GEO); runs ddsim and k4run
pre-commit run --all-files                            # ruff, mypy (strict), codespell, shellcheck, actionlint, ...
```

| Directory | Holds |
| --- | --- |
| `tests/unit/<component>/` | fast tests without the Key4hep stack |
| `tests/integration/<component>/` | tests that simulate and reconstruct; skipped without `$K4GEO` |
| `tests/fixtures/` | small realistic inputs, such as a mini geometry |
| `tests/support/` | shared helpers, including fake `ddsim` and `k4run` |

On a Slurm cluster, one integration test compares a CLD study run as jobs with the same study on
two local workers. It needs an [execution profile](../reference/profiles.md) and a scratch
directory, and submits about ten jobs (1 h and 4 GB each, two at once):

```bash
K4OPT_SLURM_PROFILE=perlmutter K4OPT_SLURM_DIR=$SCRATCH/k4opt-smoke \
    pytest tests/integration/execution/test_batch_cld.py -m "integration and slurm"
```

The visualization tests need Plotly, which the stack lacks:

```bash
pip install -r studio/requirements.txt && pip install --no-deps -e .
python -m pytest -p xdist -n auto tests/unit/publication tests/unit/visualization
```

k4Opt Studio has tests of its own ([k4Opt Studio](studio.md)).

## Continuous integration

| Job | When | What |
| --- | --- | --- |
| `lint` | every pull request (required) | pre-commit |
| `unit` | every pull request (required) | unit tests in the Key4hep container |
| `visualization` | every pull request (required) | tests of what reads studies, without the stack; a minimal installation |
| `studio` | every pull request (required) | Studio's tests and container, when something it depends on changed |
| `docs` | every pull request | builds this site strictly and checks the generated pages |
| `k4opthub` | every pull request | the quick tests of k4OptHub, and its export, with your k4opt |
| `integration` | nightly, and by hand | integration tests in the Key4hep container, about an hour |

A failure of `k4opthub` does not stop a merge. It says that a study, a problem or an evaluator of k4OptHub
does not work with your change. If you did not mean that, fix it here. If you did, adapt k4OptHub: it
stays on the k4opt it pins until every one of its tests passes with the newest one.

Run the integration tests on a branch, all of them or those of one folder or file:

```bash
gh workflow run ci.yml --ref <branch>
gh workflow run ci.yml --ref <branch> -f tests=tests/integration/execution
```

The nightly run uses the newest Key4hep nightly, so it is where a change in Key4hep that breaks k4opt
shows up. `tests/integration/optimization/test_local_builds.py` checks what k4opt assumes of local
builds: the variables `k4_local_repo` sets, and that a real package, built and copied, runs from its
copy.

Dependency updates are proposed weekly by Dependabot and merge once the required checks pass.

## Conventions

- US English (codespell), line length 100, `mypy --strict`.
- The command line is a thin layer over the library; it holds no logic.
- Keep the configuration a physicist writes as small as possible: before adding a key, ask whether
  someone describing a detector question needs it.
- A change that affects users changes the documentation in the same pull request.
