"""Internal: Optuna's TPE sampler as a strategy, and the only module of k4opt that imports Optuna.

Optuna keeps nothing on disk: its study is made in memory at the first proposal of a session of
a study of k4opt (:class:`TPE`), with every trial the study's ledger holds, which it was told as
the study opened, in number order. TPE learns from the trials alone, and its sampler is seeded
anew for each proposal, from the study's seed and the trial's number
(:func:`~k4opt.optimization._strategy.trial_seed`), so a session proposes what one that never
stopped would have proposed, and a session stopped anywhere loses nothing of it. ``study.json``
records the sampler and its seed (:func:`config`); a resume needs the same, and the same version of
Optuna.

Each parameter becomes one distribution (:func:`search_space`): continuous uniformly in its
range, integer every integer in it, a number searched in values one step of those values in order,
a categorical one of its choices.

A trial is told its objective values and the normalized margin of each limit as its constraint
value (:func:`_told`). A candidate that gave no values (invalid, failed, rejected, unscored) is
told as one that violates a limit by more than any other can: TPE ignores a trial that is FAIL,
and would propose from the same region again. No candidate is proposed twice: it would be the same
simulation and the same result.
"""

from __future__ import annotations

import contextlib
import math
import random
import sys
from collections.abc import Iterator, Mapping, Sequence
from typing import Any, Literal, cast

import optuna
from optuna.distributions import (
    BaseDistribution,
    CategoricalDistribution,
    FloatDistribution,
    IntDistribution,
)
from optuna.trial import Trial, TrialState, create_trial

from k4opt.evaluation import Scalar
from k4opt.frozen import same_json
from k4opt.optimization._proposal import EXHAUSTED, Answer, Feedback, Proposal
from k4opt.optimization._scope import StudyScope
from k4opt.optimization._strategy import trial_seed
from k4opt.optimization.errors import OptimizationError
from k4opt.problem import Domain, ProblemSpec

NAME = "optuna"
STARTUP_TRIALS = 10  # random proposals until this many trials ended, one of them with values
CONSTANT_LIAR = True  # trials still running count as bad ones, so trials at once spread out
SEEDING = "per trial, from the seed and the trial's number"

_ATTEMPTS = 20  # how often TPE is asked for a candidate that is new before one is drawn
_NO_VALUES = ("invalid", "failed", "rejected", "unscored")  # what is wrong with a candidate
_EXACT_INTEGERS = 2**53  # TPE samples integers through floats, exact up to here


def _float_bound(name: str, value: int | float) -> float:
    try:
        bound = float(value)
    except OverflowError:
        bound = None
    if bound is None or bound != value:
        text = str(value)
        shown = text if len(text) <= 24 else f"{text[:12]}... ({len(text)} digits)"
        raise OptimizationError(f"{name}: the bound {shown} is no float, which the sampler draws")
    return bound


def search_space(spec: ProblemSpec, domains: Mapping[str, Domain]) -> dict[str, BaseDistribution]:
    """The distribution of each parameter searched in ``domains`` (by name), in problem order.

    A parameter searched in a range is sampled uniformly in it, with no log scale and no step;
    the ends of a continuous range must be floats exactly, and so must its width; an integer range
    must stay within 2**53, below which the sampler's floats hold every integer. A number
    searched in values is sampled by its place among them in order (:func:`_ordered`), so that TPE
    knows which are neighbors; a categorical one takes one of its values, which have no order.
    """
    space: dict[str, BaseDistribution] = {}
    for parameter in spec.parameters:
        name = parameter.name
        domain = domains.get(name)
        if domain is None:
            continue
        if domain.values is not None:
            if parameter.kind == "categorical":
                space[name] = CategoricalDistribution(list(domain.values))
            else:
                space[name] = IntDistribution(0, len(domain.values) - 1)
            continue
        assert domain.range is not None
        low, high = domain.range
        if parameter.kind == "integer":
            if max(abs(low), abs(high)) > _EXACT_INTEGERS:
                raise OptimizationError(
                    f"{name}: an integer range beyond 2**53 in magnitude cannot be sampled exactly"
                )
            space[name] = IntDistribution(int(low), int(high))
            continue
        lower, upper = _float_bound(name, low), _float_bound(name, high)
        if upper - lower == float("inf"):
            raise OptimizationError(f"{name}: the range [{low}, {high}] is too wide to sample")
        space[name] = FloatDistribution(lower, upper)
    return space


