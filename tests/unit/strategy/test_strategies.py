"""What the strategies propose, and that they need nothing but the trials for it."""

from __future__ import annotations

from collections.abc import Callable, Mapping

import numpy as np
import pytest

from k4opt.strategy import Choice, Grid, Number, Range, State, Stop, Strategy, Trial
from k4opt.strategy.tpe import STARTUP, TPE

type Candidate = Mapping[str, Number]

SPACE: dict[str, Range | Choice] = {
    "x": Range("mm", 0.0, 10.0),
    "n": Range("1", 1.0, 5.0, 2.0),
    "material": Choice(None, ("Iron", "Copper")),
    "size": Choice("mm", (20.0, 5.0)),
}


def searched(
    strategy: type[Strategy],
    space: Mapping[str, Range | Choice],
    judge: Callable[[Candidate], Trial],
    trials: int,
    sizes: tuple[float, ...] = (),
    seed: str = "a",
) -> list[Trial]:
    """The trials of a search that measures one candidate at a time."""
    found: list[Trial] = []
    for i in range(trials):
        rng = np.random.default_rng([i, *seed.encode()])
        try:
            one = strategy(space, found, rng=rng, limit_sizes=sizes).propose()
        except Stop:
            break
        found.append(judge(one))
    return found


def ended(state: State, *objectives: float, beyond: tuple[float, ...] = ()) -> Callable[..., Trial]:
    return lambda one: Trial(one, state, objectives, (None,) * len(objectives), beyond)


def test_a_grid_is_every_combination_the_last_parameter_first() -> None:
    space = {name: SPACE[name] for name in ("n", "size")}
    trials = searched(Grid, space, ended("failed"), 99)
    assert [tuple(t.candidate.values()) for t in trials] == [
        (n, size) for n in (1, 3, 5) for size in (20, 5)
    ]


def test_values_are_those_of_the_parameters() -> None:
    for trial in searched(TPE, SPACE, lambda one: ended("complete", float(one["x"]))(one), 25):
        one = trial.candidate
        assert list(one) == list(SPACE)
        assert 0 <= float(one["x"]) <= 10 and one["n"] in (1, 3, 5)
        assert one["material"] in ("Iron", "Copper") and one["size"] in (5, 20)


def test_the_same_trials_and_random_numbers_give_the_same_candidate() -> None:
    def judge(one: Candidate) -> Trial:
        return ended("complete", (float(one["x"]) - 3) ** 2)(one)

    first = searched(TPE, SPACE, judge, 15)
    assert searched(TPE, SPACE, judge, 15) == first
    assert searched(TPE, SPACE, judge, 15, seed="b") != first


def test_it_finds_the_smallest_value() -> None:
    def judge(one: Candidate) -> Trial:
        return ended("complete", (float(one["x"]) - 3) ** 2)(one)

    trials = searched(TPE, {"x": SPACE["x"]}, judge, 40)
    assert min(trial.objectives[0] for trial in trials) < 0.05
    late = [abs(float(trial.candidate["x"]) - 3) for trial in trials[20:]]
    assert sum(late) / len(late) < 2  # at random it would be 2.9


@pytest.mark.parametrize("measured", [True, False])
def test_it_learns_from_the_distance_to_a_limit(measured: bool) -> None:
    """The limit is x <= 2. A formula says so without a value of the objective."""

    def judge(one: Candidate) -> Trial:
        x = float(one["x"])
        if x <= 2:
            return Trial(one, "complete", (-x,), (None,), (x - 2,))
        if measured:
            return Trial(one, "infeasible", (-x,), (None,), (x - 2,))
        return Trial(one, "invalid", violations=(x - 2,))

    trials = searched(TPE, {"x": SPACE["x"]}, judge, 40, sizes=(2.0,))
    late = trials[STARTUP + 10 :]
    assert sum(trial.state == "complete" for trial in late) > len(late) / 3  # at random 1 in 5


def test_nothing_is_proposed_twice_and_it_ends() -> None:
    space = {name: SPACE[name] for name in ("n", "material", "size")}
    trials = searched(TPE, space, ended("complete", 1.0), 99)
    assert len(trials) == len({tuple(t.candidate.values()) for t in trials}) == 12


def test_what_runs_is_not_proposed_again() -> None:
    space = {"size": SPACE["size"]}
    running = [Trial({"size": 5.0}, "running")]
    assert TPE(space, running=running, rng=np.random.default_rng(1)).propose() == {"size": 20}
    both = [*running, Trial({"size": 20.0}, "running")]
    for strategy in (TPE, Grid):
        with pytest.raises(Stop):
            strategy(space, running=both, rng=np.random.default_rng(1)).propose()


@pytest.mark.parametrize("state", ["failed", "inconclusive", "invalid"])
def test_a_search_in_which_nothing_was_measured_goes_on(state: State) -> None:
    trials = searched(TPE, SPACE, ended(state), STARTUP + 5, sizes=(1.0,))
    assert len(trials) == STARTUP + 5


def test_several_objectives() -> None:
    def judge(one: Candidate) -> Trial:
        x = float(one["x"])
        return ended("complete", (x - 3) ** 2, (x - 5) ** 2)(one)

    trials = searched(TPE, {"x": SPACE["x"]}, judge, 40)
    late = [float(trial.candidate["x"]) for trial in trials[20:]]
    assert sum(2 <= x <= 6 for x in late) > len(late) / 2  # at random 2 in 5


def test_it_learns_from_formulas_alone() -> None:
    space = {"x": SPACE["x"], "y": Range("mm", 0.0, 10.0)}

    def judge(one: Candidate) -> Trial:
        beyond = float(one["x"]) + float(one["y"]) - 1  # one in 200 can be built
        return ended(
            "invalid" if beyond > 0 else "complete", *[1.0] * (beyond <= 0), beyond=(beyond,)
        )(one)

    for seed in "abcd":
        trials = searched(TPE, space, judge, 50, sizes=(1.0,), seed=seed)
        assert any(trial.state == "complete" for trial in trials)


def test_a_formula_without_a_value_does_not_attract() -> None:
    def judge(one: Candidate) -> Trial:
        if (x := float(one["x"])) > 5:
            return ended("invalid", beyond=(-x,))(one)  # its own limit is met
        return ended("infeasible", 1.0, beyond=(x + 1,))(one)

    trials = searched(TPE, {"x": SPACE["x"]}, judge, 40, sizes=(1.0,))
    assert sum(trial.state == "invalid" for trial in trials[STARTUP:]) < 10
