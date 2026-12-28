"""A candidate evaluated for a judging (a study's level below its top, say) is judged by its
criteria: the tasks they read are required, the record names their metrics and its assessment
judges them, it says what it was judged by, and a reader judges it by that alone."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.evaluation import CandidateRejected, EvaluationContractError
from k4opt.execution import EvaluationSession, Rejected, RunOutcome, RunRequest, _stages
from k4opt.problem import CandidateError, Criteria, read_problem
from k4opt.problem.config import objective_of
from k4opt.problem.plan import Judging
from k4opt.record import SUMMARY_NAME, CheckedRecord, RecordError
from tests.support import simulation
from tests.support.evaluators import by_name, candidate_check, cell_count, trade_off
from tests.support.problems import statistics
from tests.unit.execution.session.conftest import BY_CELLS, RADIUS

CELLS = "gamma/test.cell_count/ecal_barrel.mean_hit_cells"
A = "test.trade_off/a"
BY_A = {"evaluator": "test.trade_off", "metric": "a", "direction": "minimize"}


@pytest.fixture
def nested_file(problem_file: Path) -> Path:
    """The problem with a second parameter, the setting ``x`` of ``test.trade_off``, which a
    study (whose top judges by :data:`BY_CELLS`) would tune for each radius by ``a``, a metric
    its top does not judge by; ``test.trade_off`` is invalid below 0.5."""
    doc = yaml.safe_load(problem_file.read_text())
    doc["parameters"]["x"] = {
        "type": "continuous",
        "targets": {"evaluators": {"test.trade_off": "x"}},
    }
    doc["evaluators"]["test.trade_off"] = {"settings": {"invalid_below": 0.5}}
    problem_file.write_text(yaml.safe_dump(doc))
    return problem_file


def below(path: Path, objective: object = None) -> Judging:
    """What a level below the top of a study of the problem ``path`` judges by: ``objective``
    (``a`` by default), without diagnostics."""
    spec = read_problem(path)
    assert BY_CELLS.criteria is not None
    chosen = objective_of(
        spec, BY_A if objective is None else objective, "inner", BY_CELLS.criteria.objectives
    )
    return Judging(Criteria((chosen,)), diagnostics=False)


def evaluate(
    session: EvaluationSession, x: float, output: Path, judging: Judging | None = None
) -> dict[str, Any]:
    outcome = session.evaluate(
        {RADIUS: 450.0, "x": x}, output, statistics(session.spec), judging=judging
    )
    data: dict[str, Any] = json.loads((outcome.run_dir / SUMMARY_NAME).read_text())
    return data


def test_each_judging_requires_names_and_judges_its_own_criteria(
    tmp_path: Path, nested_file: Path, fake: simulation.FakeDdsim
) -> None:
    inner_judging = below(nested_file)
    implementations = by_name(cell_count(), trade_off())
    with EvaluationSession.open(
        nested_file,
        implementations,
        judgings=[BY_CELLS, inner_judging],
    ) as session:
        top = evaluate(session, 0.8, tmp_path / "top")
        inner = evaluate(session, 0.8, tmp_path / "inner", inner_judging)
        for record in (top, inner):
            CheckedRecord.from_summary(session.spec, record)  # each holds up alone
    assert (top["diagnosed"], inner["diagnosed"]) == (True, False)
    assert top["criteria"] == BY_CELLS.criteria.to_dict()  # type: ignore[union-attr]
    assert inner["criteria"] == inner_judging.criteria.to_dict()
    assert [m["label"] for m in top["metrics"]] == [CELLS]
    assert [m["label"] for m in inner["metrics"]] == [A]
    assert [o["metric"] for o in top["assessment"]["objectives"]] == ["ecal_barrel.mean_hit_cells"]
    assert [o["metric"] for o in inner["assessment"]["objectives"]] == ["a"]
    assert "test.trade_off" not in top["required"] and "test.trade_off" in inner["required"]
    assert "gamma/test.cell_count" in top["required"]
    assert "gamma/test.cell_count" not in inner["required"]
    # the top runs every evaluation, a diagnostic too; a level below only what its criteria
    # read: here nothing of the sample, so it simulates nothing
    assert top["evaluations"]["test.trade_off"]["status"] == "valid"
    assert inner["samples"]["gamma"] == {"stages": {}, "evaluations": {}}
    assert list(inner["evaluations"]) == ["test.trade_off"]
    assert len(fake.calls) == 1


def test_a_candidate_only_its_inner_criteria_reject_is_valid_at_the_top(
    tmp_path: Path, nested_file: Path, fake: simulation.FakeDdsim
) -> None:
    inner_judging = below(nested_file)
    implementations = by_name(cell_count(), trade_off())
    with EvaluationSession.open(
        nested_file,
        implementations,
        judgings=[BY_CELLS, inner_judging],
    ) as session:
        top = evaluate(session, 0.2, tmp_path / "top")
        inner = evaluate(session, 0.2, tmp_path / "inner", inner_judging)
    assert top["status"] == "valid"  # test.trade_off is a diagnostic there
    assert [d["task"] for d in top["diagnostics"]] == ["test.trade_off"]
    assert inner["status"] == "invalid" and inner["assessment"]["objectives"] is None


@pytest.mark.parametrize(
    ("change", "says"),
    [
        (lambda r: r.update(diagnosed=False), r"required is|its plan|diagnostics are"),
        (lambda r: r.update(diagnosed="yes"), "diagnosed is 'yes'"),
        (lambda r: r["criteria"]["objectives"][0].update(metric="b"), "does not measure"),
        (lambda r: r["criteria"]["objectives"][0].update(evaluator="none"), "no evaluator"),
        (lambda r: r.pop("criteria"), "it records no criteria"),
    ],
)
def test_a_record_that_says_it_was_judged_otherwise_is_refused(
    tmp_path: Path, nested_file: Path, fake: simulation.FakeDdsim, change: Any, says: str
) -> None:
    with EvaluationSession.open(
        nested_file,
        {"test.cell_count": cell_count(), "test.trade_off": trade_off()},
        judgings=[BY_CELLS],
    ) as session:
        record = evaluate(session, 0.8, tmp_path / "top")
        change(record)
        with pytest.raises(RecordError, match=says):
            CheckedRecord.from_summary(session.spec, record)


def test_a_judging_the_session_was_not_opened_for_is_refused_before_anything_is_created(
    tmp_path: Path, nested_file: Path, fake: simulation.FakeDdsim
) -> None:
    with (
        EvaluationSession.open(
            nested_file,
            {"test.cell_count": cell_count(), "test.trade_off": trade_off()},
            judgings=[BY_CELLS],
        ) as session,
        pytest.raises(CandidateError, match="the session was opened to judge by"),
    ):
        session.evaluate(
            {RADIUS: 450.0, "x": 0.8},
            tmp_path / "a",
            statistics(session.spec),
            judging=below(nested_file),
        )
    assert not (tmp_path / "a").exists() and fake.calls == []


def test_the_diagnostics_of_a_session_are_those_of_a_judging(
    nested_file: Path, fake: simulation.FakeDdsim
) -> None:
    inner_judging = below(nested_file)
    implementations = by_name(cell_count(), trade_off())
    with EvaluationSession.open(
        nested_file,
        implementations,
        judgings=[BY_CELLS, inner_judging],
    ) as session:
        assert session.diagnostics() == ("test.trade_off",)
        # a judging without diagnostics runs none: what its criteria do not read is not run
        assert session.diagnostics(inner_judging) == ()
        assert session.notice() is None  # the level below judges by it
    with EvaluationSession.open(nested_file, implementations, judgings=[BY_CELLS]) as session:
        assert "test.trade_off" in (session.notice() or "")


def test_candidates_of_two_judgings_in_one_evaluation_share_their_stages(
    tmp_path: Path, nested_file: Path, fake: simulation.FakeDdsim
) -> None:
    cells = below(nested_file, "ecal_barrel.mean_hit_cells")  # both levels simulate
    requests = [
        RunRequest(
            {RADIUS: 450.0, "x": 0.8},
            tmp_path / name,
            statistics(nested_file),
            {"name": name},
            judging=judging,
        )
        for name, judging in (("top", None), ("inner", cells))
    ]
    with (
        EvaluationSession.open(
            nested_file,
            {"test.cell_count": cell_count(), "test.trade_off": trade_off()},
            judgings=[BY_CELLS, cells],
        ) as s,
        s.evaluate_each(requests) as evaluations,
    ):
        ended = {request.run["name"]: outcome for request, outcome in evaluations}  # type: ignore[index]
        for outcome in ended.values():
            assert isinstance(outcome, RunOutcome), outcome
            CheckedRecord.from_summary(s.spec, dict(outcome.summary))
    top, inner = (ended[name].summary for name in ("top", "inner"))
    assert len(fake.calls) == 1  # one simulation: the stages do not depend on the judging
    assert inner["samples"]["gamma"]["stages"]["simulation"]["reused"]["record"] == top["id"]
    assert [m["label"] for m in top["metrics"]] == [CELLS]
    assert [m["label"] for m in inner["metrics"]] == [CELLS]
    assert list(top["evaluations"]) == ["test.trade_off"] and inner["evaluations"] == {}


def test_check_and_evaluate_reject_a_candidate_for_the_judgings_that_require_its_rejecter(
    tmp_path: Path, nested_file: Path, fake: simulation.FakeDdsim
) -> None:
    doc = yaml.safe_load(nested_file.read_text())
    doc["parameters"]["x"]["targets"]["evaluators"]["test.candidate_check"] = "x"
    doc["evaluators"]["test.candidate_check"] = {"settings": {"rejects": 0.3}}
    nested_file.write_text(yaml.safe_dump(doc))
    seen = {"evaluator": "test.candidate_check", "metric": "seen"}
    checked = below(nested_file, seen | {"direction": "maximize"})
    candidate = {RADIUS: 450.0, "x": 0.3}
    implementations = by_name(cell_count(), trade_off(), candidate_check())
    with EvaluationSession.open(
        nested_file, implementations, judgings=[BY_CELLS, checked]
    ) as session:
        session.check(
            candidate, statistics(session.spec)
        )  # a diagnostic's rejection decides nothing at the top
        with pytest.raises(CandidateRejected, match=r"cannot measure 0\.3"):
            session.check(candidate, statistics(session.spec), judging=checked)
        rejected = session.evaluate(
            candidate, tmp_path / "inner", statistics(session.spec), judging=checked
        )
        top = session.evaluate(candidate, tmp_path / "top", statistics(session.spec))
    assert isinstance(rejected, Rejected) and not (tmp_path / "inner").exists()
    assert isinstance(top, RunOutcome) and top.candidate.status == "valid"


def test_a_stage_a_judging_does_not_run_is_not_checked_for_its_candidates(
    tmp_path: Path, nested_file: Path, fake: simulation.FakeDdsim, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(context: object, given: object) -> None:
        raise EvaluationContractError("this simulation cannot run")

    inner_judging = below(nested_file)
    implementations = by_name(cell_count(), trade_off())
    with EvaluationSession.open(
        nested_file,
        implementations,
        judgings=[BY_CELLS, inner_judging],
    ) as session:
        # the candidate's simulation would not run: only the problem's own judging runs it
        monkeypatch.setitem(
            _stages._RUNNERS, "simulation", replace(_stages._RUNNERS["simulation"], check=refuse)
        )
        inner = session.evaluate(
            {RADIUS: 450.0, "x": 0.8},
            tmp_path / "inner",
            statistics(session.spec),
            judging=inner_judging,
        )
        assert isinstance(inner, RunOutcome) and inner.candidate.status == "valid"
        with pytest.raises(EvaluationContractError, match="this simulation cannot run"):
            session.evaluate({RADIUS: 450.0, "x": 0.8}, tmp_path / "top", statistics(session.spec))
    assert not (tmp_path / "top").exists()
