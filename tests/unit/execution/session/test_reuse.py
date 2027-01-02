"""A stage is not run again when a stage with its signature made its output already, in the session
or in a record it is given: its record then says where the output comes from. A source that
changed or went is not reused; a record that claims a reuse it could not have made is refused."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.execution import EvaluationSession, RunRequest, _baseline, _where
from k4opt.execution.errors import UnexplainedLossError
from k4opt.problem import load_problem
from k4opt.problem.plan import GEOMETRY
from k4opt.record import SUMMARY_NAME, CheckedRecord, RecordError
from tests.support import simulation, stack
from tests.support.alone import evaluate_in
from tests.support.evaluators import cell_count
from tests.support.problems import statistics
from tests.support.software import lcg_view, republish
from tests.support.stack import alive, eventually
from tests.support.tracing import needs_tracing
from tests.unit.execution.session.conftest import BY_CELLS, RADIUS

SIMULATION = "samples/gamma/stages/simulation"


def summary(run: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((run / SUMMARY_NAME).read_text())
    return data


def simulated(record: dict[str, Any]) -> dict[str, Any]:
    stage: dict[str, Any] = record["samples"]["gamma"]["stages"]["simulation"]
    return stage


def test_a_candidate_whose_simulation_was_made_already_reuses_it(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        first = evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
        second = evaluate_in(session, {RADIUS: 450.0}, tmp_path / "b", statistics(session.spec))
        CheckedRecord.from_summary(session.spec, dict(second.summary))  # the record holds up
    assert len(fake.calls) == 1  # one simulation for both
    assert second.candidate.status == "valid"
    made, reused = simulated(summary(tmp_path / "a")), simulated(summary(tmp_path / "b"))
    events = made["outputs"]["events"]
    assert reused["reused"] == {
        "record": first.summary["id"],
        "task": "gamma/simulation",
        "run_dir": "../a",  # of the same session: where it is from b's run directory
        "path": events["path"],
        "bytes": events["bytes"],
        "sha256": events["sha256"],
        "by_footprint": False,  # of this session: no footprint needed
        "ran": made["ran"],  # where a's stage ran: what it found, it found there
    }
    assert reused["signature"] == made["signature"]
    assert reused["outputs"] == {} and reused["logs"] == {}
    assert reused["events_read"] == made["events_read"]
    assert "argv" not in reused  # it ran nothing: the record of a says how the file was made
    assert not (tmp_path / "b" / "samples" / "gamma" / "simulation").exists()
    # the evaluator read a's file, and measured what it measured for a
    measured = [
        outcome.summary["samples"]["gamma"]["evaluations"]["test.cell_count"]["measurements"]
        for outcome in (first, second)
    ]
    assert measured[0] == measured[1]


def test_another_geometry_is_simulated_again(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
        evaluate_in(session, {RADIUS: 460.0}, tmp_path / "b", statistics(session.spec))
    assert len(fake.calls) == 2
    assert "reused" not in simulated(summary(tmp_path / "b"))


@pytest.mark.parametrize("change", ["rewritten", "removed"])
def test_a_source_that_changed_or_went_is_simulated_again(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim, change: str
) -> None:
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
        events = tmp_path / "a" / simulated(summary(tmp_path / "a"))["outputs"]["events"]["path"]
        if change == "rewritten":
            events.write_text(events.read_text() + " ")
        else:
            events.unlink()
        outcome = evaluate_in(session, {RADIUS: 450.0}, tmp_path / "b", statistics(session.spec))
    assert len(fake.calls) == 2
    assert outcome.candidate.status == "valid"
    assert "reused" not in simulated(summary(tmp_path / "b"))


@needs_tracing
def test_a_session_reuses_what_the_records_it_is_given_made(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        first = evaluate_in(
            session, {RADIUS: 450.0}, tmp_path / "runs" / "a", statistics(session.spec)
        )
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        assert session.reuse([tmp_path / "runs"]) == 1  # a directory of runs, as a study is
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "b", statistics(session.spec))
    assert len(fake.calls) == 1
    assert simulated(summary(tmp_path / "b"))["reused"]["record"] == first.summary["id"]


def test_a_session_does_not_reuse_a_record_whose_signature_does_not_hold(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    record = summary(tmp_path / "a")
    simulated(record)["signature"]["document"]["definition"]["seed"] = 99  # its hash no more
    (tmp_path / "a" / SUMMARY_NAME).write_text(json.dumps(record))
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        assert session.reuse([tmp_path / "a"]) == 0
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "b", statistics(session.spec))
    assert len(fake.calls) == 2


def test_a_session_does_not_reuse_a_record_whose_signature_is_not_its_stage(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    from k4opt.record.signature import digest

    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    record = summary(tmp_path / "a")
    signature = simulated(record)["signature"]
    signature["document"]["definition"]["seed"] = 99  # hashed again: it holds by itself
    signature["sha256"] = digest(signature["document"])
    (tmp_path / "a" / SUMMARY_NAME).write_text(json.dumps(record))
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        assert session.reuse([tmp_path / "a"]) == 0  # but its stage was made with another seed
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "b", statistics(session.spec))
    assert len(fake.calls) == 2


def test_two_candidates_at_once_with_one_simulation_simulate_it_once(
    tmp_path: Path, problem_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.support import stack

    marks = tmp_path / "marks"
    marks.mkdir()
    stack.install(monkeypatch, marks, **{"*": {"sleep": 1}})
    with (
        EvaluationSession.open(
            problem_file, {"test.cell_count": cell_count()}, workers=2
        ) as session,
        session.evaluate_each(
            [
                RunRequest({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec)),
                RunRequest({RADIUS: 450.0}, tmp_path / "b", statistics(session.spec)),
            ]
        ) as evaluations,
    ):
        outcomes = {Path(request.output).name: outcome for request, outcome in evaluations}
    assert sorted(stack.started(marks)) == ["a.gamma"]  # b waited for a's, then reused it
    assert all(outcome.candidate.status == "valid" for outcome in outcomes.values())  # type: ignore[union-attr]
    assert simulated(summary(tmp_path / "b"))["reused"]["task"] == "gamma/simulation"


def test_a_stage_that_waited_for_one_that_failed_runs_itself(
    tmp_path: Path, problem_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.support import stack

    marks = tmp_path / "marks"
    marks.mkdir()
    stack.install(monkeypatch, marks, **{"a.gamma": {"sleep": 1, "exit": 3}})
    with (
        EvaluationSession.open(
            problem_file, {"test.cell_count": cell_count()}, workers=2
        ) as session,
        session.evaluate_each(
            [
                RunRequest({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec)),
                RunRequest({RADIUS: 450.0}, tmp_path / "b", statistics(session.spec)),
            ]
        ) as evaluations,
    ):
        outcomes = {Path(request.output).name: outcome for request, outcome in evaluations}
    assert sorted(stack.started(marks)) == ["a.gamma", "b.gamma"]
    assert outcomes["a"].candidate.status == "failed"  # type: ignore[union-attr]
    assert outcomes["b"].candidate.status == "valid"  # type: ignore[union-attr]
    assert "reused" not in simulated(summary(tmp_path / "b"))


def _unpublished(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """The candidate in the run directory ``name`` is not published (its record does not hold
    up when it ends)."""
    from k4opt.execution import ProvenanceError, _session

    publish = _session.publish

    def refusing(run: Any, *args: Any) -> Any:
        if run.workspace.root.name == name:
            raise ProvenanceError(f"{name} is not published")
        return publish(run, *args)

    monkeypatch.setattr(_session, "publish", refusing)


def test_what_a_candidate_that_was_not_published_made_is_not_reused(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.execution import ProvenanceError

    _unpublished(monkeypatch, "a")
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        with pytest.raises(ProvenanceError, match="a is not published"):
            evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "b", statistics(session.spec))
    assert len(fake.calls) == 2  # no record would say where a's simulation comes from
    assert "reused" not in simulated(summary(tmp_path / "b"))


def test_a_candidate_that_reused_what_one_not_published_made_is_not_published(
    tmp_path: Path, problem_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.execution import ProvenanceError
    from tests.support import stack

    marks = tmp_path / "marks"
    marks.mkdir()
    stack.install(monkeypatch, marks, **{"*": {"sleep": 1}})
    _unpublished(monkeypatch, "a")
    with (
        EvaluationSession.open(
            problem_file, {"test.cell_count": cell_count()}, workers=2
        ) as session,
        session.evaluate_each(
            [
                RunRequest({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec)),
                RunRequest({RADIUS: 450.0}, tmp_path / "b", statistics(session.spec)),
            ]
        ) as evaluations,
    ):
        outcomes = [(Path(request.output).name, outcome) for request, outcome in evaluations]
    assert sorted(stack.started(marks)) == ["a.gamma"]  # b reused a's simulation
    assert [name for name, _ in outcomes] == ["a", "b"]  # b is handed on after a
    assert all(isinstance(outcome, ProvenanceError) for _, outcome in outcomes)
    assert "were not published" in str(outcomes[1][1])
    assert not (tmp_path / "b" / SUMMARY_NAME).exists()  # it would name a record that is not


@needs_tracing
def test_a_stage_of_the_same_path_with_another_build_is_not_reused(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    view = lcg_view(tmp_path / "cvmfs")
    monkeypatch.setenv("KEY4HEP_STACK", str(view))
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        session.reuse([tmp_path / "a"])
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "b", statistics(session.spec))
    assert len(fake.calls) == 1  # the same build: its simulation is reused
    republish(view)
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        session.reuse([tmp_path / "a"])
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "c", statistics(session.spec))
    assert len(fake.calls) == 2  # the same path, not the same build


def test_a_stage_outlives_a_change_of_k4opt_that_no_stage_runs(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def evaluate(name: str) -> str | None:
        with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
            if name != "a":
                session.reuse([tmp_path / "a"])
            why = session._useless(tmp_path / "a", [tmp_path / "a"]) if name != "a" else None
            evaluate_in(session, {RADIUS: 450.0}, tmp_path / name, statistics(session.spec))
        return why

    evaluate("a")
    monkeypatch.setattr(_baseline, "code_identity", lambda: {"sha256": "newer", "git": None})
    assert evaluate("b") is None
    assert len(fake.calls) == 1
    CheckedRecord.from_summary(load_problem(problem_file), summary(tmp_path / "b"))
    monkeypatch.setattr(_baseline, "stage_fingerprint", lambda: "newer")
    why = evaluate("c")
    assert why is not None and "that runs simulations and reconstructions changed" in why
    assert len(fake.calls) == 2


def test_a_stage_run_with_another_variable_is_not_reused(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    monkeypatch.setenv("MARLIN_DLL", "/home/me/install/lib/libDDMarlinPandora.so")
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        session.reuse([tmp_path / "a"])
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "b", statistics(session.spec))
    assert len(fake.calls) == 2


def test_a_stage_made_before_a_local_library_was_rebuilt_is_not_reused(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lib = tmp_path / "install" / "lib"
    lib.mkdir(parents=True)
    (lib / "libDDCore.so").write_bytes(b"ELF v1")
    monkeypatch.setenv("LD_LIBRARY_PATH", str(lib))
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    (lib / "libDDCore.so").write_bytes(b"ELF v2")  # the same path and variable
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        session.reuse([tmp_path / "a"])
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "b", statistics(session.spec))
    assert len(fake.calls) == 2


def _reused_record(tmp_path: Path, problem_file: Path) -> tuple[EvaluationSession, dict[str, Any]]:
    session = EvaluationSession.open(problem_file, {"test.cell_count": cell_count()})
    evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    return session, dict(
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "b", statistics(session.spec)).summary
    )


@pytest.mark.parametrize(
    ("tamper", "message"),
    [
        (lambda s: s["reused"].update(task="gamma/reconstruction"), "which is no simulation"),
        (lambda s: s["reused"].update(sha256=None), "reused an output without its SHA-256"),
        (lambda s: s["reused"].update(bytes=-1), "bytes must be a size, got -1"),
        (lambda s: s.update(logs={"stdout": "x"}), "reused, but it names files of its own"),
    ],
)
def test_a_record_that_claims_a_reuse_it_could_not_have_made_is_refused(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim, tamper: Any, message: str
) -> None:
    session, data = _reused_record(tmp_path, problem_file)
    with session:
        tamper(simulated(data))
        with pytest.raises(RecordError, match=re.escape(message)):
            CheckedRecord.from_summary(session.spec, data)


@needs_tracing
def test_k4opt_evaluate_reuses_the_runs_it_is_given(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    from tests.unit.execution.session.conftest import run_candidate

    run_candidate(problem_file, [f"{RADIUS}=450"], tmp_path / "a")
    run_candidate(problem_file, [f"{RADIUS}=450"], tmp_path / "b", reuse=[tmp_path / "a"])
    assert len(fake.calls) == 1
    assert simulated(summary(tmp_path / "b"))["reused"]["run_dir"] == str(tmp_path / "a")


# --- a stage that waits for its twin holds no worker ----------------------------------------------


@pytest.fixture
def marks(tmp_path: Path) -> Path:
    """Where the fake ddsim of the workers marks each simulation's start and end."""
    path = tmp_path / "marks"
    path.mkdir()
    return path


