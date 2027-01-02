"""Searches: what becomes of a candidate, what the strategy is told, and going on."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tests.support import stack
from tests.unit.run.conftest import HEAD, RADIUS, SAMPLE, command, simulated
from tests.unit.run.test_stages import RECONSTRUCTED

type Run = Callable[..., list[dict[str, Any]]]

FITS = '''
class Fits(Measurement):
    """Whether the detector can be built at all."""

    radius: float = Setting("mm")
    fits = Metric("1", "1 if it can")

    def measure(self):
        if self.radius > 400:
            self.invalid("it overlaps the calorimeter")
        return {"fits": 1}
'''
MEASURED = """measurements:
  hits: {use: 'm.py:Hits', with: {events: g}}
  others: {use: 'm.py:Hits', with: {events: g}}
"""
ENDS = "[70 keV, 1 GeV, 3 GeV, 6 GeV]"


def optimize(parameters: str, *more: str, strategy: str = "grid") -> str:
    """The section ``optimize`` of a study that makes hits at 1 GeV many."""
    given = ["objectives: [{maximize: hits.count, at: {energy: 1 GeV}}]", *more]
    lines = [f"parameters: {{{parameters}}}", *given, f"strategy: {strategy}"]
    return "".join(f"  {line}\n" for line in ["", *lines, "confirm: {candidates: 0}"]).replace(
        "  \n", "optimize:\n", 1
    )


def threshold(of: str) -> str:
    return (
        f"{HEAD}{SAMPLE}{MEASURED}parameters: {{t: {{sets: measurements.{of}.threshold}}}}\n"
        + optimize(f"t: {ENDS}")
    )


def radius(*more: str, strategy: str = "optuna", trials: int = 6) -> str:
    return f"{HEAD}{SAMPLE}{MEASURED}parameters: {{r: {{sets: geometry.{RADIUS}}}}}\n" + optimize(
        "r: {min: 390 mm, max: 410 mm}", f"trials: {trials}", *more, strategy=strategy
    )


def outcomes(lines: list[dict[str, Any]]) -> list[str]:
    return [line["outcome"] for line in lines]


def proposals(root: Path, name: str = "a") -> list[dict[str, Any]]:
    text = (root / "runs" / name / "proposals.jsonl").read_text()
    found = [json.loads(line) for line in text.splitlines()]
    return [each["values"] for each in found if "stopped" not in each]


def test_how_a_measurement_ends_counts_where_it_decides(root: Path, run: Run) -> None:
    lines = run(threshold("hits"))
    assert outcomes(lines) == ["complete", "inconclusive", "invalid", "failed"]
    assert ["objectives" in line for line in lines] == [True, False, False, False]
    assert "too few hits" in lines[1]["why"] and "cannot do this" in lines[3]["why"]
    assert simulated(root) == 2  # the same events for all


def test_what_decides_nothing_may_fail_but_not_be_invalid(root: Path, run: Run) -> None:
    lines = run(threshold("others"))
    assert outcomes(lines) == ["complete", "complete", "invalid", "complete"]
    assert [run_["outcome"] for run_ in lines[3]["measured"].values()][2:] == ["failed"] * 2
    assert lines[3]["objectives"] == lines[0]["objectives"]


def test_a_constraint_that_is_not_met(root: Path, run: Run) -> None:
    limits = "constraints: [{metric: others.count, at: every, max: 0.5}]"
    [line] = run(
        threshold("hits").replace(ENDS, "[70 keV]").replace("  strategy", f"  {limits}\n  strategy")
    )
    assert line["outcome"] == "infeasible"
    assert line["why"] == "others.count at energy: 1 GeV is 1, max 0.5 (and 1 more)"
    assert line["violations"] == [0.5, 0.5]
    [objective] = line["objectives"]
    assert objective["name"] == "hits.count at energy: 1 GeV" and objective["value"] == 1
    assert (objective["metric"], objective["at"]["energy"]) == ("hits.count", "1 GeV")
    head = (root / "runs/a/results.csv").read_text().partition("\n")[0]
    assert "outcome,meets constraints,best,seconds," in head


def test_a_detector_that_overlaps_is_not_simulated(root: Path, run: Run) -> None:
    with (root / "m.py").open("a") as file:
        file.write(FITS)
    fits = f"  fits: {{use: 'm.py:Fits', with: {{radius: {{geometry: {RADIUS}}}}}}}\n"
    text = radius(strategy="grid").replace(
        "min: 390 mm, max: 410 mm", "min: 390 mm, max: 410 mm, step: 20 mm"
    )
    lines = run(text.replace(MEASURED, MEASURED + fits))
    assert outcomes(lines) == ["complete", "invalid"]
    assert lines[1]["why"] == "fits: it overlaps the calorimeter"
    assert simulated(root) == 2


def test_beyond_the_limit_of_a_formula_nothing_is_measured(root: Path, run: Run) -> None:
    text = radius(strategy="grid").replace("max: 410 mm", "max: 410 mm, step: 10 mm")
    text = text.replace("parameters: {", "parameters: {gap: {formula: 405 mm - r, min: 0 mm}, ", 1)
    lines = run(text)
    assert outcomes(lines) == ["complete", "complete", "invalid"]
    assert [line["violations"] for line in lines] == [[-15], [-5], [5]]
    assert simulated(root) == 4 and not lines[2]["measured"]
    path = root / "runs" / "a" / "results.jsonl"
    path.write_text("".join(path.read_text().splitlines(keepends=True)[:2]))
    assert run(text, "--delete-events")[2]["violations"] == [5]  # and when it goes on


def test_a_search_without_any_candidate_cannot_run(root: Path) -> None:
    text = radius().replace(
        "parameters: {", "parameters: {gap: {formula: 408 mm - sqrt(r * r), min: 100 mm}, ", 1
    )
    (root / "a.yaml").write_text(text)
    code, _, err = command("check", root / "a.yaml")
    assert code == 1 and "none is within the limits of all formulas" in err


def test_a_search_goes_on_as_if_it_had_not_stopped(root: Path, run: Run) -> None:
    whole = run(radius(), name="whole")
    assert len(whole) == 6 and len({line["values"]["r"] for line in whole}) == 6
    assert len(run(radius(trials=2))) == 2
    code, _, err = command_again(root, radius())
    assert code == 0 and "the search goes on to 6 trials (it had 2 trials)" in err
    code, _, err = command_again(root, radius(trials=3))
    assert code == 0 and "proposes no new candidates after 3 trials (it had 6 trials)" in err
    code, _, err = command_again(root, radius())
    assert proposals(root) == proposals(root, "whole")
    path = root / "runs" / "a" / "results.jsonl"
    path.write_text("".join(path.read_text().splitlines(keepends=True)[:3]))
    before = simulated(root)
    lines = run(radius())  # what was proposed is measured, from the events that are there
    assert [line["values"] for line in lines] == [line["values"] for line in whole]
    assert simulated(root) == before


def command_again(root: Path, text: str, *options: object) -> tuple[int, str, str]:
    (root / "a.yaml").write_text(text)
    return command("run", root / "a.yaml", "--workers", "inline", *options)


def test_a_search_over_parameters_in_another_order_is_another(root: Path, run: Run) -> None:
    whole = radius(strategy="grid").replace("max: 410 mm", "max: 410 mm, step: 10 mm")
    first = "r: {min: 390 mm, max: 410 mm, step: 10 mm}"
    second = "t: [1 keV, 2 keV]"
    text = whole.replace(
        "parameters: {", "parameters: {t: {sets: measurements.hits.threshold}, ", 1
    )
    assert first in text
    run(text.replace(first, f"{first}, {second}"))
    code, _, err = command_again(root, text.replace(first, f"{second}, {first}"))
    assert code == 1 and "since it was started: the order of what is varied" in err


def test_a_search_says_nothing_of_what_does_not_decide(root: Path) -> None:
    code, _, err = command_again(root, radius())
    assert code == 0 and "warning" not in err


def test_a_proposal_that_was_cut_is_made_again(root: Path, run: Run) -> None:
    run(radius(trials=2))
    path = root / "runs" / "a" / "proposals.jsonl"
    with path.open("a") as file:
        file.write('{"candidate": 3, "val')
    assert len(run(radius(trials=3))) == 3 and len(proposals(root)) == 3
    for damaged in ("nonsense", "null", "[1]", "5"):
        path.write_text(f"{damaged}\n")
        code, _, err = command_again(root, radius(trials=4))
        assert code == 1 and "proposals.jsonl:1 is damaged" in err, err


def test_several_workers(root: Path, run: Run) -> None:
    lines = run(radius(trials=5), "--workers", 2)
    assert outcomes(lines) == ["complete"] * 5
    assert [line["candidate"] for line in lines] == [1, 2, 3, 4, 5]


def test_events_that_a_later_candidate_reads_are_kept_until_the_end(root: Path, run: Run) -> None:
    lines = run(threshold("others"), "--delete-events")
    assert outcomes(lines) == ["complete", "complete", "invalid", "complete"]
    assert simulated(root) == 2
    assert not list((root / "runs" / "a").rglob("*.edm4hep.root"))


def test_a_search_beyond_a_limit_does_not_start(root: Path) -> None:
    (root / "a.yaml").write_text(radius(trials=10))
    code, _, err = command("run", root / "a.yaml", "--max-events", 59)
    assert code == 1 and "may simulate 60 events, more than the 59 of --max-events" in err
    assert not (root / "runs").exists()


def test_what_a_person_sees_of_a_search(root: Path) -> None:
    code, out, _ = command_again(root, radius(trials=2))
    assert code == 0 and "search, at most 2 candidates" in out
    best = next(each for each in out.splitlines() if each.startswith("best:"))
    assert best.startswith("best:       candidate 1  r=")
    assert best.endswith(" mm  hits.count[energy=1 GeV]=1")  # named as in the progress lines
    assert "on the events that selected it" in out
    limits = "constraints: [{metric: hits.count, at: every, max: 0.5}]"
    (root / "b.yaml").write_text(radius(limits, trials=2))
    code, out, _ = command("run", root / "b.yaml", "--workers", "inline")
    assert code == 1 and "2 infeasible" in out and "best:       none meets all constraints" in out


def test_the_best_of_several_objectives(root: Path, run: Run) -> None:
    with (root / "m.py").open("a") as file:
        file.write(FITS)
    channels = f"  channels: {{use: 'm.py:Channels', with: {{radius: {{geometry: {RADIUS}}}}}}}\n"
    text = radius(strategy="grid").replace("max: 410 mm", "max: 410 mm, step: 10 mm")
    text = text.replace(MEASURED, MEASURED + channels)
    text = text.replace("energy: 1 GeV}}]", "energy: 1 GeV}}, {minimize: channels.channels}]")
    (root / "a.yaml").write_text(text)
    _, out, _ = command("run", root / "a.yaml", "--workers", "inline", "--json")
    assert json.loads(out)["best"] == [1]  # all have the same hits, and it has fewest channels
    _, out, _ = command("run", root / "a.yaml", "--workers", "inline")
    assert "best:       candidate 1  r=390 mm  hits.count" in out


def test_a_strategy_that_is_not_installed(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "optuna", None)
    monkeypatch.delitem(sys.modules, "k4opt.strategy.tpe", raising=False)
    code, _, err = command_again(root, radius())
    assert code == 1 and "strategy: optuna needs Optuna, which is not installed here" in err
    assert not (root / "runs").exists()
    assert command_again(root, threshold("hits"))[0] == 0


def test_check_says_a_missing_strategy_before_the_dry_runs(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.run import cli

    monkeypatch.setitem(sys.modules, "optuna", None)
    monkeypatch.delitem(sys.modules, "k4opt.strategy.tpe", raising=False)
    monkeypatch.setattr(cli, "check", lambda *_, **__: pytest.fail("the dry runs ran first"))
    code, _, err = command("check", _written(root, radius()))
    assert code == 1 and "strategy: optuna needs Optuna, which is not installed here" in err


def test_an_optuna_older_than_that_of_the_stack_is_refused(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import optuna

    monkeypatch.setattr(optuna, "__version__", "4.3.0")
    code, _, err = command("check", _written(root, radius()))
    assert code == 1 and "optuna needs Optuna 4.4 or newer, this is 4.3.0" in err
    assert "python -m pip install 'optuna>=4.4,<6'" in err


def test_an_objective_has_a_title_that_may_change(root: Path, run: Run) -> None:
    titled = threshold("hits").replace("at: {energy: 1 GeV}}", "at: {energy: 1 GeV}, title: Hits}")
    run(titled)
    exported = json.loads((root / "runs/a/results.json").read_text())
    assert [each["title"] for each in exported["objectives"]] == ["Hits"]
    code, _, err = command_again(root, titled.replace("title: Hits", "title: Hits at 1 GeV"))
    assert code == 0, err
    exported = json.loads((root / "runs/a/results.json").read_text())
    assert [each["title"] for each in exported["objectives"]] == ["Hits at 1 GeV"]


def _written(root: Path, text: str) -> Path:
    (root / "a.yaml").write_text(text)
    return root / "a.yaml"


ODD = """
class Odd(Measurement):
    radius: float = Setting("mm", min="395 mm")
    r = Metric("mm")
    def measure(self): return {"r": self.radius}
