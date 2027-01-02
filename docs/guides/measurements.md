# Write a measurement

A measurement is a Python class. It says which events it reads, what a study can choose, and which numbers it
returns. This is a complete one:

```python
from k4opt import Collection, Events, Measurement, Metric, Setting, Value


class Hits(Measurement):
    """Hits of a photon in a calorimeter."""

    hits = Collection("SimCalorimeterHit")
    photons = Events("simulation", hits)
    threshold: float = Setting("GeV", "hits below this energy do not count", default="50 keV", min=0)
    count = Metric("1", "hits above the threshold, per photon")

    def measure(self):
        counts = [sum(h.getEnergy() > self.threshold for h in e.hits) for e in self.photons]
        return {"count": Value.mean(counts)}
```

Saved as `measurements/hits.py`, a study uses it with:

```yaml
measurements:
  showers:
    use: measurements/hits.py:Hits
    with: {photons: photons, hits: ECalBarrelCollection, threshold: 100 keV}
```

Under `with` are the names of the class: `photons` is a sample of the study, `hits` a collection of its events. The
result is called `showers.count`. To see what a class takes and returns:

```bash
k4opt describe measurements/photons.py:PhotonShower
```

## What a class declares

| | |
| --- | --- |
| `Collection("SimCalorimeterHit")` | A collection, by its EDM4hep type. The study gives its name, or a list of names, such as barrel and endcap. |
| `Events("simulation", hits)` | The events of a sample after the `"simulation"` or the `"reconstruction"`, with these collections. |
| `Setting("GeV", ...)` | What a study can choose, with its unit. The class receives a plain number in this unit. |
| `Metric("mrad", ...)` | A number the class returns, with its unit; `"1"` for a number without one. |

All of them, with their options, are in the [reference](../reference/measurement-api.md).

## Read the events

`self.photons` is what the study names: go through it with `for event in self.photons`, and take a collection by the
name it has in the class, `event.hits`. The objects are those of EDM4hep in Python, with getters: `hit.getEnergy()`
in GeV, `hit.getPosition().x` in mm, `particle.getMomentum().z` in GeV.

`self.photons.at("energy", "GeV")` is the energy the sample was made at. For a range of angles,
`self.photons.interval("theta", "deg")` has `min` and `max`.

## Return values

| | |
| --- | --- |
| `Value.mean(numbers)` | The mean, with its statistical uncertainty. |
| `Value.fraction(passed)` | The share that is true, such as an efficiency, with its uncertainty. |
| `Value(3.2, 0.1)` | A number and its uncertainty, from a fit for example. |
| `Value.missing("no tracks in this bin")` | No value, and why. |

An uncertainty is one standard deviation. A plain number has none.

A metric that no objective or constraint names decides nothing: it is recorded and shown with each candidate. Declare
one for every value you want to look at later, such as the number of clusters or a fit quality.

If something is wrong, say what:

- `self.inconclusive("no photon reached the calorimeter")`: this measurement cannot tell, for example because
  there are too few events.
- `self.invalid("two layers overlap")`: this detector is wrong. It is not measured any further, and nothing it measured
  is kept. If the detector can be measured but is not good enough, give the metric a constraint in the study instead:
  the value is kept, and the strategy learns how far off it is.
- `raise ValueError("the fit did not converge")`: the measurement failed. Any exception does this.

An error of Python counts as `failed`, and the message says where it happened. What the class printed is in
`measurement.log`, below `measurements/<measurement>/` in the directory of the candidate.

## A curve

With `along`, a metric is a curve over a list or the bins that a study chooses:

```python
import numpy as np

from k4opt import Bins, Collection, Events, Measurement, Metric, Setting, Value


class EfficiencyCurve(Measurement):
    """Tracking efficiency in bins of the momentum."""

    tracks = Collection("Track")
    particles = Collection("MCParticle", default="MCParticles")
    muons = Events("reconstruction", tracks, particles)
    true_momentum: Bins = Setting("GeV", "edges of the bins")
    efficiency = Metric("1", "muons with a track", along="true_momentum")

    def measure(self):
        momenta = [e.particles[0].getMomentum() for e in self.muons]
        p = np.array([np.sqrt(m.x**2 + m.y**2 + m.z**2) for m in momenta])
        found = np.array([len(e.tracks) > 0 for e in self.muons])
        return {
            "efficiency": {
                b: Value.fraction(found[(p >= b.min) & (p < b.max)]) for b in self.true_momentum
            }
        }
```

