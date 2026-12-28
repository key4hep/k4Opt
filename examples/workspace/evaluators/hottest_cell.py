"""calo.hottest_cell: the share of a photon's ECAL barrel energy that its most energetic cell holds.

The energy is what the cells record (the silicon of CLD's ECAL), summed over all cells of all
layers. Coarser cells collect more of the shower core in one cell, so the share grows with the
cell size. The guide "Write a performance metric" builds this evaluator step by step.
"""

from k4opt.evaluation import Collection, Evaluator, Mean, Metric


class HottestCell(Evaluator):
    name = "calo.hottest_cell"
    version = "1"
    title = "Energy of the hottest cell"
    stage = "simulation"
    collections = {"hits": Collection("SimCalorimeterHit", about="Hits of the calorimeter")}
    metrics = {
        "ecal_barrel.hottest_cell_fraction": Metric(
            "1", about="Mean share of the calorimeter energy that is in the hottest cell"
        )
    }

    def evaluate(self, request):
        fractions = []
        for event in self.events(request):
            energies = [hit.getEnergy() for hit in event.hits]
            if sum(energies) > 0:  # a photon that missed the barrel has no fraction
                fractions.append(max(energies) / sum(energies))
        if not fractions:
            self.invalid("no event deposited energy in the calorimeter")
        return {"ecal_barrel.hottest_cell_fraction": Mean(fractions)}