"""


@pytest.mark.parametrize(
    ("values", "strategy"),
    [("[390 mm, 400 mm]", "grid"), ("{min: 390 mm, max: 410 mm}", "optuna")],
)
def test_a_class_that_refuses_the_lowest_values(
    root: Path, run: Run, values: str, strategy: str
) -> None:
    with (root / "m.py").open("a") as file:
        file.write(ODD)
    odd = f"{{use: 'm.py:Odd', with: {{radius: {{geometry: {RADIUS}}}}}}}"
    lines = run(
        f"{HEAD}measurements: {{odd: {odd}}}\n"
        f"parameters: {{r: {{sets: geometry.{RADIUS}}}}}\n"
        f"optimize: {{parameters: {{r: {values}}}, objectives: [{{minimize: odd.r}}], "
        f"strategy: {strategy}, trials: 6, confirm: {{candidates: 0}}}}\n"
    )
    assert {"complete", "invalid"} >= set(outcomes(lines)) > {"invalid"}


@pytest.mark.parametrize("wrong", [{"refuse_args": {"--Digi.Cut=2": "no Cut"}}, {"exit": 1}])
def test_a_reconstruction_that_decides_nothing_spoils_no_candidate(
    root: Path, run: Run, monkeypatch: pytest.MonkeyPatch, wrong: dict[str, Any]
) -> None:
    stack.install_k4run(monkeypatch, **wrong)
    with (root / "m.py").open("a") as file:
        file.write(RECONSTRUCTED)
    (root / "reco.py").touch()
    seen = "  seen: {use: 'm.py:Seen', with: {events: g}}\n"
    text = (
        f"{HEAD}{SAMPLE}{MEASURED}{seen}"
        "reconstruction: {use: reco.py, input_option: inputFiles, geometry_option: compactFile}\n"
        "parameters: {cut: {sets: reconstruction.Digi.Cut}}\n" + optimize("cut: [1, 2]")
    )
    assert outcomes(run(text)) == ["complete", "complete"]
    assert simulated(root) == 2
    decides = text.replace("hits.count", "seen.count")
    assert "failed" in outcomes(run(decides, name="decides"))


def test_proposals_that_are_lost(root: Path, run: Run) -> None:
    run(radius(trials=2))
    (root / "runs" / "a" / "proposals.jsonl").unlink()
    code, _, err = command_again(root, radius(trials=2))
    assert code == 1 and "does not hold all candidates of results.jsonl" in err


@pytest.mark.parametrize(
    ("minimize", "best", "confirmed"),
    [([True, False], [1, 2], [1, 2]), ([False, True], [1, 3], [1, 3]), ([False], [3], [3, 2, 1])],
)
def test_the_best_of_one_objective_or_of_mixed_directions_are_feasible_candidates(
    minimize: list[bool], best: list[int], confirmed: list[int]
) -> None:
    from k4opt.run.search import best_of, to_confirm

    values = [(2, 1), (3, 5), (4, 4), (0, 9), (9, 0)]  # 4 and 5 would beat the others
    outcomes = ["complete"] * 3 + ["infeasible", "failed"]
    lines = [
        {
            "candidate": number,
            "outcome": outcome,
            "objectives": [{"value": value} for value in pair[: len(minimize)]],
        }
        for number, (outcome, pair) in enumerate(zip(outcomes, values, strict=True), start=1)
    ]
    assert best_of(minimize, lines) == best
    assert to_confirm(minimize, lines, 5) == confirmed
