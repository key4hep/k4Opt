"""An evaluator may declare metrics whose names depend on its settings (``extra_metrics``): a study
may then judge by them like by any declared metric, and the record says what each binding
declared."""

from __future__ import annotations

from collections import UserDict
from pathlib import Path
from typing import Any, Literal

import pytest
import yaml

from k4opt.evaluation import EvaluationContractError, EvaluationFailed, Evaluator, Setting
from k4opt.execution import EvaluationSession
from k4opt.problem.models import Domain
from k4opt.record import CheckedRecord
from tests.support import simulation
from tests.support.evaluators import by_name, cell_count
from tests.support.problems import statistics
from tests.unit.execution.session.conftest import RADIUS, judged


def label(energy: float) -> str:
    return f"at_{energy:g}gev".replace(".", "p")


class AtEnergies(Evaluator):
    """A value at each energy its setting lists, as a resolution at reference energies is."""

    name = "test.at_energies"
    energies: tuple[float, ...] = (10.0,)
    metrics = {"total": "1"}

    def extra_metrics(self) -> dict[str, str]:
        return {label(e): "%" for e in self.energies}

    def evaluate(self) -> dict[str, float]:
        return {"total": 1.0} | {label(e): e / 10 for e in self.energies}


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
    with EvaluationSession.open(
        path, {"test.cell_count": cell_count(), "test.at_energies": AtEnergies}, judgings=[judging]
    ) as session:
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
        EvaluationSession.open(
            path,
            {"test.cell_count": cell_count(), "test.at_energies": AtEnergies},
            judgings=[judging],
        )


