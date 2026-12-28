"""calo.hottest_cell: the share of a photon's ECAL barrel energy that its most energetic cell holds.

hottest_cell.md says what it is in words. The guide "Write a performance metric" builds this
evaluator step by step.
"""

from k4opt.evaluation import Evaluator, Events, Mean


class HottestCell(Evaluator):
    name = "calo.hottest_cell"
    version = "1"
    events = Events("simulation", hits="SimCalorimeterHit")
    metrics = {"ecal_barrel.hottest_cell_fraction": "1"}

    def evaluate(self):
        fractions = []
        for event in self.events:
            energies = [hit.getEnergy() for hit in event.hits]
            if sum(energies) > 0:  # a photon that missed the barrel has no fraction
                fractions.append(max(energies) / sum(energies))
        if not fractions:
            self.invalid("no event deposited energy in the calorimeter")
        return {"ecal_barrel.hottest_cell_fraction": Mean(fractions)}
