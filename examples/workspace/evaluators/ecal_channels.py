"""Approximate number of channels of a cylindrical ECAL barrel (ecal_channels.md).

Area = 2 pi radius length layers; channels = area / cell_size**2. The problem sets ``cell_size``
from the parameter that sets the geometry's cell size, so both always agree.
"""

import math

from k4opt.evaluation import Evaluator, Setting


class EcalChannels(Evaluator):
    name, version = "ecal.channels", "1"
    layers: int = Setting(min=1)
    radius: float = Setting(unit="mm", above=0)
    length: float = Setting(unit="mm", above=0)
    cell_size: float = Setting(unit="mm", above=0)
    metrics = {"ecal_barrel.channels": "1"}

    def evaluate(self):
        area = 2 * math.pi * self.radius * self.length
        return {"ecal_barrel.channels": area * self.layers / self.cell_size**2}
