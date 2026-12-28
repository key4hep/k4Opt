"""calo.separation: how much background a cut rejects that keeps a given share of the signal.

separation.md says how, and what the uncertainties are.
"""

import json
import math
from itertools import pairwise

import numpy as np

from k4opt.evaluation import Evaluator, Results, Setting, Value

REPLICAS = 400  # how often the signal is drawn again: the uncertainty is good to 4 %


def cut_bin(signal, efficiency):
    """The first bin up to which at least ``efficiency`` of the signal lies, of one histogram or of
    each row of several."""
    kept = np.cumsum(signal, axis=-1) / np.sum(signal, axis=-1, keepdims=True)
    return np.argmax(kept >= efficiency, axis=-1)


def counted(passed, total):
    """The mean and the variance of what the true efficiency may be after ``passed`` of ``total``
    events, each efficiency as likely before them (a Beta distribution; D. Casadei,
    JINST 7 (2012) P08021)."""
    a, b = passed + 1.0, total - passed + 1.0
    return a / (a + b), a * b / ((a + b) ** 2 * (a + b + 1))


class Separation(Evaluator):
    name, version = "calo.separation", "1"
    signal = Results(artifacts=("histogram",))  # counts of one variable, low for the signal
    background = Results(artifacts=("histogram",))
    signal_efficiency: float = Setting(above=0, max=1)
    metrics = {"background_rejection": "1", "signal_efficiency": "1", "cut": "1"}

    def _histogram(self, item):
        try:
            data = json.loads(item.artifacts["histogram"].read_text())
            edges, counts = data["edges"], data["counts"]
            under, over = data["underflow"], data["overflow"]
            if (
                not isinstance(edges, list)
                or not isinstance(counts, list)
                or len(edges) != len(counts) + 1
                or not counts
                or any(
                    isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x)
                    for x in edges
                )
                or any(b <= a for a, b in pairwise(edges))
                or any(
                    isinstance(n, bool) or not isinstance(n, int) or n < 0
                    for n in [*counts, under, over]
                )
            ):
                self.fail(f"{item.label}: malformed histogram")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.fail(f"{item.label}: cannot read histogram: {exc}")
        if under:
            self.invalid(f"{item.label}: histogram underflow; lower the first bin edge")
        if sum(counts) + over == 0:
            self.invalid(f"{item.label}: empty histogram")
        return edges, counts, over

    def evaluate(self):
        edges, s, signal_overflow = self._histogram(self.signal)
        bedges, b, background_overflow = self._histogram(self.background)
        if edges != bedges:
            self.fail("signal and background histograms need identical bin edges")
        # the events beyond the last edge are one more bin, which the cut may not reach
        s, b = np.array([*s, signal_overflow]), np.array([*b, background_overflow])
        edges = [*edges, edges[-1]]
        efficiency = self.signal_efficiency
        if sum(s[:-1]) / sum(s) < efficiency:
            self.invalid("signal efficiency needs overflow events; increase the last bin edge")
        last = cut_bin(s, efficiency)
        # the same histograms give the same uncertainties
        again = np.random.default_rng(1).multinomial(sum(s), s / sum(s), size=REPLICAS)
        others = cut_bin(again, efficiency)
        if any(others == len(s) - 1):
            self.invalid(
                "so much signal lies in the overflow that other events of the same kind could need "
                "it, so there is no uncertainty; increase the last bin edge"
            )
        kept, passed = np.cumsum(s), np.cumsum(b)
        # the background counted at each of these cuts, and how much that differs between them
        mean, variance = counted(passed[others], sum(b))
        return {
            "background_rejection": Value(
                1 - passed[last] / sum(b), math.sqrt(np.mean(variance) + np.var(mean))
            ),
            "signal_efficiency": Value(
                kept[last] / sum(s), math.sqrt(counted(kept[last], sum(s))[1])
            ),
            "cut": Value(edges[last + 1], np.std(np.array(edges)[others + 1])),
        }