def _ordered(spec: ProblemSpec, domains: Mapping[str, Domain]) -> dict[str, list[Scalar]]:
    """The values of each number searched in values, in order, as the study gives them: a whole
    number stays the integer it is, which no float rounds into its neighbor."""
    return {
        parameter.name: sorted(domain.values)
        for parameter in spec.parameters
        if parameter.kind != "categorical"
        and (domain := domains.get(parameter.name)) is not None
        and domain.values is not None
    }


def version() -> str:
    """The version of Optuna that runs, which a study records and a resume needs again."""
    return str(optuna.__version__)


def sampler() -> dict[str, Any]:
    """What a study records of the sampler of a level, but its seed: the sampler and its
    settings."""
    return {
        "name": "TPESampler",
        "n_startup_trials": STARTUP_TRIALS,
        "constant_liar": CONSTANT_LIAR,
        "seeding": SEEDING,
    }


def config(seed: int) -> dict[str, Any]:
    """What ``study.json`` records of the sampler of a study seeded with ``seed``."""
    return {"name": NAME, "version": version(), "sampler": {**sampler(), "seed": seed}}


def _seed(recorded: Mapping[str, Any]) -> int:
    seed = (recorded.get("sampler") or {}).get("seed")
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 2**32:
        raise OptimizationError(f"the recorded sampler seed {seed!r} is no seed in [0, 2**32)")
    return seed


def differences(recorded: Mapping[str, Any]) -> list[str]:
    """Why the recorded sampler is not the one this k4opt would run the study with, each said for
    a person; none if it is."""
    try:
        expected = config(_seed(recorded))
    except OptimizationError as exc:
        return [str(exc)]
    found = [
        f"its recorded {key} is {recorded.get(key)!r}, not {value!r}"
        for key, value in expected.items()
        if key != "version" and not same_json(recorded.get(key), value)
    ]
    if recorded.get("version") != optuna.__version__:
        found.append(
            f"the study was made with Optuna {recorded.get('version')}, this is Optuna "
            f"{optuna.__version__}: install optuna=={recorded.get('version')} to resume it"
        )
    return found


@contextlib.contextmanager
def _quiet() -> Iterator[None]:
    """Optuna logs every trial at INFO; k4opt reports them itself."""
    level = optuna.logging.get_verbosity()
    optuna.logging.set_verbosity(optuna.logging.WARNING)
    try:
        yield
    finally:
        optuna.logging.set_verbosity(level)


def _told(feedback: Feedback) -> tuple[TrialState, list[float] | None, dict[str, float]]:
    """How a trial that ended is told to Optuna: its state, objective values and constraint
    values, above zero for a limit that is violated."""
    if feedback.status == "valid":
        assert feedback.values is not None
        return TrialState.COMPLETE, list(feedback.values), dict(feedback.constraints)
    if feedback.status in _NO_VALUES:  # worse than any candidate that has values
        return TrialState.PRUNED, None, {"no values": math.inf}
    return TrialState.FAIL, None, {}  # nothing about the candidate: TPE ignores it


class _Points:
    """The candidates of a study whose every parameter has a finite number of values, and which of
    them were proposed; of another study, whose candidates never repeat, nothing."""

    def __init__(self, space: Mapping[str, BaseDistribution]) -> None:
        self._values: dict[str, Sequence[Any]] = {}
        for name, each in space.items():
            if isinstance(each, CategoricalDistribution):
                self._values[name] = each.choices
            elif isinstance(each, IntDistribution):
                self._values[name] = range(each.low, each.high + 1)
        self._finite = len(self._values) == len(space)
        self._number = math.prod(len(values) for values in self._values.values())
        self._proposed: set[tuple[Any, ...]] = set()

    def _point(self, params: Mapping[str, Any]) -> tuple[Any, ...]:
        return tuple(params[name] for name in self._values)

    @property
    def exhausted(self) -> bool:
        return self._finite and len(self._proposed) == self._number

    def add(self, params: Mapping[str, Any]) -> None:
        if self._finite:
            self._proposed.add(self._point(params))

    def __contains__(self, params: Mapping[str, Any]) -> bool:
        return self._finite and self._point(params) in self._proposed

    def new(self, seed: int) -> dict[str, Any]:
        """One that was not proposed yet, drawn with ``seed``; there must be one."""
        draw = random.Random(seed)
        while True:
            params = {name: draw.choice(values) for name, values in self._values.items()}
            if params not in self:
                return params


