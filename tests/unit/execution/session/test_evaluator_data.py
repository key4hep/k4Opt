"""The files the settings of an evaluator name: identified
by content when the session opens, handed to the evaluator, and watched, so that a calibration
changed between two candidates stops the session rather than measure them on two calibrations."""

from __future__ import annotations

import copy
import hashlib
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.evaluation import EvaluationContractError, Evaluator, Events
from k4opt.execution import EvaluationSession, ProvenanceError
from k4opt.record import CheckedRecord, RecordError
from tests.support import simulation
from tests.support.alone import evaluate_in
from tests.support.evaluators import calibrated
from tests.support.problems import statistics
from tests.support.simulation import COLLECTION
from tests.unit.execution.session.conftest import RADIUS

LABEL = "evaluators.test.calibrated.settings"


def with_data(problem_file: Path, data: dict[str, Any]) -> Path:
    doc = yaml.safe_load(problem_file.read_text())
    doc["evaluators"] = {
        "test.calibrated": {
            "stage": "simulation",
            "collections": {"hits": COLLECTION},
            "settings": data,
        }
    }
    problem_file.write_text(yaml.safe_dump(doc))
    return problem_file


@pytest.fixture
def calibration(tmp_path: Path) -> Path:
    path = tmp_path / "data" / "calibration.txt"
    path.parent.mkdir()
    path.write_text("2.0")
    return path


def test_an_evaluator_reads_the_data_the_problem_names_as_the_session_identified_it(
    tmp_path: Path, problem_file: Path, calibration: Path, fake: simulation.FakeDdsim
) -> None:
    problem = with_data(problem_file, {"calibration": "data/calibration.txt"})  # from the root
    with EvaluationSession.open(problem, {"test.calibrated": calibrated()}) as session:
        outcome = evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
        identity = session.identity()
        record = CheckedRecord.from_summary(session.spec, dict(outcome.summary))
    assert outcome.candidate.status == "valid"
    assert [m.value for m in record.measurements.values()] == [6.0]  # 2.0 x a mean of 3 cells
    held = identity["inputs"][f"{LABEL}.calibration"]  # what a resume compares
    assert (held["path"], held["bytes"]) == (str(calibration), 3)


