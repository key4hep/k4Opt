# k4Opt Studio

[k4Opt Studio](https://k4opt-dashboard.app.cern.ch/) is the web interface of k4Opt: a page of static
files in `studio/`, written in TypeScript with React. It has no server of its own. A result someone
opens is read in their browser and never leaves it.

`studio/README.md` says how to install, run, test and build it. Neither k4Opt nor its Python package
needs any of it, and developing Studio needs neither the Key4hep stack nor CERN.

## What is Python's and what is Studio's

- **Python** reads and checks studies, judges trials and draws the figures (`k4opt.visualization`).
- **Studio** shows them: it lays out the page, selects trials, sorts the table, and gives the figures
  its fonts, grid and controls. It computes no scientific value.

Two small rules are in both languages, because Studio needs them for files Python has not seen: how a
number reads (`k4opt/visualization/text.py`) and what a thing is called (`k4opt/problem/names.py`).
Change them together: Studio's tests compare its wording with Python's.

## The bundled example

`studio/src/examples/` holds the JSON export of a study and, apart from it, the figures k4Opt draws of
it. After a change of the figures, the wording or the export, write them again:

```bash
pip install -r studio/requirements.txt && pip install --no-deps -e .
python studio/scripts/examples.py
```

The `studio` check fails while they are not current.

## The container

```bash
docker build -t k4opt-studio studio
docker run --rm -p 8080:8080 k4opt-studio
```

Node.js builds the files and an unprivileged Nginx serves them on port 8080, as any user and with
nothing writable but `/tmp`. `/healthz` answers the probes.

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
