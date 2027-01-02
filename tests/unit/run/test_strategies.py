"""Searches with a strategy of one's own."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from k4opt.run.progress import line_of
from k4opt.run.results import read_results
from tests.unit.run.conftest import HEAD, command
from tests.unit.run.test_search import command_again, proposals

type Run = Callable[..., list[dict[str, Any]]]

EXAMPLE = Path(__file__).parents[3] / "examples/workspace/strategies/compass.py"
BOWL = """
class Bowl(Measurement):
    x: float = Setting("mm")
    y: float = Setting("mm")
    z = Metric("1")

    def measure(self):
        if self.x > 9.5:
            self.invalid("too wide")
        return {"z": (self.x - 3) ** 2 + 2 * (self.y - 7) ** 2}
"""
OWN = """
from k4opt import Setting, Stop, Strategy

class Turns(Strategy):
    '''Goes through its values again and again.'''
    values: list[float] = Setting(default=[1, 2, 10], text="where to look")

    def propose(self):
        done = len(self.trials) + len(self.running)
        return {"x": self.values[done % len(self.values)], "y": 5}

class Random(Strategy):
    def propose(self):
        return {name: self.rng.uniform(p.min, p.max) for name, p in self.parameters.items()}

class Slips(Strategy):
    def propose(self):
        return {"x": 1 / (1 - len(self.trials)), "y": 1}

class Nothing(Strategy):
    def propose(self):
        raise Stop
