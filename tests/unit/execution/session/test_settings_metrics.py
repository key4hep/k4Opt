"""An evaluator may declare metrics whose names depend on its settings (``metrics_for``): a study
may then judge by them like by any declared metric, and the record says what each binding
declared."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.evaluation import EvaluationContractError
from k4opt.execution import EvaluationSession
from k4opt.record import CheckedRecord
from tests.support import simulation
from tests.support.evaluators import cell_count
from tests.support.problems import statistics
from tests.unit.execution.session.conftest import RADIUS, judged


def label(energy: float) -> str:
    return f"at_{energy:g}gev".replace(".", "p")


class AtEnergies:
    """A value at each energy its setting lists, as a resolution at reference energies is."""

    name, version = "test.at_energies", "1"
    settings = {"energies": [10.0]}
    metrics = {("analysis", "total"): "1"}

    @classmethod
    def metrics_for(cls, settings: dict[str, Any]) -> dict[tuple[str, str], str]:
        return {("analysis", label(e)): "%" for e in settings["energies"]}

    def evaluate(self, request: Any) -> dict[tuple[str, str], float]:
        energies = request.settings["energies"]
        return {("analysis", "total"): 1.0} | {("analysis", label(e)): e / 10 for e in energies}


def with_binding(problem_file: Path, settings: dict[str, Any] | None = None) -> Path:
    doc = yaml.safe_load(problem_file.read_text())
    doc["evaluators"]["test.at_energies"] = {"settings": settings or {"energies": [10, 45.6]}}
    problem_file.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return problem_file


def objective(metric: str) -> dict[str, str]:
    return {
        "evaluator": "test.at_energies",
        "stage": "analysis",
        "metric": metric,
        "direction": "minimize",
    }


def test_a_metric_the_settings_declare_can_be_an_objective(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    path = with_binding(problem_file)
    judging = judged(path, [objective("at_45p6gev")])
    with EvaluationSession.open(path, [cell_count(), AtEnergies], judgings=[judging]) as session:
        outcome = session.evaluate(
            {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec), judging=judging
        )
        CheckedRecord.from_summary(session.spec, dict(outcome.summary))  # the record holds up
    summary = outcome.summary
    assert summary["status"] == "valid"
    measured = {m["metric"]: m for m in summary["evaluations"]["test.at_energies"]["measurements"]}
    assert measured["at_45p6gev"]["value"] == pytest.approx(4.56)
    assert measured["at_45p6gev"]["unit"] == "%"
    declared = summary["implementations"]["test.at_energies"]["metrics"]
    assert {"stage": "analysis", "metric": "at_45p6gev", "unit": "%"} in declared


def test_a_metric_the_settings_do_not_declare_is_refused(
    problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    path = with_binding(problem_file)
    judging = judged(path, [objective("at_99gev")])
    with pytest.raises(EvaluationContractError, match=r"does not measure analysis/at_99gev"):
        EvaluationSession.open(path, [cell_count(), AtEnergies], judgings=[judging])


def test_metrics_for_may_not_declare_a_metric_again(
    problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    class Twice(AtEnergies):
        @classmethod
        def metrics_for(cls, settings: dict[str, Any]) -> dict[tuple[str, str], str]:
            return {("analysis", "total"): "%"}

    path = with_binding(problem_file)
    with pytest.raises(EvaluationContractError, match=r"analysis/total, which metrics declares"):
        EvaluationSession.open(path, [cell_count(), Twice])
