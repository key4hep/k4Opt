"""Energy of hadrons in two calorimeters."""

import numpy as np

from k4opt import Collection, Events, Measurement, Metric, Value


class HadronResolution(Measurement):
    """Resolution for hadrons that share their energy between ECAL and HCAL, with one weight for each."""

    ecal = Collection("SimCalorimeterHit")
    hcal = Collection("SimCalorimeterHit")
    hadrons = Events("simulation", ecal, hcal, min_events=200)
    calibration = Events("simulation", ecal, hcal, follows=True, min_events=1000)

    resolution = Metric("%", "width over mean of the weighted sum")
    response = Metric("1", "mean of the weighted sum over the true energy")
    ecal_weight = Metric("1", "true over visible energy in the ECAL")
    hcal_weight = Metric("1", "true over visible energy in the HCAL")

    def check(self):
        for sample in (self.hadrons, self.calibration):
            if sample.at("particle") not in ("pi-", "pi+", "proton", "neutron"):
                raise TypeError(
                    f"{sample.name} is {sample.at('particle')}, this measurement needs hadrons"
                )

    def visible(self, sample):
        """One row for each event: energy seen in the ECAL and in the HCAL."""
        return np.array(
            [
                [sum(h.getEnergy() for h in e.ecal), sum(h.getEnergy() for h in e.hcal)]
                for e in sample
            ]
        )

    def measure(self):
        seen, true = self.visible(self.calibration), self.calibration.at("energy", "GeV")
        weights, _, rank, _ = np.linalg.lstsq(seen, np.full(len(seen), true), rcond=None)
        if rank < 2:
            self.inconclusive("the calibration cannot tell the two calorimeters apart")
        rest = true - seen @ weights
        half = np.linalg.inv(seen.T @ seen) @ (seen * rest[:, None]).T
        covariance = half @ half.T  # of the two weights
        spread = np.sqrt(np.diag(covariance))
        hadrons = self.visible(self.hadrons)
        energy, shift = (
            hadrons @ weights,
            np.sqrt(hadrons.mean(axis=0) @ covariance @ hadrons.mean(axis=0)),
        )
        width, mean, n = energy.std(ddof=1), energy.mean(), len(energy)
        return {
            "resolution": Value(100 * width / mean, 100 * width / mean / np.sqrt(2 * (n - 1))),
            "response": Value(
                mean / self.hadrons.at("energy", "GeV"),
                np.hypot(width / np.sqrt(n), shift) / self.hadrons.at("energy", "GeV"),
            ),
            "ecal_weight": Value(weights[0], spread[0]),
            "hcal_weight": Value(weights[1], spread[1]),
        }
