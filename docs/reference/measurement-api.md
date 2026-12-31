# Measurement API

Everything is imported from `k4opt`. [Write a measurement](../guides/measurements.md) explains it with examples.

## What a class declares

A class of measurements derives from `Measurement`.

| Attribute | Meaning |
| --- | --- |
| `Collection(type, default=None)` | A collection of this EDM4hep type; `"Link<Track,MCParticle>"` for a link. The study gives its name, or a list of names that are read one after the other. |
| `Events(stage, *collections, along=None, follows=False, min_points=1, min_events=1)` | The events of a sample after `"simulation"` or `"reconstruction"`. |
| `Results(unit=None, along=None, follows=False, min_points=1)` | What another measurement found, in `unit`. |
| `Geometry()` | The compact file of the detector, as a path. |
| `Setting(unit=None, text="", default=..., min=None, max=None, above=None, below=None)` | What a study can choose. Its type is written before it: `threshold: float = Setting("GeV")`. `min` and `max` allow the limit itself, `above` and `below` do not. |
| `Metric(unit, text="", along=None)` | A number that is measured. `unit` can also be a `Results` of the class, whose unit it then has. |
| `Artifact(text="")` | A file the class writes. A class that reads this class's results gets it with each value. |

- `along="energy"` hands over all points along this axis as a list, and `along="sample"` several samples. For a metric,
  it makes a curve over this axis, or over a list or `Bins` setting of this name.
- `follows=True` brings what belongs to the same point. Exactly one input of a class does not follow.
- `min_points` and `min_events` refuse a study with less before it runs.
- A setting is `float`, `int`, `str`, `bool`, `Interval`, `Bins`, or a list of one of these. Its default and limits are
  written as in a study (`default="50 keV"`), and the class receives plain numbers in `unit`.
- `Literal["fit", "count"]` takes only these values. `float | None` may be left out by the study: the class then gets
  `None`.
- A setting and a metric need different names: both are attributes of the class. A later attribute of the same name
  that would silently replace an earlier one is refused when Python reads the class.
- A metric that no objective or constraint names decides nothing. It is recorded and shown with every candidate: use it
  for diagnostics, values that may differ from candidate to candidate. Return `Value.missing(why)` where there is none;
  in a scan that makes the candidate inconclusive, in a search it does not.
- An `Interval` is written `{min: 80 GeV, max: 100 GeV}` and received with `min` and `max`. `Bins` are written as their
  edges, `[1 GeV, 5 GeV, 20 GeV]`, and received as one `Interval` for each bin.

## What a class does

| Method | |
| --- | --- |
| `measure(self)` | Returns `{metric: value}`, with every metric it declares. |
| `check(self)` | Optional. Compares settings, or looks at the points of the samples; raises `TypeError` for what does not fit. Runs before anything is simulated, so there are no events yet; of a class that reads the detector or other results, only when it is measured. |

Inside, a class has:

| | |
| --- | --- |
| `self.NAME` | What the study gives for each declared attribute. |
| `self.inconclusive(why)` | This measurement cannot tell. It raises `InconclusiveError`. |
| `self.invalid(why)` | This detector is wrong. It raises `InvalidError`. Nothing is kept of the measurement: for a detector that can be measured but is not good enough, give its metric a constraint, which keeps the value and tells the strategy how far off it is. |
| `raise ValueError(why)` | This measurement failed: any exception says so, with its message. There is no `self.fail`. |
| `self.rng` | Random numbers of numpy, the same each time the measurement is repeated. |
| `self.workdir` | An empty directory for the files it writes. |

## `Sample`

What an `Events` attribute is in `measure`, or a list of them with `along`.

| | |
| --- | --- |
| `for event in sample`, `len(sample)` | The events. `event.NAME` is a collection, by its name in the class. |
| `sample.at("energy", "GeV")` | The value of an axis or a property. The energy and momentum of a gun follow from each other. |
| `sample.interval("theta", "deg")` | A range, with `min` and `max`. |
| `sample.name` | The name in the study. |
| `sample.files` | The files with exactly these events, to open them in another way, such as `RDataFrame`. |

In a test: `Sample(events, energy="10 GeV", particle="gamma")`, or the events of an EDM4hep file,
`Sample.read("photons.edm4hep.root", energy="10 GeV")`, which the class reads with its own collections.

## `Value`

| | |
| --- | --- |
| `Value(value, uncertainty=None, entries=None)` | A number and one standard deviation. |
| `Value.mean(numbers)` | The mean and its standard error. |
| `Value.fraction(passed)` | The share that is true. Its uncertainty is not 0 when all or none passed (Bayesian, with a flat prior). |
| `Value.missing(why)` | No value. |

A value that comes from `Results` has `value`, `uncertainty` and `entries`, and `at("theta", "deg")` says where it was
measured. With `along="sample"`, `at("sample")` and `at("metric")` say which one it is. Infinity and NaN are refused: say `Value.missing(why)`.

`value.files["histogram"]` is the path of the `Artifact` named `histogram` that the other measurement wrote with this
value, to read what it wrote instead of measuring it again. It is read only: a class writes into its own `self.workdir`.

For a metric with `along`, return a mapping from each entry to its value, with the samples, bins or list items
themselves as keys.

## In a test

Create a class with the names a study gives under `with`, and call it. The result has each metric as an attribute:

```python
result = PhotonShower(photons=Sample(events), hits="any", core="5 mrad")()
result.direction_error.value
```

A value of another measurement, with the files it wrote: `Value(0.93, files={"histogram": "halo.json"})`.

`InconclusiveError` and `InvalidError` are imported from `k4opt.measurement`, to expect them in a test. So is
`describe(cls)`, which returns as a mapping what `k4opt describe` prints: the inputs, collections, settings and metrics
of a class.
