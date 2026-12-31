"""The sampler TPE of Optuna, which learns from every trial with values where to look next.

This is the only module that imports Optuna. Nothing is kept: each proposal comes from an Optuna
study in memory that holds the trials so far, and from a seed of its own. It works with Optuna 4.4,
which the Key4hep stack brings, and with Optuna 5: the limits of a trial are written as both read
them, and Optuna 4 is told to read them.
"""

from __future__ import annotations

import math
import warnings
from collections.abc import Mapping
from typing import Any

import optuna
from optuna.distributions import (
    BaseDistribution,
    CategoricalDistribution,
    FloatDistribution,
    IntDistribution,
)
from optuna.samplers import TPESampler
from optuna.trial import FrozenTrial, TrialState, create_trial

from k4opt.strategy.base import Choice, Number, Range, Stop, Strategy, Trial
from k4opt.strategy.grid import combinations

STARTUP = 10
"""So many candidates are drawn at random before Optuna learns from them."""
ATTEMPTS = 20
"""So often Optuna is asked for a candidate that is new, before one is drawn at random."""
DIGITS = 6
"""A number is proposed with so many digits, counted from the width of its range."""

type _Params = dict[str, Any]

_OPTUNA_5 = int(optuna.__version__.split(".")[0]) >= 5
"""Whether Optuna reads the limits of every trial by itself."""
_LIMITS = "constraints"
"""Where both versions read the limits of a trial: a list, above 0 where one is violated."""


def _limits(trial: FrozenTrial) -> list[float]:
    """The limits of ``trial``, for Optuna 4."""
    return list(trial.system_attrs.get(_LIMITS, ()))


class TPE(Strategy):
    """Proposes what is most likely to be better than what was measured. A limit that is violated
    counts by its distance, a candidate that is invalid as worse than any other, and one that
    failed or was inconclusive says nothing. No candidate is proposed twice."""

    several_objectives = constraints = discrete = True

    def propose(self) -> Mapping[str, Number]:
        space = {name: _distribution(domain) for name, domain in self.parameters.items()}
        seen = {_which(self._params(t.candidate)) for t in (*self.trials, *self.running)}
        if len(seen) == combinations(self.parameters):
            raise Stop
        level = optuna.logging.get_verbosity()
        optuna.logging.set_verbosity(optuna.logging.WARNING)  # it reports every trial
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", optuna.exceptions.ExperimentalWarning)
                return self._numbers(self._proposed(space, seen))
        finally:
            optuna.logging.set_verbosity(level)

    def _proposed(self, space: dict[str, BaseDistribution], seen: set[Any]) -> _Params:
        measured = next((len(trial.objectives) for trial in self.trials if trial.objectives), 0)
        learned = measured or any(
            0 < each < math.inf for trial in self.trials for each in trial.violations
        )  # else it would take the first candidate for the best
        startup = STARTUP if learned else len(self.trials) + ATTEMPTS + 1
        sampler = TPESampler(
            seed=int(self.rng.integers(2**32)),
            n_startup_trials=startup,
            constant_liar=True,
            constraints_func=None if _OPTUNA_5 else _limits,
        )
        study = optuna.create_study(directions=["minimize"] * max(measured, 1), sampler=sampler)
        study.add_trials([self._told(trial, space) for trial in (*self.trials, *self.running)])
        for _ in range(ATTEMPTS):
            trial = study.ask(space)
            params = self._params(self._numbers(trial.params))
            if _which(params) not in seen:
                return params
            study.tell(trial, state=TrialState.FAIL)  # which it ignores
        while True:  # there is one that is new
            params = {name: self._drawn(domain) for name, domain in space.items()}
            if _which(params) not in seen:
                return params

    def _drawn(self, domain: BaseDistribution) -> Any:
        if isinstance(domain, CategoricalDistribution):
            return domain.choices[self.rng.integers(len(domain.choices))]
        if isinstance(domain, IntDistribution):
            return int(self.rng.integers(domain.low, domain.high + 1))
        assert isinstance(domain, FloatDistribution)
        return float(self.rng.uniform(domain.low, domain.high))

    def _told(self, trial: Trial, space: dict[str, BaseDistribution]) -> FrozenTrial:
        state, constraints = TrialState.FAIL, list[float]()  # it learns nothing
        if trial.state == "running":
            state = TrialState.RUNNING
        elif trial.objectives or trial.state == "invalid":
            state = TrialState.COMPLETE if trial.objectives else TrialState.PRUNED
            first = len(self.limit_sizes) - len(trial.violations)
            constraints = [
                distance / (self.limit_sizes[i] or 1)
                for i, distance in enumerate(trial.violations, first)
            ]
            if trial.state == "invalid" and not any(each > 0 for each in trial.violations):
                constraints = [math.inf]  # not for a limit whose distance is known
        return create_trial(
            state=state,
            params=self._params(trial.candidate),
            distributions=space,
            values=list(trial.objectives) if state == TrialState.COMPLETE else None,
            system_attrs={} if state == TrialState.RUNNING else {_LIMITS: constraints},
        )

    def _params(self, candidate: Mapping[str, Number]) -> _Params:
        """``candidate`` as Optuna holds it: of values in an order, which one it is."""
        found: _Params = {}
        for name, domain in self.parameters.items():
            value = candidate[name]
            if isinstance(domain, Choice):
                ordered = _ordered(domain)
                found[name] = value if ordered is None else ordered.index(value)
            elif domain.step is not None:
                assert isinstance(value, float | int)
                found[name] = round((value - domain.min) / domain.step)
            else:
                found[name] = value
        return found

    def _numbers(self, params: _Params) -> dict[str, Number]:
        found: dict[str, Number] = {}
        for name, domain in self.parameters.items():
            value = params[name]
            if isinstance(domain, Choice):
                ordered = _ordered(domain)
                found[name] = value if ordered is None else ordered[value]
            elif domain.step is not None:
                found[name] = domain.values[value]
            else:
                found[name] = _rounded(value, domain)
        return found


def _distribution(domain: Range | Choice) -> BaseDistribution:
    if isinstance(domain, Choice):
        if _ordered(domain) is None:
            return CategoricalDistribution(domain.values)
        return IntDistribution(0, len(domain.values) - 1)
    if domain.count is not None:
        return IntDistribution(0, domain.count - 1)
    return FloatDistribution(domain.min, domain.max)


def _ordered(domain: Choice) -> list[Number] | None:
    """The values in their order, so that it knows which are neighbors; texts have none."""
    return None if domain.unit is None else sorted(domain.values)


def _rounded(value: float, domain: Range) -> float:
    digits = DIGITS - 1 - math.floor(math.log10(domain.max - domain.min))
    return min(max(round(value, digits), domain.min), domain.max)


def _which(params: _Params) -> tuple[Any, ...]:
    return tuple(params.values())