"""


@pytest.fixture(autouse=True)
def classes(root: Path) -> None:
    with (root / "m.py").open("a") as file:
        file.write(BOWL)
    (root / "s.py").write_text(OWN)
    shutil.copy(EXAMPLE, root)


def bowl(strategy: str, trials: int = 60) -> str:
    return (
        f"{HEAD}measurements: {{bowl: {{use: 'm.py:Bowl', with: {{x: 1 mm, y: 1 mm}}}}}}\n"
        "parameters: {x: {sets: measurements.bowl.x}, y: {sets: measurements.bowl.y}}\n"
        "optimize:\n  parameters: {x: {min: 0 mm, max: 10 mm}, y: {min: 0 mm, max: 10 mm}}\n"
        f"  objectives: [{{minimize: bowl.z}}]\n  strategy: {strategy}\n  trials: {trials}\n"
        "  confirm: {candidates: 0}\n"
    )


def test_a_search_measures_the_same_points_however_it_runs(root: Path, run: Run) -> None:
    lines = run(bowl("'compass.py:Compass'"), name="one")
    assert 20 < len(lines) < 60  # it stopped by itself
    best = min(line["objectives"][0]["value"] for line in lines if line.get("objectives"))
    assert best < 0.1
    run(bowl("'compass.py:Compass'"), "--workers", 4, name="four")
    one, four = (
        {tuple(each.values()) for each in proposals(root, name)} for name in ("one", "four")
    )
    assert one == four
    run(bowl("'compass.py:Compass'", trials=9))
    code, _, err = command_again(root, bowl("'compass.py:Compass'"))
    assert code == 0 and "the search goes on to 60 trials" in err
    assert proposals(root) == proposals(root, "one")


def test_random_numbers_are_the_same_when_a_search_goes_on(root: Path, run: Run) -> None:
    run(bowl("'s.py:Random'", trials=6), name="whole")
    run(bowl("'s.py:Random'", trials=2))
    run(bowl("'s.py:Random'", trials=6))
    assert proposals(root) == proposals(root, "whole")
    assert len({each["x"] for each in proposals(root)}) == 6


def test_a_strategy_has_random_numbers_of_its_own_if_it_has_a_seed(root: Path, run: Run) -> None:
    run(bowl("'s.py:Random'", trials=3), name="study")
    run(bowl("{use: 's.py:Random', seed: 1}", trials=3), name="same")  # the seed of the study
    run(bowl("{use: 's.py:Random', seed: 2}", trials=3), name="other")
    study, same, other = (proposals(root, name) for name in ("study", "same", "other"))
    assert same == study and not {each["x"] for each in other} & {each["x"] for each in study}
    run(bowl("{use: optuna, seed: 2}", trials=3), name="optuna")
    assert len(proposals(root, "optuna")) == 3


@pytest.mark.parametrize("workers", ["inline", 3])
def test_a_repeated_proposal_counts_and_is_not_measured_again(
    root: Path, run: Run, workers: object
) -> None:
    lines = run(bowl("'s.py:Turns'", trials=8), "--workers", workers)
    by_number = {line["candidate"]: line for line in lines}
    assert sorted(by_number) == list(range(1, 9))
    for number, line in by_number.items():
        first = (number - 1) % 3 + 1
        assert line.get("same_as") == (None if number == first else first)
        assert line["outcome"] == by_number[first]["outcome"]
        assert line.get("objectives") == by_number[first].get("objectives")
    assert by_number[6]["outcome"] == "invalid"
    assert line_of(by_number[5]).endswith("the same as candidate 2")
    assert len(list((root / "runs" / "a" / "candidates").iterdir())) <= 3
    code, out, _ = command("run", root / "a.yaml", "--workers", "inline")
    assert code == 0 and "candidate 2 " in out.partition("best:")[2]  # the first of the equal ones


def test_a_strategy_that_looks_only_at_what_ended_waits_for_what_runs(root: Path, run: Run) -> None:
    with (root / "s.py").open("a") as file:
        file.write(
            "\n\nclass Counts(Strategy):\n    def propose(self):\n"
            "        return {'x': 1 + len(self.trials), 'y': 5}\n"
        )
    lines = run(bowl("'s.py:Counts'", trials=6), "--workers", 3)
    assert len({line["values"]["x"] for line in lines}) >= 3  # not one design six times


def test_five_failures_in_a_row_stop_a_search_also_with_a_repeat_among_them(root: Path) -> None:
    with (root / "m.py").open("a") as file:
        file.write("\n\nclass Breaks(Bowl):\n    def measure(self):\n        raise RuntimeError\n")
    turns = "{use: 's.py:Turns', with: {values: [1, 2, 3, 4, 1, 5, 6, 7, 8, 9]}}"
    (root / "a.yaml").write_text(bowl(turns, trials=10).replace("m.py:Bowl", "m.py:Breaks"))
    code, out, _ = command("run", root / "a.yaml", "--workers", "inline", "--json")
    assert code == 1 and "5 candidates in a row failed" in out
    assert len(read_results(root / "runs/a")) == 6  # the repeat of 1 neither fails nor succeeds


@pytest.mark.parametrize(
    ("strategy", "said"),
    [
        ("Slips", "Slips: ZeroDivisionError: "),
        ("Nothing", "Nothing raised Stop before it proposed anything"),
    ],
)
def test_a_strategy_that_fails_stops_the_study(root: Path, strategy: str, said: str) -> None:
    (root / "a.yaml").write_text(bowl(f"'s.py:{strategy}'"))
    code, _, err = command("run", root / "a.yaml", "--workers", "inline")
    assert code == 1 and said in err and "Traceback" not in err


def test_an_edited_strategy_does_not_go_on(root: Path, run: Run) -> None:
    run(bowl("{use: 's.py:Turns', with: {values: [1, 2]}}", trials=2))
    code, _, err = command_again(root, bowl("{use: 's.py:Turns', with: {values: [1, 3]}}"))
    assert code == 1 and "the study changed since it was started" in err
    (root / "s.py").write_text(f"{OWN}\n# more\n")
    code, _, err = command_again(root, bowl("{use: 's.py:Turns', with: {values: [1, 2]}}"))
    assert code == 1 and "s.py was edited" in err


def test_what_is_said_of_a_strategy(root: Path) -> None:
    code, out, _ = command("describe", f"{root}/s.py:Turns")
    assert code == 0 and "Goes through its values" in out and "where to look" in out
    (root / "a.yaml").write_text(bowl("{use: 's.py:Turns', with: {values: [1, 2]}}"))
    code, out, _ = command("explain", root / "a.yaml")
    assert code == 0 and "s.py:Turns" in out and "[1, 2]" in out
    code, out, _ = command("explain", root / "a.yaml", "--json")
    assert json.loads(out)["search"]["strategy"]