class TPE:
    """Optuna's TPE sampler for one study, in an Optuna study in memory. What it is told before
    its first proposal of the session (the study's trials so far, as the study opens) is
    collected; that proposal makes the Optuna study of them, in number order, each as Optuna holds
    a trial that ended so, or as a RUNNING trial for one still under way."""

    def __init__(self, scope: StudyScope, recorded: Mapping[str, Any]) -> None:
        self._space = search_space(scope.spec, scope.domains)
        self._ordered = _ordered(scope.spec, scope.domains)
        self._places = {
            name: {value: place for place, value in enumerate(values)}
            for name, values in self._ordered.items()
        }
        self._directions = cast(list[Literal["minimize", "maximize"]], scope.directions)
        self._seed = _seed(recorded)
        self._points = _Points(self._space)
        # until its first proposal: each trial it was told, its values and how it ended
        self._before: dict[int, tuple[Mapping[str, Any], Feedback | None]] = {}
        self._study: optuna.Study | None = None
        self._running: dict[int, Trial] = {}
        self._valued = False  # whether any trial has values

    def _params(self, values: Mapping[str, Any]) -> dict[str, Any]:
        """The candidate ``values`` as Optuna holds it."""
        places = self._places
        return {k: places[k][v] if k in places else v for k, v in values.items()}

    def _open(self) -> optuna.Study:
        """The Optuna study of the trials told so far."""
        study = optuna.create_study(
            directions=self._directions, sampler=optuna.samplers.RandomSampler(seed=0)
        )
        for number, (values, feedback) in sorted(self._before.items()):
            params = self._params(values)
            if feedback is None:
                study.enqueue_trial(params)
                self._running[number] = study.ask(fixed_distributions=self._space)
                continue
            state, objectives, constraints = _told(feedback)
            study.add_trial(
                create_trial(
                    state=state,
                    params=params,
                    distributions=self._space,
                    values=objectives,
                    constraints=constraints,
                )
            )
        self._before = {}
        return study

    @property
    def exhausted(self) -> bool:
        """Whether every candidate was proposed, where there is a finite number of them."""
        return self._points.exhausted

    def propose(self, number: int) -> Proposal | Answer:
        if self.exhausted:
            return EXHAUSTED
        seed = trial_seed(self._seed, number)
        with _quiet():
            if self._study is None:
                self._study = self._open()
            self._study.sampler = optuna.samplers.TPESampler(
                seed=seed,
                # with no values at all, TPE would take the first candidate for the best one
                n_startup_trials=STARTUP_TRIALS if self._valued else sys.maxsize,
                constant_liar=CONSTANT_LIAR,
            )
            self._running[number] = trial = self._ask(self._study, seed)
        ordered = self._ordered
        params = {name: trial.params[name] for name in self._space}
        return Proposal({k: ordered[k][v] if k in ordered else v for k, v in params.items()})

    def _ask(self, study: optuna.Study, seed: int) -> Trial:
        for _ in range(_ATTEMPTS):
            trial = study.ask(fixed_distributions=self._space)
            if trial.params not in self._points:
                return trial
            study.tell(trial, state=TrialState.FAIL)  # TPE ignores it
        study.enqueue_trial(self._points.new(seed))
        return study.ask(fixed_distributions=self._space)

    def proposed(self, number: int, proposal: Proposal) -> None:
        """Before its first proposal, a trial of the study so far; after it, one it asked Optuna
        for itself."""
        if self._study is None:
            self._before[number] = (proposal.values, None)
        elif number not in self._running:
            raise OptimizationError(f"trial {number} is none that Optuna's TPE proposed")
        self._points.add(self._params(proposal.values))

    def tell(self, number: int, feedback: Feedback) -> None:
        self._valued |= feedback.status == "valid"
        if self._study is None:
            self._before[number] = (self._before[number][0], feedback)
            return
        trial = self._running.pop(number)
        state, objectives, constraints = _told(feedback)
        with _quiet():
            for key, value in constraints.items():
                trial.set_constraint(key, value)
            self._study.tell(trial, objectives, state)
