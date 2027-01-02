# k4Opt Studio

Look at detector optimization studies in the browser: their trials on any two objectives or parameters,
in a sortable table, and one by one with values, uncertainties, constraints, timing and provenance. Its Hub
shows the studies, problems, samples and measurements of k4OptHub, and how to use them.

It is at [k4opt-dashboard.app.cern.ch](https://k4opt-dashboard.app.cern.ch/), with the published studies and
a page for your own, which never leave your browser.

## Develop

You need Node.js 24 or newer, and nothing of Key4hep or CERN.

```bash
cd studio
npm ci            # install
npm run dev       # run it, reloading as you edit, with the published studies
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

The tests need no network. `STUDIO_PUBLICATION=https://... npm run dev` shows another publication, and
`k4opt publish` with a local web server makes one to try.

## Where things are

| Path | Holds |
| --- | --- |
| `index.html`, `src/pages/Published.tsx` | the published studies: the list of them, or one (`Study.tsx`); and the Hub (`HubPage.tsx`). Each is loaded when it is wanted |
| `local.html`, `src/pages/Local.tsx` | results from the reader's disk, on a page without any connection |
| `src/publication.ts` | asking for the catalog, the studies, their averages and the Hub: the one place that connects |
| `src/catalog/` | the list of studies: what the catalog says of each (`entry.ts`), search, suggestions and filters (`search.ts`, `suggest.ts`, `particles.ts`; no React), the rows, cards and table with their small plots |
| `src/hub/` | the catalog of k4OptHub: reading it (`read.ts`), its addresses (`link.ts`), search and wording (`search.ts`, `words.ts`), and how to use a measurement (`usage.ts`), without React; its list (`Hub.tsx`), the page of an entry (`Item.tsx`), the map of how they are connected (`atlas/`), and the choice between them (`Views.tsx`) |
| `src/results/` | reading an export, finding its inner studies (`levels.ts`), naming and wording its values, the table's columns; the averages of the parameter effects (`effects.ts`); no React |
| `src/filter.ts` | which trials the reader keeps, for the figure, the table and the counts alike; no React |
| `src/figure/` | drawing the trials: as marks (`draw.ts`) with Plotly, which `Plot.tsx` alone calls, as lines (`parallel.ts`) and as parameter effects (`effects.ts`) on a canvas |
| `src/map/` | the Study view: the map of a study, its layout and its cards |
| `assets/detectors/` | 3D models of detectors, each named as its compact file |
| `src/components/` | the parts of a page |
| `src/styles/tokens.css` | every color and font, light and dark |
| `nginx.conf`, `publication.conf`, `start.sh` | the server of the container |
| `tests/*.json` | what the tests compare Studio with, written by k4opt |
| `tests/made.ts` | a made-up study of four parameters, for the tests of the parameter effects |

A trial is named by its study's id and its number, `[id, number]`, everywhere: in the selection, the
table and the `customdata` of a figure's points. Never by its place in a list.

Which rules Studio shares with k4Opt, and how it is deployed, is in
[the documentation](https://key4hep.github.io/k4Opt/contributing/studio/).

`tests/fixtures/nested.json` is a study of three levels that k4opt ran with made-up measurements.
`quickstart.json` is a real run of a scan of two ECAL cell sizes, of 50 photons, `grid.json` one of
`cld-pi0-grid.yaml`, and `synthetic.json` holds made-up numbers. These four were written by an earlier k4opt and
converted to `results.json`, every number kept, so they also hold a map, effects and commands.
`confirmed.json` is a real run of `examples/workspace/studies/fewest_channels.yaml`, with its best candidate
measured again on new events. None is part of the website.
