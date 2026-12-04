"""What a strategy is told of each trial beyond its objectives and constraints: every
measurement of its valid evaluations, by the reference of its metric, and each task of its record
with how it ended, its time, memory and what an evaluation measured whatever its status; nothing
for a trial without a record. It is told the same live, when the study opens again (replayed, or
after the state it committed), and as ``load_study`` reads the trial back."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from k4opt.evaluation import Measurement
from k4opt.frozen import same_json
from k4opt.optimization import (
    Feedback,
    Proposal,
    StudyResults,
    TrialResult,
    load_results,
    load_strategy,
)
from k4opt.problem import MetricRef
from k4opt.problem.plan import Kind
from tests.support import simulation
from tests.support.evaluators import cell_count, partial, toy_significance, trade_off, yields
from tests.support.studies import budget, optimize_problem
from tests.unit.optimization.conftest import CELLS, RADIUS, Told, ledger
from tests.unit.optimization.test_checkpoint import committed
from tests.unit.optimization.test_custom_strategy import strategy_file

GRID = {RADIUS: [150.0, 250.0, 350.0, 450.0]}
"""Two radii below ``invalid_below`` of ``test.partial`` (300), two above."""

PARTIAL = MetricRef("test.partial", "analysis", "hits")
CHECKED = MetricRef("test.trade_off", "analysis", "a")


@pytest.fixture
def partial_problem(write_problem: Callable[..., Path]) -> Path:
    """``test.partial`` measures the objective, its ``a``, and ``hits``, which nothing names, and
    is invalid below 300 mm, keeping what it measured; ``test.trade_off``, which no objective or
    constraint reads, is a diagnostic: valid, whatever ``test.partial`` says."""
    return write_problem(
        evaluators=[
            {"name": "test.partial", "version": "1", "settings": {"invalid_below": 300.0}},
            {"name": "test.trade_off", "version": "1"},
        ],
        objectives=[("test.partial", "analysis", "a", "minimize")],
    )


def run(problem: Path, output: Path, trials: int = 4, **given: Any) -> Any:
    kwargs: dict[str, Any] = given or {"strategy": "grid", "grid": GRID}
    return optimize_problem(
        problem,
        [partial(), trade_off()],
        output,
        **budget(trials, kwargs.get("resume", False)),
        **kwargs,
    )


def told_of(told: Told) -> dict[int, Feedback]:
    return dict(told.feedback())


def test_a_valid_trial_tells_every_measurement_of_its_valid_evaluations_by_its_metric(
    tmp_path: Path, partial_problem: Path, told: Told
) -> None:
    run(partial_problem, tmp_path / "s")
    for number, feedback in told_of(told).items():
        x = GRID[RADIUS][number]
        if x < 300:
            continue
        result = feedback.result
        assert feedback.status == "valid" and feedback.values == (x,)
        assert list(result.measurements) == [
            MetricRef("test.partial", "analysis", "a"),
            MetricRef("test.partial", "analysis", "b"),
            PARTIAL,
            CHECKED,
            MetricRef("test.trade_off", "analysis", "b"),
        ]
        hits = result.measurement("test.partial/analysis/hits")  # neither objective nor limit
        assert hits == Measurement("analysis", "hits", round(2 * x), "1")
        assert result.measurement(PARTIAL) == hits
        a = result.measurements[MetricRef("test.partial", "analysis", "a")]
        assert (a.unit, a.uncertainty) == ("mm", 0.5)  # as measured
        assert result.measurements[MetricRef("test.partial", "analysis", "b")].uncertainty is None
        assert result.measurement("test.partial/analysis/nothing") is None  # never 0
        assert list(result.tasks) == ["geometry", "test.partial", "test.trade_off"]
        assert [t.required for t in result.tasks.values()] == [True, True, False]
        assert all(t.elapsed_seconds is not None for t in result.tasks.values())


def test_an_invalid_trial_tells_what_its_valid_evaluations_measured_and_its_partial_values(
    tmp_path: Path, partial_problem: Path, told: Told
) -> None:
    run(partial_problem, tmp_path / "s")
    for number, feedback in told_of(told).items():
        x = GRID[RADIUS][number]
        if x >= 300:
            continue
        result = feedback.result
        assert (feedback.status, feedback.values, feedback.feasible) == ("invalid", None, None)
        assert dict(feedback.constraints) == {}
        assert result.assessment is not None and result.assessment.objectives is None
        # the diagnostic was valid: what it measured is a measurement of the candidate
        assert list(result.measurements) == [CHECKED, MetricRef("test.trade_off", "analysis", "b")]
        # what the invalid evaluation still returned is in its task, next to its status, only
        own = result.tasks["test.partial"]
        assert (own.status, own.message) == ("invalid", f"x = {x} is below invalid_below")
        assert [m.metric for m in own.measurements] == ["a", "b", "hits"]
        assert result.measurement(PARTIAL) is None
        assert feedback.message == f"test.partial invalid: x = {x} is below invalid_below"


def test_a_trial_without_a_record_tells_no_task_and_no_measurement(
    tmp_path: Path, partial_problem: Path, scripted: Any
) -> None:
    made = scripted([Proposal({RADIUS: 9000.0}), Proposal({RADIUS: 450.0})])
    run(partial_problem, tmp_path / "s", trials=2, strategy="grid", grid=GRID)
    (strategy,) = made
    (_, malformed), (_, valid) = strategy.told
    assert malformed.status == "malformed"
    assert dict(malformed.result.tasks) == {} and dict(malformed.result.measurements) == {}
    assert malformed.result.measurement(PARTIAL) is None and malformed.record is None
    assert valid.result.measurement(PARTIAL) is not None


def test_a_strategy_is_told_the_same_live_when_the_study_opens_again_and_as_it_reads_back(
    tmp_path: Path, partial_problem: Path, told: Told
) -> None:
    output = tmp_path / "s"
    run(partial_problem, output)
    run(partial_problem, output, trials=0, resume=True)  # made again: told every trial again
    live = told_of(told)
    ((_, _, replayed),) = told.opened[1:]  # the second study opened
    again = {number: feedback for kind, number, feedback in replayed if kind == "told"}
    study = load_results(output)
    assert sorted(live) == sorted(again) == [0, 1, 2, 3]
    for number, feedback in live.items():
        form = feedback.result.to_dict()
        assert same_json(form, again[number].result.to_dict())
        assert same_json(form, replace(study.trial(number), inner=None).to_dict())
        assert feedback.result.tasks == study.trial(number).tasks
    assert {f.status for f in live.values()} == {"valid", "invalid"}


MEASURING = """
    from k4opt.optimization import EXHAUSTED, Proposal

    class Measuring:
        \"\"\"Proposes the radii it is given in turn, and keeps what it was told of each trial's
        measurements as its state, which no ledger replay could make again once restored.\"\"\"

        def __init__(self, study, *, radii):
            self.radii, self.next, self.seen = list(radii), 0, []

        def propose(self, trial):
            if self.next >= len(self.radii):
                return EXHAUSTED
            self.next += 1
            return Proposal({"radius": self.radii[self.next - 1]})

        def proposed(self, trial, proposal):
            pass

        def tell(self, trial, feedback):
            result = feedback.result
            measured = result.measurements.items()
            self.seen.append(
                [
                    trial,
                    feedback.status,
                    {ref.label: [m.value, m.unit, m.uncertainty] for ref, m in measured},
                    {
                        label: [task.status, [m.value for m in task.measurements]]
                        for label, task in result.tasks.items()
                    },
                ]
            )

        def checkpoint(self):
            return {"next": self.next, "seen": self.seen}

        def restore(self, state):
            self.next, self.seen = state["next"], state["seen"]
