"""Several measurements of one candidate, evaluated without a session: the stages run once,
whatever number of measurements read them, a failure concerns only what reads it, and each
measurement writes on its own."""

from __future__ import annotations

import copy
import errno
import os
import time
from pathlib import Path
from typing import Any

import pytest

from k4opt import program
from k4opt.errors import EvaluationContractError
from k4opt.execution import _drive, _measure, _work
from k4opt.execution.errors import EnvironmentLossError, InfrastructureLossError
from k4opt.execution.results import Status
from k4opt.execution.spec import Criteria, ProblemSpec
from k4opt.execution.tasks import Judging, Kind, stage_task
from k4opt.record.results import CandidateRecord
from tests.support import evaluate as bridge
from tests.support import simulation
from tests.support.common import accepted
from tests.support.evaluate import evaluate_candidate
from tests.support.measurements import beside, entry, measured, result_of
from tests.support.simulation import events_with
from tests.support.specs import spec_of

CELL = "ecal_cell_size"


@pytest.fixture(autouse=True)
def measurements(tmp_path: Path) -> None:
    """The measurement classes beside the problems of the tests."""
    beside(tmp_path)


READS = {
    "test.cell_count": entry("CellCount", {"events": "gamma"}),
    "test.hit_energy": entry("HitEnergy", {"events": "gamma"}),
    "test.trade_off": entry("TradeOff", given={"x": 2.0}),
    "test.reader": entry("Reader", {"events": "gamma"}),
}


def problem(doc: dict[str, Any], *bindings: str, **entries: dict[str, Any]) -> ProblemSpec:
    """``doc`` measured by ``bindings`` (:data:`READS`) and ``entries``; without a sample if none
    reads one."""
    doc = copy.deepcopy(doc)
    doc["evaluators"] = {name: READS[name] for name in bindings} | entries
    if not {"test.cell_count", "test.hit_energy", "test.reader"} & set(bindings):
        del doc["samples"]
    return spec_of(doc)


@pytest.fixture
def geometry(tmp_path: Path) -> Path:
    path = tmp_path / "compact.xml"
    path.write_text("<lccdd/>", encoding="utf-8")
    return path


