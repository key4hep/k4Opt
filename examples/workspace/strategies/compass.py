"""A strategy of your own: compass search on the numeric parameters a study searches.

It measures the middle of the domain, then all its neighbors one step away along each parameter
at once (a batch: it waits until every one of them ended), moves to the best of them if it
improves on the center, and halves the step otherwise; once the step is below ``min_step`` it has
nothing more to propose. Steps are fractions of each parameter's range, and an integer parameter
moves by one integer at least, so that a narrow range is searched whole. It learns only from
measured values: a trial without one (invalid, failed, rejected, malformed, interrupted) or one
that misses a limit (infeasible) is never compared, and a point measured once is not proposed
again.

It can also weigh a measurement other than its objective (another objective, or a metric the problem
does not name at all), by one fixed rule: with ``resolution`` the objective counts in steps of that
size (in its unit: values within one step are taken as equal), and among points in the same step the
one with the better value of the measurement ``prefer`` wins (``prefer_direction``, ``minimize`` by
default), read from what each trial measured (``feedback.result.measurement``). A point whose
evaluation did not measure it ranks after any that did: a missing value is not 0. For the CLD study,
a cell size whose angular residual is as good to 0.05 mrad, but that fires fewer cells, is the
better one::

    resolution: 0.05
    prefer: gamma_10gev/calo.photon/simulation/ecal_barrel.fired_cells

It decides in ``propose`` and remembers in ``proposed`` and ``tell``, so that a study made again
from its ledger (a resume) tells it everything it was told before, in the same order, and it goes
on exactly where it was::

    k4opt optimize examples/workspace/studies/cld-pi0-compass.yaml \\
      --trials 12 --workers 2 --output runs/cld-pi0-compass

A study names it as its strategy (``strategy: {implementation: strategies/compass.py:CompassSearch,
settings: ...}``); the settings are the keyword arguments below.
"""

from __future__ import annotations

import math

from k4opt.optimization import EXHAUSTED, WAITING, Answer, Feedback, Proposal, StudyContext

type Score = tuple[float, ...]
"""How good a point is, lower being better, compared element by element."""


class CompassSearch:
    """Compass search: settings ``step`` (the first step, a fraction of each range), ``min_step``
    (exhausted below it), ``objective`` (its label; the first objective by default) and, to weigh
    another measurement, ``resolution`` (the objective's step, in its unit), ``prefer`` (the label
    of the measurement that decides within a step) and ``prefer_direction``."""

    def __init__(
        self,
        study: StudyContext,
        *,
        step: float = 0.25,
        min_step: float = 0.02,
        objective: str | None = None,
        resolution: float | None = None,
        prefer: str | None = None,
        prefer_direction: str = "minimize",
    ) -> None:
        # the interval each parameter is searched in: its domain's range (study.domains)
        self.ranges = {name: domain.range for name, domain in study.domains.items()}
        if any(interval is None for interval in self.ranges.values()):
            raise ValueError(
                "it searches parameters in a range only; give each searched parameter a range: "
                "[low, high] in the study, or fix it"
            )
        labels = [o.label for o in study.objectives]
        if objective is not None and objective not in labels:
            raise ValueError(f"objective {objective!r} is none of {labels}")
        if resolution is not None and not (resolution > 0 and math.isfinite(resolution)):
            raise ValueError(f"resolution {resolution!r} is no positive step of the objective")
        if prefer_direction not in ("minimize", "maximize"):
            raise ValueError(f"prefer_direction {prefer_direction!r} is no direction")
        self.index = labels.index(objective) if objective is not None else 0
        self.sign = 1 if study.objectives[self.index].direction == "minimize" else -1
        self.resolution, self.prefer = resolution, prefer
        self.prefer_sign = 1 if prefer_direction == "minimize" else -1
        self.parameters = study.parameters
        self.step, self.min_step = step, min_step
        self.center = self._point(
            {p.name: (self._low(p.name) + self._high(p.name)) / 2 for p in study.parameters}
        )
        self.best: Score | None = None  # the score of the center, once measured
        self.round = [self.center]  # the points of this round
        self.queue = [self.center]  # those of them still to propose
        self.open: dict[int, dict[str, float | int]] = {}  # trial -> point, under way
        self.scores: dict[tuple[float | int, ...], Score | None] = {}  # None: no value

    def propose(self, trial: int) -> Proposal | Answer:
        if self.queue:
            return Proposal(self.queue[0], {"step": self.step})
        return WAITING if self.open else EXHAUSTED

    def proposed(self, trial: int, proposal: Proposal) -> None:
        point = dict(proposal.values)
        if point in self.queue:
            self.queue.remove(point)
        self.open[trial] = point

    def tell(self, trial: int, feedback: Feedback) -> None:
        point = self.open.pop(trial)
        measured = feedback.status == "valid" and feedback.feasible and feedback.values
        self.scores[self._key(point)] = self._score(feedback) if measured else None
        if not self.open and not self.queue:
            self._next_round()

    def _score(self, feedback: Feedback) -> Score:
        """How good a feasible valid trial is, lower being better: its objective (in steps of
        ``resolution``, if given), then the measurement it prefers (missing: worst)."""
        assert feedback.values is not None
        value = self.sign * feedback.values[self.index]
        if self.resolution is None:
            score: Score = (value,)
        else:
            steps = value / self.resolution
            if not math.isfinite(steps):  # a step too small for the value: no float holds it
                too = f"resolution {self.resolution!r} is too small"
                raise ValueError(f"{too} for the objective's value {value!r}")
            score = (math.floor(steps),)
        if self.prefer is not None:
            other = feedback.result.measurement(self.prefer)
            score += (math.inf if other is None else self.prefer_sign * other.value,)
        return score

    @property
    def exhausted(self) -> bool:
        return not (self.queue or self.open)

    def _next_round(self) -> None:
        """Move to the best point of the round that improves on the center, or halve the step;
        then the neighbors of the center not measured yet, or, if all are, decide again."""
        while self.step >= self.min_step:
            known = [
                (score, index, point)
                for index, point in enumerate(self.round)
                if (score := self.scores.get(self._key(point))) is not None
            ]
            if known and (self.best is None or min(known)[0] < self.best):
                self.best, _, self.center = min(known)
            elif self.round != [self.center]:
                self.step /= 2
            self.round = self._neighbors()
            self.queue = [p for p in self.round if self._key(p) not in self.scores]
            if self.queue:
                return
        self.round, self.queue = [], []

    def _low(self, name: str) -> float:
        interval = self.ranges[name]
        assert interval is not None  # checked when it was made
        return interval[0]

    def _high(self, name: str) -> float:
        interval = self.ranges[name]
        assert interval is not None
        return interval[1]

    def _neighbors(self) -> list[dict[str, float | int]]:
        found = []
        for parameter in self.parameters:
            low, high = self._low(parameter.name), self._high(parameter.name)
            step = self.step * (high - low)
            if parameter.kind == "integer":  # at least to the next integer, however small the step
                step = max(round(step), 1)
            for sign in (-1, 1):
                moved = dict(self.center)
                moved[parameter.name] = min(max(moved[parameter.name] + sign * step, low), high)
                point = self._point(moved)
                if point != self.center and point not in found:
                    found.append(point)
        return found

    def _point(self, values: dict[str, float]) -> dict[str, float | int]:
        return {
            p.name: round(values[p.name]) if p.kind == "integer" else float(values[p.name])
            for p in self.parameters
        }

    def _key(self, point: dict[str, float | int]) -> tuple[float | int, ...]:
        return tuple(point[p.name] for p in self.parameters)
