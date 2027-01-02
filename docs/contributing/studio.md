# k4Opt Studio

[k4Opt Studio](https://k4opt-dashboard.app.cern.ch/) is the web interface of k4Opt: static files in
`studio/`, written in TypeScript with React. Its server runs no code of its own. It serves these files,
and passes on the published studies from where they were
published: a study published there is in Studio at once, and nothing of it is in this repository.

`studio/README.md` says how to install, run, test and build it. Neither k4Opt nor its Python package
needs any of it, and developing Studio needs neither the Key4hep stack nor CERN.

## Two pages

| Page | Shows | May connect to |
| --- | --- | --- |
| `index.html` | the published studies (Results) and k4OptHub (Hub) | its own server, for the catalog, the snapshots, the commands, the software sheets and files, and the catalog of k4OptHub |
| `local.html` | results someone opens from their disk | nothing, not even its own server |

The browser enforces this: each page has a content security policy of its own, written into it by the
build (`studio/vite.config.ts`). So a private file is never opened on the first page, which leads to the
second.

A published study is shown only if its bytes have the checksum the catalog names. `?study=ID` opens its latest
results. With the snapshot, a link keeps showing what it showed:
`?study=ID&snapshot=DIGITS&inner=ID&trial=N&effects=1&view=study`. `inner` is there for a trial of an inner
study alone, and names the study that holds it. `effects=1` is there while the parameter effects are shown; the
snapshot holds them. `view` is there only where it differs from what the link shows by itself: the map without a
trial, `inner` or `effects`, the results with one.

## What it reads

Studio reads `results.json`, which `k4opt run` writes beside the results of every study
(`k4opt/run/export.py`, format `k4opt.results/1`): what the study is, what it varies and decides, and each
candidate with what it measured, what ran for it, what was tried inside it and what it was measured again as. Its
reader is `src/results/read.ts`, and the two change together.

It also holds the parameter effects (`effects`) and the commands to run a trial again (`commands`), both below.

## The list of studies

Without `study`, the address is that of the list, and says what is searched, filtered and sorted:
`?q=pi0&detector=CLD&detector=IDEA&sort=trials&as=table`. All of it happens in the browser (`src/catalog/`):

- **The catalog says everything.** The list reads no snapshot. A study's title, description, topics and authors,
  what it varies and what it is built of are in its entry, and so is its small plot. Python decides what is
  plotted and which trials are best.
- **Nothing is listed by hand.** The choices of a filter are the values the studies have. A detector's color follows
  from the name of its concept.
- **Search** needs every word, each at the start of a word of the study, or within one if it is longer than two
  letters. Particles are found by symbol, name or Geant4 name, and a charge is never ignored (`particles.ts`).
- **Back** returns to the same place: typing and filtering replace the entry of the browser's history, which also
  holds how far the reader scrolled.
- The list loads neither Plotly nor React Flow. They come with the first study.

## The Hub

`?hub` opens the map of what k4OptHub offers. Its list has a tab for each kind (`?hub&kind=measurement`) and one search
for all (`?hub&q=photon`). `?hub=KEY` opens an entry, by the file and class of a measurement, the file of a problem,
the key of samples, or the directory of a study.

- **Everything comes from `hub.json`**, which `k4opt hub export` writes and k4OptHub publishes with each
  merge into its `main`. A new entry is in Studio soon after, without a change here.
- **It is apart from Results.** Either works while the other is out of reach, and neither list asks for the files of
  the other. Only a published study asks for `hub.json`, once it is shown, for its link "Recipe in k4OptHub"
  (`src/hub/recipe.ts`). The links in the header lead back to what was shown last in each: a list, a study or an entry.
- **How entries are connected** is worked out in `src/hub/connections.ts`, both ways, from what the entries name
  themselves: `problem` of a configuration, `samples` and `measurements` of a problem.
  The pages, the search and "Recipe in k4OptHub" all ask it. `files` only lists what a recipe is made of and is no
  connection. An entry that is named but not in the Hub is shown as such. A row of the list and the page of its entry
  say how much uses it in the same words (`connectedText` in `src/hub/Connected.tsx`).
- **The map of the Hub** (`&view=map`, `columns` or `groups`; `&focus=KEY` chooses an entry, `&kind=KIND` highlights a
  kind) shows the same connections (`src/hub/atlas/`): `network.ts` makes marks and lines of the entries, `places.ts`
  arranges them, `names.ts` finds room for their names and `engine.ts` draws it all on a canvas, with the running
  lights on a second one above, and follows the pointer and the keyboard. The same catalog always gives the same
  places. Up to 60 entries are all named; of more, names come with zooming in. What the canvas shows, the panel
  beside it says in links. Once the entries were added on different days (`added`), a strip below the map shows the
  Hub as it was on any of them (`time.ts`): places stay those of today, and two entries are connected once both are
  there.
- **The colors of the Hub** are the reader's choice (`src/hub/scheme.ts`), kept in the browser as the theme is. To add a
  scheme, name it there and give it its colors for the light and the dark theme in `src/styles/schemes.css`.
- The map of an entry is the map of a study without results, drawn by the same code (`mapOfPlan` in
  `src/map/model.ts`).
- A published study finds itself in the Hub by the path of its study file, else its problem by its path, so either
  may have changed since, and its measurements by their code alone. `src/hub/compare.ts` says whether they have: it
  compares the path and the SHA-256 of every file the run read (`study.sources` of `results.json`) and of the code of
  each measurement (`map.measurements`) with those the same study file uses in k4OptHub now; the content alone never
  makes a file "the same". A file the run read without its SHA-256 leaves it open.

## The map of a study

The export holds a `map` beside the parameters, which `k4opt run` makes from the plan when the study starts
(`k4opt/run/studymap.py`): what runs at each level, what each task reads, what each parameter sets and what is
measured to decide, with how each sample is made, what each measurement declares and the geometry. Its task nodes
are named as the candidates' `tasks` name them (`0/g_1/simulation`), so the cards show how each task went. Studio
draws it (`src/map/`) and decides nothing of it.

- `read.ts` checks the map before it is drawn: every edge between two of its nodes, no cycle, every sample and
  parameter it names known, alike samples that are alike, at most 2,000 nodes and 10,000 edges. A map that does
  not hold together is refused alone: the results open, with a note that says why.
- `tests/fixtures/mapped-*.json` are what k4opt writes; `K4OPT_STUDIO_FIXTURES=1` with
  `tests/unit/run/test_studymap.py` writes them again.
- `model.ts` makes the cards of it, with what the trials of the top study recorded; `layout.ts` places them in
  columns, the same in every pass, so that folding moves only what is below. A pass is a step on the page, and
  each level with levels below it is a frame around the steps it repeats. React Flow
  (`@xyflow/react`) moves and zooms the canvas; it lays nothing out.
- The results are drawn the first time they are shown, and both views stay as they were while the file is open.
  Switching between them is an entry of the browser's history on the published page.

## The levels of a nested study

The export of a nested study holds its inner studies whole, each within the trial it tuned. Studio reads all of
them once, with the same reader, and finds them by their ids (`src/results/levels.ts`):

- An `inner` id is looked up in the snapshot that is open. It is never asked for from a server.
- A file is refused if two of its studies have one id, or if a study is not linked to the trial that holds it. Whether
  the selected trial is the best one is for the exporter to check. A trial that was interrupted may have no inner study, no selection or no measurement yet.
- What the reader chose to see is kept for each study of the open file, in memory alone (`Explorer.tsx`), and
  goes with the file. The view chosen last (`StudyView.tsx`) is where a study not seen before starts, in the next
  file as well, as the sizes of the panels are. The
  figure, the inspector and the table are made anew for each level, so that nothing late gets from one to another.
- On the published page, a change of level is an entry of the browser's history, and a selection replaces the
  entry. An entry left with no trial selected says so in its state, not in the address, so that a link passed on
  opens with the usual one. Neither reads the snapshot again. On the page for private files neither touches the address.

## Commands to run a trial again

`k4opt run` writes them (`k4opt/run/commands.py`, at most 16 MiB), and Studio only shows them:

- An export holds them as `commands`. A publication holds them in a file of its own, `commands/`, which is read
  when someone opens **Run this trial yourself**.
- What is private or was changed since the run is left out, with the reason. A new reason needs its text in
  `src/results/commands.ts`.
- `src/results/commands.ts` makes the text for the shell. A file may come from anyone, so it quotes every value and
  refuses what could run or write anything else. Studio runs nothing.
- `tests/commands.json` holds the commands of the study in `tests/fixtures/grid.json`, and
  `tests/fixtures/run-again.json` those of a study with a reconstruction, written by
  `tests/unit/run/test_run_again.py` with `K4OPT_STUDIO_FIXTURES=1`.

## Software sheet

A publication holds it in `software/`, beside the snapshot (`k4opt/run/sheet.py`), read when someone opens
**Provenance** or **Run this trial yourself**. `src/results/software.ts` reads it; `tests/software.json` is one that
k4opt wrote. It names the files published with the study by their SHA-256: Studio links to them as downloads under
their own names, and never shows their content.

## Parameter effects

k4opt computes the averages (`k4opt/run/effects.py`), and Studio draws them (`src/figure/effects.ts`):

- `results.json` holds them as `effects`, and so does each published snapshot. They are of the objectives of a
  search, or of each value a scan measured. `tests/fixtures/scan-effects.json` is written by
  `tests/unit/run/test_effects.py` (`K4OPT_STUDIO_FIXTURES=1`).
- They take at most 8 MiB (`MOST_BYTES`), and no more than leaves the file below the 50 MB Studio opens. Beyond
  that the averages by two parameters inside candidates go first, then all averages inside candidates, then the
  study's own averages by two parameters, each with the reason `size`.
- `effects.made_from` is a digest of what they are made from: the parameters, the candidates and the settings,
  not the software. `k4opt run` and `k4opt publish` keep those of the `results.json` there while it matches, and
  make them again otherwise.
- `src/results/effects.ts` checks them against the study before they are drawn. If they do not fit, they are refused
  alone, and the trials are shown.
- `src/figure/effectsText.ts` holds what is said of them, for the page and for the image alike.

## What is Python's and what is Studio's

- **Python** reads and checks studies, judges trials, finds the Pareto front, and measures.
- **Studio** shows what was recorded: it draws the trials on the axes a reader chooses, sorts the table,
  and says which trial is which. It works out no scientific value. An analysis that does, such as the
  importance of parameters or their effects, belongs in Python.

The parallel coordinates (`src/figure/parallel.ts`) also draw infeasible trials and those without a result. Numbers a study lists keep their distances on an axis,
so that a range can be drawn along it. They are painted on a canvas: Plotly's need `eval`, which the content
security policy forbids, and do not say which trial a line is.

## The container

```bash
docker build -t k4opt-studio studio
docker run --rm -p 8080:8080 k4opt-studio

# what it serves and passes on, and what it does not
K4OPT_STUDIO_IMAGE=k4opt-studio python -m pytest tests/unit/test_studio_container.py
```

Node.js builds the files and an unprivileged Nginx serves them on port 8080, as any user and with
nothing writable but `/tmp`. `/healthz` answers the probes.

Nginx passes on the kinds of files k4opt publishes, below `/data/`: the catalog, the snapshots of studies, the
commands of their trials, their software sheets, and the files their authors published. Those last are always
downloads (`application/octet-stream`, `Content-Disposition: attachment`, a sandboxing policy), never a page of
Studio's origin. It asks for
them by their names alone, without anything of the reader's request, and keeps those it read at hand while
the publication does not answer. `STUDIO_PUBLICATION` names another publication, by its address.

It passes on the catalog of k4OptHub in the same way, as `/data/hub.json`. k4OptHub publishes that file.
`STUDIO_HUB` names another one, by the full address of the file.

## Deployment on CERN OpenShift

`openshift/` holds the deployment, service and route, named `k4opt-dashboard` as the address is, in
the project `k4opt`. `.github/workflows/deploy-dashboard.yml` builds the image on every push to `main`
that touches `studio/` or `openshift/`, pushes it to `ghcr.io/key4hep/k4opt-dashboard`, and, when the
repository variable `DASHBOARD_DEPLOY` is `true`, rolls exactly that image out in the `production`
environment from a self-hosted runner with access to the OpenShift API.

Provisioned once, by hand: the OpenShift project; a deploying service account with a token, stored as
the secrets `OC_SERVER` and `OC_TOKEN` of the `production` environment; the self-hosted runner; and
the public GHCR package.

To go back to an earlier version:

```bash
oc rollout undo deployment/k4opt-dashboard -n k4opt
```