The study writes the edges, `true_momentum: [1 GeV, 2 GeV, 5 GeV, 10 GeV]`. In the results, each bin has a row.

## Read what another measurement wrote

A class can read the results of another one with `Results()`. With each value it gets the files that the other class
wrote, by the names of their `Artifact`s:

```python
import json

from k4opt import Measurement, Metric, Results, Setting, Value


class Rejection(Measurement):
    """Background rejected by a cut on the halo fraction that keeps a share of the signal."""

    signal = Results()
    background = Results(follows=True)
    kept: float = Setting(default=0.9, text="share of the signal that is kept")
    rejection = Metric("1", "share of the background that is rejected")

    def measure(self):
        signal, background = (
            json.loads(value.files["fractions"].read_text()) for value in (self.signal, self.background)
        )
        cut = sorted(signal)[int(self.kept * (len(signal) - 1))]
        return {"rejection": Value.fraction([each > cut for each in background])}
```

```yaml
measurements:
  shower:
    use: measurements/shape.py:HaloFraction  # writes fractions = Artifact(...)
    with: {showers: [photons, pions], hits: ECalBarrelCollection}
  rejection:
    use: measurements/shape.py:Rejection
    with:
      signal: {metric: shower.halo, at: {sample: photons}}
      background: {metric: shower.halo, at: {sample: pions}}
```

The halo is computed once. A result of `rejection` is used again only where that of `shower` is.

## Look at the detector

A class can read the detector instead of events, and a setting can be a dimension of it:

```python
import math

from k4opt import Measurement, Metric, Setting


class BarrelChannels(Measurement):
    """Cells of a calorimeter barrel."""

    radius: float = Setting("mm")
    length: float = Setting("mm")
    cell: float = Setting("mm")
    layers: int = Setting()
    channels = Metric("1", "cells to read out")

    def measure(self):
        area = 2 * math.pi * self.radius * self.length
        return {"channels": self.layers * area / self.cell**2}
```

```yaml
measurements:
  readout:
    use: measurements/readout.py:BarrelChannels
    with: {radius: 2150 mm, length: 4420 mm, layers: 40, cell: {geometry: ECal_cell_size}}
```

`{geometry: NAME}` is the constant of the detector, for each candidate its own. A class that needs the whole
description declares `detector = Geometry()` and receives the path of the compact file. Measurements without events run
first, so a detector they call invalid is never simulated.

## Test it

A class works without a study. Give it events of your own making:

```python
from types import SimpleNamespace

from k4opt import Collection, Events, Measurement, Metric, Sample, Value


class EnergySum(Measurement):
    """Energy in a calorimeter."""

    hits = Collection("SimCalorimeterHit")
    photons = Events("simulation", hits)
    energy = Metric("GeV")

    def measure(self):
        return {"energy": Value.mean([sum(h.getEnergy() for h in e.hits) for e in self.photons])}


def hit(energy):
    return SimpleNamespace(getEnergy=lambda: energy)


def test_energy_sum():
    events = [SimpleNamespace(hits=[hit(1.0), hit(3.0)]), SimpleNamespace(hits=[hit(6.0)])]
    result = EnergySum(photons=Sample(events, energy="10 GeV"), hits="any")()
    assert result.energy.value == 5
```

To try it on a file that `ddsim` or a reconstruction wrote, read the file. The class takes the collections it needs,
by the names you give, as in a study (this needs the Key4hep stack):

```python
photons = Sample.read("photons.edm4hep.root", energy="10 GeV")
print(EnergySum(photons=photons, hits="ECalBarrelCollection")().energy)
```

Give a path, not a `root://` URL; copy such a file with `xrdcp` first.

## Helper files

A class can import other Python files beside its own: `import fits` finds `measurements/fits.py`. They are recorded
with it. A subclass can change a default, and keeps the rest: `threshold = Setting(default="1 MeV")`.

Keep nothing on the class: each candidate gets a new instance, and a study stops if a list, dict or set of the class
changes as it measures.

For random numbers use `self.rng`, a generator of numpy that gives the same numbers when the measurement is repeated.
To keep a file, such as a histogram, declare `histogram = Artifact("deposited energy")`, write it into
`self.workdir` and return its path under that name. `result.json` there is k4opt's own: name yours otherwise.
