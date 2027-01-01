"""Several measurements, several samples and measurements of measurements of one candidate."""

from __future__ import annotations

import copy
import json
import math
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt import program
from k4opt.event_files import EventFile
from k4opt.execution import EvaluationSession, RunError, RunOutcome
from k4opt.execution.tasks import Judging, Kind, TaskId
from k4opt.problem import Criteria
from k4opt.record import SUMMARY_NAME, CheckedRecord, RecordError
from tests.support import simulation, stack
from tests.support.alone import evaluate_in
from tests.support.common import accepted, counted_hashes, scientific
from tests.support.geometry import MINI_COMPACT
from tests.support.measurements import entry, measured
from tests.support.problems import statistics
from tests.support.simulation import events_with
from tests.unit.execution.session.conftest import (
    CELLS,
    EACH_SAMPLE,
    ECHO,
    ENERGY,
    PION_CELLS,
    RADIUS,
    SIGNIFICANT,
    YIELDS,
    change,
    combined,
    declare,
    particle,
    run_candidate,
    two_samples,
)

# --- several measurements of one candidate ------------------------------------------------


def test_several_measurements_measure_on_one_simulation(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    declare(problem_file, ["test.cell_count", "test.hit_energy"], [CELLS, ENERGY])
    output = tmp_path / "a"
    outcome = run_candidate(problem_file, [f"{RADIUS}=450"], output)
    assert outcome.candidate.status == "valid"
    assert len(fake.calls) == 1  # one simulation for both
    assert sorted(p.name for p in output.iterdir()) == [
        "evaluators",
        "geometry",
        "samples",
        SUMMARY_NAME,
    ]
    assert sorted(p.name for p in (output / "evaluators").iterdir()) == [
        "test.cell_count",
        "test.hit_energy",
    ]
    summary = json.loads((output / SUMMARY_NAME).read_text())
    assert list(summary["evaluations"]) == ["test.cell_count", "test.hit_energy"]
    assert measured(outcome, "test.hit_energy") == {"energy": pytest.approx(10 / 3)}  # 4, 2, 4 hits
    assert list(summary["samples"]["gamma"]["stages"]) == ["generation", "simulation"]


def test_two_bindings_of_one_class_are_recorded(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    doc = yaml.safe_load(problem_file.read_text())
    doc["evaluators"]["cells_again"] = doc["evaluators"]["test.cell_count"]
    problem_file.write_text(yaml.safe_dump(doc, sort_keys=False))  # in this order
    output = tmp_path / "a"
    run_candidate(problem_file, [f"{RADIUS}=450"], output)
    assert len(fake.calls) == 1
    summary = json.loads((output / SUMMARY_NAME).read_text())
    assert list(summary["evaluations"]) == ["test.cell_count", "cells_again"]
    assert (
        summary["implementations"]["cells_again"] == summary["implementations"]["test.cell_count"]
    )


def test_a_failed_simulation_keeps_the_result_of_a_measurement_that_needs_none(
    tmp_path: Path, problem_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch, returncode=2, stderr="G4Exception: bad volume")
    declare(problem_file, ["test.cell_count", "test.parameter_echo"], [CELLS, ECHO])
    output = tmp_path / "a"
    outcome = run_candidate(problem_file, [f"{RADIUS}=450"], output)
    assert (outcome.candidate.message or "").startswith("gamma/simulation failed: ddsim exited")
    summary = json.loads((output / SUMMARY_NAME).read_text())
    assert summary["status"] == "failed"
    cells, echo = (
        summary["evaluations"]["test.cell_count"],
        summary["evaluations"]["test.parameter_echo"],
    )
    assert (cells["status"], cells["elapsed_seconds"], cells["workdir"]) == ("blocked", None, None)
    assert echo["status"] == "valid"
    assert measured(outcome, "test.parameter_echo") == {"radius": 450.0}
    assert cells["artifacts"] == {}  # what was not measured is missing, not made up


def test_the_summary_is_the_same_for_the_same_candidate(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    declare(
        problem_file,
        ["test.cell_count", "test.hit_energy", "test.parameter_echo"],
        [CELLS, ENERGY, ECHO],
    )
    first = run_candidate(problem_file, [f"{RADIUS}=450"], tmp_path / "a")
    second = run_candidate(problem_file, [f"{RADIUS}=450"], tmp_path / "b")

    def normalized(outcome: RunOutcome) -> str:
        """The summary as written, without its directory, its times, peak memory and own id."""
        return json.dumps(scientific(json.loads(outcome.summary_path.read_text())))  # key order

    assert normalized(first) == normalized(second)
    assert first.summary["id"] != second.summary["id"]  # two records, each its own identity


def test_a_misspelled_collection_fails_the_measurement(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    doc = yaml.safe_load(problem_file.read_text())
    wrong = {"hits": "InnerTrackerBarelCollection"}
    doc["evaluators"]["test.cell_count"] = entry("CellCount", {"events": "gamma"}, given=wrong)
    problem_file.write_text(yaml.safe_dump(doc))
    outcome = run_candidate(problem_file, [f"{RADIUS}=450"], tmp_path / "a")
    assert outcome.candidate.status == "failed" and len(fake.calls) == 1
    summary = json.loads((tmp_path / "a" / SUMMARY_NAME).read_text())
    (evaluation,) = summary["evaluations"].values()
    assert evaluation["status"] == "failed"
    assert "InnerTrackerBarelCollection" in evaluation["message"]


# --- several samples: each simulated once, on one geometry ---------------------------------


def test_each_sample_is_simulated_once_on_the_one_geometry_and_measured_on_its_own(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim, guard: list[str]
) -> None:
    two_samples(problem_file)
    session = EvaluationSession.open(problem_file, judgings=[EACH_SAMPLE])
    outcome = evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    assert guard == ["discover", "materialize"]  # one geometry for both
    assert [particle(argv) for argv, _ in fake.calls] == ["gamma", "pi-"]
    compact = str(accepted(tmp_path / "a", "geometry") / MINI_COMPACT)
    assert all(f"--compactFile={compact}" in argv for argv, _ in fake.calls)
    for sample in ("gamma", "pion"):  # each sample's stages in a directory of its own
        assert sorted(p.name for p in (tmp_path / "a" / "samples" / sample).iterdir()) == [
            "simulation"
        ]
    record = outcome.candidate
    assert record.status == "valid"
    assert sorted(record.evaluations) == [PION_CELLS, "test.cell_count"]
    gamma, pion = record.record("test.cell_count"), record.record(PION_CELLS)
    assert gamma.request.roles["events"][0].label == "gamma/simulation"
    assert pion.request.roles["events"][0].label == "pion/simulation"
    assert list(outcome.summary["samples"]) == ["gamma", "pion"]  # type: ignore[call-overload]
    assert outcome.events == {"gamma": (3, 3), "pion": (3, 3)}
    CheckedRecord.from_summary(session.spec, json.loads(outcome.summary_path.read_text()))


def pions_crash(monkeypatch: pytest.MonkeyPatch, crashing: str = "pi-") -> None:
    fake = simulation.install(monkeypatch, events_with([1, 1, 2, 3], [4, 5], [6, 7, 8, 9]))

    def crash(argv: list[str], **kwargs: Any) -> Any:
        code = fake(argv, **kwargs)
        return 2 if particle(argv) == crashing else code

    monkeypatch.setattr(program, "execute", crash)


def test_a_sample_whose_simulation_fails_blocks_only_what_reads_it(
    tmp_path: Path, problem_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pions_crash(monkeypatch)
    doc = two_samples(problem_file)
    doc["evaluators"]["test.parameter_echo"] = entry("Echo")
    problem_file.write_text(yaml.safe_dump(doc))
    judging = Judging(Criteria(("test.cell_count", PION_CELLS, "test.parameter_echo")))
    session = EvaluationSession.open(problem_file, judgings=[judging])
    outcome = evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    record = outcome.candidate
    statuses = {label: r.result.status for label, r in record.evaluations.items()}
    assert statuses == {
        "test.cell_count": "valid",
        PION_CELLS: "blocked",
        "test.parameter_echo": "valid",
    }
    assert record.status == "failed"
    message = record.message or ""
    assert message.startswith("pion/simulation failed: ddsim exited with status 2")
    assert message.endswith(f"; blocked: {PION_CELLS}")
    assert measured(outcome, "test.cell_count") == {"cells": 3.0}
    written = json.loads(outcome.summary_path.read_text())
    assert written["evaluations"][PION_CELLS]["blocked_by"] == ["pion/simulation"]
    assert written["samples"]["gamma"]["stages"]["simulation"]["status"] == "done"
    CheckedRecord.from_summary(session.spec, written)  # and the record holds up


def test_a_file_read_by_two_samples_is_hashed_once_and_named_for_each(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim, monkeypatch: pytest.MonkeyPatch
) -> None:
    hepmc = tmp_path / "zh.hepmc"  # next to the problem file
    hepmc.write_bytes(b"HepMC::Version 3\n")
    doc = yaml.safe_load(problem_file.read_text())
    doc["samples"]["gamma"]["generation"] = {"file": hepmc.name}
    pion = copy.deepcopy(doc["samples"]["gamma"]) | {"simulation": {"executor": "ddsim"}}
    problem_file.write_text(yaml.safe_dump(doc))
    two_samples(problem_file, **pion)
    hashed = counted_hashes(monkeypatch, tmp_path)
    session = EvaluationSession.open(problem_file)
    inputs = session.identity()["inputs"]
    assert list(inputs) == ["samples.gamma.generation.file", "samples.pion.generation.file"]
    assert inputs["samples.gamma.generation.file"] == inputs["samples.pion.generation.file"]
    assert hashed.count(str(hepmc)) == 1  # read once
    outcome = evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    assert [f"--inputFiles={hepmc}" in argv for argv, _ in fake.calls] == [True, True]
    assert outcome.candidate.status == "valid"


def test_a_file_that_changes_while_the_second_sample_runs_leaves_no_record(
    tmp_path: Path, problem_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch, events_with([1], [2], [3]))
    hepmc = tmp_path / "zh.hepmc"
    hepmc.write_bytes(b"HepMC::Version 3\n")
    doc = two_samples(problem_file)
    doc["samples"]["gamma"]["generation"] = {"file": hepmc.name}
    problem_file.write_text(yaml.safe_dump(doc))

    def rewriting(argv: list[str], **kwargs: Any) -> Any:
        if len(fake.calls) == 1:  # the second simulation, of pion, after gamma read the file
            hepmc.write_bytes(b"HepMC::Version 3\nE 1\n")
        return fake(argv, **kwargs)

    monkeypatch.setattr(program, "execute", rewriting)
    session = EvaluationSession.open(problem_file)
    with pytest.raises(RunError, match=r"samples\.gamma\.generation\.file: .* changed after"):
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    assert len(fake.calls) == 2
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()
    for sample in ("gamma", "pion"):  # what ran is kept, to look at
        assert (tmp_path / "a" / "samples" / sample / "simulation").is_dir()


def test_samples_with_the_same_events_are_simulated_once(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    doc = yaml.safe_load(problem_file.read_text())
    two_samples(problem_file, **doc["samples"]["gamma"])
    session = EvaluationSession.open(problem_file)
    outcome = evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    assert len(fake.calls) == 1
    assert outcome.candidate.status == "valid"
    samples = outcome.summary["samples"]  # type: ignore[index]
    gamma, pion = (samples[name]["stages"]["simulation"] for name in ("gamma", "pion"))
    assert "reused" not in gamma and "reused" in pion
    assert gamma["signature"]["sha256"] == pion["signature"]["sha256"]


# --- measurements of the results of others -------------------------------------------------


def toy(signal: float, *backgrounds: float) -> float:
    """The toy significance of ``signal`` over the sum of ``backgrounds``."""
    b = sum(backgrounds)
    return math.sqrt(2 * ((signal + b) * math.log1p(signal / b) - signal))


def test_a_measurement_reads_the_results_of_others_by_input(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    combined(problem_file)
    session = EvaluationSession.open(problem_file, judgings=[SIGNIFICANT])
    outcome = evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    record = outcome.candidate
    assert record.status == "valid", record.message
    assert list(record.evaluations) == ["yields.sig", "yields.zz", "yields.ww", "significance"]
    # every event is selected, so each sample is expected as often as its cross section says
    luminosity = 1e3 * 10.8
    expected = toy(*(fb * luminosity for fb in YIELDS.values()))
    assert measured(outcome, "significance") == {"significance": pytest.approx(expected)}
    plan = record.plan[TaskId(Kind.EVALUATOR, "significance")]
    assert [need.label for need in plan.needs] == [
        "geometry",
        "yields.sig",
        "yields.zz",
        "yields.ww",
    ]
    assert plan.directory == "evaluators/significance"
    summary = json.loads(outcome.summary_path.read_text())
    evaluation = summary["evaluations"]["significance"]
    names = ["yields.sig", "yields.zz", "yields.ww"]
    assert evaluation["roles"] == {"selected": names, "generated": names}
    assert evaluation["reads"] == [need.label for need in plan.needs]
    declared = summary["implementations"]["significance"]
    assert declared["class"] == "ToySignificance"
    read = {"many": True, "stage": None, "metrics": {}, "artifacts": ["result"]}
    assert declared["roles"] == {"selected": read, "generated": read}
    CheckedRecord.from_summary(session.spec, summary)


def sums(problem_file: Path) -> None:
    """:func:`combined` with ``total``, which sums ``half`` and ``double``, which both read the
    significance."""
    doc = combined(problem_file)
    read = [("significance", {"metric": "significance"})]
    doc["evaluators"] |= {
        "half": entry("Sum", {"values": read}),
        "double": entry("Sum", {"values": read * 2}),
        "total": entry(
            "Sum", {"values": [("half", {"metric": "total"}), ("double", {"metric": "total"})]}
        ),
    }
    problem_file.write_text(yaml.safe_dump(doc, sort_keys=False))


@pytest.mark.parametrize("workers", ["inline", 2])
def test_measurements_read_measurements_of_the_candidate_to_any_depth(
    tmp_path: Path, problem_file: Path, monkeypatch: pytest.MonkeyPatch, workers: Any
) -> None:
    if workers == "inline":
        simulation.install(monkeypatch)
    else:
        stack.install(monkeypatch)
    sums(problem_file)
    judging = Judging(Criteria(("total",)))
    with EvaluationSession.open(
        problem_file, judgings=[judging], workers=workers, observe="none"
    ) as session:
        outcome = evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    record = outcome.candidate
    assert record.status == "valid", record.message
    significance = measured(outcome, "significance")["significance"]
    assert measured(outcome, "total")["total"] == pytest.approx(3 * significance)
    summary = json.loads(outcome.summary_path.read_text())
    assert summary["evaluations"]["total"]["roles"] == {"values": ["half", "double"]}
    CheckedRecord.from_summary(session.spec, summary)


def test_what_reads_a_blocked_measurement_of_the_candidate_is_blocked(
    tmp_path: Path, problem_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch, returncode=2)
    sums(problem_file)
    session = EvaluationSession.open(problem_file)
    outcome = evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    results = outcome.candidate.evaluations
    assert {results[name].result.status for name in ("significance", "half", "total")} == {
        "blocked"
    }


def test_an_invalid_input_blocks_what_reads_it(
    tmp_path: Path, problem_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pions_crash(monkeypatch, "pi+")  # the ww background
    doc = combined(problem_file)
    doc["evaluators"]["test.parameter_echo"] = entry("Echo")
    problem_file.write_text(yaml.safe_dump(doc, sort_keys=False))
    judging = Judging(Criteria(("significance", "test.parameter_echo")))
    session = EvaluationSession.open(problem_file, judgings=[judging])
    outcome = evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    record = outcome.candidate
    statuses = {label: r.result.status for label, r in record.evaluations.items()}
    assert statuses == {
        "yields.sig": "valid",
        "yields.zz": "valid",
        "yields.ww": "blocked",
        "significance": "blocked",  # never called with a background missing
        "test.parameter_echo": "valid",  # reads neither, so keeps its result
    }
    assert record.results[TaskId(Kind.EVALUATOR, "significance")].blocked_by == (
        TaskId(Kind.STAGE, "simulation", "ww"),
    )
    assert record.status == "failed"
    assert (record.message or "").endswith("; blocked: yields.ww, significance")
    written = json.loads(outcome.summary_path.read_text())
    blocked = written["evaluations"]["significance"]
    assert blocked["message"] == "not run: ww/simulation failed"
    assert blocked["workdir"] is None
    assert not (tmp_path / "a" / "evaluators" / "significance").exists()
    CheckedRecord.from_summary(session.spec, written)


def test_an_empty_background_is_invalid(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    doc = combined(problem_file)
    tight = {"min_energy": "1000 GeV"}  # nothing of the backgrounds is selected
    for name in ("zz", "ww"):
        doc["evaluators"][f"yields.{name}"] = entry("Yields", {"events": name}, given=tight)
    problem_file.write_text(yaml.safe_dump(doc, sort_keys=False))
    session = EvaluationSession.open(problem_file, judgings=[SIGNIFICANT])
    outcome = evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    significance = outcome.candidate.record("significance").result
    assert (significance.status, significance.message) == ("invalid", "no expected background")
    assert outcome.candidate.status == "invalid"
    CheckedRecord.from_summary(session.spec, json.loads(outcome.summary_path.read_text()))


def test_a_record_whose_roles_disagree_with_its_problem_is_refused(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    combined(problem_file)
    session = EvaluationSession.open(problem_file, judgings=[SIGNIFICANT])
    outcome = evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    written = json.loads(outcome.summary_path.read_text())
    roles = "implementations/significance/roles"
    for path, value, message in [
        (
            "evaluations/significance/roles/selected",
            ["yields.zz"],
            "evaluator 'significance': roles {'selected': ['yields.zz'], 'generated': "
            "['yields.sig', 'yields.zz', 'yields.ww']}, but the problem's are",
        ),
        (
            f"{roles}/selected/many",
            "no",
            "implementation of 'significance': roles.selected: many must be True or False, got "
            "'no'",
        ),
        (
            f"{roles}/selected/many",
            False,
            "evaluator 'significance': input 'selected' reads one item, but the problem gives 3",
        ),
        (
            roles,
            None,
            "evaluator 'significance' has no inputs the problem names; remove inputs: from its "
            "entry",
        ),
        (
            "evaluations/yields.sig/artifacts",
            {},
            "evaluator 'yields.sig' returned a valid result without its declared artifact(s) "
            "result",
        ),
    ]:
        tampered = copy.deepcopy(written)
        change(tampered, path, value)
        with pytest.raises(RecordError, match=re.escape(message)):
            CheckedRecord.from_summary(session.spec, tampered)


def test_a_threshold_alone_is_measured_on_events_that_exist_already(
    tmp_path: Path, problem_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # nothing the events come of depends on the candidate: the session opens, every candidate
    # reads the same events, and gets its own threshold
    stack.install(monkeypatch)
    events_file = tmp_path / "earlier.edm4hep.root"
    events_file.write_text(json.dumps({"events": [[1, 2], [3], [4]], "compact": MINI_COMPACT}))
    doc = yaml.safe_load(problem_file.read_text())
    doc["samples"]["gamma"] = {"simulation": {"files": events_file.name}}
    doc["evaluators"] = {"test.yields": entry("Yields", {"events": "gamma"})}
    del doc["evaluators"]["test.yields"]["settings"]["given"]
    thresholds = [json.dumps({"min_energy": f"{each} GeV"}) for each in (1, 2)]
    doc["parameters"] = {
        "threshold": {
            "type": "categorical",
            "choices": thresholds,
            "targets": {"evaluators": {"test.yields": "given"}},
        }
    }
    problem_file.write_text(yaml.safe_dump(doc))
    held = {"gamma": [EventFile(events_file, 3, (Path(MINI_COMPACT).name,))]}
    with EvaluationSession.open(problem_file, event_files=held) as session:
        two = statistics(session.spec, events=2)
        assert two.seed is None
        first, second = (
            evaluate_in(session, {"threshold": given}, tmp_path / name, two)
            for given, name in zip(thresholds, "ab", strict=True)
        )
    # events of 2 hits and 1 hit of 1 GeV each: both pass 1 GeV, one passes 2 GeV
    assert [measured(each, "test.yields")["selected"] for each in (first, second)] == [2, 1]
    for outcome in (first, second):
        assert outcome.candidate.status == "valid"
        stage = outcome.summary["samples"]["gamma"]["stages"]["simulation"]  # type: ignore[index]
        assert stage["events_read"] == 2
        CheckedRecord.from_summary(session.spec, outcome.summary)
    read = first.summary["samples"]["gamma"]["stages"]["simulation"]["files"]  # type: ignore[index]
    assert (read["files[0]"]["path"], read["files[0]"]["events"]) == (str(events_file), [0, 2])
