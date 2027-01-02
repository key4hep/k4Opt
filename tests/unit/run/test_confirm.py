"""The best candidates of a search measured again, on new events."""

from __future__ import annotations

import csv
import itertools
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from k4opt.execution.tasks import ATTEMPTS
from k4opt.run.results import read_results
from k4opt.run.search import to_confirm
from tests.unit.run.conftest import HEAD, command, edit

type Run = Callable[..., list[dict[str, Any]]]

NOISY = '''
class Noisy(Measurement):
    """The same for every x, but for noise of one unit: the best of many is luck."""

    c = Collection("SimTrackerHit", default="InnerTrackerBarrelCollection")
    events = Events("simulation", c)
    x: float = Setting()
    noise = Metric("1", "true value 0, with noise")
    size = Metric("1", "x itself")

    def measure(self):
        return {
            "noise": Value(float(self.rng.normal()), 1.0, entries=len(self.events)),
            "size": Value(self.x, 0.1),
        }
'''
XS = ", ".join(str(x) for x in range(1, 21))


@pytest.fixture(autouse=True)
def noisy(root: Path) -> None:
    with (root / "m.py").open("a") as file:
        file.write(NOISY)


def study(*more: str, xs: str = XS, objectives: str = "[{minimize: n.noise}]") -> str:
    lines = [f"parameters: {{x: [{xs}]}}", f"objectives: {objectives}", "strategy: grid", *more]
    return (
        f"{HEAD}samples:\n  g: {{particle: gamma, energy: 1 GeV, theta: 90 deg}}\n"
        "measurements:\n  n: {use: 'm.py:Noisy', with: {events: g}}\n"
        "parameters: {x: {sets: measurements.n.x}}\n"
        "optimize:\n" + "".join(f"  {line}\n" for line in lines)
    )


def confirmed(root: Path, name: str = "a") -> list[dict[str, Any]]:
    return list(read_results(root / "runs" / name / "confirm").values())


def simulations(root: Path, name: str = "a") -> int:
    return len(list((root / "runs" / name).rglob(f"simulation/{ATTEMPTS}/*.claim")))


def test_the_best_is_measured_again_on_new_events(root: Path, run: Run) -> None:
    lines = run(study())
    best = min(lines, key=lambda line: line["objectives"][0]["value"])
    [again] = confirmed(root)
    assert (again["candidate"], again["round"], again["values"]) == (
        best["candidate"],
        1,
        best["values"],
    )
    then, now = best["measured"]["n"]["key"], again["measured"]["n"]["key"]
    assert {part for part in now if now[part] != then[part]} == {"events"}
    assert best["objectives"][0]["value"] < -1  # the best of 20 was lucky
    assert abs(again["objectives"][0]["value"]) < 3  # and is not on new events
    assert simulations(root) == 2  # the search shares one, the confirmation has its own
    with (root / "runs/a/results.csv").open() as file:
        rows = {row["candidate"]: row for row in csv.DictReader(file)}
    assert {number for number, row in rows.items() if row["best"] == "True"} == {
        str(best["candidate"])
    }
    assert "meets constraints" not in rows[str(best["candidate"])]  # the search has none
    with (root / "runs/a/confirm/results.csv").open() as file:
        assert "best" not in next(csv.DictReader(file))  # no verdict on new events
    code, _, _ = command("run", root / "a.yaml", "--workers", "inline")
    assert code == 0 and simulations(root) == 2 and len(confirmed(root)) == 1


def test_more_events_for_every_sample_alike(root: Path, run: Run) -> None:
    run(study("confirm: {candidates: 2, events_factor: 4}"))
    found = confirmed(root)
    assert [line["round"] for line in found] == [1, 1]
    [entries] = {
        line["measured"]["n"]["metrics"]["noise"]["values"][0]["entries"] for line in found
    }
    assert entries == 12  # 4 times the 3 events of the search


def test_no_verdict_on_a_constraint(root: Path, run: Run) -> None:
    run(study("constraints: [{metric: n.size, max: 2}]", objectives="[{maximize: n.size}]"))
    [again] = confirmed(root)
    assert again["values"] == {"x": 2} and again["outcome"] == "complete"
    [limit] = again["limits"]
    assert (limit["value"], limit["uncertainty"], limit["goal"], limit["sigmas"]) == (
        2,
        0.1,
        "max 2",
        0,
    )


def test_nothing_is_confirmed_if_nothing_is_complete(root: Path) -> None:
    (root / "a.yaml").write_text(study("constraints: [{metric: n.size, max: 0}]"))
    code, out, err = command("run", root / "a.yaml", "--workers", "inline")
    assert code == 1, err
    assert "again:      none, as no candidate is complete" in out
    assert not (root / "runs/a/confirm/candidates").exists()


