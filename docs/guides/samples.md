# Choose the events

`samples` names the events that are measured. They come from a particle gun, or from files.

## Particle guns

```yaml
samples:
  photons:
    particle: gamma
    energy: 10 GeV
    theta: {min: 80 deg, max: 100 deg}
    distribution: uniform
```

- `particle` is the name Geant4 uses: `gamma`, `e-`, `mu-`, `pi0`, `pi-`, `kaon-`, `kaon0L`, `proton`, `neutron`, and
  their antiparticles.
- `energy` is the total energy, with the mass. Give `momentum` instead if you mean the momentum. The momentum can be a
  range, `{min: 1 GeV, max: 10 GeV}`, filled evenly. So can the energy of a photon, which has no mass.
- `theta` is one angle, or a range with a `distribution`: `uniform` in the angle, `cos(theta)` for the same number of
  particles in every solid angle, or `eta`.
- `phi` is the full circle unless you give it. `vertex: [0 mm, 0 mm, 10 mm]` moves the gun.

Each event has one particle.

### Several energies and angles

A list measures at each value:

```yaml
samples:
  photons:
    particle: gamma
    energy: [1 GeV, 10 GeV, 50 GeV]
    theta: [30 deg, 90 deg]
```

These are 3 × 2 = 6 points, each with events of its own. A measurement gives one result for each point, unless its
class [combines them](several-samples.md).

## How many events

```yaml
events_per_point: 1000
seed: 42
```

`events_per_point` is the number of events at each point, for each detector: the study above simulates 6,000 events
for one detector, and `explain` prints the sum. A sample can have a number of its own.

The statistical uncertainty of a mean falls with the square root of the number of events. Start with 50 events to
see that everything works, look at the uncertainties, and then choose the number: four times the events halve them.

**All candidates of a scan see the same particles**, those that the `seed` decides. The difference between two cell
sizes is therefore more precise than the uncertainties of the two values suggest. Another seed gives other
particles, which is an independent check of a result. [Statistical precision](precision.md) says more.

Two samples that ask for the same events, such as a calibration with the same gun, are refused until you say what
you want. To give one of them events of its own:

```yaml
samples:
  calibration: {particle: pi-, energy: 50 GeV, theta: 90 deg, stream: calibration}
```

If both have the same `stream`, they share their events on purpose, for example to reconstruct them in two ways.

## Files

Events that exist already replace the gun. The key says how far they are:

```yaml
samples:
  zh: {generated: /eos/experiment/fcc/example/zh.hepmc}            # still to simulate
  pions: {simulated: /eos/experiment/fcc/example/pi0_50gev/*.root} # still to reconstruct
  jets: {reconstructed: /eos/experiment/fcc/example/zqq/*.root}    # ready to measure
```

- Give one path or a list. `*` and `?` work in the name of the file. EOS files can also be read from the server:
  `root://eospublic.cern.ch//eos/experiment/fcc/example/zqq/*.root`.
- The events are used in the order of the file names. `events_per_point` takes the first ones, and `skip: 1000`
  leaves out the first 1,000. Without `events_per_point`, all events of simulated and reconstructed files are used. They
  are copied into the results, so take only as many as you need.
- Generated events are simulated from one file for each sample. `events_per_point` is needed unless that is a text file
  of HepMC.
- The list of files is fixed when the study starts. Files that are added later are counted, and not used.
- Files of simulated or reconstructed events belong to the detector they were made with, so a study cannot change its
  geometry. `check` compares the name of the detector.

A measurement can need to know more about the files than they say:

```yaml
samples:
  zz:
    generated: /eos/experiment/fcc/example/zz.hepmc
    at: {sqrt_s: 240 GeV}
    properties: {cross_section: 1.36 pb}
```

`at` holds the conditions the events were made at. They tell results apart, and events are matched by them, as with
the energy of a gun. `properties` holds other facts, which the class can read.

Generated events of beams that cross at an angle need `ddsim`'s boost. It is an option of this sample:

```yaml
samples:
  zh:
    generated: /eos/experiment/fcc/example/zh.hepmc
    simulation:
      with: {crossingAngleBoost: 0.015}
```
