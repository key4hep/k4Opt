"""The example strategy that keeps a state of its own, a (1+1) evolution strategy: driven with a
study's context and the calls a study makes, it finds what it is told is best and stays in its
domain; handed back what it checkpointed, it goes on with the very draws it would have made, which
a strategy made again from its calls alone does not; and in a study, resumed after a stop, it
goes on as if never stopped."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.optimization import EXHAUSTED, load_results, load_strategy
from tests.support.evaluators import trade_off
from tests.support.studies import budget, mini_environment, optimize_problem
from tests.unit.examples.test_compass import context, drive, radii
from tests.unit.optimization.conftest import problem_document
from tests.unit.optimization.test_custom_strategy import strategy_file

EVOLUTION = (
    Path(__file__).resolve().parents[3] / "examples" / "workspace" / "strategies" / "evolution.py"
)
SETTINGS = yaml.safe_load(EVOLUTION.with_suffix(".yaml").read_text())


@pytest.fixture(scope="module")
def evolution() -> Any:
    return load_strategy(f"{EVOLUTION}:OnePlusOne")


def test_it_finds_the_least_of_what_it_is_told_within_its_domain(evolution: Any) -> None:
    strategy = evolution(context(), **SETTINGS)
    proposed = radii(drive(strategy, lambda radius: (radius - 420.0) ** 2, slots=1))
    assert proposed[0] == 350.0  # the middle of [100, 600] first
    assert all(100.0 <= radius <= 600.0 for radius in proposed)
    assert min(abs(radius - 420.0) for radius in proposed) < 5.0
    assert strategy.exhausted and strategy.propose(len(proposed)) is EXHAUSTED


def test_the_same_seed_proposes_the_same_and_another_otherwise(evolution: Any) -> None:
    def measure(radius: float) -> float:
        return abs(radius - 200.0)

    first = radii(drive(evolution(context(), **SETTINGS), measure, rounds=10))
    assert first == radii(drive(evolution(context(), **SETTINGS), measure, rounds=10))
    other = radii(drive(evolution(context(), **SETTINGS | {"seed": 8}), measure, rounds=10))
    assert first != other


def test_restored_from_its_checkpoint_it_goes_on_with_the_draws_it_would_have_made(
    evolution: Any, tmp_path: Path
) -> None:
    def measure(radius: float) -> float:
        return (radius - 500.0) ** 2

    live = evolution(context(), **SETTINGS)
    calls = drive(live, measure, rounds=4)
    state = json.loads(json.dumps(live.checkpoint()))  # as the study keeps it: plain JSON
    again = evolution(context(), **SETTINGS)
    again.restore(state)
    assert again.checkpoint() == state
    assert radii(drive(again, measure, rounds=6)) == radii(drive(live, measure, rounds=6))
    # made again from its calls alone, it draws its first steps again: why it keeps a state
    source = EVOLUTION.read_text().replace("def checkpoint(", "def _checkpoint(")
    source = source.replace("def restore(", "def _restore(")
    replayed = load_strategy(f"{strategy_file(tmp_path, source, 'replay_only')}:OnePlusOne")
    made = replayed(context(), **SETTINGS)
    for kind, number, item in calls:
        (made.proposed if kind == "proposed" else made.tell)(number, item)
    assert made.propose(len(radii(calls))) != again.propose(len(radii(calls)))


def test_an_integer_parameter_takes_integers_and_a_categorical_one_is_refused(
    evolution: Any,
) -> None:
    proposed = radii(drive(evolution(context(type="integer", range=[1, 9]), **SETTINGS), abs))
    assert all(float(radius).is_integer() and 1 <= radius <= 9 for radius in proposed)
    with pytest.raises(ValueError, match="it searches parameters in a range only"):
        evolution(context(type="categorical", choices=[100.0, 200.0]), **SETTINGS)


def test_a_study_stopped_and_resumed_goes_on_as_if_never_stopped(
    evolution: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mini_environment(monkeypatch)
    problem = tmp_path / "problem.yaml"
    problem.write_text(yaml.safe_dump(problem_document()), encoding="utf-8")

    def study(output: Path, trials: int, resume: bool = False) -> Any:
        return optimize_problem(
            problem,
            [trade_off()],
            output,
            **budget(trials, resume),
            strategy=evolution,
            strategy_settings=SETTINGS,
            resume=resume,
        )

    study(tmp_path / "clean", 8)
    study(tmp_path / "s", 3)
    study(tmp_path / "s", 5, resume=True)
    candidates = [t.candidate for t in load_results(tmp_path / "s").trials]
    assert candidates == [t.candidate for t in load_results(tmp_path / "clean").trials]


@pytest.mark.parametrize(
    "steps", [{"sigma": 0.0}, {"min_sigma": 0.0}, {"min_sigma": 0.3}, {"sigma": 0.8}]
)
def test_steps_that_are_no_fractions_of_a_range_are_refused(
    evolution: Any, steps: dict[str, float]
) -> None:
    with pytest.raises(ValueError, match=r"0 < min_sigma < sigma <= 0\.5"):
        evolution(context(), **SETTINGS | steps)


def test_it_proposes_one_offspring_at_a_time(evolution: Any) -> None:
    from k4opt.optimization import WAITING, Proposal

    strategy = evolution(context(), **SETTINGS)
    first = strategy.propose(0)
    assert isinstance(first, Proposal)
    strategy.proposed(0, first)
    assert strategy.propose(1) is WAITING  # the next is drawn from what this one shows
