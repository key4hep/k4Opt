"""A strategy that keeps a state of its own: a (1+1) evolution strategy on the numeric parameters a
study searches.

It keeps a center, the best point measured so far (the middle of the domain at first), and draws
one offspring from it at a time from a random number generator of its own: one Gaussian step per
parameter, ``sigma`` times the parameter's range, reflected once at a bound and clipped, an
integer parameter rounded. It proposes the next only once the last ended (it answers ``WAITING``
meanwhile, so with more workers the others stay idle): a trial that improves on the center moves
the center there and widens the step, one that does not narrows it (the one-fifth rule: the step
holds still when one trial in five succeeds). It never compares a trial without a measured value,
or one that misses a limit, and ends its search once the step is below ``min_sigma``.

Its generator advances as it proposes, by draws the proposals' values do not show, so a strategy
made again from the study's ledger alone would draw its first steps again after a resume. It
hands its state to the study instead (``checkpoint``), which commits it with each decision and
after each call, and gives it back when the study is resumed (``restore``): it goes on with the
next draws of its generator::

    k4opt optimize examples/workspace/problems/cld-ecal-granularity.yaml \\
      --strategy examples/workspace/strategies/evolution.py:OnePlusOne \\
      --strategy-settings examples/workspace/strategies/evolution.yaml \\
      --trials 12 --output runs/cld-ecal-evolution
    # stopped (Ctrl-C) after a few trials; then, with the same strategy and settings:
    k4opt optimize examples/workspace/problems/cld-ecal-granularity.yaml \\
      --strategy examples/workspace/strategies/evolution.py:OnePlusOne \\
      --strategy-settings examples/workspace/strategies/evolution.yaml \\
      --trials 6 --output runs/cld-ecal-evolution --resume
"""

from __future__ import annotations

import random
from typing import Any

from k4opt.optimization import EXHAUSTED, WAITING, Answer, Feedback, Proposal, StudyContext


class OnePlusOne:
    """A (1+1) evolution strategy: settings ``seed`` (of its generator), ``sigma`` (the first
    step, a fraction of each range), ``min_sigma`` (exhausted below it) and ``objective`` (its
    label; the first objective by default)."""

    def __init__(
        self,
        study: StudyContext,
        *,
        seed: int,
        sigma: float = 0.2,
        min_sigma: float = 0.01,
        objective: str | None = None,
    ) -> None:
        labels = [o.label for o in study.objectives]
        if objective is not None and objective not in labels:
            raise ValueError(f"objective {objective!r} is none of {labels}")
        if not 0 < min_sigma < sigma <= 0.5:
            raise ValueError(
                f"sigma {sigma} and min_sigma {min_sigma} are no steps: give "
                "0 < min_sigma < sigma <= 0.5 (fractions of each range)"
            )
        self.index = labels.index(objective) if objective is not None else 0
        self.sign = 1 if study.objectives[self.index].direction == "minimize" else -1
        self.parameters = study.parameters
        # the interval each parameter is searched in: its domain's bounds (study.domains)
        self.bounds = {name: domain.bounds for name, domain in study.domains.items()}
        if any(bounds is None for bounds in self.bounds.values()):
            raise ValueError(
                "it searches parameters in bounds only; give each searched parameter bounds: "
                "[low, high] in the study, or fix it"
            )
        self.min_sigma = min_sigma
        self.rng = random.Random(seed)
        self.sigma = sigma
        self.center = {
            p.name: self._value(p, sum(self.bounds[p.name] or (0, 0)) / 2) for p in study.parameters
        }
        self.best: float | None = None  # the score of the center, once measured
        self.started = False  # whether the center itself was proposed
        self.open: dict[int, dict[str, Any]] = {}  # trial -> point, under way

    def propose(self, trial: int) -> Proposal | Answer:
        if self.open:  # one offspring at a time: the next is drawn from what this one shows
            return WAITING
        if self.sigma < self.min_sigma:
            return EXHAUSTED
        if not self.started:
            self.started = True
            return Proposal(dict(self.center), {"sigma": self.sigma})
        return Proposal(self._step(), {"sigma": self.sigma})

    def proposed(self, trial: int, proposal: Proposal) -> None:
        self.open[trial] = dict(proposal.values)

    def tell(self, trial: int, feedback: Feedback) -> None:
        point = self.open.pop(trial)
        measured = feedback.status == "valid" and feedback.feasible and feedback.values
        score = self.sign * feedback.values[self.index] if measured and feedback.values else None
        if score is not None and (self.best is None or score < self.best):
            improved = self.best is not None  # the first value measured improves on nothing
            self.center, self.best = point, score
            if improved:
                self.sigma = min(self.sigma * 1.5, 0.5)
        else:
            self.sigma *= 1.5**-0.25

    @property
    def exhausted(self) -> bool:
        return self.sigma < self.min_sigma and not self.open

    def checkpoint(self) -> dict[str, Any]:
        """All it needs to go on, plain JSON: its generator's state above all."""
        version, internal, gauss = self.rng.getstate()
        return {
            "rng": [version, list(internal), gauss],
            "sigma": self.sigma,
            "center": self.center,
            "best": self.best,
            "started": self.started,
            "open": {str(trial): point for trial, point in self.open.items()},
        }

    def restore(self, state: dict[str, Any]) -> None:
        version, internal, gauss = state["rng"]
        self.rng.setstate((version, tuple(internal), gauss))
        self.sigma, self.center, self.best = state["sigma"], state["center"], state["best"]
        self.started = state["started"]
        self.open = {int(trial): point for trial, point in state["open"].items()}

    def _step(self) -> dict[str, Any]:
        """A point one Gaussian step from the center: reflected once at a bound, then clipped."""
        point = {}
        for parameter in self.parameters:
            low, high = self.bounds[parameter.name] or (0, 0)
            value = self.center[parameter.name] + self.rng.gauss(0.0, self.sigma * (high - low))
            if value < low:
                value = 2 * low - value
            elif value > high:
                value = 2 * high - value
            point[parameter.name] = self._value(parameter, min(max(value, low), high))
        return point

    @staticmethod
    def _value(parameter: Any, value: float) -> float | int:
        return round(value) if parameter.kind == "integer" else float(value)