@pytest.mark.parametrize("given", [{"table": "data/calibration.txt"}, {}])
def test_the_metrics_can_depend_on_a_file_whatever_directory_the_run_starts_in(
    tmp_path: Path,
    problem_file: Path,
    calibration: Path,
    fake: simulation.FakeDdsim,
    monkeypatch: pytest.MonkeyPatch,
    given: dict[str, str],
) -> None:
    class PerLine(Evaluator):
        name = "test.calibrated"
        events = Events("simulation", hits="SimCalorimeterHit")
        table: Path = Path("data/calibration.txt")

        def extra_metrics(self) -> dict[str, str]:
            return {f"at_{line}": "1" for line in self.table.read_text().split()}

        def evaluate(self) -> dict[str, float]:
            return dict.fromkeys(self.extra_metrics(), 1.0)

    calibration.write_text("low high")
    problem = with_data(problem_file, given)
    monkeypatch.chdir(tmp_path / "data")
    with EvaluationSession.open(problem, {"test.calibrated": PerLine}) as session:
        outcome = evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
        record = CheckedRecord.from_summary(session.spec, dict(outcome.summary))
    assert {ref.metric for ref in record.measurements} == {"at_low", "at_high"}


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def test_each_evaluation_records_the_data_it_read_by_content(
    tmp_path: Path, problem_file: Path, calibration: Path, fake: simulation.FakeDdsim
) -> None:
    (calibration.parent / "reference.txt").write_text("1")
    problem = with_data(problem_file, {"calibration": str(calibration), "tables": "data"})
    with EvaluationSession.open(problem, {"test.calibrated": calibrated()}) as session:
        outcome = evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    data = outcome.summary["samples"]["gamma"]["evaluations"]["test.calibrated"]["data"]
    assert data == {
        "calibration": {"path": str(calibration), "bytes": 3, "sha256": _sha256("2.0")},
        "tables": {
            "path": str(calibration.parent),
            "files": {
                "calibration.txt": {"bytes": 3, "sha256": _sha256("2.0")},
                "reference.txt": {"bytes": 1, "sha256": _sha256("1")},
            },
        },
    }


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d["calibration"].update(sha256="2.0"), r"calibration\.sha256 must be 64"),
        (lambda d: d["calibration"].update(bytes=-1), r"calibration\.bytes must be a size"),
        (lambda d: d["calibration"].pop("bytes"), r"calibration names no bytes"),
        (lambda d: d["calibration"].pop("sha256"), r"calibration names no sha256"),
        (lambda d: d.update(calibration={"path": d["calibration"]["path"]}), "names no bytes"),
        (lambda d: d.pop("calibration"), r"data names \[\], but the evaluation read"),
        (lambda d: d.update(other=d["calibration"]), r"names \['calibration', 'other'\]"),
        (lambda d: d["calibration"].update(path="calibration.txt"), "is not absolute"),
    ],
)
def test_a_record_without_a_well_formed_identity_of_the_data_read_is_refused(
    tmp_path: Path,
    problem_file: Path,
    calibration: Path,
    fake: simulation.FakeDdsim,
    change: Any,
    message: str,
) -> None:
    problem = with_data(problem_file, {"calibration": str(calibration)})
    with EvaluationSession.open(problem, {"test.calibrated": calibrated()}) as session:
        outcome = evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    summary = copy.deepcopy(dict(outcome.summary))
    change(summary["samples"]["gamma"]["evaluations"]["test.calibrated"]["data"])
    with pytest.raises(RecordError, match=message):
        CheckedRecord.from_summary(session.spec, summary)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda used: used.pop("calibration"), "settings.used lacks the file calibration"),
        (lambda used: used.update(calibration=None), "is None, but the problem gives '/"),
        (lambda used: used.update(calibration="/other.txt"), "is '/other.txt', but the problem"),
    ],
)
def test_a_record_cannot_leave_out_a_file_the_problem_names(
    tmp_path: Path,
    problem_file: Path,
    calibration: Path,
    fake: simulation.FakeDdsim,
    change: Any,
    message: str,
) -> None:
    problem = with_data(problem_file, {"calibration": str(calibration)})
    with EvaluationSession.open(problem, {"test.calibrated": calibrated()}) as session:
        outcome = evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    summary = copy.deepcopy(dict(outcome.summary))
    evaluation = summary["samples"]["gamma"]["evaluations"]["test.calibrated"]
    del evaluation["data"]["calibration"]
    change(evaluation["settings"]["used"])
    with pytest.raises(RecordError, match=message):
        CheckedRecord.from_summary(session.spec, summary)


def test_an_evaluation_that_was_not_called_names_no_data(
    tmp_path: Path, problem_file: Path, calibration: Path, fake: simulation.FakeDdsim
) -> None:
    problem = with_data(problem_file, {"calibration": str(calibration)})
    fake.returncode = 1  # the simulation fails: the evaluation is blocked
    with EvaluationSession.open(problem, {"test.calibrated": calibrated()}) as session:
        outcome = evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    summary = copy.deepcopy(dict(outcome.summary))
    evaluation = summary["samples"]["gamma"]["evaluations"]["test.calibrated"]
    assert evaluation["status"] == "blocked" and evaluation["data"] == {}
    CheckedRecord.from_summary(session.spec, summary)
    evaluation["data"] = {"calibration": {"path": str(calibration), "bytes": 3, "sha256": "0" * 64}}
    with pytest.raises(RecordError, match=r"data names \['calibration'\], but the evaluation"):
        CheckedRecord.from_summary(session.spec, summary)