def test_extra_metrics_may_not_declare_a_metric_again(
    problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    class Twice(AtEnergies):
        def extra_metrics(self) -> dict[str, str]:
            return {"total": "%"}

    path = with_binding(problem_file)
    with pytest.raises(EvaluationContractError, match=r"total, which metrics has already"):
        EvaluationSession.open(path, {"test.cell_count": cell_count(), "test.at_energies": Twice})


def test_a_mistake_in_extra_metrics_or_check_says_where_it_is(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    here = rf"\({__file__}:\d+\)"

    class Misspelt(AtEnergies):
        def extra_metrics(self) -> dict[str, str]:
            return {label(e): "%" for e in self.energy}  # type: ignore[attr-defined]

    class GivingUp(AtEnergies):
        def extra_metrics(self) -> dict[str, str]:
            raise EvaluationFailed("no table")

    class Unchecked(AtEnergies):
        def check(self) -> None:
            self.energy  # type: ignore[attr-defined]  # noqa: B018

    path = with_binding(problem_file)
    said = rf"Misspelt\.extra_metrics\(\) failed: AttributeError: .* 'energy' {here}"
    with pytest.raises(EvaluationContractError, match=said):
        EvaluationSession.open(
            path, {"test.cell_count": cell_count(), "test.at_energies": Misspelt}
        )
    said = rf"GivingUp\.extra_metrics\(\) failed: EvaluationFailed: no table {here}"
    with pytest.raises(EvaluationContractError, match=said):
        EvaluationSession.open(
            path, {"test.cell_count": cell_count(), "test.at_energies": GivingUp}
        )
    said = rf"evaluator 'test\.at_energies': check\(\) failed: AttributeError: .* 'energy' {here}"
    with (
        EvaluationSession.open(
            path, {"test.cell_count": cell_count(), "test.at_energies": Unchecked}
        ) as session,
        pytest.raises(EvaluationContractError, match=said),
    ):
        session.evaluate({RADIUS: 450.0}, tmp_path / "run", statistics(session.spec))


class Length(Evaluator):
    """A length of 10 mm, reported in the unit its setting asks for: a unit that extra_metrics
    reads."""

    name = "test.length"
    unit: str = "mm"

    def extra_metrics(self) -> Any:
        return {"length": self.unit}

    def evaluate(self) -> dict[str, float]:
        return {"length": 10.0 if self.unit == "mm" else 1.0}


class Needing(Length):
    """As ``Length``, but only a parameter gives the unit: there is no default to go by."""

    unit: str


class Quiet(Length):
    """As ``Length``, but does without the setting where it cannot read it."""

    def extra_metrics(self) -> Any:
        try:
            return super().extra_metrics()
        except Exception:
            return {"length": "mm"}


class Lazy(Length):
    """Returns a mapping that reads the setting only when a unit is asked of it."""

    def extra_metrics(self) -> Any:
        def unit() -> str:
            return self.unit

        class Units(UserDict[str, str]):
            def __getitem__(self, metric: str) -> str:
                return unit()

        return Units(length="")


@pytest.mark.parametrize("evaluator", [Length, Needing, Quiet, Lazy])
def test_metrics_that_would_change_from_candidate_to_candidate_are_refused_at_the_start(
    problem_file: Path, evaluator: type[Length]
) -> None:
    doc = yaml.safe_load(problem_file.read_text())
    doc["evaluators"]["test.length"] = {}
    doc["parameters"]["length_unit"] = {
        "type": "categorical",
        "choices": ["mm", "cm"],
        "targets": {"evaluators": {"test.length": "unit"}},
    }
    problem_file.write_text(yaml.safe_dump(doc), encoding="utf-8")
    said = (
        r"evaluator 'test.length': extra_metrics\(\) reads the setting 'unit', which "
        "parameters.length_unit sets: every candidate must be measured by the same metrics"
    )
    with pytest.raises(EvaluationContractError, match=said):
        EvaluationSession.open(
            problem_file, {"test.cell_count": cell_count(), "test.length": evaluator}
        )


def test_a_parameter_may_set_what_extra_metrics_does_not_read(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    class Scaled(AtEnergies):
        scale: float

    path = with_binding(problem_file)
    doc = yaml.safe_load(path.read_text())
    doc["parameters"]["scale"] = {
        "type": "continuous",
        "targets": {"evaluators": {"test.at_energies": "scale"}},
    }
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    with EvaluationSession.open(
        path, {"test.cell_count": cell_count(), "test.at_energies": Scaled}
    ) as session:
        outcome = session.evaluate(
            {RADIUS: 450.0, "scale": 2.0}, tmp_path / "a", statistics(session.spec)
        )
    assert outcome.summary["status"] == "valid"


def test_a_study_that_would_go_beyond_a_limit_does_not_start(
    problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    class Limited(AtEnergies):
        scale: float = Setting(unit="mm", above=0)

    path = with_binding(problem_file)
    doc = yaml.safe_load(path.read_text())
    doc["parameters"]["scale"] = {
        "type": "continuous",
        "unit": "cm",
        "targets": {"evaluators": {"test.at_energies": "scale"}},
    }
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    classes = by_name(cell_count(), Limited)
    said = (
        r"parameters\.scale: the study tries 0\.0 cm, but of evaluator 'test\.at_energies' "
        r"settings\.scale must be above 0 mm, got 0\.0"
    )
    with pytest.raises(EvaluationContractError, match=said):
        EvaluationSession.open(path, classes, domains={"scale": Domain(range=(0.0, 2.0))})
    EvaluationSession.open(path, classes, domains={"scale": Domain(range=(0.1, 2.0))}).close()


def test_an_integer_range_must_hold_only_what_a_literal_lists(problem_file: Path) -> None:
    class Listed(AtEnergies):
        layers: Literal[1, 2, 4] = 1

    path = with_binding(problem_file)
    doc = yaml.safe_load(path.read_text())
    doc["parameters"]["layers"] = {
        "type": "integer",
        "targets": {"evaluators": {"test.at_energies": "layers"}},
    }
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    classes = by_name(cell_count(), Listed)
    with pytest.raises(EvaluationContractError, match=r"tries 3, but .* must be one of 1, 2, 4"):
        EvaluationSession.open(path, classes, domains={"layers": Domain(range=(1, 4))})
    for domain in (Domain(range=(1, 2)), Domain(values=(1, 4))):
        EvaluationSession.open(path, classes, domains={"layers": domain}).close()


def test_a_value_a_study_does_not_search_must_be_one_the_setting_takes(problem_file: Path) -> None:
    class Layered(AtEnergies):
        layers: int = Setting(1, min=1)

    path = with_binding(problem_file)
    doc = yaml.safe_load(path.read_text())
    doc["parameters"]["layers"] = {
        "type": "integer",
        "default": 0,
        "targets": {"evaluators": {"test.at_energies": "layers"}},
    }
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    classes = by_name(cell_count(), Layered)
    domains = {RADIUS: Domain(range=(400.0, 500.0))}
    said = r"parameters\.layers: the study keeps it at 0, but .* must be at least 1, got 0"
    for fixed in ({}, {"layers": 0}):  # by its default, or as the study says
        with pytest.raises(EvaluationContractError, match=said):
            EvaluationSession.open(path, classes, domains=domains, fixed=fixed)
    EvaluationSession.open(path, classes, domains=domains, fixed={"layers": 2}).close()
    EvaluationSession.open(path, classes).close()  # no study: the candidate gives the value
