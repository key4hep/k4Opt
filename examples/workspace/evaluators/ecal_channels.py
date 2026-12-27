"""Approximate cylindrical ECAL barrel channel cost, not a count from detector segmentation.

Area = 2 pi radius length layers; channels = area / cell_size**2. Dimensions, layer count and
cell size are explicit settings: the problem sets ``cell_size`` from the parameter that sets the
geometry's cell size, so both always agree. Gaps, endcaps and variations between layers are
omitted.
"""

import math

from k4opt.evaluation import EvaluationContractError, Evaluator, Metric, Quantity, Setting


class EcalChannels(Evaluator):
    name, version = "ecal.channels", "1"
    title = "Readout channels of a calorimeter barrel"
    about = "An estimate from the settings, not a count of the cells of the geometry."
    settings = {
        "layers": Setting(int, about="Number of layers"),
        "radius": Quantity("mm", about="Mean radius of the barrel"),
        "length": Quantity("mm", about="Length of the barrel"),
        "cell_size": Quantity("mm", about="Side of a square cell"),
    }
    metrics = {
        ("geometry", "ecal_barrel.channels"): Metric(
            "1", about="Area of a cylinder times the number of layers, divided by the cell area"
        )
    }

    @classmethod
    def check(cls, request):
        if any(request.settings[k] <= 0 for k in ("layers", "radius", "length")):
            raise EvaluationContractError("layers, radius and length must be positive")
        # set by a parameter: a candidate whose cell size is not positive has no channels
        if request.settings["cell_size"] <= 0:
            cls.reject(f"cell_size must be positive, got {request.settings['cell_size']} mm")

    def evaluate(self, request):
        size = request.settings["cell_size"]
        area = 2 * math.pi * request.settings["radius"] * request.settings["length"]
        return {("geometry", "ecal_barrel.channels"): area * request.settings["layers"] / size**2}
