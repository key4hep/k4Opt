"""``test.calibrated``: the distinct cells hit per event, scaled by the number in the file the
problem names as its ``calibration``. Loaded from its file, as ``k4opt evaluate --evaluator``
loads one."""

from pathlib import Path

from k4opt.evaluation import Evaluator, Events, Mean


class Calibrated(Evaluator):
    name = "test.calibrated"
    version = "1"
    events = Events("simulation", hits="SimCalorimeterHit")
    calibration: Path
    tables: Path | None = None
    metrics = {"ecal_barrel.calibrated_cells": "1"}

    def evaluate(self):
        scale = float(self.calibration.read_text())
        cells = [len({hit.getCellID() for hit in event.hits}) for event in self.events]
        return {"ecal_barrel.calibrated_cells": Mean(scale * count for count in cells)}
