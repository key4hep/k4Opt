"""Example evaluator ``ecal.response``: what fraction of a photon's energy the ECAL barrel's cells
record, event by event.

A small evaluator beside the problem that names it (``implementation: evaluator.py:EcalResponse``
in problem.yaml): a problem, a study and their code in one directory need no more than that.
"""

from k4opt.evaluation import Collection, Evaluator

PHOTON = 22  # PDG code


class EcalResponse(Evaluator):
    # the name and version of its entry in the problem
    name = "ecal.response"
    version = "1"
    # it reads the simulation: k4opt runs the gun and ddsim first and hands the file over
    stage = "simulation"
    collections = {
        "hits": Collection("SimCalorimeterHit"),
        "particles": Collection("MCParticle", default="MCParticles"),
    }
    metrics = {"ecal_barrel.response": "1"}

    def evaluate(self, request):
        responses = []
        for event in self.events(request):
            primaries = [p for p in event.particles if p.getGeneratorStatus() == 1]
            if len(primaries) != 1 or primaries[0].getPDG() != PHOTON:
                self.fail("expected one generated photon per event")
            photon = primaries[0]
            if photon.isDecayedInTracker():  # it arrives as an electron and a positron
                continue
            momentum = photon.getMomentum()
            energy = (momentum.x**2 + momentum.y**2 + momentum.z**2) ** 0.5
            responses.append(sum(hit.getEnergy() for hit in event.hits) / energy)
        if not responses:
            self.invalid("no photon reached the calorimeter")
        # a list is averaged: its mean, with the standard error, is the measurement
        return {"ecal_barrel.response": responses}
