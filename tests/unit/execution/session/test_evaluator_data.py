"""The files an evaluator reads beyond the stages (its ``data``): named by the problem, identified
by content when the session opens, handed to the evaluator, and watched, so that a calibration
changed between two candidates stops the session rather than measure them on two calibrations."""

from __future__ import annotations

import copy
import hashlib
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.evaluation import EvaluationContractError
from k4opt.execution import EvaluationSession, ProvenanceError
from k4opt.problem import ProblemConfigError, parse_problem
from k4opt.record import CheckedRecord, RecordError
from tests.support import simulation
from tests.support.evaluators import calibrated
from tests.support.problems import statistics
from tests.support.simulation import COLLECTION
from tests.unit.execution.session.conftest import RADIUS

LABEL = "evaluators.test.calibrated.data"


def with_data(problem_file: Path, data: dict[str, Any]) -> Path:
    doc = yaml.safe_load(problem_file.read_text())
    doc["evaluators"] = {
        "test.calibrated": {
            "stage": "simulation",
            "collections": {"hits": COLLECTION},
            "data": data,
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
    with EvaluationSession.open(problem, [calibrated()]) as session:
        outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
        identity = session.identity()
        record = CheckedRecord.from_summary(session.spec, dict(outcome.summary))
    assert outcome.candidate.status == "valid"
    assert [m.value for m in record.measurements.values()] == [6.0]  # 2.0 x a mean of 3 cells
    held = identity["inputs"][f"{LABEL}.calibration"]  # what a resume compares
    assert (held["path"], held["bytes"]) == (str(calibration), 3)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def test_each_evaluation_records_the_data_it_read_by_content(
    tmp_path: Path, problem_file: Path, calibration: Path, fake: simulation.FakeDdsim
) -> None:
    (calibration.parent / "reference.txt").write_text("1")
    problem = with_data(problem_file, {"calibration": str(calibration), "tables": "data"})
    with EvaluationSession.open(problem, [calibrated()]) as session:
        outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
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
    with EvaluationSession.open(problem, [calibrated()]) as session:
        outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    summary = copy.deepcopy(dict(outcome.summary))
    change(summary["samples"]["gamma"]["evaluations"]["test.calibrated"]["data"])
    with pytest.raises(RecordError, match=message):
        CheckedRecord.from_summary(session.spec, summary)


def test_an_evaluation_that_was_not_called_names_no_data(
    tmp_path: Path, problem_file: Path, calibration: Path, fake: simulation.FakeDdsim
) -> None:
    problem = with_data(problem_file, {"calibration": str(calibration)})
    fake.returncode = 1  # the simulation fails: the evaluation is blocked
    with EvaluationSession.open(problem, [calibrated()]) as session:
        outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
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
    with EvaluationSession.open(problem, [calibrated()]) as session:
        session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
        calibration.write_text("999.0")
        with pytest.raises(ProvenanceError, match=rf"{LABEL}\.calibration: .* changed"):
            session.evaluate({RADIUS: 460.0}, tmp_path / "b", statistics(session.spec))
    assert not (tmp_path / "b" / "summary.json").exists()


def test_a_directory_of_data_is_identified_file_by_file(
    tmp_path: Path, problem_file: Path, calibration: Path, fake: simulation.FakeDdsim
) -> None:
    (calibration.parent / "reference.txt").write_text("1")
    problem = with_data(problem_file, {"calibration": str(calibration), "tables": "data/"})
    with EvaluationSession.open(problem, [calibrated()]) as session:
        labels = [label for label in session.identity()["inputs"] if label.startswith(LABEL)]
        assert sorted(labels) == [
            f"{LABEL}.calibration",
            f"{LABEL}.tables/calibration.txt",
            f"{LABEL}.tables/reference.txt",
        ]
        (calibration.parent / "added.txt").write_text("new")
        with pytest.raises(ProvenanceError, match=rf"{LABEL}\.tables/added\.txt appeared"):
            session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))


def test_data_that_is_not_there_is_refused_when_the_session_opens(
    problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    problem = with_data(problem_file, {"calibration": "data/missing.txt"})
    with pytest.raises(EvaluationContractError, match=r"data\.calibration: .* is no file"):
        EvaluationSession.open(problem, [calibrated()])


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"calibration": "../outside.txt"}, "must not go up"),
        ({"calibration": ""}, "must be a non-empty string"),
        ({"cali-bration": "x"}, "must be a name"),
        (["x"], "mapping"),
    ],
)
def test_data_is_a_mapping_of_names_to_paths_of_the_workspace_or_absolute(
    problem_file: Path, data: Any, message: str
) -> None:
    doc = yaml.safe_load(with_data(problem_file, {}).read_text())
    doc["evaluators"]["test.calibrated"]["data"] = data
    with pytest.raises(ProblemConfigError, match=message):
        parse_problem(doc)


def test_data_is_written_back_as_the_problem_gives_it(problem_file: Path) -> None:
    doc = yaml.safe_load(with_data(problem_file, {"calibration": "data/c.txt"}).read_text())
    spec = parse_problem(doc)
    written = spec.to_dict()["evaluators"]["test.calibrated"]  # type: ignore[index]
    assert written["data"] == {"calibration": "data/c.txt"}
