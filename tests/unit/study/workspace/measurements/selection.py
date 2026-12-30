"""Event selections."""

import numpy as np

from k4opt import Collection, Events, Measurement, Metric, Setting, Value


class Significance(Measurement):
    """Expected significance of a signal after a cut on the visible energy, with generator weights."""

    pfos = Collection("ReconstructedParticle")
    header = Collection("EventHeader", default="EventHeader")
    signal = Events("reconstruction", pfos, header)
    backgrounds = Events("reconstruction", pfos, header, along="sample", follows=True)
    min_visible: float = Setting("GeV", min=0)
    min_kept: int = Setting(default=20, text="events each sample must keep after the cut")

    significance = Metric("1", "s / sqrt(s + b)")

    def expected(self, sample):
        """Expected events after the cut, and the variance from the size of the sample."""
        kept, weight = np.array(
            [
                (sum(p.getEnergy() for p in e.pfos) > self.min_visible, e.header[0].getWeight())
                for e in sample
            ],
            float,
        ).T
        if kept.sum() < self.min_kept:
            self.inconclusive(
                f"{sample.name}: {kept.sum():.0f} events after the cut, needs {self.min_kept}"
            )
        share = (weight * kept).sum() / weight.sum()
        variance = (
            weight**2 * (kept - share) ** 2
        ).sum() / weight.sum() ** 2  # fixed number of events, any sign of weight
        scale = sample.at("cross_section", "pb") * self.signal.at("luminosity", "1/pb")
        return scale * share, scale**2 * variance

    def measure(self):
        s, vs = self.expected(self.signal)
        b, vb = map(sum, zip(*(self.expected(x) for x in self.backgrounds)))
        n = s + b
        if s <= 0 or b < 0:
            self.inconclusive("negative weights outweigh the others after the cut")
        return {
            "significance": Value(
                s / np.sqrt(n),
                np.hypot((s / 2 + b) / n**1.5 * np.sqrt(vs), s / (2 * n**1.5) * np.sqrt(vb)),
            )
        }
