"""Evaluator ``pfo.energy``: the mean energy of the particle-flow objects per event, which every
calibration of the reconstruction changes (the acceptance test of a rerun)."""

from k4opt.evaluation import Collection, Evaluator, Events, Mean


class PfoEnergy(Evaluator):
    name = "pfo.energy"
    version = "1"
    events = Events(
        "reconstruction", pfos=Collection("ReconstructedParticle", default="PandoraPFOs")
    )
    metrics = {"pfo.energy": "GeV"}

    def evaluate(self):
        totals = [sum(p.getEnergy() for p in event.pfos) for event in self.events]
        if not totals:
            self.invalid("no events")
        return {"pfo.energy": Mean(totals)}
