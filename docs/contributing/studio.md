# k4Opt Studio

[k4Opt Studio](https://k4opt-dashboard.app.cern.ch/) is the web interface of k4Opt: static files in
`studio/`, written in TypeScript with React. Its server runs no code of its own. It serves these files,
and passes on the published studies from where [`k4opt publish`](../guides/share-and-reproduce.md) put
them: a study published there is in Studio at once, and nothing of it is in this repository.

`studio/README.md` says how to install, run, test and build it. Neither k4Opt nor its Python package
needs any of it, and developing Studio needs neither the Key4hep stack nor CERN.

## Two pages

| Page | Shows | May connect to |
| --- | --- | --- |
| `index.html` | the published studies (Results) and k4OptHub (Hub) | its own server, for the catalog, the snapshots, the parameter effects, the commands and the catalog of k4OptHub |
| `local.html` | results someone opens from their disk | nothing, not even its own server |

The browser enforces this: each page has a content security policy of its own, written into it by the
build (`studio/vite.config.ts`). So a private file is never opened on the first page, which leads to the
second.

A published study is shown only if its bytes have the checksum the catalog names. `?study=ID` opens its latest
results. With the snapshot, a link keeps showing what it showed:
`?study=ID&snapshot=DIGITS&inner=ID&trial=N&effects=DIGITS&view=study`. `inner` is there for a trial of an inner
study alone, and names the study that holds it. `effects` is there while the parameter effects are shown, and
names the averages. `view` is there only where it differs from what the link shows by itself: the map without a
trial, `inner` or `effects`, the results with one.

## The list of studies

Without `study`, the address is that of the list, and says what is searched, filtered and sorted:
`?q=pi0&detector=CLD&detector=IDEA&sort=trials&as=table`. All of it happens in the browser (`src/catalog/`):

- **The catalog says everything.** The list reads no snapshot. A study's title, description, topics and authors,
  what it varies and what it is built of are in its entry, and so is its small plot. k4opt decides what is plotted
  and which trials are best (`k4opt/publication/preview.py`).
- **Nothing is listed by hand.** The choices of a filter are the values the studies have. A detector's color follows
  from the name of its concept.
- **Search** needs every word, each at the start of a word of the study, or within one if it is longer than two
  letters. Particles are found by symbol, name or Geant4 name, and a charge is never ignored (`particles.ts`).
- **Back** returns to the same place: typing and filtering replace the entry of the browser's history, which also
  holds how far the reader scrolled.
- The list loads neither Plotly nor React Flow. They come with the first study.

## The Hub

`?hub` opens the map of what k4OptHub offers. Its list has a tab for each kind (`?hub&kind=evaluator`) and one search
for all (`?hub&q=photon`). `?hub=KEY` opens an entry, by the file and class of an evaluator, the file of a problem or of
samples, or the directory of a study.

- **Everything comes from `hub.json`**, which [k4OptHub publishes](documentation.md#k4opthub-as-one-file) with each
  merge into its `main`. A new entry is in Studio soon after, without a change here.
- **It is apart from Results.** Either works while the other is out of reach, and neither list asks for the files of
  the other. Only a published study asks for `hub.json`, once it is shown, for its link "Recipe in k4OptHub"
  (`src/hub/recipe.ts`). The links in the header lead back to what was shown last in each: a list, a study or an entry.
- **How entries are connected** is worked out in `src/hub/connections.ts`, both ways, from what the entries name
  themselves: `problem` of a configuration, `sampleFiles` and `bindings` of a problem, `includes` of a sample file.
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
- A published study finds its problem in the Hub by its name alone, so the problem may have changed since, and its
  evaluators by their code alone. For a published study `src/hub/compare.ts` says whether it has: it compares the path and the checksum of every
  file the run recorded with those the same study file uses in k4OptHub now. The recorded problem says where each input
  was; the content alone never makes a file "the same". A file from outside k4OptHub, such as a steering file of the
  reconstruction, leaves it open. While a file of the run may be any file of k4OptHub, none of them is called added.

## The map of a study

The export holds a `map` beside the study (`study_map` in `k4opt/optimization/studymap.py`): what runs at each
level, what each task reads, what each parameter sets and what is measured to decide. Studio draws it
(`src/map/`) and decides nothing of it.

- `read.ts` checks the map before it is drawn: every edge between two of its nodes, no cycle, every pointer into
  the definition beside it, alike samples that are alike, at most 2,000 nodes and 10,000 edges. A map that does
  not hold together is refused alone: the results open, with a note that says why.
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
- A file is refused if two of its studies have one id, or if a study is not linked to the trial that holds it, as
  `check_inner` (`k4opt/optimization/_results.py`) has it. Whether the selected trial is the best one is
  Python's to check. A trial that was interrupted may have no inner study, no selection or no measurement yet.
- What the reader chose to see is kept for each study of the open file, in memory alone (`Explorer.tsx`), and
  goes with the file. The view chosen last (`StudyView.tsx`) is where a study not seen before starts, in the next
  file as well, as the sizes of the panels are. The
  figure, the inspector and the table are made anew for each level, so that nothing late gets from one to another.
- On the published page, a change of level is an entry of the browser's history, and a selection replaces the
  entry. An entry left with no trial selected says so in its state, not in the address, so that a link passed on
  opens with the usual one. Neither reads the snapshot again. On the page for private files neither touches the address.

## Commands to run a trial again

k4opt makes them from the records of a study (`k4opt/optimization/commands.py`), and Studio only shows them:

- An export holds them as `commands`. A publication holds them in a file of its own, `commands/`, which is read
  when someone opens **Run this trial yourself**.
- k4opt leaves out what is private or was changed since the run, and gives the reason. A new reason needs its text
  in `src/results/commands.ts`.
- `src/results/commands.ts` makes the text for the shell. A file may come from anyone, so it quotes every value and
  refuses what could run or write anything else. Studio runs nothing.
- `tests/commands.json` holds the commands of the study in `tests/fixtures/grid.json`.

## Parameter effects

k4opt averages (`k4opt/optimization/effects.py`), and Studio draws (`src/figure/effects.ts`):

- An export holds the averages as `effects`. A publication holds them in a file of its own, `effects/`, since they
  can be made again for the same snapshot. The page asks for that file once the tab is opened.
- `src/results/effects.ts` checks them against the study before they are drawn. If they do not fit, they are refused
  alone, and the trials are shown.
- `src/figure/effectsText.ts` holds what is said of them, for the page and for the image alike.

`tests/benchmarks/effects.py` measures how well the averages describe known functions. Run it after a change of the
model or of what decides whether averages are shown: `python tests/benchmarks/effects.py --help`.

## What is Python's and what is Studio's

- **Python** reads and checks studies, judges trials, finds the Pareto front, and measures.
- **Studio** shows what was recorded: it draws the trials on the axes a reader chooses, sorts the table,
  and says which trial is which. It works out no scientific value. An analysis that does, such as the
  importance of parameters or their effects, belongs in Python.

Four things are in both languages, because Studio needs them for files Python has not seen. Change them
together; the tests compare Studio with Python:

| In Python | In Studio |
| --- | --- |
| `trials_figure` (`k4opt/visualization/trials.py`) | `src/figure/draw.ts` |
| `parallel_figure` (`k4opt/visualization/analysis.py`) | `src/figure/parallel.ts` |
| how a number reads (`k4opt/visualization/text.py`) | `src/results/format.ts` |
| what a thing is called (`k4opt/problem/names.py`) | `src/results/names.ts` |

`parallel.ts` differs from its Python counterpart on purpose. It also draws infeasible trials and those without a
result, and has no axes for how far a constraint is met. Numbers a study lists keep their distances on an axis,
so that a range can be drawn along it. It paints on a canvas itself: Plotly's parallel coordinates need `eval`,
which the content security policy forbids, and do not say which trial a line is.

After a change of one of them in Python, write down again what Studio is compared with:

```bash
pip install -r studio/requirements.txt && pip install --no-deps -e .
pip install pytest pytest-cov
K4OPT_WRITE_STUDIO=1 python -m pytest tests/unit/visualization/test_studio.py
```

Without the variable, the same test fails while that is not current.

`studio/tests/hub.json`, the catalog of a k4OptHub, is written in the same way by
`tests/unit/hub/test_export.py`, after a change of `k4opt/hub` or of `examples/workspace`.

## The container

```bash
docker build -t k4opt-studio studio
docker run --rm -p 8080:8080 k4opt-studio

# what it serves and passes on, and what it does not
K4OPT_STUDIO_IMAGE=k4opt-studio python -m pytest tests/unit/test_studio_container.py
```

Node.js builds the files and an unprivileged Nginx serves them on port 8080, as any user and with
nothing writable but `/tmp`. `/healthz` answers the probes.

Nginx passes on three kinds of files, below `/data/`: the catalog, the snapshots of studies, and their parameter
effects. It asks for
them by their names alone, without anything of the reader's request, and keeps those it read at hand while
the publication does not answer. `STUDIO_PUBLICATION` names another publication, by its address.

It passes on the catalog of k4OptHub in the same way, as `/data/hub.json`. k4OptHub publishes that file
([k4OptHub as one file](documentation.md#k4opthub-as-one-file)); `STUDIO_HUB` names another one, by the full address of the file.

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
