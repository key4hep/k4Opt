"""How much a calorimeter costs, as far as that follows from its dimensions alone."""

from math import pi

from k4opt import Measurement, Metric, Setting


class BarrelChannels(Measurement):
    """Readout channels of a barrel calorimeter with square cells."""

    radius: float = Setting("mm", "of the innermost layer", min=0)
    length: float = Setting("mm", "of the barrel", min=0)
    layers: int = Setting(min=1)
    cell: float = Setting("mm", "side of a cell", min=0)

    channels = Metric("1", "readout channels")

    def measure(self):
        # The layers further out are a little larger. For comparing cell sizes that is no matter.
        area = 2 * pi * self.radius * self.length
        return {"channels": self.layers * area / self.cell**2}
