"""One candidate evaluated alone, and the stage files a caller supplies."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.errors import EvaluationContractError
from k4opt.execution import RunError
from k4opt.execution.errors import UnfencedLossError
from k4opt.geometry import GeometrySource
from k4opt.problem import load_problem
from k4opt.record import SUMMARY_NAME
from tests.support import simulation
from tests.support.problems import add_targets
from tests.unit.execution.session.conftest import (
    RADIUS,
    run_candidate,
)


def test_a_setting_a_parameter_cannot_set_names_that_parameter(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    doc = yaml.safe_load(problem_file.read_text())
    add_targets(doc["parameters"][RADIUS], evaluators={"test.cell_count": "random"})
    del doc["evaluators"]["test.cell_count"]["settings"]["random"]
    problem_file.write_text(yaml.safe_dump(doc))
    with pytest.raises(EvaluationContractError) as info:
        run_candidate(problem_file, [f"{RADIUS}=450"], tmp_path / "a")
    assert str(info.value) == (
        f"parameters.{RADIUS}.targets.evaluators.test.cell_count: random takes a int"
    )
    assert not (tmp_path / "a").exists()


def test_a_generation_file_is_simulated_and_its_hash_recorded(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    hepmc = tmp_path / "zh.hepmc"
    hepmc.write_bytes(b"HepMC::Version 3\n")
    doc = yaml.safe_load(problem_file.read_text(encoding="utf-8"))
    doc["samples"]["gamma"]["generation"] = {"file": "zh.hepmc"}  # next to the problem file
    problem_file.write_text(yaml.safe_dump(doc), encoding="utf-8")

    outcome = run_candidate(problem_file, [f"{RADIUS}=450.0"], tmp_path / "runs" / "s")

    ((argv, _),) = fake.calls
    assert f"--inputFiles={hepmc}" in argv and not any(a.startswith("--gun") for a in argv)
    generation = outcome.summary["samples"]["gamma"]["stages"]["generation"]  # type: ignore[index]
    assert generation["file"] == str(hepmc)
    assert generation["sha256"] == hashlib.sha256(hepmc.read_bytes()).hexdigest()
    assert outcome.candidate.status == "valid"


def test_a_missing_generation_file_is_a_clean_error_before_any_side_effect(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    doc = yaml.safe_load(problem_file.read_text(encoding="utf-8"))
    doc["samples"]["gamma"]["generation"] = {"file": "gone.hepmc"}
    problem_file.write_text(yaml.safe_dump(doc), encoding="utf-8")
    output = tmp_path / "runs" / "s"
    with pytest.raises(EvaluationContractError, match=r"samples\.gamma\.generation\.file"):
        run_candidate(problem_file, [f"{RADIUS}=450.0"], output)
    assert not output.exists() and fake.calls == []


# --- stage files that the caller supplies ---------------------------------------------------


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"given": 3}, "settings.given must be a str"),
        ({"given": None}, "settings.given must be a str"),
    ],
)
def test_the_settings_of_an_evaluation_are_checked_before_materialization(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    settings: dict[str, Any],
    message: str,
) -> None:
    doc = yaml.safe_load(problem_file.read_text())
    doc["evaluators"]["test.cell_count"]["settings"] |= settings
    problem_file.write_text(yaml.safe_dump(doc))
    with pytest.raises(EvaluationContractError, match=message):
        run_candidate(problem_file, [f"{RADIUS}=450"], tmp_path / "a")
    assert not (tmp_path / "a").exists() and fake.calls == []


def test_an_evaluation_gets_exactly_its_settings(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    doc = yaml.safe_load(problem_file.read_text())
    del doc["evaluators"]["test.cell_count"]["settings"]["random"]
    doc["evaluators"]["test.cell_count"]["settings"]["threshold"] = 1
    problem_file.write_text(yaml.safe_dump(doc))
    with pytest.raises(EvaluationContractError, match="its settings are points, given, random"):
        run_candidate(problem_file, [f"{RADIUS}=450"], tmp_path / "a")


def test_summary_preserves_the_definition_loaded_before_execution(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from k4opt.execution import _work

    definition = load_problem(problem_file).to_dict()
    measure = _work.measure

    def editing(*args: Any) -> Any:
        problem_file.write_text("replaced while evaluating")
        return measure(*args)

    monkeypatch.setattr(_work, "measure", editing)
    outcome = run_candidate(problem_file, [f"{RADIUS}=450"], tmp_path / "a")
    assert outcome.summary["problem"]["definition"] == definition
    assert json.loads(outcome.summary_path.read_text())["problem"]["definition"] == definition


def test_summary_write_failure_is_a_controlled_error(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from k4opt.execution import _publish

    def denied(*args: Any, **kwargs: Any) -> None:
        raise PermissionError("summary is not writable")

    monkeypatch.setattr(_publish, "write_json", denied)
    with pytest.raises(RunError, match="cannot write summary"):
        run_candidate(problem_file, [f"{RADIUS}=450"], tmp_path / "a")
    assert len(fake.calls) == 1
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()


def test_the_candidate_time_counts_the_checks_and_every_task_the_geometry_too(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from k4opt.execution import _drive, _preflight, _session, _work

    class Clock:
        now = 0.0

        def perf_counter(self) -> float:
            return self.now

        def time_ns(self) -> int:  # the files of the tests are stamped with the real one
            return time.time_ns()

    clock = Clock()
    for module in (_drive, _session, _work):
        monkeypatch.setattr(module, "time", clock)
    materialize = GeometrySource.materialize

    def slow_materialize(self: GeometrySource, *args: Any, **kwargs: Any) -> Any:
        clock.now += 100.0
        return materialize(self, *args, **kwargs)

    def check(cls: Any, settings: Any) -> None:
        clock.now += 0.5

    monkeypatch.setattr(GeometrySource, "materialize", slow_materialize)
    monkeypatch.setattr(_preflight, "check", check)
    outcome = run_candidate(problem_file, [f"{RADIUS}=450"], tmp_path / "a")
    assert outcome.summary["elapsed_seconds"] == 100.5
    assert outcome.summary["geometry"]["elapsed_seconds"] == 100.0  # type: ignore[index]


def test_an_unwritable_evaluator_directory_is_no_failure_of_the_candidate(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mkdir = Path.mkdir

    def denied(self: Path, *args: Any, **kwargs: Any) -> None:
        # the evaluator's own directory: that of the attempt it runs as
        if self.parent.name == "attempts" and self.parent.parent.name == "test.cell_count":
            raise PermissionError("evaluator directory is not writable")
        mkdir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", denied)
    # the evaluator was never called: where it was to write cannot be written, which is the run
    # directory's failure. No record says the candidate failed
    with pytest.raises(UnfencedLossError, match="cannot create evaluator directory"):
        run_candidate(problem_file, [f"{RADIUS}=450"], tmp_path / "a")
    assert not (tmp_path / "a" / "summary.json").exists()
