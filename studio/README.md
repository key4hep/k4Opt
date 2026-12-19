# k4Opt Studio

Look at a detector optimization study in the browser: its figures, every trial in a sortable table,
and for the selected trial its values, uncertainties, constraints, timing and provenance.

Open it at [k4opt-dashboard.app.cern.ch](https://k4opt-dashboard.app.cern.ch/), and drop in a study of
your own, exported with `k4opt study export DIR --format json`. The file stays in your browser.

## Develop

You need Node.js 24 or newer, and nothing of Key4hep or CERN.

```bash
cd studio
npm ci            # install
npm run dev       # run it, reloading as you edit
npm run lint      # npm run format fixes what it can
npm run typecheck
npm test          # unit tests
npm run build     # into dist/, static files for any web server and any path
npx playwright install chromium  # once
npm run e2e       # tests of the build in a browser
```

**On lxplus, or any home directory on AFS or EOS,** work in a clone on the local disk. The packages
are about 200 MB in 1,800 files, the test browser as much again:

```bash
git clone https://github.com/key4hep/k4Opt.git /tmp/$USER/k4Opt && cd /tmp/$USER/k4Opt/studio
export npm_config_cache=/tmp/$USER/npm PLAYWRIGHT_BROWSERS_PATH=/tmp/$USER/playwright
```

## Where things are

| Path | Holds |
| --- | --- |
| `src/App.tsx` | the open study and the selected trial: all the state there is |
| `src/results/` | reading an export, naming and wording its values, the table's columns; no React |
| `src/figure/` | the figures k4Opt drew, in Studio's surroundings; `Plot.tsx` alone calls Plotly |
| `src/components/` | the parts of the page |
| `src/styles/tokens.css` | every color and font, light and dark |
| `src/examples/` | the bundled study and its figures |
| `scripts/` | Python: writes the figures and what the tests expect |

A trial is named by its study's id and its number, `[id, number]`, everywhere: in the selection, the
table and the `customdata` of a figure's points. Never by its place in a list.

The figures come from Python. How the bundled ones are made, which rules Studio shares with k4Opt, and
how it is deployed is in [the documentation](https://key4hep.github.io/k4Opt/contributing/studio/).

`src/examples/quickstart.json` is a real run of `examples/workspace/studies/quickstart.yaml` on
9 December 2026: 50 photons for each of two cell sizes, a demonstration of the workflow and no
measurement. `tests/fixtures/synthetic.json` holds made-up numbers.