@pytest.fixture
def runs(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Each ddsim run, by its command."""
    fake = simulation.install(monkeypatch, events_with([1, 1, 2, 3], [4, 5], [6, 7, 8, 9]))
    return fake.calls  # type: ignore[return-value]


def evaluate(spec: ProblemSpec, tmp_path: Path, geometry: Path) -> CandidateRecord:
    return evaluate_candidate(
        spec,
        {CELL: 6},
        judging=Judging(Criteria(spec.bindings)),
        inputs={"geometry": geometry},
        workdir=tmp_path / "run",
        directory=tmp_path,
    )


def test_two_simulation_readers_share_one_ddsim_run(
    doc: dict[str, Any], tmp_path: Path, geometry: Path, runs: list[Any]
) -> None:
    spec = problem(doc, "test.cell_count", "test.hit_energy")
    candidate = evaluate(spec, tmp_path, geometry)
    assert len(runs) == 1 and candidate.status is Status.VALID
    events = accepted(tmp_path / "run", "samples/gamma/simulation") / "events.edm4hep.root"
    for record in candidate.records:
        (item,) = record.request.roles["events"]
        assert item.artifacts["simulation"].path == events
    assert measured(candidate, "test.cell_count", tmp_path / "run") == {"cells": 3.0}
    assert measured(candidate, "test.hit_energy", tmp_path / "run") == {
        "energy": pytest.approx(10 / 3)  # 1 GeV per hit: 4, 2, 4
    }
    # the geometry given, its task made none
    assert sorted(p.name for p in (tmp_path / "run").iterdir()) == [
        "evaluators",
        "geometry",
        "samples",
    ]


def test_a_measurement_that_reads_no_stage_runs_no_simulation(
    doc: dict[str, Any], tmp_path: Path, geometry: Path, runs: list[Any]
) -> None:
    spec = problem(doc, "test.trade_off")
    candidate = evaluate(spec, tmp_path, geometry)
    assert runs == [] and candidate.status is Status.VALID
    assert measured(candidate, "test.trade_off", tmp_path / "run") == {"a": 2.0, "b": 0.5}


def test_an_independent_measurement_keeps_its_result_when_the_simulation_fails(
    doc: dict[str, Any], tmp_path: Path, geometry: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch, returncode=2, stderr="G4Exception")
    candidate = evaluate(problem(doc, "test.cell_count", "test.trade_off"), tmp_path, geometry)
    statuses = {label: r.result.status for label, r in candidate.evaluations.items()}
    assert statuses == {"test.cell_count": "blocked", "test.trade_off": "valid"}
    assert candidate.status is Status.FAILED


@pytest.mark.parametrize(
    ("given", "status", "message"),
    [
        ({"x": 2.0}, "valid", None),
        ({"x": 2.0, "invalid_below": 3.0}, "invalid", "x = 2.0 is below invalid_below"),
        ({"x": 2.0, "failed_below": 3.0}, "failed", "ValueError: x = 2.0 is below failed_below"),
    ],
)
def test_the_candidate_status_follows_its_measurements(
    doc: dict[str, Any],
    tmp_path: Path,
    geometry: Path,
    runs: list[Any],
    given: dict[str, float],
    status: str,
    message: str | None,
) -> None:
    spec = problem(doc, **{"test.trade_off": entry("TradeOff", given=given)})
    candidate = evaluate(spec, tmp_path, geometry)
    result = candidate.record("test.trade_off").result
    assert (candidate.status, result.status) == (status, status)
    assert (result.message or "").startswith(message or "")


def test_each_measurement_writes_and_names_its_files_on_its_own(
    doc: dict[str, Any], tmp_path: Path, geometry: Path, runs: list[Any]
) -> None:
    spec = problem(doc, "test.cell_count", "test.hit_energy")
    candidate = evaluate(spec, tmp_path, geometry)
    for record in candidate.records:
        assert record.request.workdir is not None
        binding = record.request.workdir.parents[1].name
        assert record.request.workdir.parents[1] == tmp_path / "run" / "evaluators" / binding
        assert record.result.artifacts["result"].name == "result.json"


def test_one_evaluation_may_fill_two_inputs_and_is_made_once(
    doc: dict[str, Any], tmp_path: Path, geometry: Path, runs: list[Any]
) -> None:
    read = [("test.trade_off", {"metric": "a", "unit": "mm"})]
    total = entry("Sum", {"values": read * 2})
    spec = problem(doc, "test.trade_off", total=total)
    candidate = evaluate(spec, tmp_path, geometry)
    assert candidate.status is Status.VALID
    assert measured(candidate, "total", tmp_path / "run") == {"total": 4.0}
    # the evaluation read once, whatever number of places read it
    assert [item.label for item in candidate.record("total").request.roles["values"]] == [
        "test.trade_off"
    ]


def test_a_measurement_of_a_failed_simulation_is_blocked_and_not_called(
    doc: dict[str, Any], tmp_path: Path, geometry: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch, returncode=2)
    called: list[Any] = []
    execute = program.execute

    def counted(argv: list[str], **kwargs: Any) -> Any:
        called.append(argv)
        return execute(argv, **kwargs)

    monkeypatch.setattr(program, "execute", counted)
    candidate = evaluate(problem(doc, "test.cell_count"), tmp_path, geometry)
    (record,) = candidate.records
    assert record.result.status == "blocked" and record.elapsed_seconds is None
    assert len(fake.calls) == 1


def test_each_measurement_is_given_the_files_of_the_stage_it_reads_and_no_others(
    doc: dict[str, Any], tmp_path: Path, geometry: Path, runs: list[Any]
) -> None:
    spec = problem(doc, "test.reader", "test.trade_off")
    candidate = evaluate(spec, tmp_path, geometry)
    needs = {
        task.id.name: [need.label for need in task.needs]
        for task in candidate.plan.of(Kind.EVALUATOR)
    }
    assert needs == {
        "test.reader": ["geometry", "gamma/simulation"],
        "test.trade_off": ["geometry"],
    }
    request = candidate.record("test.reader").request
    (item,) = request.roles["events"]
    assert list(item.artifacts) == ["simulation"]  # not the generation it was made from
    assert candidate.record("test.trade_off").request.roles == {}
    assert request.workdir is not None
    mine = result_of(candidate, "test.reader", tmp_path / "run")["files"]["mine"]
    assert (request.workdir / mine).read_text() == "events.edm4hep.root"


class Clock:
    """A ``time`` module whose ``perf_counter`` only moves when told to, or slept."""

    def __init__(self) -> None:
        self.now = 0.0

    def perf_counter(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def time_ns(self) -> int:  # the files of the tests are stamped with the real one
        return time.time_ns()


def test_every_second_is_counted_once(
    doc: dict[str, Any], tmp_path: Path, geometry: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = Clock()
    for module in (_drive, _work, bridge):
        monkeypatch.setattr(module, "time", clock)
    monkeypatch.setattr(time, "sleep", clock.sleep)  # of the measurements: 0.5 s checks, 1 s
    simulation.install(monkeypatch)
    fake = program.execute

    def slow_ddsim(argv: list[str], **kwargs: Any) -> Any:
        clock.now += 10.0
        return fake(argv, **kwargs)

    monkeypatch.setattr(program, "execute", slow_ddsim)
    slow = entry("Slow", {"events": "gamma"})
    spec = problem(doc, "test.cell_count", one=slow, two=slow)
    candidate = evaluate(spec, tmp_path, geometry)
    assert candidate.status is Status.VALID
    assert candidate.results[stage_task("simulation", "gamma")].elapsed_seconds == 10.0
    seconds = {label: record.elapsed_seconds for label, record in candidate.evaluations.items()}
    # the call makes the instance too, which checks its settings again
    assert seconds == {"test.cell_count": 0.0, "one": 1.5, "two": 1.5}
    assert candidate.elapsed_seconds == 14.0  # with the two checks before anything ran


def test_a_measurement_that_keeps_values_on_its_class_stops_the_study(
    doc: dict[str, Any], tmp_path: Path, geometry: Path
) -> None:
    spec = problem(doc, pooled=entry("Pooled", given={"x": 2.0}))
    with pytest.raises(EvaluationContractError, match=r"Pooled: Pooled\._pool changed as it"):
        evaluate(spec, tmp_path, geometry)


@pytest.mark.parametrize("made", ["table", "file", "directory"])
def test_a_measurement_that_makes_k4opt_s_result_json_stops_the_study(
    doc: dict[str, Any], tmp_path: Path, geometry: Path, made: str
) -> None:
    spec = problem(doc, clobbers=entry("Clobbers", given={"made": made}))
    with pytest.raises(EvaluationContractError, match=r"Clobbers: result\.json is k4opt's own"):
        evaluate(spec, tmp_path, geometry)


def test_a_measurement_that_removes_its_workdir_stops_the_study(
    doc: dict[str, Any], tmp_path: Path, geometry: Path
) -> None:
    with pytest.raises(EvaluationContractError, match=r"result\.json cannot be written: No such"):
        evaluate(problem(doc, leaves=entry("Leaves")), tmp_path, geometry)


def test_a_result_that_cannot_be_read_fails_the_measurement_that_reads_it(
    doc: dict[str, Any], tmp_path: Path, geometry: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = _measure.measure

    def broken(cls: Any, *args: Any) -> Any:  # a result.json cut short as it was written
        result = real(cls, *args)
        if cls.__name__ == "TradeOff":
            result.artifacts["result"].write_text("{")
        return result

    monkeypatch.setattr(_work, "measure", broken)
    total = entry("Sum", {"values": [("test.trade_off", {"metric": "a", "unit": "mm"})]})
    candidate = evaluate(problem(doc, "test.trade_off", total=total), tmp_path, geometry)
    result = candidate.record("total").result
    assert result.status == "failed"
    assert (result.message or "").startswith("the result of test.trade_off is no JSON")


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (OSError(errno.EIO, "Input/output error"), "Input/output error"),
        (PermissionError(errno.EACCES, "Permission denied"), "Permission denied"),  # a token went
        (FileNotFoundError(errno.ENOENT, "No such file"), "not there where it was read"),
        (None, "other bytes than its task made"),  # changed as it was read
    ],
)
def test_a_result_the_filesystem_fails_as_it_is_read_loses_the_attempt(
    doc: dict[str, Any],
    tmp_path: Path,
    geometry: Path,
    monkeypatch: pytest.MonkeyPatch,
    error: OSError | None,
    message: str,
) -> None:
    real = Path.read_text

    def failing(path: Path, *args: Any, **kwargs: Any) -> str:
        if path.name == "result.json" and "test.trade_off" in path.parts:
            if error is not None:
                raise error
            path.write_text("{")
            return "{"
        return real(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", failing)
    total = entry("Sum", {"values": [("test.trade_off", {"metric": "a", "unit": "mm"})]})
    with pytest.raises(InfrastructureLossError, match=message):
        evaluate(problem(doc, "test.trade_off", total=total), tmp_path, geometry)


@pytest.mark.parametrize("code", [errno.EROFS, errno.EACCES])
def test_a_result_the_filesystem_cannot_take_loses_the_attempt(
    doc: dict[str, Any], tmp_path: Path, geometry: Path, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    real = Path.open

    def failing(path: Path, *args: Any, **kwargs: Any) -> Any:
        if path.name == "result.json" and args[:1] == ("x",):
            raise OSError(code, os.strerror(code), str(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", failing)
    with pytest.raises(InfrastructureLossError, match=f"cannot be written: {os.strerror(code)}"):
        evaluate(problem(doc, "test.trade_off"), tmp_path, geometry)


@pytest.mark.parametrize("verdict", ["invalid", "inconclusive"])
def test_a_verdict_a_measurement_made_of_a_reader_the_filesystem_failed_loses_the_attempt(
    doc: dict[str, Any],
    tmp_path: Path,
    geometry: Path,
    monkeypatch: pytest.MonkeyPatch,
    verdict: str,
) -> None:
    # the class catches the reader's error and says invalid or inconclusive: a disk that failed
    # the reader is no verdict all the same; a file the reader cannot read is
    from k4opt import edm4hep
    from k4opt.execution import _stages

    simulation.install(monkeypatch)
    monkeypatch.setattr(_stages, "count_events", lambda path: 3)  # k4opt's own look passes
    doc = copy.deepcopy(doc)
    doc["evaluators"] = {"cautious": entry("Cautious", {"events": "gamma"}, {"verdict": verdict})}
    spec = spec_of(doc)
    for run in "ab":
        (tmp_path / run).mkdir()
        beside(tmp_path / run)

    def reader(error: Exception) -> Any:
        def frames(path: Path) -> Any:
            raise error

        return frames

    monkeypatch.setattr(edm4hep, "_frames", reader(OSError(errno.EIO, "Input/output error")))
    with pytest.raises(InfrastructureLossError, match="Input/output error"):
        evaluate(spec, tmp_path / "a", geometry)
    monkeypatch.setattr(edm4hep, "_frames", reader(RuntimeError("bad basket")))
    found = evaluate(spec, tmp_path / "b", geometry).record("cautious").result
    if verdict == "invalid":
        assert found.status == "invalid" and "bad basket" in (found.message or "")
    else:
        assert found.status == "valid"


def test_a_reader_that_fails_to_load_fails_only_where_it_reads(
    doc: dict[str, Any], tmp_path: Path, geometry: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # a podio whose Python part does not match its library raises as it is imported, not only
    # ImportError: the measurement is prepared all the same, and its reading loses the attempt
    # to the environment, never fails the candidate
    import importlib.abc
    import sys

    from k4opt import edm4hep
    from k4opt.execution import _stages
    from tests.support.measured import CellCount

    reader = edm4hep._frames
    simulation.install(monkeypatch)
    monkeypatch.setattr(edm4hep, "_frames", reader)
    monkeypatch.setattr(_stages, "count_events", lambda path: 3)  # k4opt's own look passes

    class Broken(importlib.abc.MetaPathFinder):
        def find_spec(self, name: str, *args: object) -> None:
            if name == "podio.reading":
                raise AttributeError("podio has no attribute 'LinkCollection'")

    monkeypatch.delitem(sys.modules, "podio.reading", raising=False)
    monkeypatch.setattr(sys, "meta_path", [Broken(), *sys.meta_path])
    _measure.prepare(CellCount)
    with pytest.raises(EnvironmentLossError, match="AttributeError: podio has no attribute"):
        evaluate(problem(doc, "test.cell_count"), tmp_path, geometry)
