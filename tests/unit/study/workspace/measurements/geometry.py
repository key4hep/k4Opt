"""Checks and numbers of the geometry alone."""

import math

from k4opt import Geometry, Measurement, Metric, Setting


class NoOverlaps(Measurement):
    """Whether the volumes of a detector overlap."""

    geometry = Geometry()
    volume: str

    def measure(self): ...


class RisingRadii(Measurement):
    """Whether the layers follow each other with room between them."""

    radii: list[float] = Setting("mm")
    gap: float = Setting("mm", "smallest distance between two layers", min=0)

    def measure(self):
        for a, b in zip(self.radii, self.radii[1:]):
            if b - a < self.gap:
                self.invalid(f"layers at {a:g} mm and {b:g} mm are closer than {self.gap:g} mm")


class CylinderChannels(Measurement):
    """Cells on a barrel: area times layers over the area of a cell."""

    radius: float = Setting("mm")
    length: float = Setting("mm")
    cell: float = Setting("mm")
    layers: int
    channels = Metric("1", "readout channels")

    def measure(self):
        return {"channels": 2 * math.pi * self.radius * self.length * self.layers / self.cell**2}
