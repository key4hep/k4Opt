"""``test.yields``: how many events of a sample pass a selection, as sums of weights (every event
weighs 1), and the energy each event deposited as the artifact ``histogram``; for the framework's
tests of combined evaluators. Loaded from its file, as ``k4opt evaluate --evaluator`` loads one."""

import json

from k4opt.evaluation import Evaluator, Events, Result, Setting, Value

SELECTED = "selected.sum_weights"
GENERATED = "generated.sum_weights"


class Yields(Evaluator):
    name = "test.yields"
    version = "1"
    events = Events("simulation", hits="SimCalorimeterHit")
    # an event is selected if its hits deposit at least min_energy
    min_energy: float = Setting(0.0, unit="GeV")
    metrics = {SELECTED: "1", GENERATED: "1"}
    artifacts = ("histogram",)  # the energy each event deposited, in GeV: JSON [energy, ...]

    def evaluate(self):
        energies = [sum(hit.getEnergy() for hit in event.hits) for event in self.events]
        selected = sum(1 for energy in energies if energy >= self.min_energy)
        histogram = self.workdir / "histogram.json"
        histogram.write_text(json.dumps(energies))
        return Result(
            {SELECTED: Value(selected, selected**0.5), GENERATED: len(energies)},
            artifacts={"histogram": histogram},
        )
