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
from k4opt.problem import CandidateError
from k4opt.record import CheckedRecord
from tests.support import simulation
from tests.support.evaluators import cell_count
from tests.support.problems import statistics, two_samples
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


def test_a_mistake_in_metrics_for_or_check_says_where_it_is(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    here = rf"\({__file__}:\d+\)"

    class Misspelt(AtEnergies):
        @classmethod
        def metrics_for(cls, settings: dict[str, Any]) -> dict[tuple[str, str], str]:
            return {("analysis", label(e)): "%" for e in settings["energy"]}

    class Unchecked(AtEnergies):
        @classmethod
        def check(cls, request: Any) -> None:
            request.settings["energy"]

    path = with_binding(problem_file)
    said = rf"Misspelt\.metrics_for\(\) failed: KeyError: 'energy' {here}"
    with pytest.raises(EvaluationContractError, match=said):
        EvaluationSession.open(path, [cell_count(), Misspelt])
    said = rf"evaluator 'test\.at_energies': check\(\) failed: KeyError: 'energy' {here}"
    with (
        EvaluationSession.open(path, [cell_count(), Unchecked]) as session,
        pytest.raises(EvaluationContractError, match=said),
    ):
        session.evaluate({RADIUS: 450.0}, tmp_path / "run", statistics(session.spec))


class Length:
    """A length of 10 mm, reported in the unit its setting asks for: a unit that metrics_for
    reads."""

    name, version = "test.length", "1"
    settings = {"unit": "mm"}

    @classmethod
    def metrics_for(cls, settings: dict[str, Any]) -> dict[tuple[str, str], str]:
        return {("analysis", "length"): settings["unit"]}

    def evaluate(self, request: Any) -> dict[tuple[str, str], float]:
        return {("analysis", "length"): 10.0 if request.settings["unit"] == "mm" else 1.0}


def test_a_candidate_that_would_change_the_metrics_is_refused(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    # a parameter sets the setting metrics_for reads: the metric would be recorded in the unit
    # declared when the session opened, whatever the candidate measures it in
    doc = yaml.safe_load(problem_file.read_text())
    doc["evaluators"]["test.length"] = {}
    doc["parameters"]["unit"] = {
        "type": "categorical",
        "choices": ["mm", "cm"],
        "default": "mm",
        "targets": {"evaluators": {"test.length": "unit"}},
    }
    problem_file.write_text(yaml.safe_dump(doc), encoding="utf-8")
    with EvaluationSession.open(problem_file, [cell_count(), Length]) as session:
        kept = session.evaluate(
            {RADIUS: 450.0, "unit": "mm"}, tmp_path / "a", statistics(session.spec)
        )
        assert kept.summary["status"] == "valid"
        with pytest.raises(
            CandidateError, match=r"'test.length' would measure other metrics .*analysis/length"
        ):
            session.evaluate(
                {RADIUS: 450.0, "unit": "cm"}, tmp_path / "b", statistics(session.spec)
            )
    assert not (tmp_path / "b").exists()  # refused before anything of it was made


class PerSample(AtEnergies):
    name, version, stage = "test.per_sample", "1", "simulation"


def test_a_metric_is_checked_against_the_sample_that_measures_it(
    problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    doc = two_samples(yaml.safe_load(problem_file.read_text()))
    doc["evaluators"]["test.per_sample"] = {
        "stage": "simulation",
        "samples": {
            "gamma": {"settings": {"energies": [10]}},
            "pion": {"settings": {"energies": [20]}},
        },
    }
    problem_file.write_text(yaml.safe_dump(doc), encoding="utf-8")

    def at(sample: str, metric: str) -> Any:
        wanted = {"evaluator": "test.per_sample", "stage": "analysis", "metric": metric}
        return judged(problem_file, [wanted | {"sample": sample, "direction": "minimize"}])

    with pytest.raises(EvaluationContractError, match=r"does not measure analysis/at_20gev"):
        EvaluationSession.open(
            problem_file, [cell_count(), PerSample], judgings=[at("gamma", "at_20gev")]
        )
    EvaluationSession.open(
        problem_file, [cell_count(), PerSample], judgings=[at("pion", "at_20gev")]
    ).close()


class Optional:
    """Declares its metric only where its setting asks for it, and measures it everywhere."""

    name, version, stage = "test.optional", "1", "simulation"
    settings = {"declare": True}

    @classmethod
    def metrics_for(cls, settings: dict[str, Any]) -> dict[tuple[str, str], str]:
        return {("analysis", "x"): "GeV"} if settings["declare"] else {}

    def evaluate(self, request: Any) -> dict[tuple[str, str], float]:
        return {("analysis", "x"): 1.0}


def optional_on_two_samples(problem_file: Path, gamma: bool, pion: bool) -> Path:
    doc = two_samples(yaml.safe_load(problem_file.read_text()))
    doc["evaluators"]["test.optional"] = {
        "stage": "simulation",
        "samples": {
            "gamma": {"settings": {"declare": gamma}},
            "pion": {"settings": {"declare": pion}},
        },
    }
    problem_file.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return problem_file


def test_a_record_of_samples_declaring_differently_reads_back(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    # gamma declares x, pion does not but measures it: one metric has one unit in the binding,
    # live as in the record
    path = optional_on_two_samples(problem_file, gamma=True, pion=False)
    with EvaluationSession.open(path, [cell_count(), Optional]) as session:
        outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
        assert outcome.summary["status"] == "valid"
        CheckedRecord.from_summary(session.spec, dict(outcome.summary))  # the record holds up
    pion = outcome.summary["samples"]["pion"]["evaluations"]["test.optional"]["measurements"]
    assert [(m["metric"], m["unit"]) for m in pion] == [("x", "GeV")]


def test_an_empty_declaration_declares_no_metric(
    problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    path = optional_on_two_samples(problem_file, gamma=False, pion=False)
    wanted = {"evaluator": "test.optional", "stage": "analysis", "metric": "x", "sample": "gamma"}
    judging = judged(path, [wanted | {"direction": "minimize"}])
    with pytest.raises(EvaluationContractError, match=r"does not measure analysis/x"):
        EvaluationSession.open(path, [cell_count(), Optional], judgings=[judging])
