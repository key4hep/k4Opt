"""Approximate cylindrical ECAL barrel channel cost, not a count from detector segmentation.

Area = 2 pi radius length layers; channels = area / cell_size**2. Dimensions, layer count and
cell size are explicit settings: the problem sets ``cell_size`` from the parameter that sets the
geometry's cell size, so both always agree. Gaps, endcaps and variations between layers are
omitted.
"""

import math

from k4opt.evaluation import Evaluator, Metric, Setting


class EcalChannels(Evaluator):
    name, version = "ecal.channels", "1"
    title = "Readout channels of a calorimeter barrel"
    about = "An estimate from the settings, not a count of the cells of the geometry."
    layers: int = Setting(min=1, about="Number of layers")
    radius: float = Setting(unit="mm", above=0, about="Mean radius of the barrel")
    length: float = Setting(unit="mm", above=0, about="Length of the barrel")
    cell_size: float = Setting(unit="mm", above=0, about="Side of a square cell")
    metrics = {
        "ecal_barrel.channels": Metric(
            "1", about="Area of a cylinder times the number of layers, divided by the cell area"
        )
    }

    def evaluate(self, request):
        area = 2 * math.pi * self.radius * self.length
        return {"ecal_barrel.channels": area * self.layers / self.cell_size**2}