@pytest.fixture
def mixed(tmp_path: Path, problem_file: Path) -> Path:
    """:func:`problem_file` with a second sample, ``pion``, whose momentum the candidate
    gives: candidates at one radius simulate ``gamma`` alike, and each its own ``pion``."""
    document = yaml.safe_load(problem_file.read_text())
    pion = copy.deepcopy(document["samples"]["gamma"])
    pion["generation"]["particle"] = "pi-"
    del pion["generation"]["energy"]
    document["samples"]["pion"] = pion
    document["parameters"]["energy"] = {
        "targets": {"generation": {"option": "momentum", "samples": ["pion"]}},
        "type": "continuous",
        "unit": "GeV",
    }
    document["evaluators"]["test.cell_count"]["samples"] = ["gamma", "pion"]
    problem_file.write_text(yaml.safe_dump(document))
    return problem_file


def evaluated(
    problem: Path, requests: list[RunRequest], workers: int = 2, **open_: Any
) -> dict[str, Any]:
    """The outcome of each request, by the name of its run directory, evaluated by ``workers``
    for :data:`BY_CELLS` (another sample's evaluation is a diagnostic); no worker is left once
    the session closed."""
    open_.setdefault("judgings", [BY_CELLS])
    with (
        EvaluationSession.open(
            problem, {"test.cell_count": cell_count()}, workers=workers, **open_
        ) as session,
        session.evaluate_each(requests) as evaluations,
    ):
        outcomes = {Path(request.output).name: outcome for request, outcome in evaluations}
    assert stack.workers() == []
    return outcomes


