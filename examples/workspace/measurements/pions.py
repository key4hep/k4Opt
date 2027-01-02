"""Particle-flow measurements."""

from k4opt import Collection, Events, Measurement, Metric, Setting, Value


class PhotonPairs(Measurement):
    """Neutral pions whose two photons are reconstructed apart."""

    pfos = Collection("ReconstructedParticle")
    particles = Collection("MCParticle", default="MCParticles")
    pions = Events("reconstruction", pfos, particles)
    min_energy: float = Setting("GeV", "a pion counts if both photons have this energy", min=0)
    resolved = Metric("1", "pions with both photons found")

    def measure(self):
        found = []
        for event in self.pions:
            # The two photons that the pion decayed to, as the simulation knows them: the truth.
            decay = event.particles[0].getDaughters()
            photons = [p for p in decay if p.getPDG() == 22 and p.getEnergy() >= self.min_energy]
            if len(photons) != 2:
                continue
            # Half the energy is asked of what was found, so that its resolution costs no photon.
            seen = [
                p for p in event.pfos if p.getPDG() == 22 and p.getEnergy() >= self.min_energy / 2
            ]
            found.append(len(seen) == 2)
        if not found:
            self.inconclusive("no pion with two photons of enough energy")
        return {"resolved": Value.fraction(found)}
