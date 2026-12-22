"""Toy binned pi0 rejection at a requested photon efficiency, without systematics.

Signal and background are histograms of one dimensionless shower variable, low for the signal.
Accept values through the first whole bin reaching the requested signal efficiency. Report
rejection as the fraction of background rejected (1 - efficiency), finite even for zero passes.
There is no interpolation within a bin and no claim of independent validation of the cut.

The uncertainties come from a bootstrap: both histograms are drawn again from themselves many
times, the cut is chosen anew each time, and the spread of the results is the uncertainty. So it
includes that the cut itself depends on the signal events. A histogram that ends so early that some
of these cuts would lie beyond its last edge is not valid: what they reject is not known.
"""

import json
import math
from itertools import pairwise

import numpy as np

from k4opt.evaluation import (
    EvaluationContractError,
    EvaluationResult,
    Evaluator,
    Measurement,
    Role,
)

REPLICAS = 400  # how often the histograms are drawn again: the uncertainty is good to 4 %


def separate(signal, background, edges, efficiency):
    """The background rejection, the signal efficiency and the cut, at the upper edge of the first
    bin up to which at least ``efficiency`` of the signal lies."""
    kept = np.cumsum(signal) / sum(signal)
    last = np.argmax(kept >= efficiency)
    return 1 - sum(background[: last + 1]) / sum(background), kept[last], edges[last + 1]


class Separation(Evaluator):
    name, version = "calo.separation", "1"
    roles = {"signal": Role(artifacts=("histogram",)), "background": Role(artifacts=("histogram",))}
    settings = {"signal_efficiency": float}
    metrics = {
        ("analysis", "background_rejection"): "1",
        ("analysis", "signal_efficiency"): "1",
        ("analysis", "cut"): "1",
    }

    @classmethod
    def check(cls, request):
        if not 0 < request.settings["signal_efficiency"] <= 1:
            raise EvaluationContractError("signal_efficiency must be in (0, 1]")

    def _histogram(self, item):
        try:
            data = json.loads(item.artifacts["histogram"].path.read_text())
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

    def evaluate(self, request):
        (signal,), (background,) = request.roles["signal"], request.roles["background"]
        edges, s, signal_overflow = self._histogram(signal)
        bedges, b, background_overflow = self._histogram(background)
        if edges != bedges:
            self.fail("signal and background histograms need identical bin edges")
        # the events beyond the last edge are one more bin, which the cut may not reach
        s, b = np.array([*s, signal_overflow]), np.array([*b, background_overflow])
        edges = [*edges, edges[-1]]
        efficiency = request.settings["signal_efficiency"]
        if sum(s[:-1]) / sum(s) < efficiency:
            self.invalid("signal efficiency needs overflow events; increase the last bin edge")
        values = separate(s, b, edges, efficiency)
        rng = np.random.default_rng(1)  # the same histograms give the same uncertainties
        again = []
        for _ in range(REPLICAS):
            signal_again = rng.multinomial(sum(s), s / sum(s))
            background_again = rng.multinomial(sum(b), b / sum(b))
            if sum(signal_again[:-1]) / sum(signal_again) < efficiency:
                self.invalid(
                    "so much signal lies in the overflow that other events of the same kind could "
                    "need it, so there is no uncertainty; increase the last bin edge"
                )
            again.append(separate(signal_again, background_again, edges, efficiency))
        return EvaluationResult.valid(
            Measurement(stage, metric, float(value), "1", float(spread))
            for (stage, metric), value, spread in zip(
                self.metrics, values, np.std(again, axis=0), strict=True
            )
        )
