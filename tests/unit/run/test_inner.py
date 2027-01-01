"""A search inside each candidate of another: what is measured, on which events, and what of it the
outer search sees."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from k4opt.execution.tasks import ATTEMPTS
from k4opt.run.results import read_results
from tests.support import stack
from tests.unit.run.conftest import HEAD, RADIUS, command, edit
from tests.unit.run.test_stages import RECONSTRUCTED

type Run = Callable[..., list[dict[str, Any]]]

CUT = '''
class Cut(Measurement):
    """Best at a cut of 1 GeV in a small detector, and of 3 GeV in a large one."""

    c = Collection("SimTrackerHit", default="InnerTrackerBarrelCollection")
    events = Events("simulation", c)
    radius: float = Setting("mm")
    cut: float = Setting("GeV")
    miss = Metric("GeV", "how far the cut is from the best one")
    hits = Metric("1", "hits per event")

    def measure(self):
        best = 1 if self.radius < 400 else 3
        if self.cut > 8:
            raise ValueError("cannot do this")
        if self.cut > 6:
            self.invalid("no such cut")
        hits = Value.mean([len(event.c) for event in self.events])
        return {"miss": abs(self.cut - best) + self.radius / 1000, "hits": hits}
'''


@pytest.fixture(autouse=True)
def cut(root: Path) -> None:
    with (root / "m.py").open("a") as file:
        file.write(CUT)


def nested(cuts: str = "[1 GeV, 2 GeV, 3 GeV]", *more: str, parameters: str = "") -> str:
    """For each radius the best cut. ``more`` are lines of ``inner``."""
    inner = "".join(f"    {line}\n" for line in (*more, "strategy: grid"))
    return (
        f"{HEAD}samples:\n  g: {{particle: gamma, energy: 1 GeV, theta: 90 deg}}\n"
        "measurements:\n  it:\n    use: m.py:Cut\n"
        f"    with: {{events: g, radius: {{geometry: {RADIUS}}}}}\n"
        f"parameters:\n  r: {{sets: geometry.{RADIUS}}}\n  t: {{sets: measurements.it.cut}}\n"
        f"{parameters}"
        "optimize:\n  parameters: {r: {min: 390 mm, max: 410 mm, step: 20 mm}}\n"
        "  objectives: [{minimize: it.miss}]\n  strategy: grid\n  confirm: {candidates: 0}\n"
        f"  inner:\n    parameters: {{t: {cuts}}}\n    objectives: [{{minimize: it.miss}}]\n"
        f"{inner}"
    )


def inside(root: Path, number: int, name: str = "a") -> list[dict[str, Any]]:
    """What was tried inside a candidate."""
    return list(read_results(root / "runs" / name / "inner" / f"{number:06}").values())


def simulated(root: Path, stage: str = "simulation") -> int:
    """How often ddsim ran, or k4run."""
    return len(list((root / "runs/a").rglob(f"samples/*/{stage}/{ATTEMPTS}/*.claim")))


def cut_short(path: Path, lines: int) -> None:
    path.write_text("".join(path.read_text().splitlines(keepends=True)[:lines]))


def events(root: Path) -> list[Path]:
    return list((root / "runs").rglob("events.edm4hep.root"))


def test_the_best_of_each_candidate_is_measured_again(root: Path, run: Run) -> None:
    lines = run(nested())
    assert [line["values"] for line in lines] == [
        {"r": "390 mm", "t": "1 GeV"},
        {"r": "410 mm", "t": "3 GeV"},
    ]
    assert [line["objectives"][0]["value"] for line in lines] == [0.39, 0.41]
    assert lines[1]["inner"] == {"candidate": 3, "directory": "inner/000002"}
    assert simulated(root) == 4  # for each radius those of the search and new ones
    tried = inside(root, 2)
    assert [line["within"] for line in tried] == [2, 2, 2]
    assert [line["values"]["t"] for line in tried] == ["1 GeV", "2 GeV", "3 GeV"]
    then, now = (line["measured"]["it"]["key"] for line in (tried[2], lines[1]))
    assert {part for part in now if now[part] != then[part]} == {"events"}
    assert (root / "runs/a/inner/000002/results.csv").read_text().count("\n") == 7
    code, _, err = command("run", root / "a.yaml", "--workers", "inline")
    assert code == 0 and simulated(root) == 4, err  # there is nothing left to do


@pytest.mark.parametrize("delete", [(), ("--delete-events",)])
def test_a_search_inside_goes_on(root: Path, run: Run, delete: tuple[str, ...]) -> None:
    whole = run(nested())
    cut_short(root / "runs/a/results.jsonl", 1)
    cut_short(root / "runs/a/inner/000002/results.jsonl", 2)
    cut_short(root / "runs/a/inner/000002/proposals.jsonl", 2)
    again = run(nested(), *delete)
    assert [line["objectives"] for line in again] == [line["objectives"] for line in whole]
    assert simulated(root) == 4 and [line["candidate"] for line in inside(root, 2)] == [1, 2, 3]
    assert not (delete and events(root))


def test_a_fixed_class_counts_what_ended_as_measured_again(root: Path, run: Run) -> None:
    run(nested())
    cut_short(root / "runs/a/results.jsonl", 1)  # the second candidate was searching inside
    classes = root / "m.py"
    edit(classes, classes.read_text().replace("self.radius / 1000", "self.radius / 100"))
    code, _, err = command("run", root / "a.yaml", "--workers", "inline", "--repeat-failed")
    assert code == 0 and "1 candidate is measured again" in err, err


def test_events_are_deleted_once_nothing_needs_them(root: Path, run: Run) -> None:
    lines = run(nested(), "--delete-events")
    assert [line["outcome"] for line in lines] == ["complete"] * 2
    assert simulated(root) == 4 and not events(root)


@pytest.mark.parametrize("delete", [(), ("--delete-events",)])
def test_a_search_of_the_reconstruction_inside(
    root: Path, run: Run, monkeypatch: pytest.MonkeyPatch, delete: tuple[str, ...]
) -> None:
    stack.install_k4run(monkeypatch)
    with (root / "m.py").open("a") as file:
        file.write(RECONSTRUCTED)
    (root / "reco.py").touch()
    text = (
        nested("[1, 2, 3]")
        .replace("it:\n    use: m.py:Cut\n", "it:\n    use: m.py:Seen\n")
        .replace(f", radius: {{geometry: {RADIUS}}}", "")
        .replace("measurements.it.cut", "reconstruction.Digi.Cut")
        .replace("minimize: it.miss", "maximize: it.count")
        .replace(
            "measurements:",
            "reconstruction: {use: reco.py, input_option: inputFiles, "
            "geometry_option: compactFile}\nmeasurements:",
        )
    )
    lines = run(text, *delete)
    assert [line["outcome"] for line in lines] == ["complete"] * 2, lines[0]["why"]
    _, out, _ = command("explain", root / "a.yaml", "--json")
    cost = json.loads(out)["cost"]
    assert (cost["simulations"], cost["reconstructions"]) == (4, 8)
    assert (simulated(root), simulated(root, "reconstruction")) == (4, 8)
    assert bool(events(root)) != bool(delete)


def test_with_workers_the_same_is_found(root: Path, run: Run) -> None:
    one = run(nested(), name="one")
    run(nested(), "--workers", 3, name="three")
    three = read_results(root / "runs/three")
    assert [line["inner"] for line in one] == [three[n]["inner"] for n in (1, 2)]
    assert [line["values"] for line in one] == [three[n]["values"] for n in (1, 2)]


def test_a_limit_inside_is_one_of_the_outer_search(root: Path, run: Run) -> None:
    limit = "constraints: [{metric: it.miss, max: 0.4 GeV}]"
    lines = run(nested("[2 GeV, 3 GeV]", limit))
    assert [line["outcome"] for line in lines] == ["infeasible", "infeasible"]
    assert [line["values"]["t"] for line in lines] == ["2 GeV", "3 GeV"]  # the closest ones
    assert [round(line["violations"][0], 6) for line in lines] == [0.99, 0.01]


def test_a_formula_of_both_searches(root: Path, run: Run) -> None:
    ratio = "  ratio: {formula: r / 390 mm * t, max: 1.5 GeV}\n"
    lines = run(nested("[1 GeV, 2 GeV]", parameters=ratio))
    assert [line["outcome"] for line in lines] == ["complete", "complete"]
    assert [line["values"]["t"] for line in lines] == ["1 GeV", "1 GeV"]
    assert inside(root, 1)[1]["outcome"] == "invalid"
    lines = run(nested("[3 GeV, 1.45 GeV]", parameters=ratio), name="b")
    assert [line["outcome"] for line in lines] == ["complete", "invalid"]
    assert [round(each, 3) for each in lines[1]["violations"]] == [0.024]  # the least of both
    assert "no candidate of inner can be used; 2.2: ratio is 1.52" in lines[1]["why"]


def test_nothing_inside_can_be_used(root: Path, run: Run) -> None:
    lines = run(nested("[7 GeV, 9 GeV]"))
    assert [line["outcome"] for line in lines] == ["failed", "failed"]
    assert "no candidate of inner can be used; 1.2: it: " in lines[0]["why"]
    assert lines[0]["inner"] == {"candidate": None, "directory": "inner/000001"}
    before = len(list((root / "runs/a/inner").glob("*/candidates/*")))
    run(nested("[7 GeV, 9 GeV]"), "--repeat-failed")
    after = [path.name for path in (root / "runs/a/inner").glob("*/candidates/*")]
    assert before == 4 and len(after) == 6 and simulated(root) == 2
    lines = run(nested("[7 GeV]"), name="b")
    assert [line["outcome"] for line in lines] == ["invalid", "invalid"]


def test_failed_trials_inside_do_not_stop_the_study(run: Run) -> None:
    lines = run(nested("[9 GeV, 9.5 GeV, 10 GeV, 11 GeV, 12 GeV, 1 GeV]"))
    assert [line["outcome"] for line in lines] == ["complete", "complete"]


def test_what_a_person_sees_of_a_search_inside(root: Path) -> None:
    (root / "a.yaml").write_text(nested())
    code, out, err = command("run", root / "a.yaml", "--workers", "inline")
    assert code == 0, err
    assert "candidate 1.2:" in out and "candidate 2:" in out
    assert "best:       candidate 1  r=390 mm  t=1 GeV" in out
    text = (root / "runs/a/study.json").read_text()
    assert json.loads(text)["search"]["inner"]["strategy"] == "grid"


def test_a_study_whose_inner_search_changed_is_another(root: Path, run: Run) -> None:
    run(nested())
    (root / "a.yaml").write_text(nested("[3 GeV, 2 GeV, 1 GeV]"))
    code, _, err = command("run", root / "a.yaml", "--workers", "inline")
    assert code == 1 and "optimize.inner.parameters.t" in err


def test_the_best_is_confirmed_as_its_search_inside_chose(root: Path, run: Run) -> None:
    text = nested().replace("confirm: {candidates: 0}", "confirm: {candidates: 1}")
    lines = run(text)
    [again] = read_results(root / "runs/a/confirm").values()
    assert again["candidate"] == 1 and again["values"] == lines[0]["values"]
    assert simulated(root) == 5  # nothing inside is measured again
    _, out, _ = command("explain", root / "a.yaml", "--json")
    assert json.loads(out)["cost"]["simulations"] == 5
