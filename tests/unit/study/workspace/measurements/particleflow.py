"""Particle-flow measurements."""

from k4opt import Collection, Events, Measurement, Metric, Setting, Value


class PhotonPairs(Measurement):
    """Neutral pions whose two photons are reconstructed apart."""

    pfos = Collection("ReconstructedParticle")
    pions = Events("reconstruction", pfos)
    min_energy: float = Setting("GeV", "photons below this energy do not count", min=0)
    resolved = Metric("1", "pions with both photons found")

    def measure(self):
        return {
            "resolved": Value.fraction(
                [sum(p.getEnergy() >= self.min_energy for p in e.pfos) == 2 for e in self.pions]
            )
        }
