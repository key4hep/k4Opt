"""Each stage that ran records its signature: what it was made from, and the SHA-256 of that
document. Equal for stages made from the same things, whatever the candidate or the run
directory; another geometry, seed or option makes another one; a record whose signature is not
what the record itself says is refused."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from k4opt.execution import EvaluationSession
from k4opt.problem import load_problem
from k4opt.problem.statistics import stage_seed
from k4opt.record import CheckedRecord, RecordError
from k4opt.record.read import check_summary
from k4opt.record.signature import digest
from tests.support import simulation
from tests.support.alone import evaluate_in
from tests.support.evaluators import cell_count
from tests.support.problems import EVENTS, GAMMA, SEED, statistics
from tests.unit.execution.session.conftest import RADIUS

SIMULATED = ("samples", "gamma", "stages", "simulation")


def signature(record: dict[str, Any], stage: str = "simulation") -> dict[str, Any]:
    found: dict[str, Any] = record["samples"]["gamma"]["stages"][stage]["signature"]
    return found


def evaluate(session: EvaluationSession, radius: float, output: Path) -> dict[str, Any]:
    outcome = evaluate_in(session, {RADIUS: radius}, output, statistics(session.spec))
    data: dict[str, Any] = json.loads(outcome.summary_path.read_text())
    return data


def test_a_stage_made_from_the_same_things_has_the_same_signature(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        first = evaluate(session, 450.0, tmp_path / "a")
        again = evaluate(session, 450.0, tmp_path / "b")  # another run directory, same values
        other = evaluate(session, 460.0, tmp_path / "c")  # another geometry
    simulated = signature(first)
    assert simulated["sha256"] == digest(simulated["document"])
    assert signature(again) == simulated
    assert signature(other)["sha256"] != simulated["sha256"]
    document, changed = simulated["document"], signature(other)["document"]
    differ = [key for key in document if document[key] != changed[key]]
    assert differ == ["reads"]  # the geometry it read, and nothing else
    assert document["reads"]["geometry"]["fingerprint"] == first["geometry"]["fingerprint"]
    # the gun the simulation fires is a stage too, which makes no file: the simulation reads its
    # signature alone
    gun = signature(first, "generation")["sha256"]
    assert document["reads"]["generation"] == {"signature": gun}
    assert document["definition"] == {
        key: value
        for key, value in first["samples"]["gamma"]["stages"]["simulation"]["definition"].items()
        if key != "timeout"
    }
    ddsim = first["environment"]["observed"]["programs"]["ddsim"]
    # by content: the same program elsewhere makes the same events
    assert document["program"] == (
        None
        if ddsim is None
        else {
            "bytes": ddsim["bytes"],
            "sha256": ddsim["sha256"],
            "interpreter": ddsim["interpreter"],
        }
    )
    assert document["k4opt"] == first["environment"]["observed"]["k4opt_source"]["stages"]
    assert document["software"] == first["environment"]["observed"]["software"]["id"]


@pytest.mark.parametrize(
    ("seed", "events"), [(SEED + 1, EVENTS), (SEED, EVENTS + 1)], ids=["seed", "events"]
)
def test_other_statistics_make_another_signature_and_the_same_ones_the_same(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim, seed: int, events: int
) -> None:
    # what a stage is made with is the study's: its signature follows what it ran with, never
    # which study asked
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        first = evaluate(session, 450.0, tmp_path / "a")
        given = statistics(session.spec, events=events, seed=seed)
        other = evaluate_in(session, {RADIUS: 450.0}, tmp_path / "b", given)
        again = evaluate_in(session, {RADIUS: 460.0}, tmp_path / "c", given)
    made = json.loads(other.summary_path.read_text())
    assert signature(first)["sha256"] != signature(made)["sha256"]
    defined = signature(made)["document"]["definition"]
    assert (defined["seed"], defined["events"]) == (
        stage_seed(seed, GAMMA, "simulation"),
        events,
    )
    # the same statistics, another candidate's geometry: the same definition, other inputs
    later = json.loads(again.summary_path.read_text())
    assert signature(later)["document"]["definition"] == defined


def _resigned(data: dict[str, Any], change: Any) -> None:
    """Change the simulation's signature document with ``change`` and give it the matching
    SHA-256: a signature that holds together, but not with the record."""
    held = signature(data)
    change(held["document"])
    held["sha256"] = digest(held["document"])


@pytest.mark.parametrize(
    ("tamper", "message"),
    [
        (
            lambda data: signature(data).update(sha256="a" * 64),
            "its signature's SHA-256 is not that of its document",
        ),
        (
            lambda data: _resigned(data, lambda d: d["definition"].update(seed=7)),
            "its signature says it was made from other definition than the record does",
        ),
        (
            lambda data: _resigned(data, lambda d: d["reads"]["geometry"].update(fingerprint="x")),
            "its signature says it was made from other reads than the record does",
        ),
        (
            lambda data: _resigned(data, lambda d: d.update(k4opt="0" * 64)),
            "its signature says it was made from other k4opt than the record does",
        ),
        (
            lambda data: data["samples"]["gamma"]["stages"]["simulation"].pop("signature"),
            "stage 'gamma/simulation': signature must be a mapping",
        ),
        (
            lambda data: data["samples"]["gamma"]["stages"]["generation"].pop("signature"),
            "stage 'gamma/generation': signature must be a mapping",
        ),
    ],
)
def test_a_record_whose_signature_is_not_what_it_says_is_refused(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim, tamper: Any, message: str
) -> None:
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        data = evaluate(session, 450.0, tmp_path / "a")
        CheckedRecord.from_summary(session.spec, data)  # as written, it holds up
        tamper(data)
        with pytest.raises(RecordError, match=re.escape(message)):
            CheckedRecord.from_summary(session.spec, data)


def test_a_record_whose_software_is_not_what_its_id_says_is_refused(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        record = evaluate(session, 450.0, tmp_path / "a")
    record["environment"]["observed"]["software"]["variables"] = "0" * 64  # one digest of all
    with pytest.raises(RecordError, match="is not that of its parts"):
        check_summary(load_problem(problem_file), record)
