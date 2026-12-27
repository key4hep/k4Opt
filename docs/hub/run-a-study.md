# Run a study

## Set up

On a machine with CVMFS, such as lxplus:

```bash
git clone https://github.com/key4hep/k4OptHub.git
cd k4OptHub
source setup.sh
```

`setup.sh` sets up Key4hep's current nightly build and the k4opt version the studies were validated
with. Source it in every new shell. The k4opt version is pinned in the repository. The Key4hep build
is not: a nightly is replaced after a week, so the repository's tests run the studies on the current
one every night, and each run records the build it ran on. The k4opt version is in
`requirements.txt`; it may be older than the one the rest of this documentation
describes.

## Choose a study

Find one in [the Hub of k4Opt Studio](https://k4opt-dashboard.app.cern.ch/?hub&kind=study). Its README gives the
question, what it varies and what it measures, its validation, and how long it takes. Read it first:
it says what the study's numbers do and do not mean.

## Check what it will do

```bash
k4opt explain studies/allegro/o1_v03/ecal_plate_inclination/scan.yaml
```

`explain` lists the candidates and how many simulations it runs at most, without running
anything. Studies may also provide a single-candidate check with few events, such as the ALLEGRO
study's `smoke.yaml`, which runs the whole chain quickly:

```bash
k4opt evaluate studies/allegro/o1_v03/ecal_plate_inclination/smoke.yaml --workers 8 --output runs/smoke
```

## Run it

```bash
k4opt optimize studies/allegro/o1_v03/ecal_plate_inclination/scan.yaml --workers 48 --output runs/scan
```

Choose `--workers` by the memory of each simulation and the machine you run on; the study's README
gives the cost. An interrupted study continues with `--resume`. See
[Run large studies](../guides/large-studies.md).

## Read the results

```bash
k4opt study show runs/scan
k4opt study export runs/scan --format csv --output scan.csv
```

See [Inspect and compare results](../guides/inspect-results.md).
Compare your numbers with the study's results only if you ran it with the same events and seed.
