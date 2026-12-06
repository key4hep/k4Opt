# Dashboard deployment

The [k4Opt dashboard](https://k4opt-dashboard.app.cern.ch/) is a Streamlit app in `dashboard/`
that shows the studies of a publication. It reads `K4OPT_DASHBOARD_DATA`, a directory or URL, and
holds no study itself: publishing a study needs no redeployment.

## Layout

`app.py` (configuration, sidebar, navigation), `data.py` (reading the publication, caches),
`studies.py` and `study.py` (the pages), `views/` (the tabs of a study), `trial.py`, `widgets.py`,
and the Streamlit-free `tables.py` and `labels.py`. A new figure is a function of `StudyResults`
in `k4opt.visualization`, shown with `st.plotly_chart`.

## The container

```bash
docker build -f dashboard/Dockerfile -t k4opt-dashboard .
docker run -p 8080:8080 -e K4OPT_DASHBOARD_DATA=https://k4opt-data.web.cern.ch k4opt-dashboard
```

The image holds the pinned packages of `dashboard/requirements.txt`, k4opt without optional
dependencies, Graphviz and the app. It listens on 8080 and answers `/_stcore/health`, and runs as
an arbitrary user of group 0, as OpenShift requires.

## Deployment on CERN OpenShift

`openshift/` holds the deployment, service and route (`k4opt-dashboard` in the project `k4opt`).
`.github/workflows/deploy-dashboard.yml` builds the image on every push to `main` that touches
`dashboard/`, `k4opt/`, `pyproject.toml` or `openshift/`, pushes it to
`ghcr.io/key4hep/k4opt-dashboard`, and, when the repository variable `DASHBOARD_DEPLOY` is `true`,
rolls exactly that image out in the `production` environment from a self-hosted runner with
access to the OpenShift API.

Provisioned once, by hand: the OpenShift project; a deploying service account with a token,
stored as the secrets `OC_SERVER` and `OC_TOKEN` of the `production` environment; the
self-hosted runner; the public GHCR package; and the data site, an EOS directory served
anonymously by WebEOS at `https://k4opt-data.web.cern.ch`. Studies are published straight into
that directory with `k4opt publish`.

**Everything the deployed dashboard reads is public.** The route and the data site are open to
the Internet. Only studies meant to be public belong in its publication.
