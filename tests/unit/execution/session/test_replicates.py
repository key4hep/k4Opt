"""A replicate of a candidate is the same candidate on other events: every stage's seed another of
the stream the study's seed starts for it, recorded and checked when the record is read. A source
of candidates may give ``WAIT`` when it has none now: the session then waits for a candidate to
end before it asks again."""

from __future__ import annotations

import io
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.cli import main
from k4opt.execution import WAIT, EvaluationSession, RunError, RunRequest, Wait
from k4opt.problem import CandidateError, load_problem, parse_problem
from k4opt.problem.candidate import check_replicate, configure
from k4opt.problem.statistics import REPLICATES, stage_seed
from k4opt.record import SUMMARY_NAME, CheckedRecord, RecordError
from k4opt.record.signature import digest
from tests.support import simulation
from tests.support.evaluators import cell_count
from tests.support.problems import GAMMA, PION, SEED, statistics
from tests.support.studies import evaluation_study
from tests.unit.execution.session.conftest import RADIUS


def seed_of(replicate: int) -> int:
    """The seed of the simulation of ``gamma`` in ``replicate``, of the tests' study seed."""
    return stage_seed(SEED, GAMMA, "simulation", replicate)


def summary(run: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((run / SUMMARY_NAME).read_text())
    return data


def simulated(record: dict[str, Any]) -> dict[str, Any]:
    stage: dict[str, Any] = record["samples"]["gamma"]["stages"]["simulation"]
    return stage


def seeds(fake: simulation.FakeDdsim) -> list[int]:
    """The seed of each ddsim call."""
    return [
        int(argument.partition("=")[2])
        for argv, _ in fake.calls
        for argument in argv
        if argument.startswith("--random.seed=")
    ]


# --- the seeds of a replicate -------------------------------------------------------------------


def test_no_two_replicates_of_a_stage_share_their_seed() -> None:
    # the stride has an inverse modulo the prime: each replicate's seed is its own
    many = range(200_000)
    assert len({seed_of(replicate) for replicate in many}) == len(many)
    last = REPLICATES - 1  # the seed of replicate 0 comes back only after every other one
    assert seed_of(last) != seed_of(0) and 1 <= seed_of(last) < 2**31


def test_each_replicate_derives_one_seed_alike_everywhere() -> None:
    derived = [seed_of(replicate) for replicate in (0, 1, 2, 3)]
    assert len(set(derived)) == 4
    assert all(1 <= seed < 2**31 for seed in derived)  # what ddsim and Gaudi take, never 0
    assert derived == [seed_of(replicate) for replicate in (0, 1, 2, 3)]
    # another study seed, sample or stage: another stream
    assert stage_seed(SEED + 1, GAMMA, "simulation") != derived[0]
    assert stage_seed(SEED, PION, "simulation") != derived[0]
    assert stage_seed(SEED, GAMMA, "reconstruction") != derived[0]


def test_a_replicate_changes_the_seeds_and_nothing_else(problem_file: Path) -> None:
    spec = load_problem(problem_file)
    values = {RADIUS: 450.0}
    problem, other = (
        configure(spec, values, statistics(spec)),
        configure(spec, values, statistics(spec), replicate=2),
    )
    stages, again = problem.samples["gamma"].stages, other.samples["gamma"].stages
    assert stages["simulation"].seed == seed_of(0)
    assert again["simulation"].seed == seed_of(2)
    assert stages["simulation"].events == again["simulation"].events  # the events: as many
    assert {name: s.to_dict() for name, s in stages.items() if name != "simulation"} == {
        name: s.to_dict() for name, s in again.items() if name != "simulation"
    }
    assert (other.geometry, other.evaluators) == (problem.geometry, problem.evaluators)


@pytest.mark.parametrize("replicate", [-1, True, 1.0, "1", 2**31 - 1])
def test_a_replicate_is_an_integer_below_the_prime(problem_file: Path, replicate: object) -> None:
    with pytest.raises(CandidateError, match=r"replicate must be an integer from 0 to 2147483646"):
        check_replicate(load_problem(problem_file), replicate)


def test_a_problem_that_makes_no_events_from_a_seed_has_no_replicate() -> None:
    # it measures the geometry alone: another replicate would be the candidate itself
    spec = parse_problem(
        {
            "schema_version": "k4opt.problem/v1alpha1",
            "geometry": "FCCee/CLD/compact/CLD_o2_v09/CLD_o2_v09.xml",
            "parameters": {
                "cell": {
                    "type": "continuous",
                    "unit": "mm",
                    "targets": {"geometry": "ECal_cell_size"},
                }
            },
            "evaluators": {"ecal.channels": {}},
        }
    )
    assert check_replicate(spec, 0) == 0
    with pytest.raises(CandidateError, match="the problem makes no events"):
        check_replicate(spec, 1)


def from_file(tmp_path: Path, problem_file: Path) -> None:
    """Have the sample of the problem read its events from a file generated elsewhere."""
    doc = yaml.safe_load(problem_file.read_text())
    events = tmp_path / "zh.hepmc"
    events.write_text("HepMC::Version 3\n")
    doc["samples"]["gamma"]["generation"] = {"file": str(events)}
    problem_file.write_text(yaml.safe_dump(doc))


def test_the_replicates_of_a_generation_file_read_events_of_their_own(
    tmp_path: Path, problem_file: Path
) -> None:
    from_file(tmp_path, problem_file)
    spec = load_problem(problem_file)
    given = statistics(spec)
    count = given.events["gamma"]
    made = [
        configure(spec, {RADIUS: 450.0}, given, replicate).samples["gamma"].stages["simulation"]
        for replicate in range(3)
    ]
    assert [stage.first_event for stage in made] == [None, count, 2 * count]
    assert [stage.events for stage in made] == [count] * 3
    assert len({stage.seed for stage in made}) == 3
    assert "first_event" not in made[0].to_dict()  # as every other simulation from the start
    assert made[1].to_dict()["first_event"] == count


# --- a replicate evaluated and recorded ---------------------------------------------------------


def test_a_replicate_runs_records_and_reads_back_with_its_own_seeds(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        first = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
        other = session.evaluate(
            {RADIUS: 450.0}, tmp_path / "b", statistics(session.spec), replicate=1
        )
        again = session.evaluate(
            {RADIUS: 450.0}, tmp_path / "c", statistics(session.spec), replicate=1
        )
        for outcome in (first, other, again):
            CheckedRecord.from_summary(session.spec, summary(outcome.run_dir))  # each holds up
    assert seeds(fake) == [seed_of(0), seed_of(1)]  # c reused b's events, not a's
    assert [summary(tmp_path / name)["replicate"] for name in "abc"] == [0, 1, 1]
    made, replicated = simulated(summary(tmp_path / "a")), simulated(summary(tmp_path / "b"))
    assert replicated["definition"]["seed"] == seed_of(1)
    assert replicated["signature"]["sha256"] != made["signature"]["sha256"]
    assert simulated(summary(tmp_path / "c"))["reused"]["record"] == other.summary["id"]


@pytest.mark.parametrize("replicate", [0, 2, None, "1"])
def test_a_record_whose_replicate_is_not_its_seeds_is_refused(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim, replicate: object
) -> None:
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        outcome = session.evaluate(
            {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec), replicate=1
        )
        data = summary(outcome.run_dir)
        data["replicate"] = replicate
        with pytest.raises(RecordError, match=r"definition|replicate must be an integer"):
            CheckedRecord.from_summary(session.spec, data)


def test_a_record_whose_seed_is_resigned_to_another_replicate_is_refused(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        outcome = session.evaluate(
            {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec), replicate=1
        )
        data = summary(outcome.run_dir)
        stage = simulated(data)
        stage["definition"]["seed"] = seed_of(2)  # the stage and its signature agree
        stage["signature"]["document"]["definition"]["seed"] = seed_of(2)
        stage["signature"]["sha256"] = digest(stage["signature"]["document"])
        with pytest.raises(RecordError, match="definition"):  # but not with the record's replicate
            CheckedRecord.from_summary(session.spec, data)


def test_a_replicate_with_a_supplied_stage_is_refused_before_anything_is_created(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    events = tmp_path / "earlier.edm4hep.root"
    events.write_bytes(b"fake")
    inputs = {"gamma/simulation": events}
    with (
        EvaluationSession.open(
            problem_file, {"test.cell_count": cell_count()}, inputs=inputs
        ) as session,
        pytest.raises(CandidateError, match="gamma/simulation are supplied"),
    ):
        session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec), replicate=1)
    assert not (tmp_path / "a").exists() and fake.calls == []


def test_a_record_of_a_supplied_stage_that_claims_a_replicate_is_refused(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    # a record of what a session refuses to make: another seed would not make the supplied
    # events anew, so a reader refuses it by the same rule, though every stage still agrees
    events = tmp_path / "earlier.edm4hep.root"
    events.write_bytes(b"fake")
    inputs = {"gamma/simulation": events}
    with EvaluationSession.open(
        problem_file, {"test.cell_count": cell_count()}, inputs=inputs
    ) as session:
        outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
        data = summary(outcome.run_dir)
        CheckedRecord.from_summary(session.spec, data)  # as made, it holds up
        assert "seed" not in simulated(data)["definition"]  # no seed k4opt made it with
        data["replicate"] = 1
        with pytest.raises(RecordError, match=r"replicate 1: the stages gamma/simulation are"):
            CheckedRecord.from_summary(session.spec, data)


def test_k4opt_evaluate_replicate(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    from tests.support.evaluators import CELL_COUNT

    out, err = io.StringIO(), io.StringIO()
    code = main(
        [
            "evaluate",
            str(evaluation_study(problem_file)),
            "--evaluator",
            f"test.cell_count={CELL_COUNT}",
            "--param",
            f"{RADIUS}=450",
            "--replicate",
            "3",
            "--output",
            str(tmp_path / "run"),
        ],
        stdout=out,
        stderr=err,
    )
    assert code == 0, err.getvalue()
    assert summary(tmp_path / "run")["replicate"] == 3
    assert seeds(fake) == [seed_of(3)]


# --- a source of candidates that waits (with workers: tests/unit/execution/test_parallel.py) -----


def test_a_source_that_waits_with_nothing_under_way_is_an_error(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    def source() -> Iterator[RunRequest | Wait]:
        yield WAIT

    with (
        EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session,
        pytest.raises(RunError, match=re.escape("waits for a candidate to end, but none")),
        session.evaluate_each(source()) as evaluations,
    ):
        list(evaluations)
    assert fake.calls == []


def test_a_replicate_of_a_generation_file_runs_records_and_reads_back(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    from_file(tmp_path, problem_file)
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        given = statistics(session.spec)
        for name, replicate in (("a", 0), ("b", 1)):
            session.evaluate({RADIUS: 450.0}, tmp_path / name, given, replicate=replicate)
        spec = session.spec
    skipped = [[a for a in argv if a.startswith("--skipNEvents")] for argv, _ in fake.calls]
    assert skipped == [[], [f"--skipNEvents={given.events['gamma']}"]]
    made, other = simulated(summary(tmp_path / "a")), simulated(summary(tmp_path / "b"))
    assert made["signature"]["sha256"] != other["signature"]["sha256"]
    record = summary(tmp_path / "b")
    CheckedRecord.from_summary(spec, record)
    # a record that claims other events than its replicate's is refused
    simulated(record)["definition"]["first_event"] = 0
    with pytest.raises(RecordError):
        CheckedRecord.from_summary(spec, record)
