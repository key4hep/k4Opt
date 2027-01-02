# Combine several samples

A class is measured once for each point of its events: with three energies and two angles, it gives six results. Two
words in the class change that. `along` combines points, and `follows` adds events that belong to the same point.

## A fit over energies

`along="energy"` hands over all energies at once:

```python
import numpy as np

from k4opt import Collection, Events, Measurement, Metric, Value


class Linearity(Measurement):
    """How the energy that is seen grows with the energy of the photon."""

    hits = Collection("SimCalorimeterHit")
    showers = Events("simulation", hits, along="energy", min_points=2, min_events=100)
    slope = Metric("1", "energy seen over true energy")

    def measure(self):
        true = [sample.at("energy", "GeV") for sample in self.showers]
        seen = [np.mean([sum(h.getEnergy() for h in e.hits) for e in s]) for s in self.showers]
        return {"slope": Value(np.polyfit(true, seen, 1)[0])}
```

`self.showers` is now a list of samples. With energies at two angles, the class still gives one result for each angle.
`min_points` and `min_events` say what the fit needs, so that a study with less is refused before it runs.

The energy resolution of a calorimeter is measured like this. The class is in `measurements/photons.py` of the
[example workspace](https://github.com/key4hep/k4Opt/tree/main/examples/workspace), and its study is:

```yaml
--8<-- "examples/workspace/studies/energy_resolution.yaml"
```

For photons at the center of the CLD barrel it finds a stochastic term of 14.9 ± 0.2 % √GeV and a constant term of
1.9 ± 0.3 %, from these resolutions:

| Energy | σ/E |
| ---: | ---: |
| 1 GeV | 15.3 ± 0.4 % |
| 2 GeV | 10.9 ± 0.2 % |
| 5 GeV | 6.7 ± 0.1 % |
| 10 GeV | 5.1 ± 0.3 % |
| 20 GeV | 4.1 ± 0.5 % |
| 50 GeV | 2.9 ± 0.2 % |

The constant term is driven by the few photons that lose energy before or behind the calorimeter. Without the 5 lowest
of the 1,000 photons of 20 GeV, their resolution would be 3.4 % instead of 4.1 %. This is also why the uncertainties
do not simply follow from the number of photons.

It took 20 minutes on 6 cores of lxplus, most of it for the photons of 50 GeV.

## A calibration

One input of a class leads. Every other one says `follows=True`, and brings the events at the same energy, angle and
so on:

```python
import math

from k4opt import Collection, Events, Measurement, Metric, Value


class Response(Measurement):
    """Energy of hadrons, calibrated on other events."""

    hits = Collection("SimCalorimeterHit")
    hadrons = Events("simulation", hits)
    calibration = Events("simulation", hits, follows=True, min_events=100)
    response = Metric("1", "calibrated energy over true energy")

    def measure(self):
        seen = Value.mean([sum(h.getEnergy() for h in e.hits) for e in self.calibration])
        scale = self.calibration.at("energy", "GeV") / seen.value
        true = self.hadrons.at("energy", "GeV")
        found = [scale * sum(h.getEnergy() for h in e.hits) / true for e in self.hadrons]
        mean = Value.mean(found)
        relative = seen.uncertainty / seen.value  # of the calibration, the same at every energy
        return {
            "response": Value(mean.value, math.hypot(mean.uncertainty, mean.value * relative))
        }
```

This one reads one calorimeter. Many hadrons begin to shower in the ECAL already, so a real calibration adds its
energy, with a weight of its own.

If the calibration was made at one energy only, say that it serves all of them:

```yaml
samples:
  pions: {particle: pi-, energy: [10 GeV, 50 GeV, 100 GeV], theta: [70 deg, 90 deg]}
  calibration: {particle: pi-, energy: 50 GeV, theta: [70 deg, 90 deg], stream: calibration}
measurements:
  hadrons:
    use: measurements/hadrons.py:Response
    with:
      hadrons: pions
      calibration: {sample: calibration, every: energy}
      hits: HCalBarrelCollection
```

Each angle uses the calibration at its own angle, and this one for every energy. k4opt never guesses: without
`every: energy`, it says at which energies there is no calibration.

`at` picks some of the points: `hadrons: {sample: pions, at: {energy: 50 GeV}}`.

## Backgrounds

`along="sample"` hands over several samples, whatever they are called:

```python
from k4opt import Collection, Events, Measurement, Metric, Setting, Value


class Significance(Measurement):
    """Expected significance after a cut on the visible energy."""

    pfos = Collection("ReconstructedParticle")
    signal = Events("reconstruction", pfos)
    backgrounds = Events("reconstruction", pfos, along="sample", follows=True)
    min_visible: float = Setting("GeV", "smallest visible energy", min=0)
    significance = Metric("1", "s / sqrt(s + b)")

    def expected(self, sample):
        """Events after the cut, for the luminosity of the signal sample."""
        kept = sum(sum(p.getEnergy() for p in e.pfos) > self.min_visible for e in sample)
        produced = sample.at("cross_section", "pb") * self.signal.at("luminosity", "1/pb")
        return produced * kept / len(sample)

    def measure(self):
        s = self.expected(self.signal)
        b = sum(self.expected(sample) for sample in self.backgrounds)
        if s == 0:
            self.inconclusive("no signal after the cut")
        return {"significance": Value(s / (s + b) ** 0.5)}
```

```yaml
samples:
  zh:
    reconstructed: /eos/experiment/fcc/example/zh/*.root
    at: {sqrt_s: 240 GeV}
    properties: {cross_section: 0.2 pb, luminosity: 10.8 1/ab}
  zz:
    reconstructed: /eos/experiment/fcc/example/zz/*.root
    at: {sqrt_s: 240 GeV}
    properties: {cross_section: 1.36 pb}
  ww:
    reconstructed: /eos/experiment/fcc/example/ww/*.root
    at: {sqrt_s: 240 GeV}
    properties: {cross_section: 16.4 pb}
measurements:
  selection:
    use: measurements/selection.py:Significance
    with: {signal: zh, backgrounds: [zz, ww], pfos: PandoraPFOs, min_visible: 100 GeV}
```

## Results of other measurements

A measurement can read what others found. This one keeps the largest value over the angles:

```python
from k4opt import Measurement, Metric, Results


class Worst(Measurement):
    """The largest value of a metric over the angles."""

    values = Results(along="theta")
    worst = Metric(values, "the largest over the angles")

    def measure(self):
        return {"worst": max(self.values, key=lambda value: value.value)}
```

```yaml
measurements:
  worst:
    use: measurements/worst.py:Worst
    with: {values: shower.direction_error}
```

`Metric(values, ...)` has the unit of what it reads. If one of the values is missing, so is the result.

The largest of many uncertain values is on average too large: with few events, the angle with the
largest fluctuation wins.