def test_what_a_person_sees(root: Path) -> None:
    (root / "a.yaml").write_text(study("constraints: [{metric: n.size, max: 3}]"))
    code, out, err = command("run", root / "a.yaml", "--workers", "inline")
    assert code == 0, err
    [best] = [line["candidate"] for line in confirmed(root)]
    assert f"candidate {best}, confirm 1:  complete" in out
    assert "again:      candidate " in out and "σ within max 3" in out
    assert "on new events; confirm/results.csv has all values" in out
    _, out, _ = command("explain", root / "a.yaml")
    assert "confirm   the best again, on new events" in out
    _, out, _ = command("run", root / "a.yaml", "--workers", "inline", "--json")
    assert [line["candidate"] for line in json.loads(out)["confirmed"]] == [best]


def test_more_trials_confirm_in_a_new_round(root: Path, run: Run) -> None:
    run(study("trials: 3"))
    [first] = confirmed(root)
    run(study())
    found = {line["candidate"]: line for line in confirmed(root)}
    assert found[first["candidate"]] == first  # it stays as it was
    assert [line["round"] for line in found.values()] in ([1], [1, 2])
    if len(found) == 2:
        new = next(line for line in found.values() if line["round"] == 2)
        a, b = (line["measured"]["n"]["key"]["events"] for line in (first, new))
        assert a != b


def test_more_candidates_are_confirmed_after_the_search(root: Path, run: Run) -> None:
    run(study())  # the best one is confirmed
    run(study("confirm: {candidates: 1, events_factor: 1}"))  # as when it is not given
    run(study("confirm: {candidates: 3}"))
    assert sorted(line["round"] for line in confirmed(root)) == [1, 2, 2]
    run(study("confirm: {candidates: 0}"), name="b")
    assert confirmed(root, "b") == []
    run(study("confirm: {candidates: 2}"), name="b")
    assert [line["round"] for line in confirmed(root, "b")] == [1, 1]


def test_a_confirmation_that_was_stopped_goes_on(root: Path, run: Run) -> None:
    run(study("confirm: {candidates: 3}"))
    whole = confirmed(root)
    path = root / "runs/a/confirm/results.jsonl"
    path.write_text("".join(path.read_text().splitlines(keepends=True)[:1]))
    before = simulations(root)
    run(study("confirm: {candidates: 3}"))
    again = confirmed(root)
    assert [(line["candidate"], line["round"]) for line in again] == [
        (line["candidate"], line["round"]) for line in whole
    ]
    assert [line["objectives"] for line in again] == [line["objectives"] for line in whole]
    assert simulations(root) == before  # what was made is used again


def test_a_failed_confirmation_is_reported_and_not_replaced(root: Path, run: Run) -> None:
    with (root / "m.py").open("a") as file:
        file.write(
            "\nclass Fragile(Noisy):\n    def measure(self):\n"
            "        if len(self.events) > 3:\n            raise ValueError('too many')\n"
            "        return super().measure()\n"
        )
    text = study("confirm: {candidates: 2, events_factor: 2}").replace("Noisy", "Fragile")
    run(text)
    assert [line["outcome"] for line in confirmed(root)] == ["failed", "failed"]
    assert "too many" in confirmed(root)[0]["why"]
    run(text, "--repeat-failed")
    assert len(list((root / "runs/a/confirm/candidates").glob("*-2"))) == 2


def test_a_fixed_class_measures_the_search_and_its_confirmation_again(root: Path, run: Run) -> None:
    text = study("trials: 4", "constraints: [{metric: n.size, max: 30}]")
    run(text)
    classes = root / "m.py"
    edit(
        classes,
        classes.read_text().replace(
            '"size": Value(self.x, 0.1)', '"size": Value(10 * self.x, 0.1)'
        ),
    )
    lines = run(text, "--repeat-failed")
    sizes = [line["measured"]["n"]["metrics"]["size"]["values"][0]["value"] for line in lines]
    assert sizes == [10 * line["values"]["x"] for line in lines] and confirmed(root)
    for line in confirmed(root):
        [limit] = line["limits"]
        assert limit["value"] == 10 * line["values"]["x"] and limit["goal"] == "max 30"


def test_a_fixed_class_chooses_the_candidates_to_confirm_again(root: Path, run: Run) -> None:
    text = study(objectives="[{minimize: n.size}]")
    run(text)
    classes = root / "m.py"
    edit(classes, classes.read_text().replace("Value(self.x, 0.1)", "Value(-self.x, 0.1)"))
    (root / "a.yaml").write_text(text)
    _, _, err = command("run", root / "a.yaml", "--workers", "inline", "--json", "--repeat-failed")
    assert "20 candidates are measured again" in err  # and the one to confirm chosen again
    run(text, "--output", root / "runs" / "fresh")
    again, fresh = (
        [(line["candidate"], line["round"], line["objectives"]) for line in confirmed(root, name)]
        for name in ("a", "fresh")
    )
    assert again == fresh and [each[:2] for each in fresh] == [(20, 1)]


def test_several_objectives_need_as_many_candidates(root: Path) -> None:
    both = "[{minimize: n.noise}, {maximize: n.size}]"
    for more, said in (
        ((), "several objectives have no single best"),
        (("confirm: {candidates: 1}",), "2 objectives need at least 2"),
    ):
        (root / "a.yaml").write_text(study(*more, objectives=both))
        code, _, err = command("check", root / "a.yaml")
        assert code == 1 and said in err