def verified(outcome: Any) -> dict[str, Any]:
    """The summary on disk of a valid candidate, which holds up without the session."""
    assert outcome.candidate.status == "valid"
    data: dict[str, Any] = json.loads(outcome.summary_path.read_text())
    CheckedRecord.from_summary(load_problem(Path(data["problem"]["path"])), data)
    return data


def test_a_stage_waiting_for_its_twin_leaves_its_worker_to_another_stage(
    tmp_path: Path, mixed: Path, marks: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # a's gamma ends only once b's pion started: b's gamma, which waits for a's, must leave b's
    # pion the second worker (it held it before, and a's gamma waited in vain)
    stack.install(monkeypatch, marks, **{"a.gamma": {"await": ["b.pion.started"]}})
    outcomes = evaluated(
        mixed,
        [
            RunRequest({RADIUS: 450.0, "energy": 10.0}, tmp_path / "a", statistics(mixed)),
            RunRequest({RADIUS: 450.0, "energy": 20.0}, tmp_path / "b", statistics(mixed)),
        ],
    )
    assert sorted(stack.started(marks)) == ["a.gamma", "a.pion", "b.pion"]  # gamma once
    made, reused = verified(outcomes["a"]), verified(outcomes["b"])
    assert simulated(reused)["reused"]["record"] == made["id"]
    assert simulated(reused)["signature"] == simulated(made)["signature"]
    assert "reused" not in reused["samples"]["pion"]["stages"]["simulation"]


class _LateGeometry:
    """A session's backend that hands on the end of the first candidate's geometry only once a
    simulation of another candidate was handed out: the later candidate's geometry made first."""

    def __init__(self, inner: Any) -> None:
        self._inner, self._first, self._late = inner, None, False
        self._held: list[Any] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def submit(self, spec: Any, seen: Any) -> Any:
        if spec.task.id == GEOMETRY and self._first is None:
            self._first = spec.workspace
        elif spec.task.id.name == "simulation" and spec.workspace != self._first:
            self._late = True
        return self._inner.submit(spec, seen)

    def wait(self, timeout: float) -> list[Any]:
        ended = []
        for each in self._inner.wait(timeout):
            first = each[0].task == GEOMETRY and each[0].workspace == self._first
            (self._held if first else ended).append(each)
        if self._late:
            ended, self._held = ended + self._held, []
        return ended


def test_candidates_whose_geometries_end_out_of_order_never_wait_for_each_other(
    tmp_path: Path, mixed: Path, marks: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # b's geometry is made first, and its gamma starts; a's then would wait for b's gamma while
    # its pion runs, which b's pion would wait for: each relying on the other, neither could be
    # published. A candidate waits only for those added before it: a simulates gamma itself
    started = _where.started
    monkeypatch.setattr(_where, "started", lambda *args: _LateGeometry(started(*args)))
    stack.install(monkeypatch, marks, **{"*": {"sleep": 1}})
    outcomes = evaluated(
        mixed,
        [
            RunRequest({RADIUS: 450.0, "energy": 10.0}, tmp_path / name, statistics(mixed))
            for name in ("a", "b")
        ],
    )
    assert sorted(stack.started(marks)) == ["a.gamma", "a.pion", "b.gamma"]
    made, reused = verified(outcomes["a"]), verified(outcomes["b"])
    assert all("reused" not in stage for stage in _stages(made))
    assert "reused" not in simulated(reused)
    assert reused["samples"]["pion"]["stages"]["simulation"]["reused"]["record"] == made["id"]


def _stages(record: dict[str, Any]) -> list[dict[str, Any]]:
    """The stages of every sample of ``record``."""
    return [stage for sample in record["samples"].values() for stage in sample["stages"].values()]


def test_stages_waiting_for_one_that_failed_run_once_more_and_the_rest_reuse_that(
    tmp_path: Path, problem_file: Path, marks: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stack.install(monkeypatch, marks, **{"a.gamma": {"sleep": 1, "exit": 3}})
    outcomes = evaluated(
        problem_file,
        [
            RunRequest({RADIUS: 450.0}, tmp_path / name, statistics(problem_file))
            for name in ("a", "b", "c")
        ],
        workers=3,
    )
    assert outcomes["a"].candidate.status == "failed"
    started = sorted(stack.started(marks))
    assert started[0] == "a.gamma" and len(started) == 2  # one of b and c ran it again
    ran = started[1].partition(".")[0]
    other = ({"b", "c"} - {ran}).pop()
    made = verified(outcomes[ran])
    assert "reused" not in simulated(made)
    assert simulated(verified(outcomes[other]))["reused"]["record"] == made["id"]


def test_a_stage_waiting_for_one_whose_worker_keeps_being_killed_runs_itself(
    tmp_path: Path, problem_file: Path, marks: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stack.install(
        monkeypatch, marks, **{"*": {"sleep": 1}, "a.gamma": {"sleep": 1, "kill": "parent"}}
    )
    outcomes = evaluated(
        problem_file,
        [
            RunRequest({RADIUS: 450.0}, tmp_path / name, statistics(problem_file))
            for name in ("a", "b")
        ],
    )
    # killed from outside every time, a's simulation is lost, and a with it: no record, no
    # verdict. What waited for it runs itself, and b is evaluated all the same
    assert isinstance(outcomes["a"], UnexplainedLossError)
    assert sorted(stack.started(marks)) == ["a.gamma", "b.gamma"]
    assert "reused" not in simulated(verified(outcomes["b"]))


class _StoppedError(Exception):
    """What stops the coordinator at a chosen point."""


def test_stopping_while_a_stage_waits_for_its_twin_leaves_nothing_running_nor_waiting(
    tmp_path: Path, problem_file: Path, marks: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.execution._schedule import Scheduler

    # neither a nor b simulates until stopped; c, evaluated afterwards, does
    never = {"await": ["never"]}
    stack.install(monkeypatch, marks, **{"a.gamma": never, "b.gamma": never})
    park, seen = Scheduler.park, []

    def stopping(self: Scheduler, *args: Any) -> None:  # as Ctrl-C would, once one waits
        park(self, *args)
        seen.append(self.busy)
        raise _StoppedError

    monkeypatch.setattr(Scheduler, "park", stopping)
    with EvaluationSession.open(
        problem_file, {"test.cell_count": cell_count()}, workers=2
    ) as session:
        requests = [
            RunRequest({RADIUS: 450.0}, tmp_path / name, statistics(session.spec))
            for name in ("a", "b")
        ]
        with pytest.raises(_StoppedError), session.evaluate_each(requests) as each:
            list(each)
        assert seen == [1]  # the one that waits holds no worker
        assert len(stack.started(marks)) <= 1  # the twin never started (the other may have)
        assert all(eventually(lambda p=p: not alive(p)) for p in stack.started(marks).values())
        assert not (tmp_path / "a" / SUMMARY_NAME).exists()
        assert not (tmp_path / "b" / SUMMARY_NAME).exists()
        monkeypatch.setattr(Scheduler, "park", park)
        # what they ran or waited for is forgotten: c simulates, as a stage of its own
        outcome = evaluate_in(session, {RADIUS: 450.0}, tmp_path / "c", statistics(session.spec))
    assert "reused" not in simulated(verified(outcome))
    assert "c.gamma" in stack.started(marks)
    assert stack.workers() == []


def test_two_samples_alike_in_one_candidate_are_simulated_once(
    tmp_path: Path, problem_file: Path, marks: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    document = yaml.safe_load(problem_file.read_text())
    document["samples"]["twin"] = copy.deepcopy(document["samples"]["gamma"])
    document["evaluators"]["test.cell_count"]["samples"] = ["gamma", "twin"]
    problem_file.write_text(yaml.safe_dump(document))
    stack.install(monkeypatch, marks, **{"*": {"sleep": 1}})
    outcomes = evaluated(
        problem_file, [RunRequest({RADIUS: 450.0}, tmp_path / "a", statistics(problem_file))]
    )
    # the name plays no part in the seeds: alike, they are one simulation, of the same events
    assert len(stack.started(marks)) == 1
    record = verified(outcomes["a"])
    stages = [record["samples"][name]["stages"]["simulation"] for name in ("gamma", "twin")]
    assert ["reused" in stage for stage in stages].count(True) == 1
    assert stages[0]["signature"]["sha256"] == stages[1]["signature"]["sha256"]


def test_a_failure_while_waiting_stages_are_settled_stops_only_its_own_candidate(
    tmp_path: Path, problem_file: Path, marks: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.execution import _drive

    original, calls = _drive.reused, []

    def failing_once(*args: Any) -> Any:
        calls.append(args)
        if len(calls) == 1:
            raise _StoppedError("cannot take it")
        return original(*args)

    monkeypatch.setattr(_drive, "reused", failing_once)
    stack.install(monkeypatch, marks, **{"a.gamma": {"sleep": 1}})
    names = ("a", "b", "c")
    outcomes = evaluated(
        problem_file,
        [RunRequest({RADIUS: 450.0}, tmp_path / name, statistics(problem_file)) for name in names],
        workers=3,
    )
    assert sorted(stack.started(marks)) == ["a.gamma"]
    made = verified(outcomes["a"])
    failed = [name for name in ("b", "c") if isinstance(outcomes[name], _StoppedError)]
    (other,) = {"b", "c"} - set(failed)
    assert len(failed) == 1 and not (tmp_path / failed[0] / SUMMARY_NAME).exists()
    assert simulated(verified(outcomes[other]))["reused"]["record"] == made["id"]


# --- recorded outputs: found at any depth, read once, hashed when reused --------------------------


@needs_tracing
def test_a_directory_is_searched_for_runs_at_any_depth(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        first = evaluate_in(
            session,
            {RADIUS: 450.0},
            tmp_path / "study" / "inner" / "t" / "a",
            statistics(session.spec),
        )
        evaluate_in(session, {RADIUS: 460.0}, tmp_path / "study" / "b", statistics(session.spec))
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        assert session.reuse([tmp_path / "study"]) == 2
        assert session.reuse([tmp_path / "study", tmp_path / "study" / "b"]) == 0  # read already
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "c", statistics(session.spec))
    assert len(fake.calls) == 2
    assert simulated(summary(tmp_path / "c"))["reused"]["record"] == first.summary["id"]


@needs_tracing
def test_a_directory_searched_before_a_run_in_it_ended_is_searched_again(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as later:
        assert later.reuse([runs]) == 0
        with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
            first = evaluate_in(session, {RADIUS: 450.0}, runs / "a", statistics(session.spec))
        assert later.reuse([runs]) == 1
        evaluate_in(later, {RADIUS: 450.0}, tmp_path / "b", statistics(later.spec))
    assert len(fake.calls) == 1
    assert simulated(summary(tmp_path / "b"))["reused"]["record"] == first.summary["id"]


@needs_tracing
@pytest.mark.parametrize("change", ["rewritten", "removed"])
def test_a_recorded_output_that_changed_gives_way_to_another_of_its_signature(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim, change: str
) -> None:
    for name in ("a", "b"):  # two sessions, each simulating what the other did
        with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
            evaluate_in(
                session, {RADIUS: 450.0}, tmp_path / "runs" / name, statistics(session.spec)
            )
    assert (
        simulated(summary(tmp_path / "runs" / "a"))["signature"]
        == simulated(summary(tmp_path / "runs" / "b"))["signature"]
    )
    events = (
        tmp_path
        / "runs"
        / "a"
        / simulated(summary(tmp_path / "runs" / "a"))["outputs"]["events"]["path"]
    )
    if change == "rewritten":
        events.write_text(events.read_text() + " ")
    else:
        events.unlink()
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        assert session.reuse([tmp_path / "runs"]) == 2  # registered; hashed only when reused
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "c", statistics(session.spec))
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "d", statistics(session.spec))
    assert len(fake.calls) == 2
    for name in ("c", "d"):
        assert simulated(summary(tmp_path / name))["reused"]["run_dir"] == str(
            tmp_path / "runs" / "b"
        )


def test_a_recorded_output_that_changed_is_never_reused(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    events = tmp_path / "a" / simulated(summary(tmp_path / "a"))["outputs"]["events"]["path"]
    events.write_text(events.read_text() + " ")
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        assert session.reuse([tmp_path / "a"]) == 1
        outcome = evaluate_in(session, {RADIUS: 450.0}, tmp_path / "b", statistics(session.spec))
    assert len(fake.calls) == 2
    assert outcome.candidate.status == "valid"
    assert "reused" not in simulated(summary(tmp_path / "b"))


@needs_tracing
def test_a_summary_of_another_program_hides_no_run_below_it(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    results = tmp_path / "results"
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        first = evaluate_in(
            session, {RADIUS: 450.0}, results / "study" / "a", statistics(session.spec)
        )
    (results / SUMMARY_NAME).write_text(json.dumps({"schema": "another.tool/1"}))
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        assert session.reuse([results]) == 1
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "b", statistics(session.spec))
    assert len(fake.calls) == 1
    assert simulated(summary(tmp_path / "b"))["reused"]["record"] == first.summary["id"]


@needs_tracing
def test_a_run_reached_through_symlinks_is_found_once_and_a_loop_ends(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        first = evaluate_in(
            session, {RADIUS: 450.0}, tmp_path / "storage" / "a", statistics(session.spec)
        )
    study = tmp_path / "study"
    study.mkdir()
    (study / "trial-000000").symlink_to(tmp_path / "storage" / "a")  # kept elsewhere
    (study / "again").symlink_to(tmp_path / "storage")  # the same run, another way
    (study / "loop").symlink_to(study)
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        assert session.reuse([study]) == 1
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "b", statistics(session.spec))
    assert len(fake.calls) == 1
    assert simulated(summary(tmp_path / "b"))["reused"]["record"] == first.summary["id"]


@needs_tracing
def test_a_recorded_output_out_of_reach_for_a_while_serves_again_once_back(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    events = tmp_path / "a" / simulated(summary(tmp_path / "a"))["outputs"]["events"]["path"]
    away = tmp_path / "away"
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        assert session.reuse([tmp_path / "a"]) == 1
        events.rename(away)  # a network mount that went away
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "b", statistics(session.spec))
        away.rename(events)  # and came back, the same file
        assert session.reuse([tmp_path / "a"]) == 0  # read already: nothing to read again
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "c", statistics(session.spec))
    assert len(fake.calls) == 2  # a's, and b's while a's was out of reach
    assert "reused" not in simulated(summary(tmp_path / "b"))
    assert simulated(summary(tmp_path / "c"))["reused"]["run_dir"] == str(tmp_path / "a")


@needs_tracing
def test_a_run_read_through_a_symlink_is_not_read_again_where_it_leads(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "storage" / "a", statistics(session.spec))
    study = tmp_path / "study"
    study.mkdir()
    (study / "trial-000000").symlink_to(tmp_path / "storage" / "a")
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        assert session.reuse([study]) == 1
        assert session.reuse([tmp_path / "storage" / "a"]) == 0  # the same run
        assert session.reuse([tmp_path / "storage"]) == 0
        evaluate_in(session, {RADIUS: 450.0}, tmp_path / "b", statistics(session.spec))
    assert len(fake.calls) == 1
    # where the first path that reached it puts it
    assert simulated(summary(tmp_path / "b"))["reused"]["run_dir"] == str(study / "trial-000000")
