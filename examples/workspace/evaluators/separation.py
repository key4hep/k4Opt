"""Toy binned pi0 rejection at a requested photon efficiency, without systematics.

Signal and background are histograms of one dimensionless shower variable, low for the signal.
Accept values through the first whole bin reaching the requested signal efficiency. Report
rejection as the fraction of background rejected (1 - efficiency), finite even for zero passes.
There is no interpolation within a bin and no claim of independent validation of the cut.

The uncertainty of an efficiency is the standard deviation of what the true one may be after the
counted events (``counted``), so it is not zero where all events passed or none did. For the
rejection it also includes that the cut depends on the signal events: the signal histogram is drawn
again from itself many times (a bootstrap), and the cut is chosen anew each time. The uncertainty of
the cut is the spread of these cuts, zero if all are the same bin edge. A histogram that ends so
early that some of them would lie beyond its last edge is not valid: what they reject is not known.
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
    Metric,
    Role,
    Setting,
)

REPLICAS = 400  # how often the signal is drawn again: the uncertainty is good to 4 %


def cut_bin(signal, efficiency):
    """The first bin up to which at least ``efficiency`` of the signal lies, of one histogram or of
    each row of several."""
    kept = np.cumsum(signal, axis=-1) / np.sum(signal, axis=-1, keepdims=True)
    return np.argmax(kept >= efficiency, axis=-1)


def counted(passed, total):
    """The mean and the variance of what the true efficiency may be after ``passed`` of ``total``
    events, each efficiency as likely before them (a Beta distribution; T. Ullrich and Z. Xu,
    physics/0701199)."""
    a, b = passed + 1.0, total - passed + 1.0
    return a / (a + b), a * b / ((a + b) ** 2 * (a + b + 1))


class Separation(Evaluator):
    name, version = "calo.separation", "1"
    title = "Background rejection at a fixed signal efficiency"
    about = (
        "Accepts values of one variable up to a cut: the first bin edge at which enough of the "
        "signal events are kept."
    )
    roles = {
        "signal": Role(artifacts=("histogram",), about="The sample to keep"),
        "background": Role(artifacts=("histogram",), about="The sample to reject"),
    }
    settings = {"signal_efficiency": Setting(float, about="Share of the signal to keep, 0 to 1")}
    metrics = {
        ("analysis", "background_rejection"): Metric(
            "1", about="Share of the background events above the cut"
        ),
        ("analysis", "signal_efficiency"): Metric(
            "1", about="Share of the signal events below the cut"
        ),
        ("analysis", "cut"): Metric("1", about="Upper edge of the accepted values"),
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
        measured = {
            "background_rejection": (
                1 - passed[last] / sum(b),
                math.sqrt(np.mean(variance) + np.var(mean)),
            ),
            "signal_efficiency": (
                kept[last] / sum(s),
                math.sqrt(counted(kept[last], sum(s))[1]),
            ),
            "cut": (edges[last + 1], np.std(np.array(edges)[others + 1])),
        }
        return EvaluationResult.valid(
            Measurement("analysis", metric, float(value), "1", float(uncertainty))
            for metric, (value, uncertainty) in measured.items()
        )