# --- which are chosen -----------------------------------------------------------------------------


def lines_of(values: list[list[float]], outcome: str = "complete") -> list[dict[str, Any]]:
    return [
        {"candidate": i, "outcome": outcome, "objectives": [{"value": v} for v in each]}
        for i, each in enumerate(values, 1)
    ]


def test_one_objective_the_best_in_order() -> None:
    lines = lines_of([[3], [1], [2], [1]])
    lines[3]["same_as"] = 2
    lines.append({"candidate": 5, "outcome": "infeasible", "objectives": [{"value": 0}]})
    assert to_confirm([True], lines, 3) == [2, 3, 1]
    assert to_confirm([False], lines, 2) == [1, 3]
    assert to_confirm([True], lines_of([[1]], "failed"), 3) == []


def test_several_objectives_spread_over_the_front_in_any_order() -> None:
    rng = np.random.default_rng(5)
    u = np.sort(rng.random(12))
    front = np.c_[u, 1 / (u + 0.05), (u - 0.5) ** 2].tolist()
    beaten = [[2.0, 30.0, 1.0]]  # worse than all in every objective
    chosen = to_confirm([True] * 3, lines_of(front + beaten), 5)
    assert len(chosen) == 5 and 13 not in chosen
    for order in itertools.permutations(range(3)):
        values = [[each[i] for i in order] for each in front + beaten]
        assert sorted(to_confirm([True] * 3, lines_of(values), 5)) == sorted(chosen)
    same = [[1.0, x, -x] for x in (1.0, 2.0, 3.0)]  # the first is equal for all and does not count
    assert sorted(to_confirm([True] * 3, lines_of(same), 2)) == [1, 3]
    assert to_confirm([True, True], lines_of([[1, 2]]), 4) == [1]


def test_the_confirmed_value_is_unbiased_in_a_toy() -> None:
    """The best of 40 on nearly flat values is too good; measured again, it is not. This holds
    for any choice that reads only the first values: the confirmation's own events are new."""
    rng = np.random.default_rng(7)
    selected, again = [], []
    for _ in range(400):
        true = rng.normal(0, 0.2, 40)
        seen = true + rng.normal(0, 1, 40)
        [best] = to_confirm([True], lines_of([[x] for x in seen]), 1)
        selected.append(seen[best - 1] - true[best - 1])
        again.append(rng.normal() + 0)  # new events: the same truth, other noise
    assert np.mean(selected) < -1.5
    assert abs(np.mean(again)) < 0.2


def test_events_of_files_for_a_confirmation(root: Path) -> None:
    events = {"events": [[1, 2]] * 8, "others": ["InnerTrackerBarrelCollection"]}
    (root / "a.root").write_text(json.dumps(events))
    text = study().replace(
        "samples:\n  g: {particle: gamma, energy: 1 GeV, theta: 90 deg}\n",
        "samples:\n  g: {simulated: a.root}\n",
    )
    (root / "a.yaml").write_text(text.replace("events_per_point: 3\n", ""))
    code, _, err = command("check", root / "a.yaml")
    assert code == 1 and "the best candidates are measured again on new events" in err
    (root / "a.yaml").write_text(text.replace("events_per_point: 3", "events_per_point: 5"))
    code, _, err = command("check", root / "a.yaml")
    assert code == 1 and "hold 8 events" in err  # 5 for the search and 5 new ones
    (root / "a.yaml").write_text(text.replace("events_per_point: 3", "events_per_point: 4"))
    code, _, err = command("run", root / "a.yaml", "--workers", "inline")
    assert code == 0, err
    [again] = confirmed(root)
    then = read_results(root / "runs/a")[again["candidate"]]["measured"]["n"]["key"]["events"]
    assert again["measured"]["n"]["key"]["events"] != then


def test_a_confirmation_past_the_end_of_the_files_fails_and_says_why(root: Path) -> None:
    events = {"events": [[1, 2]] * 8, "others": ["InnerTrackerBarrelCollection"]}
    (root / "a.root").write_text(json.dumps(events))
    text = study("trials: 2", objectives="[{maximize: n.size}]").replace(
        "samples:\n  g: {particle: gamma, energy: 1 GeV, theta: 90 deg}\n",
        "samples:\n  g: {simulated: a.root}\n",
    )
    (root / "a.yaml").write_text(text.replace("events_per_point: 3", "events_per_point: 4"))
    code, _, err = command("run", root / "a.yaml", "--workers", "inline")
    assert code == 0, err
    # one more trial is the best: it is confirmed on the events after those of the first
    (root / "a.yaml").write_text((root / "a.yaml").read_text().replace("trials: 2", "trials: 3"))
    code, _, err = command("run", root / "a.yaml", "--workers", "inline")
    assert code == 0 and "Traceback" not in err, err
    first, second = sorted(confirmed(root), key=lambda line: line["round"])
    assert first["outcome"] == "complete" and second["candidate"] == 3
    assert (second["outcome"], second["why"]) == (
        "failed",
        "the files of g hold 8 events, and confirm 2 reads 12",
    )