"""


def test_what_a_checkpointing_strategy_learnt_of_the_measurements_survives_a_resume(
    tmp_path: Path, partial_problem: Path
) -> None:
    code = strategy_file(tmp_path / "strategies", MEASURING, name="measuring")
    measuring = load_strategy(f"{code}:Measuring")
    settings = {"radii": GRID[RADIUS]}
    whole, halves = tmp_path / "whole", tmp_path / "halves"
    run(partial_problem, whole, strategy=measuring, strategy_settings=settings)
    run(partial_problem, halves, trials=2, strategy=measuring, strategy_settings=settings)
    run(
        partial_problem,
        halves,
        trials=2,
        resume=True,
        strategy=measuring,
        strategy_settings=settings,
    )
    assert ledger(halves).committed is not None
    assert committed(halves) == committed(whole)  # restored, then told the rest alike
    seen = committed(whole)["seen"]
    assert [status for _, status, _, _ in seen] == ["invalid", "invalid", "valid", "valid"]
    assert seen[0][2] == {
        "test.trade_off/analysis/a": [150.0, "mm", None],
        "test.trade_off/analysis/b": [1 / 150.0, "1/mm", None],
    }
    assert seen[0][3]["test.partial"] == ["invalid", [150.0, 1 / 150.0, 300]]


def test_a_trial_result_holds_nothing_it_could_change(
    tmp_path: Path, partial_problem: Path
) -> None:
    run(partial_problem, tmp_path / "s", trials=4)
    trial: TrialResult = load_results(tmp_path / "s").trial(3)
    with pytest.raises(TypeError):
        trial.tasks["geometry"] = trial.tasks["test.partial"]  # type: ignore[index]
    with pytest.raises(TypeError):
        trial.measurements[PARTIAL] = None  # type: ignore[index]
    assert isinstance(trial.tasks["test.partial"].measurements, tuple)


def told_and_read_back(
    problem: Path, output: Path, implementations: list[Any], told: Told
) -> dict[int, Feedback]:
    """Two trials of ``problem`` with the grid; what the strategy was told of each, once that is
    what ``load_study`` and the JSON form read back."""
    grid = {RADIUS: [300.0, 450.0]}
    optimize_problem(problem, implementations, output, trials=2, strategy="grid", grid=grid)
    study = load_results(output)
    back = StudyResults.from_dict(json.loads(study.to_json()))
    live = told_of(told)
    for number, feedback in live.items():
        assert feedback.status == "valid"
        form = feedback.result.to_dict()
        assert same_json(form, study.trial(number).to_dict())
        assert same_json(form, back.trial(number).to_dict())
        assert back.trial(number).measurements == feedback.result.measurements
    return live


def test_the_same_metric_on_two_samples_is_told_as_two_measurements(
    tmp_path: Path, sampled_problem: Path, monkeypatch: pytest.MonkeyPatch, told: Told
) -> None:
    simulation.install(monkeypatch)
    for feedback in told_and_read_back(
        sampled_problem, tmp_path / "s", [cell_count()], told
    ).values():
        refs = list(feedback.result.measurements)
        assert refs == [
            MetricRef("test.cell_count", *CELLS, sample) for sample in ("gamma", "pion")
        ]
        assert [ref.label for ref in refs] == [
            "gamma/test.cell_count/simulation/ecal_barrel.mean_hit_cells",
            "pion/test.cell_count/simulation/ecal_barrel.mean_hit_cells",
        ]
        tasks = feedback.result.tasks
        assert [label for label in tasks if tasks[label].id.kind is Kind.STAGE] == [
            "gamma/generation",
            "gamma/simulation",
            "pion/generation",
            "pion/simulation",
        ]
        assert set(feedback.result.stage_seconds) <= set(tasks)


def test_a_combined_evaluator_and_what_it_reads_are_told_by_their_own_references(
    tmp_path: Path, combined_problem: Path, monkeypatch: pytest.MonkeyPatch, told: Told
) -> None:
    simulation.install(monkeypatch)
    evaluators = [yields(), toy_significance()]
    for feedback in told_and_read_back(combined_problem, tmp_path / "s", evaluators, told).values():
        result = feedback.result
        labels = [ref.label for ref in result.measurements]
        # each sample's yields, and the significance of the candidate, which has no sample
        assert labels[-2:] == [
            "significance/analysis/expected_significance",
            "significance/analysis/expected_background",
        ]
        assert {label.split("/")[0] for label in labels[:-2]} == {"sig", "bkg"}
        significance = result.measurement("significance/analysis/expected_significance")
        assert significance is not None and feedback.values == (significance.value,)
        background = result.measurement(
            MetricRef("significance", "analysis", "expected_background")
        )
        assert background is not None and background.unit == "1"  # no objective names it
        assert result.tasks["significance"].id.sample is None