def test_data_changed_between_two_candidates_stops_the_session(
    tmp_path: Path, problem_file: Path, calibration: Path, fake: simulation.FakeDdsim
) -> None:
    problem = with_data(problem_file, {"calibration": str(calibration)})
    with EvaluationSession.open(problem, {"test.calibrated": calibrated()}) as session:
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
        calibration.write_text("999.0")
        with pytest.raises(ProvenanceError, match=rf"{LABEL}\.calibration: .* changed"):
            evaluate_in(session, {RADIUS: 460.0}, tmp_path / "b", statistics(session.spec))
    assert not (tmp_path / "b" / "summary.json").exists()


def test_a_directory_of_data_is_identified_file_by_file(
    tmp_path: Path, problem_file: Path, calibration: Path, fake: simulation.FakeDdsim
) -> None:
    (calibration.parent / "reference.txt").write_text("1")
    problem = with_data(problem_file, {"calibration": str(calibration), "tables": "data/"})
    with EvaluationSession.open(problem, {"test.calibrated": calibrated()}) as session:
        labels = [label for label in session.identity()["inputs"] if label.startswith(LABEL)]
        assert sorted(labels) == [
            f"{LABEL}.calibration",
            f"{LABEL}.tables/calibration.txt",
            f"{LABEL}.tables/reference.txt",
        ]
        (calibration.parent / "added.txt").write_text("new")
        with pytest.raises(ProvenanceError, match=rf"{LABEL}\.tables/added\.txt appeared"):
            evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))


def test_data_that_is_not_there_is_refused_when_the_session_opens(
    problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    problem = with_data(problem_file, {"calibration": "data/missing.txt"})
    with pytest.raises(EvaluationContractError, match=r"settings\.calibration: .* is no file"):
        EvaluationSession.open(problem, {"test.calibrated": calibrated()})


@pytest.mark.parametrize(
    ("given", "message"),
    [
        ("../outside.txt", r"settings\.calibration must not go up"),
        ("", "calibration must not be blank"),
        (3, "calibration must be a path, got 3"),
        (None, "calibration must be a path, got None"),
        (["x"], "calibration must be a path"),
    ],
)
def test_a_file_is_a_path_of_the_workspace_or_absolute(
    problem_file: Path, given: Any, message: str
) -> None:
    with pytest.raises(EvaluationContractError, match=message):
        EvaluationSession.open(
            with_data(problem_file, {"calibration": given}), {"test.calibrated": calibrated()}
        )


def test_no_parameter_sets_a_file(problem_file: Path, calibration: Path) -> None:
    doc = yaml.safe_load(with_data(problem_file, {}).read_text())
    doc["parameters"]["file"] = {
        "type": "categorical",
        "choices": [str(calibration), "other"],
        "default": "other",
        "targets": {"evaluators": {"test.calibrated": "calibration"}},
    }
    problem_file.write_text(yaml.safe_dump(doc))
    with pytest.raises(EvaluationContractError, match="is a file, which no parameter can set"):
        EvaluationSession.open(problem_file, {"test.calibrated": calibrated()})


def test_a_default_is_relative_to_the_workspace_too(
    tmp_path: Path, problem_file: Path, calibration: Path, fake: simulation.FakeDdsim
) -> None:
    class Default(calibrated()):  # type: ignore[misc]
        calibration: Path = Path("data/calibration.txt")

        def extra_metrics(self) -> Any:
            assert isinstance(self.calibration, Path) and self.tables is None
            return {}

    with EvaluationSession.open(
        with_data(problem_file, {}), {"test.calibrated": Default}
    ) as session:
        outcome = evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
        record = CheckedRecord.from_summary(session.spec, dict(outcome.summary))
        assert f"{LABEL}.calibration" in session.identity()["inputs"]
    assert [m.value for m in record.measurements.values()] == [6.0]
    recorded = outcome.summary["samples"]["gamma"]["evaluations"]["test.calibrated"]
    assert recorded["settings"]["used"] == {"calibration": "data/calibration.txt", "tables": None}
