"""``test.calibrated``: the distinct cells hit per event, scaled by the number in the file the
problem names as its ``calibration`` data. Loaded from its file, as ``k4opt evaluate --evaluator``
loads one."""

from k4opt.evaluation import Collection, Evaluator, Mean


class Calibrated(Evaluator):
    name = "test.calibrated"
    version = "1"
    stage = "simulation"
    collections = {"hits": Collection("SimCalorimeterHit")}
    metrics = {"ecal_barrel.calibrated_cells": "1"}

    def evaluate(self, request):
        scale = float(request.data["calibration"].read_text())
        cells = [len({hit.getCellID() for hit in event.hits}) for event in self.events(request)]
        return {"ecal_barrel.calibrated_cells": Mean(scale * count for count in cells)}
