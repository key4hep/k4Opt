"""An evaluator may declare metrics whose names depend on its settings (``metrics_for``): a study
may then judge by them like by any declared metric, and the record says what each binding
declared."""

from __future__ import annotations

import copy
from collections import UserDict
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.evaluation import EvaluationContractError, EvaluationFailed, Setting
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
    metrics = {"total": "1"}

    @classmethod
    def metrics_for(cls, settings: dict[str, Any]) -> dict[str, str]:
        return {label(e): "%" for e in settings["energies"]}

    def evaluate(self, request: Any) -> dict[str, float]:
        energies = request.settings["energies"]
        return {"total": 1.0} | {label(e): e / 10 for e in energies}


def with_binding(problem_file: Path, settings: dict[str, Any] | None = None) -> Path:
    doc = yaml.safe_load(problem_file.read_text())
    doc["evaluators"]["test.at_energies"] = {"settings": settings or {"energies": [10, 45.6]}}
    problem_file.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return problem_file


def objective(metric: str) -> dict[str, str]:
    return {
        "evaluator": "test.at_energies",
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
    assert {"metric": "at_45p6gev", "unit": "%"} in declared


def test_two_bindings_of_one_class_declare_the_metrics_of_their_own_settings(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    doc = yaml.safe_load(problem_file.read_text())
    doc["evaluators"] |= {
        "low": {"settings": {"energies": [10]}},
        "high": {"settings": {"energies": [20]}},
    }
    problem_file.write_text(yaml.safe_dump(doc), encoding="utf-8")
    classes = {"test.cell_count": cell_count(), "low": AtEnergies, "high": AtEnergies}

    def judge(binding: str) -> Any:
        return judged(problem_file, [objective("at_20gev") | {"evaluator": binding}])

    with pytest.raises(EvaluationContractError, match=r"'low' does not measure at_20gev"):
        EvaluationSession.open(problem_file, classes, judgings=[judge("low")])
    with EvaluationSession.open(problem_file, classes, judgings=[judge("high")]) as session:
        outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
        CheckedRecord.from_summary(session.spec, dict(outcome.summary))
    declared = {
        binding: [m["metric"] for m in outcome.summary["implementations"][binding]["metrics"]]
        for binding in ("low", "high")
    }
    assert declared == {"low": ["total", "at_10gev"], "high": ["total", "at_20gev"]}


def test_a_metric_the_settings_do_not_declare_is_refused(
    problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    path = with_binding(problem_file)
    judging = judged(path, [objective("at_99gev")])
    with pytest.raises(EvaluationContractError, match=r"does not measure at_99gev"):
        EvaluationSession.open(path, [cell_count(), AtEnergies], judgings=[judging])


def test_metrics_for_may_not_declare_a_metric_again(
    problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    class Twice(AtEnergies):
        @classmethod
        def metrics_for(cls, settings: dict[str, Any]) -> dict[str, str]:
            return {"total": "%"}

    path = with_binding(problem_file)
    with pytest.raises(EvaluationContractError, match=r"total, which metrics declares"):
        EvaluationSession.open(path, [cell_count(), Twice])


def test_a_mistake_in_metrics_for_or_check_says_where_it_is(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    here = rf"\({__file__}:\d+\)"

    class Misspelt(AtEnergies):
        @classmethod
        def metrics_for(cls, settings: dict[str, Any]) -> dict[str, str]:
            return {label(e): "%" for e in settings["energy"]}

    class GivingUp(AtEnergies):
        @classmethod
        def metrics_for(cls, settings: dict[str, Any]) -> dict[str, str]:
            raise EvaluationFailed("no table")

    class Unchecked(AtEnergies):
        @classmethod
        def check(cls, request: Any) -> None:
            request.settings["energy"]

    path = with_binding(problem_file)
    said = rf"Misspelt\.metrics_for\(\) failed: KeyError: 'energy' {here}"
    with pytest.raises(EvaluationContractError, match=said):
        EvaluationSession.open(path, [cell_count(), Misspelt])
    said = rf"GivingUp\.metrics_for\(\) failed: EvaluationFailed: no table {here}"
    with pytest.raises(EvaluationContractError, match=said):
        EvaluationSession.open(path, [cell_count(), GivingUp])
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
    def metrics_for(cls, settings: dict[str, Any]) -> dict[str, str]:
        return {"length": settings["unit"]}

    def evaluate(self, request: Any) -> dict[str, float]:
        return {"length": 10.0 if request.settings["unit"] == "mm" else 1.0}


class Quiet(Length):
    """As ``Length``, but does without the setting where it cannot read it."""

    @classmethod
    def metrics_for(cls, settings: dict[str, Any]) -> dict[str, str]:
        try:
            return super().metrics_for(settings)
        except Exception:
            return {"length": "mm"}


class Copying(Quiet):
    """As ``Quiet``, but reads a copy of the settings."""

    @classmethod
    def metrics_for(cls, settings: dict[str, Any]) -> dict[str, str]:
        return super().metrics_for(copy.deepcopy(settings))


class ShallowlyCopying(Quiet):
    @classmethod
    def metrics_for(cls, settings: dict[str, Any]) -> dict[str, str]:
        return super().metrics_for(copy.copy(settings))


class Lazy(Length):
    """Returns a mapping that reads the setting only when a unit is asked of it."""

    @classmethod
    def metrics_for(cls, settings: dict[str, Any]) -> Any:
        class Units(UserDict[str, str]):
            def __getitem__(self, metric: str) -> str:
                return Quiet.metrics_for(settings)[metric]

        return Units(length="")


@pytest.mark.parametrize("evaluator", [Length, Quiet, Copying, ShallowlyCopying, Lazy])
@pytest.mark.parametrize("declared", ["mm", str])  # with a default, or for a parameter to give
def test_metrics_that_would_change_from_candidate_to_candidate_are_refused_at_the_start(
    problem_file: Path, evaluator: type[Length], declared: Any
) -> None:
    doc = yaml.safe_load(problem_file.read_text())
    doc["evaluators"]["test.length"] = {}
    doc["parameters"]["length_unit"] = {
        "type": "categorical",
        "choices": ["mm", "cm"],
        "targets": {"evaluators": {"test.length": "unit"}},
    }
    problem_file.write_text(yaml.safe_dump(doc), encoding="utf-8")
    varied = type("Varied", (evaluator,), {"settings": {"unit": declared}})
    said = (
        "evaluator 'test.length': metrics_for reads the setting 'unit', which "
        "parameters.length_unit sets: every candidate must be measured by the same metrics"
    )
    with pytest.raises(EvaluationContractError, match=said):
        EvaluationSession.open(problem_file, [cell_count(), varied])


def test_a_parameter_may_set_what_metrics_for_does_not_read(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    class Scaled(AtEnergies):
        settings = {"energies": [10.0], "scale": float}

    path = with_binding(problem_file)
    doc = yaml.safe_load(path.read_text())
    doc["parameters"]["scale"] = {
        "type": "continuous",
        "targets": {"evaluators": {"test.at_energies": "scale"}},
    }
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    with EvaluationSession.open(path, [cell_count(), Scaled]) as session:
        outcome = session.evaluate(
            {RADIUS: 450.0, "scale": 2.0}, tmp_path / "a", statistics(session.spec)
        )
    assert outcome.summary["status"] == "valid"


@pytest.mark.parametrize("copied", [copy.deepcopy, copy.copy, lambda settings: settings])
def test_metrics_for_may_change_the_values_it_gets(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim, copied: Any
) -> None:
    class Sorting(AtEnergies):
        settings = {"energies": [20, 10]}

        @classmethod
        def metrics_for(cls, settings: dict[str, Any]) -> dict[str, str]:
            energies = copied(settings)["energies"]
            energies.sort()
            return {label(e): "%" for e in energies}

    doc = yaml.safe_load(problem_file.read_text())
    doc["evaluators"]["test.at_energies"] = {}
    problem_file.write_text(yaml.safe_dump(doc), encoding="utf-8")
    with EvaluationSession.open(problem_file, [cell_count(), Sorting]) as session:
        outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    assert outcome.summary["status"] == "valid"
    assert Sorting.settings == {"energies": [20, 10]}


def test_a_missing_setting_is_said_before_metrics_for_misses_it(problem_file: Path) -> None:
    class Needed(AtEnergies):
        settings = {"energies": Setting(list, about="Energies to report at"), "cut": 1.0}

    doc = yaml.safe_load(problem_file.read_text())
    doc["evaluators"]["test.at_energies"] = {}
    problem_file.write_text(yaml.safe_dump(doc), encoding="utf-8")
    with pytest.raises(EvaluationContractError, match=r"missing .*energies.*Energies to report"):
        EvaluationSession.open(problem_file, [cell_count(), Needed])


class Optional:
    """Declares its metric only where its setting asks for it, and measures it everywhere."""

    name, version, stage = "test.optional", "1", "simulation"
    settings = {"declare": True}

    @classmethod
    def metrics_for(cls, settings: dict[str, Any]) -> dict[str, str]:
        return {"x": "GeV"} if settings["declare"] else {}

    def evaluate(self, request: Any) -> dict[str, float]:
        return {"x": 1.0}


def test_an_empty_declaration_declares_no_metric(
    problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    doc = yaml.safe_load(problem_file.read_text())
    doc["evaluators"]["test.optional"] = {"stage": "simulation", "settings": {"declare": False}}
    problem_file.write_text(yaml.safe_dump(doc), encoding="utf-8")
    wanted = {"evaluator": "test.optional", "metric": "x", "sample": "gamma"}
    judging = judged(problem_file, [wanted | {"direction": "minimize"}])
    with pytest.raises(EvaluationContractError, match=r"does not measure x"):
        EvaluationSession.open(problem_file, [cell_count(), Optional], judgings=[judging])
