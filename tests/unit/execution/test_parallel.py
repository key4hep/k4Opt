"""Candidates evaluated with workers: their tasks in worker processes, on a fake stack.

The fake ``ddsim`` and ``podio`` (:mod:`tests.support.stack`) and ``test.worker_probe`` do in the
workers what a test tells them through the environment, which the workers inherit; markers in a
directory, never sleeps, say when a simulation started or ended.
"""

from __future__ import annotations

import copy
import errno
import gc
import json
import multiprocessing
import os
import pickle
import re
import resource
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from multiprocessing.connection import Connection
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

from k4opt.cli import main
from k4opt.evaluation import EvaluationContractError, load_evaluator
from k4opt.execution import (
    WAIT,
    EvaluationSession,
    ProvenanceError,
    RunError,
    RunOutcome,
    RunRequest,
    Wait,
    _backends,
    _drive,
    _files,
    _process,
    _publish,
    _session,
    _worker,
)
from k4opt.execution._publish import observed_inputs
from k4opt.execution._reuse import REUSED
from k4opt.execution._tasks import TaskSpec
from k4opt.execution.errors import (
    InfrastructureLossError,
    UnexplainedLossError,
    UnfencedLossError,
)
from k4opt.frozen import FrozenMap
from k4opt.problem import CandidateError, Criteria, Objective, Statistics, load_problem
from k4opt.problem.plan import GEOMETRY, Judging, Task, stage_task
from k4opt.program import Observation
from k4opt.record import SUMMARY_NAME, CheckedRecord
from k4opt.record.results import DONE, TaskResult
from k4opt.software.observe import FOOTPRINT
from tests.support import stack
from tests.support.common import accepted, scientific
from tests.support.evaluators import CELL_COUNT, cell_count, implementations, worker_probe
from tests.support.geometry import MINI_COMPACT, MINI_GEO
from tests.support.imports import FromFile
from tests.support.in_place import K4OPT
from tests.support.problems import EVENTS, SEED, add_targets, evaluated, statistics
from tests.support.stack import alive, eventually
from tests.support.studies import evaluation_study
from tests.support.tracing import needs_tracing

RADIUS = "radius"
SUPPORT = "InnerTrackerSupportCAD.shape.ref"  # cad/support.stl in the mini geometry
REPO = Path(__file__).resolve().parents[3]

type Opener = Callable[..., EvaluationSession]

BOTH = Statistics(SEED, {"gamma": EVENTS, "pion": EVENTS})
"""What every candidate of :func:`write_problem`'s problems is evaluated with."""


@pytest.fixture(autouse=True)
def mini_k4geo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("K4GEO", str(MINI_GEO))


@pytest.fixture
def marks(tmp_path: Path) -> Path:
    """Where the fake ddsim marks each simulation's start and end."""
    path = tmp_path / "marks"
    path.mkdir()
    return path


def write_problem(
    path: Path,
    doc: dict[str, Any],
    probes: tuple[str, ...] = (),
    required: bool = True,
    probed: tuple[str, ...] = ("gamma",),
) -> Path:
    """The problem ``doc`` on the mini geometry with the samples ``gamma`` and ``pion``, each
    measured by ``test.cell_count``, and the samples ``probed`` by a ``test.worker_probe`` bound
    as each of ``probes`` (``required`` or a diagnostic): judged by :data:`GAMMA_CELLS`."""
    doc = copy.deepcopy(doc)
    doc["geometry"] = MINI_COMPACT
    doc["parameters"] = {
        RADIUS: {
            "targets": {"geometry": "InnerTracker_Barrel_radius_1"},
            "type": "continuous",
            "unit": "mm",
        }
    }
    gamma = doc["samples"]["gamma"]
    pion = copy.deepcopy(gamma)
    pion["generation"]["particle"] = "pi-"
    doc["samples"]["pion"] = pion
    doc["evaluators"] = {
        "test.cell_count": {
            "stage": "simulation",
            "samples": ["gamma", "pion"],
            "collections": {"hits": "ECalBarrelCollection"},
        },
        **{
            name: {
                "stage": "simulation",
                "samples": list(probed),
                "settings": {"binding": name},
            }
            | ({"required": True} if required else {})
            for name in probes
        },
    }
    path.write_text(yaml.safe_dump(doc))
    return path


GAMMA_CELLS = Judging(
    Criteria(
        (
            Objective(
                "test.cell_count", "simulation", "ecal_barrel.mean_hit_cells", "minimize", "gamma"
            ),
        )
    )
)
"""What the sessions of these tests judge a candidate by: the mean hit cells of ``gamma``, so
that a probe not ``required`` is a diagnostic."""


@pytest.fixture
def problem(tmp_path: Path, doc: dict[str, Any]) -> Path:
    return write_problem(tmp_path / "problem.yaml", doc)


def probe(monkeypatch: pytest.MonkeyPatch, **told: dict[str, Any]) -> None:
    """Tell ``test.worker_probe`` what to do, by binding or ``<run>.<binding>``."""
    monkeypatch.setenv("PYTEST_WORKER_PROBE", json.dumps(told))


def classes_of(path: Path) -> dict[str, type[Any]]:
    """The class of each binding of the problem file ``path`` (:func:`write_problem`'s):
    ``test.cell_count``, and ``test.worker_probe`` for each probe."""
    bindings = yaml.safe_load(path.read_text())["evaluators"]
    return {
        binding: cell_count() if binding == "test.cell_count" else worker_probe()
        for binding in bindings
    }


@pytest.fixture
def session_of(problem: Path) -> Iterator[Opener]:
    """Open sessions of ``problem`` (or ``path``) with ``test.cell_count``, and
    ``test.worker_probe`` if it binds that, each closed after the test. Their stages are observed
    at ``observe``, ``none`` by default: the fake ddsim of these tests waits for others by listing
    a directory they change, which observation would rightly take for an input that changed."""
    opened: list[EvaluationSession] = []

    def open_(
        workers: int | str, path: Path = problem, observe: Observation = "none"
    ) -> EvaluationSession:
        session = EvaluationSession.open(
            path, classes_of(path), judgings=[GAMMA_CELLS], workers=workers, observe=observe
        )
        opened.append(session)
        return session

    yield open_
    for session in opened:
        session.close()
    assert stack.workers() == []


def verified(outcome: RunOutcome) -> dict[str, Any]:
    """The summary on disk, which verifies as a record of its problem without the session."""
    summary = json.loads(outcome.summary_path.read_text())
    spec = load_problem(Path(summary["problem"]["path"]))
    assessment = CheckedRecord.from_summary(spec, summary).assessment
    assert (None if assessment is None else assessment.to_dict()) == summary["assessment"]
    return summary


def files_of(summary: dict[str, Any]) -> list[str]:
    """Every path relative to the run directory that the summary names."""
    found = []
    for sample in summary["samples"].values():
        for stage in sample["stages"].values():
            found += [output["path"] for output in stage["outputs"].values()]
            found += list(stage["logs"].values())
        for evaluation in sample["evaluations"].values():
            found += [artifact["path"] for artifact in evaluation["artifacts"].values()]
            found += [evaluation["log"]] if evaluation["log"] else []
    return found


# --- what runs at once --------------------------------------------------------------------------


def test_the_simulations_of_two_samples_run_at_once(
    tmp_path: Path, marks: Path, session_of: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    stack.install(monkeypatch, marks, **{"*": {"await": 2}})  # each waits for the other to start
    outcome = evaluated(session_of(2), {RADIUS: 450.0}, tmp_path / "a")
    assert outcome.candidate.status == "valid", outcome.candidate.message
    summary = verified(outcome)
    assert summary["environment"]["observed"]["execution"] == {
        "backend": "process",
        "workers": 2,
    }
    ended = {path.name for path in marks.glob("*.ended")}
    assert ended == {"a.gamma.ended", "a.pion.ended"}


def test_the_evaluations_of_one_simulation_run_at_once_each_on_an_instance_it_checked(
    tmp_path: Path,
    doc: dict[str, Any],
    marks: Path,
    session_of: Opener,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    names = ("p1", "p2", "p3")
    problem = write_problem(tmp_path / "three.yaml", doc, names)
    stack.install(monkeypatch, marks)
    every = [str(marks / name) for name in names]
    probe(monkeypatch, **{name: {"mark": str(marks / name), "await": every} for name in names})
    outcome = evaluated(session_of(3, problem), {RADIUS: 450.0}, tmp_path / "a")
    assert outcome.candidate.status == "valid", outcome.candidate.message
    for name in names:
        (measured,) = outcome.candidate.record(f"gamma/{name}").result.measurements
        assert (measured.metric, measured.value) == ("checked", 1)
    verified(outcome)


def test_a_task_that_sets_a_variable_in_its_worker_fails_its_candidate_and_ends_the_worker(
    tmp_path: Path,
    doc: dict[str, Any],
    marks: Path,
    session_of: Opener,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from k4opt.execution import ProvenanceError

    problem = write_problem(tmp_path / "probe.yaml", doc, ("p",))
    stack.install(monkeypatch)
    # one worker: without the check, b's simulation would run with MY_SCALE=2 under a's software
    probe(monkeypatch, **{"a.p": {"setenv": {"MY_SCALE": "2"}, "mark": str(marks / "a")}})
    session = session_of(1, problem)
    message = r"gamma/p: the worker process that ran it no longer runs as .* differs in MY_SCALE"
    with pytest.raises(ProvenanceError, match=message):
        session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    assert not (tmp_path / "a" / "summary.json").exists()
    probe(monkeypatch, p={"mark": str(marks / "b")})
    outcome = session.evaluate({RADIUS: 500.0}, tmp_path / "b", statistics(session.spec))
    assert outcome.candidate.status == "valid", outcome.candidate.message
    assert (marks / "a").read_text() != (marks / "b").read_text()  # another worker
    software = verified(outcome)["environment"]["observed"]["software"]
    assert software["id"] == session.identity()["software"]["id"]  # type: ignore[index]


def test_what_an_evaluator_prints_in_a_worker_goes_to_its_log(
    tmp_path: Path,
    doc: dict[str, Any],
    session_of: Opener,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    problem = write_problem(tmp_path / "probe.yaml", doc, ("p",))
    stack.install(monkeypatch)
    probe(monkeypatch, p={"print": "measured in a worker"})
    outcome = evaluated(session_of(2, problem), {RADIUS: 450.0}, tmp_path / "a")
    evaluation = verified(outcome)["samples"]["gamma"]["evaluations"]["p"]
    own = accepted(tmp_path / "a", "samples/gamma/evaluators/p")
    assert evaluation["log"] == f"samples/gamma/evaluators/p/attempts/{own.name}/evaluator.log"
    log = (tmp_path / "a" / evaluation["log"]).read_text()
    assert log == "measured in a worker\n" * 2
    cells = verified(outcome)["samples"]["gamma"]["evaluations"]["test.cell_count"]
    own = accepted(tmp_path / "a", "samples/gamma/evaluators/test.cell_count")
    assert cells["log"] == (
        f"samples/gamma/evaluators/test.cell_count/attempts/{own.name}/evaluator.log"
    )


def test_a_candidate_gives_the_same_record_with_one_job_and_with_four(
    tmp_path: Path,
    doc: dict[str, Any],
    session_of: Opener,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    problem = write_problem(tmp_path / "probe.yaml", doc, ("p",))
    stack.install(monkeypatch, **{"gamma": {"hits": [[1, 2], [3], [4, 5, 6]]}})
    one = evaluated(session_of("inline", problem), {RADIUS: 450.0}, tmp_path / "one")
    four = evaluated(session_of(4, problem), {RADIUS: 450.0}, tmp_path / "four")
    first, second = verified(one), verified(four)
    assert scientific(first) == scientific(second)
    # each stage made with the same events and seed, whatever ran it: the same signature
    for sample in ("gamma", "pion"):
        made = [r["samples"][sample]["stages"]["simulation"] for r in (first, second)]
        assert made[0]["definition"] == made[1]["definition"]
        assert made[0]["signature"]["sha256"] == made[1]["signature"]["sha256"]
    assert first["environment"]["observed"]["execution"] == {
        "backend": "inline",
    }
    assert second["environment"]["observed"]["execution"] == {
        "backend": "process",
        "workers": 4,
    }
    assert first["samples"]["gamma"]["evaluations"]["p"]["log"] is None
    assert second["samples"]["gamma"]["evaluations"]["p"]["log"] is not None
    assert first["status"] == "valid" and first["metrics"][0]["value"] == 2.0
    # both verify without the session, and without an optimizer
    check = (
        "import json, sys\n"
        "sys.modules['optuna'] = None\n"
        "from k4opt.problem import load_problem\n"
        "from k4opt.record import CheckedRecord\n"
        "for path in sys.argv[1:]:\n"
        "    summary = json.load(open(path))\n"
        "    spec = load_problem(summary['problem']['path'])\n"
        "    checked = CheckedRecord.from_summary(spec, summary)\n"
        "    assert checked.assessment.to_dict() == summary['assessment']\n"
    )
    paths = [str(one.summary_path), str(four.summary_path)]
    done = subprocess.run([sys.executable, "-c", check, *paths], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_concurrent_candidates_each_write_and_record_only_their_own_files(
    tmp_path: Path, marks: Path, session_of: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    stack.install(monkeypatch, marks, **{"*": {"await": 2}})  # simulations of two at once, too
    requests = [
        RunRequest({RADIUS: radius}, tmp_path / name, BOTH, {"name": name})
        for name, radius in [("a", 300.0), ("b", 400.0), ("c", 500.0)]
    ]
    with session_of(2).evaluate_each(requests) as evaluations:
        ended = list(evaluations)
    assert sorted(request.run["name"] for request, _ in ended) == ["a", "b", "c"]  # type: ignore[index]
    ids = set()
    for request, outcome in ended:
        assert isinstance(outcome, RunOutcome), outcome
        summary = verified(outcome)
        assert outcome.run_dir == tmp_path / request.run["name"]  # type: ignore[index]
        assert summary["run"] == request.run and summary["candidate"] == request.candidate
        for name in files_of(summary):
            assert (outcome.run_dir / name).is_file() and not Path(name).is_absolute()
        ids.add(summary["id"])
    assert len(ids) == 3


# where the second candidate writes, from tmp_path, given the first writes to real/a/b
_OVERLAPS = {
    "the same directory": ("real/a/b", "already exists; choose a new directory"),
    "it through a symlink": ("alias/a/b", "already exists; choose a new directory"),
    "a directory inside it": ("real/a/b/c", "overlaps"),
    "the directory around it": ("real/a", "overlaps"),
    "inside it through a dangling symlink": ("ahead/c", "overlaps"),
}


@pytest.mark.parametrize("where", list(_OVERLAPS))
def test_an_output_that_overlaps_a_candidate_under_way_is_refused(
    tmp_path: Path, session_of: Opener, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    # the first candidate's geometry reaches its worker only once the session took the second
    # request, as when making a geometry takes longer than preparing the next candidate: the
    # second request, for a directory that is the first one's, or inside or around it, also
    # through a symlink to where the first candidate has not written yet, is refused as with
    # one job, not left to write into the first one's workspace
    stack.install(monkeypatch)
    taken: list[object] = []
    held: list[tuple[TaskSpec, Any]] = []
    start, submit = _session.EvaluationSession._start, _process.ProcessBackend.submit
    wait = _process.ProcessBackend.wait

    def starting(self: Any, request: RunRequest, *rest: Any) -> Any:
        taken.append(request.run["name"])  # type: ignore[index]
        return start(self, request, *rest)

    def submitting(self: Any, spec: TaskSpec, seen: Any) -> Any:
        if spec.task.id == GEOMETRY and len(taken) < 2:
            held.append((spec, seen))
            return _backends.Handle(spec.workspace, spec.task.id, spec.attempt)
        return submit(self, spec, seen)

    def waiting(self: Any, timeout: float) -> Any:
        while held and len(taken) >= 2:
            submit(self, *held.pop(0))
        return wait(self, timeout)

    monkeypatch.setattr(_session.EvaluationSession, "_start", starting)
    monkeypatch.setattr(_process.ProcessBackend, "submit", submitting)
    monkeypatch.setattr(_process.ProcessBackend, "wait", waiting)
    (tmp_path / "real").mkdir()
    (tmp_path / "alias").symlink_to(tmp_path / "real")
    (tmp_path / "ahead").symlink_to(tmp_path / "real" / "a" / "b" / "x")  # dangling yet
    relative, refusal = _OVERLAPS[where]
    second = tmp_path / relative
    requests = [
        RunRequest({RADIUS: 300.0}, tmp_path / "real" / "a" / "b", BOTH, {"name": "first"}),
        RunRequest({RADIUS: 400.0}, second, BOTH, {"name": "second"}),
    ]
    with session_of(2).evaluate_each(requests) as evaluations:
        ended = {request.run["name"]: outcome for request, outcome in evaluations}  # type: ignore[index]
    assert taken == ["first", "second"] and not held
    refused, outcome = ended["second"], ended["first"]
    assert isinstance(refused, RunError), refused
    assert str(refused).startswith(f"output {second} {refusal}")
    assert isinstance(outcome, RunOutcome) and outcome.candidate.status == "valid"
    assert verified(outcome)["candidate"] == {RADIUS: 300.0}
    if relative.endswith("/c"):  # nothing was made inside the first one's directory
        assert not Path(os.path.realpath(second)).exists()


def test_an_output_inside_a_recorded_run_directory_is_refused(
    tmp_path: Path, session_of: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    stack.install(monkeypatch)
    session = session_of("inline")
    recorded = session.evaluate({RADIUS: 300.0}, tmp_path / "a", statistics(session.spec))
    for inside in (tmp_path / "a" / "b", tmp_path / "a" / "gamma" / "simulation" / "b"):
        with pytest.raises(RunError, match=r"inside .*the run directory of a recorded candidate"):
            session.evaluate({RADIUS: 400.0}, inside, statistics(session.spec))
        assert not inside.exists()
    assert verified(recorded)["candidate"] == {RADIUS: 300.0}  # left as it was


@pytest.mark.parametrize("held", ["{}", '{"schema": "another/1"}', "not json", None])
def test_an_output_inside_a_directory_with_another_summary_is_accepted(
    tmp_path: Path, session_of: Opener, monkeypatch: pytest.MonkeyPatch, held: str | None
) -> None:
    # only a summary of k4opt's schema makes a run directory: another program's summary.json,
    # or one that cannot be read, is no reason to refuse
    stack.install(monkeypatch)
    (tmp_path / "data").mkdir()
    if held is None:
        (tmp_path / "data" / SUMMARY_NAME).mkdir()
    else:
        (tmp_path / "data" / SUMMARY_NAME).write_text(held)
    outcome = evaluated(session_of("inline"), {RADIUS: 300.0}, tmp_path / "data" / "a")
    assert outcome.candidate.status == "valid"


def test_a_dangling_symlink_as_output_is_refused_as_existing(
    tmp_path: Path, session_of: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    stack.install(monkeypatch)
    (tmp_path / "link").symlink_to(tmp_path / "nowhere")
    with pytest.raises(RunError, match=r"link already exists; choose a new directory"):
        evaluated(session_of("inline"), {RADIUS: 300.0}, tmp_path / "link")
    assert not (tmp_path / "nowhere").exists()


@pytest.mark.parametrize("workers", ["inline", 2])
@pytest.mark.parametrize("named", ["gamma/simulation#events", "geometry/added.xml"])
def test_a_file_changed_after_the_last_task_keeps_the_record_from_being_written(
    tmp_path: Path,
    session_of: Opener,
    monkeypatch: pytest.MonkeyPatch,
    workers: int | str,
    named: str,
) -> None:
    # every task that read the file found it as it was made; only the candidate's own check,
    # once all its tasks ended, can tell that its record would not say what the files hold
    stack.install(monkeypatch)
    publish = _session.publish

    def publishing(run: Any, *rest: Any) -> Any:
        if named == "geometry/added.xml":  # a file added to the geometry changes it too
            changed = run.workspace.root / run.specs[GEOMETRY].own / "added.xml"
        else:
            changed = run.results[stage_task("simulation", "gamma")].output
        with changed.open("ab") as handle:
            handle.write(b"more")
        return publish(run, *rest)

    monkeypatch.setattr(_session, "publish", publishing)
    with pytest.raises(RunError, match=rf"^{named} changed after it was made, so the record"):
        evaluated(session_of(workers), {RADIUS: 300.0}, tmp_path / "a")
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()


def test_a_file_not_there_as_the_record_is_written_is_lost_never_changed(
    tmp_path: Path, session_of: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    # every task found it; where the record is written it is not seen: that says nothing of
    # what was made, and used to stop a study as a file that changed does
    stack.install(monkeypatch)
    monkeypatch.setattr(_files, "GONE_LOOKS", (0.0, 0.0))
    publish = _session.publish

    def publishing(run: Any, *rest: Any) -> Any:
        run.results[stage_task("simulation", "gamma")].output.unlink()
        return publish(run, *rest)

    monkeypatch.setattr(_session, "publish", publishing)
    with pytest.raises(InfrastructureLossError, match="gamma/simulation#events is not there"):
        evaluated(session_of("inline"), {RADIUS: 300.0}, tmp_path / "a")
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()


def test_a_footprint_not_seen_as_the_record_is_written_is_read_again_then_lost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # made where its stage ran: read at once where the record is written, a miss stopped the
    # study ("its footprint is not there as recorded"); and a look that finds it says nothing
    # of the read after it, so the read itself is what is tried again
    from k4opt.execution._baseline import FootprintGoneError, recorded_footprint

    footprint = tmp_path / "footprint.json.gz"
    with pytest.raises(FootprintGoneError, match="cannot be read"):
        recorded_footprint(footprint, "0" * 64, "gamma/simulation", "advice")
    footprint.write_bytes(b"other bytes")
    with pytest.raises(ProvenanceError, match="is not the file its record names") as other:
        recorded_footprint(footprint, "0" * 64, "gamma/simulation", "advice")
    assert not isinstance(other.value, FootprintGoneError)

    monkeypatch.setattr(_files.time, "sleep", lambda pause: None)
    reads: list[Path] = []

    def late(path: Path, sha256: object, stage: str, advice: str) -> Any:
        reads.append(path)
        if len(reads) < 3:
            raise FootprintGoneError("not there")
        return "the footprint"

    monkeypatch.setattr(_publish, "recorded_footprint", late)
    assert _publish._seen(footprint, "0" * 64, "gamma/simulation") == "the footprint"
    assert len(reads) == 3

    def never(path: Path, sha256: object, stage: str, advice: str) -> Any:
        reads.append(path)
        raise FootprintGoneError("not there")

    monkeypatch.setattr(_publish, "recorded_footprint", never)
    with pytest.raises(InfrastructureLossError, match=r"its footprint .* is not there"):
        _publish._seen(footprint, "0" * 64, "gamma/simulation")
    assert len(reads) == 3 + len(_files.GONE_LOOKS)

    def another(path: Path, sha256: object, stage: str, advice: str) -> Any:
        raise ProvenanceError("is not the file its record names")

    monkeypatch.setattr(_publish, "recorded_footprint", another)
    with pytest.raises(ProvenanceError, match="not the file"):  # other bytes: at once
        _publish._seen(footprint, "0" * 64, "gamma/simulation")


def test_an_outcome_that_says_its_job_could_not_write_is_run_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # a job that could not make its evaluator's directory where it ran wrote that into its
    # outcome, in the run directory: it can be written, so the attempt is run again, and no
    # study stops for it
    from types import SimpleNamespace

    said = UnfencedLossError("gamma/test: cannot create evaluator directory: Input/output error")
    monkeypatch.setattr(_drive, "read_outcome", lambda *given: ({}, "0" * 64))
    monkeypatch.setattr(_drive, "decode", lambda held, spec: (said, None))
    task = SimpleNamespace(id=stage_task("simulation", "gamma"))
    spec = SimpleNamespace(attempt="0" * 16)
    taken, _ = _drive._taken(SimpleNamespace(ran={}), task, spec, tmp_path, "samples")  # type: ignore[arg-type]
    assert isinstance(taken, InfrastructureLossError)
    assert not isinstance(taken, UnfencedLossError) and str(taken) == str(said)


def threaded(path: Path, threads: int) -> Path:
    """``path``'s problem with the gamma simulation run on ``threads`` threads."""
    document = yaml.safe_load(path.read_text())
    document["samples"]["gamma"]["simulation"]["numberOfThreads"] = threads
    path.write_text(yaml.safe_dump(document))
    return path


def test_a_simulation_on_several_threads_holds_as_many_workers(
    tmp_path: Path,
    doc: dict[str, Any],
    marks: Path,
    session_of: Opener,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    problem = threaded(write_problem(tmp_path / "threads.yaml", doc), 2)
    stack.install(monkeypatch, marks, **{"*": {"await": 2}})  # each waits for the other
    outcome = evaluated(session_of(3, problem), {RADIUS: 450.0}, tmp_path / "a")  # 2 + 1 slots
    assert outcome.candidate.status == "valid", outcome.candidate.message
    simulated = verified(outcome)["samples"]["gamma"]["stages"]["simulation"]
    assert "--numberOfThreads=2" in simulated["argv"]

    stack.install(monkeypatch, marks)
    session = session_of(2, problem)  # the gamma simulation takes both workers: it runs alone
    assert not [warning for warning in session.warnings if "threads" in warning]
    outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "b", statistics(session.spec))
    assert outcome.candidate.status == "valid", outcome.candidate.message
    times = {name: (marks / f"b.{name}.started").stat().st_mtime_ns for name in ("gamma", "pion")}
    ended = {name: (marks / f"b.{name}.ended").stat().st_mtime_ns for name in times}
    first, second = sorted(times, key=times.__getitem__)
    assert ended[first] <= times[second]  # one after the other
    warned = [warning for warning in session_of(1, problem).warnings if "threads" in warning]
    assert warned == [
        "gamma/simulation simulates with 2 threads, more than the 1 worker(s) of the session: it "
        "runs alone, on 2 processors"
    ]


# --- how much memory each task took ------------------------------------------------------------

MIB = 1 << 20


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc/self/clear_refs is Linux's")
def test_each_task_records_its_own_peak_memory_in_reused_workers(
    tmp_path: Path,
    doc: dict[str, Any],
    marks: Path,
    session_of: Opener,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    problem = write_problem(tmp_path / "probe.yaml", doc, ("p",))
    stack.install(monkeypatch, marks, **{"a.gamma": {"allocate": 300}})
    probe(monkeypatch, **{"a.p": {"allocate": 200}})
    session = session_of(2, problem)
    big = verified(session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec)))
    # the same two workers, another geometry (the same one would reuse a's simulations)
    small = verified(session.evaluate({RADIUS: 460.0}, tmp_path / "b", statistics(session.spec)))
    for summary in (big, small):
        for sample in ("gamma", "pion"):
            simulated = summary["samples"][sample]["stages"]["simulation"]["peak_memory_bytes"]
            assert simulated["process"] > 0 and simulated["program"] > 0
        assert summary["geometry"]["peak_memory_bytes"]["program"] is None
    stages = {
        run: summary["samples"]["gamma"]["stages"]["simulation"]["peak_memory_bytes"]["program"]
        for run, summary in (("a", big), ("b", small))
    }
    assert stages["a"] >= 300 * MIB > stages["b"] + 200 * MIB  # ddsim, and only ddsim
    probed = {
        run: summary["samples"]["gamma"]["evaluations"]["p"]["peak_memory_bytes"]
        for run, summary in (("a", big), ("b", small))
    }
    assert probed["a"]["process"] >= 200 * MIB > probed["b"]["process"] + 100 * MIB
    assert probed["a"]["program"] is None
    # what the worker held while ddsim ran is its own, not ddsim's
    simulated = big["samples"]["gamma"]["stages"]["simulation"]["peak_memory_bytes"]
    assert simulated["process"] < 300 * MIB


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc/self/clear_refs is Linux's")
def test_what_making_the_instance_took_counts_in_a_worker(
    tmp_path: Path,
    doc: dict[str, Any],
    session_of: Opener,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    problem = write_problem(tmp_path / "probe.yaml", doc, ("p",))
    stack.install(monkeypatch)
    probe(monkeypatch, init={"allocate": 300})  # in __init__, released before evaluate()
    summary = verified(evaluated(session_of(2, problem), {RADIUS: 450.0}, tmp_path / "a"))
    memory = summary["samples"]["gamma"]["evaluations"]["p"]["peak_memory_bytes"]
    assert memory["process"] >= 300 * MIB


def test_what_making_the_instance_took_counts_in_the_tasks_time(
    tmp_path: Path,
    doc: dict[str, Any],
    session_of: Opener,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    problem = write_problem(tmp_path / "probe.yaml", doc, ("p",))
    stack.install(monkeypatch)
    probe(monkeypatch, init={"sleep": 0.5})
    outcome = evaluated(session_of(2, problem), {RADIUS: 450.0}, tmp_path / "a")
    (result,) = [r for r in outcome.candidate.results.values() if r.id.label == "gamma/p"]
    assert result.record is not None and result.record.elapsed_seconds is not None
    assert result.elapsed_seconds is not None and result.elapsed_seconds >= 0.5  # the task
    assert result.record.elapsed_seconds < 0.5  # its evaluate() call alone


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc/self/clear_refs is Linux's")
def test_with_one_job_the_session_records_its_own_peak_memory(
    tmp_path: Path, session_of: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A program this process starts never reports less than this process's own peak (Linux keeps
    # it across exec), which grows over a test session: gamma takes 200 MiB beyond it.
    floor = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024  # Linux's are KiB
    told = floor // MIB + 200
    stack.install(monkeypatch, **{"gamma": {"allocate": told}})
    summary = verified(evaluated(session_of("inline"), {RADIUS: 450.0}, tmp_path / "a"))
    memory = {
        sample: summary["samples"][sample]["stages"]["simulation"]["peak_memory_bytes"]
        for sample in ("gamma", "pion")
    }
    assert memory["gamma"]["program"] >= told * MIB > memory["pion"]["program"]
    assert summary["samples"]["gamma"]["evaluations"]["test.cell_count"]["peak_memory_bytes"][
        "process"
    ] == pytest.approx(memory["pion"]["process"], rel=0.5)  # this process, not ddsim


# --- what fails where ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("told", "error"), [("raise", "ValueError: "), ("contract", "evaluate() failed: ")]
)
def test_an_exception_in_a_worker_stops_its_candidate_with_its_traceback(
    tmp_path: Path,
    doc: dict[str, Any],
    session_of: Opener,
    monkeypatch: pytest.MonkeyPatch,
    told: str,
    error: str,
) -> None:
    problem = write_problem(tmp_path / "probe.yaml", doc, ("p",))
    stack.install(monkeypatch)
    probe(monkeypatch, **{"a.p": {told: "no measurement here"}})
    session = session_of(2, problem)
    with pytest.raises(EvaluationContractError, match="no measurement here") as raised:
        session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    # the line of the evaluator, and where the traceback is
    message = str(raised.value)
    said = re.search(r"\((/.*worker_probe\.py):(\d+)\); see (.*/evaluator\.log)$", message)
    assert said is not None and f"{error}no measurement here" in message
    line = Path(said[1]).read_text().splitlines()[int(said[2]) - 1]
    assert "raise " in line or "EvaluationContractError" in line
    log = (tmp_path / "a" / said[3]).read_text()
    assert log.startswith("Traceback") and f"line {said[2]}, in evaluate" in log
    cause = raised.value.__cause__
    assert isinstance(cause, _worker.RemoteTraceback) and "worker_probe.py" in str(cause)
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()
    # the session goes on, with the same worker processes
    assert (
        session.evaluate({RADIUS: 450.0}, tmp_path / "b", statistics(session.spec)).candidate.status
        == "valid"
    )


@needs_tracing
def test_two_stages_of_a_candidate_that_read_an_input_as_two_files_refuse_its_record(
    tmp_path: Path, marks: Path, session_of: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    # gamma reads the calibration and ends; another process changes it; then pion reads it
    calibration = tmp_path / "calibration.json"
    calibration.write_text("X")
    read = [str(calibration)]
    stack.install(
        monkeypatch, marks, gamma={"read": read}, pion={"await": ["changed"], "read": read}
    )

    def change_between_them() -> None:  # once gamma's footprint says what it read
        attempts = tmp_path / "a" / "samples" / "gamma" / "simulation" / "attempts"
        assert stack.eventually(lambda: any(attempts.glob(f"*/{FOOTPRINT}")))
        calibration.write_text("Y")
        (marks / "changed").touch()

    changing = threading.Thread(target=change_between_them)
    changing.start()
    session = session_of(2, observe="files")
    # pion began before the change: what it read is not known, and the change is seen at publish
    with pytest.raises(ProvenanceError, match=re.escape(str(calibration))):
        session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    changing.join()
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()


def test_two_stages_that_read_an_input_as_two_files_are_named() -> None:
    # one after the other, each identified it whole: it changed between them
    def read(sample: str, identity: str, key: str = "observed") -> TaskResult:
        undeclared = FrozenMap({"/data/calibration.json": identity})
        provenance = FrozenMap({key: FrozenMap({"undeclared": undeclared})})
        return TaskResult(stage_task("simulation", sample), DONE, provenance=provenance)

    same = [read("gamma", "sha256:x"), read("pion", "sha256:x", REUSED)]
    assert observed_inputs(same) == {"/data/calibration.json": "sha256:x"}
    unknown = [read("gamma", "sha256:x"), read("pion", None)]  # type: ignore[arg-type]
    assert observed_inputs(unknown) == {"/data/calibration.json": "sha256:x"}
    with pytest.raises(
        ProvenanceError,
        match="not the same file for gamma/simulation and pion/simulation: it changed between",
    ):
        observed_inputs([read("gamma", "sha256:x"), read("pion", "sha256:y", REUSED)])


def test_an_exception_that_cannot_be_rebuilt_is_raised_as_a_task_error() -> None:
    class OddError(Exception):
        def __init__(self, first: str, second: str) -> None:
            super().__init__(f"{first} {second}")

    failure = _worker.Failure.of(OddError("two", "arguments"))
    assert failure.exception is None
    error = failure.error()
    assert isinstance(error, _worker.TaskError)
    assert str(error).endswith("OddError: two arguments")
    assert isinstance(error.__cause__, _worker.RemoteTraceback)


_KILLS: dict[str, tuple[str, str]] = {
    # what is killed: (who is told, and how), and what the loss says
    "ddsim": ("ddsim", "its program was killed by SIGKILL"),
    "the worker during ddsim": ("ddsim-parent", "died (killed by SIGKILL)"),
    "the worker during an evaluation": ("probe", "died (killed by SIGKILL)"),
    # stopped as a batch system, or a person, stops a process: the worker unwinds, and ends by
    # the signal, not with an exit status of its own that would read as its code's
    "the worker during an evaluation, by SIGTERM": ("probe", "died (killed by SIGTERM)"),
}


def _kill(monkeypatch: pytest.MonkeyPatch, marks: Path, killed: str, once: Path | None) -> None:
    """Have ``killed`` killed like the kernel's OOM killer does, every time, or the first time
    alone if ``once`` is a file not made yet."""
    who, _ = _KILLS[killed]
    first = {} if once is None else {"once": str(once)}
    if who == "probe":
        stack.install(monkeypatch, marks)
        how = "SIGTERM" if "SIGTERM" in killed else True
        probe(monkeypatch, **{"a.p": {"kill": how, **first}})
        return
    kill = "self" if who == "ddsim" else "parent"
    extra = {} if kill == "self" else {"sleep": 600}
    stack.install(monkeypatch, marks, **{"a.gamma": {"kill": kill, **extra, **first}})
    probe(monkeypatch)


def test_a_worker_that_died_while_it_was_sent_something_leaves_nothing_on_the_terminal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    said: list[object] = []
    monkeypatch.setattr(sys, "unraisablehook", said.append)

    def dead(*args: Any, **kwargs: Any) -> subprocess.Popen[bytes]:
        process = popen(*args, **kwargs)
        process.kill()
        process.wait()
        return process

    popen = subprocess.Popen
    monkeypatch.setattr(_process.subprocess, "Popen", dead)
    session: Any = SimpleNamespace(more=bytes(10**7))  # than a pipe holds: half of it is sent
    backend = _process.ProcessBackend(session, 1)
    worker = backend._spawn()
    assert isinstance(worker.lost, OSError)
    backend._end(worker)
    del worker
    gc.collect()
    assert said == []


@pytest.mark.parametrize("observe", ["none", "files"])
@pytest.mark.parametrize("workers", [1, 2])
@pytest.mark.parametrize("killed", list(_KILLS))
def test_a_process_killed_from_outside_once_runs_again_as_a_new_attempt(
    tmp_path: Path,
    doc: dict[str, Any],
    marks: Path,
    session_of: Opener,
    monkeypatch: pytest.MonkeyPatch,
    killed: str,
    workers: int,
    observe: Observation,
) -> None:
    # the kernel's OOM killer, or anyone, killing what ran the task says nothing about the
    # candidate: the attempt is lost, and the task runs again as a new one, which the record
    # names with the lost one beside it
    problem = write_problem(tmp_path / "probe.yaml", doc, ("p",))
    _kill(monkeypatch, marks, killed, tmp_path / "killed-once")
    session = session_of(workers, problem, observe)
    outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    assert outcome.candidate.status == "valid", outcome.candidate.message
    summary = verified(outcome)
    task = (
        summary["samples"]["gamma"]["evaluations"]["p"]
        if "evaluation" in killed
        else summary["samples"]["gamma"]["stages"]["simulation"]
    )
    (lost,) = task["lost"]
    assert lost["cause"] == "unexplained" and _KILLS[killed][1] in lost["message"]
    assert lost["attempt"] != task["attempt"]
    assert task["ran"]["host"]
    directory = (
        "samples/gamma/evaluators/p" if "evaluation" in killed else "samples/gamma/simulation"
    )
    left = json.loads(
        (outcome.run_dir / directory / "attempts" / f"{lost['attempt']}.outcome.json").read_text()
    )
    assert left["abandoned"]["cause"] == "unexplained"  # given up: nothing of it is ever taken
    assert eventually(lambda: not any(alive(pid) for pid in stack.started(marks).values()))


@pytest.mark.parametrize("required", [True, False])
@pytest.mark.parametrize("killed", list(_KILLS))
def test_a_process_always_killed_from_outside_stops_its_candidate_without_a_record(
    tmp_path: Path,
    doc: dict[str, Any],
    marks: Path,
    session_of: Opener,
    monkeypatch: pytest.MonkeyPatch,
    killed: str,
    required: bool,
) -> None:
    # no verdict without evidence: a task whose every attempt is killed from outside never
    # fails, not even a diagnostic; its candidate stops without a record, for its caller to
    # evaluate again, and the session goes on
    problem = write_problem(tmp_path / "probe.yaml", doc, ("p",), required=required)
    _kill(monkeypatch, marks, killed, None)
    session = session_of(2, problem)
    with pytest.raises(UnexplainedLossError, match="attempt 3; the 2 before it lost too") as raised:
        session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    assert _KILLS[killed][1] in str(raised.value)
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()
    assert eventually(lambda: not any(alive(pid) for pid in stack.started(marks).values()))
    again = session.evaluate({RADIUS: 450.0}, tmp_path / "b", statistics(session.spec))
    assert again.candidate.status == "valid", again.candidate.message


def test_a_candidate_that_reused_a_stage_of_one_whose_evaluation_was_lost_is_lost_with_it(
    tmp_path: Path,
    doc: dict[str, Any],
    marks: Path,
    session_of: Opener,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # b reuses the simulation a made, then every attempt of a's evaluation is killed: a is lost,
    # without a record that b's could name. That says nothing about b either: it is lost the
    # same way, never refused as an error of its own, and both evaluate again
    problem = write_problem(tmp_path / "probe.yaml", doc, ("p",))
    stack.install(monkeypatch, marks, **{"*": {"sleep": 1}})
    probe(monkeypatch, **{"a.p": {"kill": True}})
    session = session_of(2, problem)
    requests = [RunRequest({RADIUS: 450.0}, tmp_path / name, BOTH) for name in "ab"]
    with session.evaluate_each(requests) as evaluations:
        outcomes = {Path(request.output).name: outcome for request, outcome in evaluations}
    assert sorted(stack.started(marks)) == ["a.gamma", "a.pion"]  # b reused both simulations
    assert isinstance(outcomes["a"], UnexplainedLossError)
    lost = outcomes["b"]
    assert isinstance(lost, UnexplainedLossError), lost
    assert "whose evaluation was lost" in str(lost)
    assert not (tmp_path / "b" / SUMMARY_NAME).exists()
    probe(monkeypatch)  # no longer killed
    again = [RunRequest({RADIUS: 450.0}, tmp_path / name, BOTH, again=True) for name in "ab"]
    with session.evaluate_each(again) as evaluations:  # each where it was, in new attempts
        for _, outcome in evaluations:
            assert isinstance(outcome, RunOutcome), outcome
            assert outcome.candidate.status == "valid", outcome.candidate.message
            verified(outcome)


def test_a_worker_that_cannot_be_started_loses_its_attempt_and_fails_nothing(
    tmp_path: Path,
    doc: dict[str, Any],
    session_of: Opener,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # no process to be had for a moment (EAGAIN): the task never began, so it runs again
    problem = write_problem(tmp_path / "probe.yaml", doc, ("p",))
    stack.install(monkeypatch)
    probe(monkeypatch)
    session = session_of(2, problem)
    spawn, failed = _process.ProcessBackend._spawn, []

    def spawning(self: Any) -> Any:
        if not failed:
            failed.append(1)
            raise BlockingIOError(errno.EAGAIN, "Resource temporarily unavailable")
        return spawn(self)

    monkeypatch.setattr(_process.ProcessBackend, "_spawn", spawning)
    outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    assert outcome.candidate.status == "valid", outcome.candidate.message
    (lost,) = _lost_in(verified(outcome))
    assert lost["cause"] == "infrastructure"
    assert "could not be started" in lost["message"]
    assert "temporarily unavailable" in lost["message"]


@pytest.mark.parametrize(
    ("where", "name", "says"),
    [
        (_drive, "publish_outcome", "could not be written"),  # of a task that ended well
        (_drive, "accept", "could not be accepted"),
        (_publish, "write_json", "cannot write summary"),
    ],
)
def test_a_run_directory_that_cannot_be_written_loses_the_candidate_and_fails_nothing(
    tmp_path: Path,
    doc: dict[str, Any],
    session_of: Opener,
    monkeypatch: pytest.MonkeyPatch,
    where: Any,
    name: str,
    says: str,
) -> None:
    # its tasks ended, but what they left, the attempt accepted or the record cannot be written:
    # the filesystem's failure, never the candidate's. It stops without a record, as one whose
    # directory cannot be written (an optimizer stops its study, the trial still to evaluate)
    problem = write_problem(tmp_path / "probe.yaml", doc, ("p",))
    stack.install(monkeypatch)
    probe(monkeypatch)
    session = session_of(1, problem)
    real, failed = getattr(where, name), []

    def failing(*args: Any, **more: Any) -> Any:
        if not failed:
            failed.append(1)
            raise OSError(errno.EIO, "Input/output error")
        return real(*args, **more)

    monkeypatch.setattr(where, name, failing)
    with pytest.raises(UnfencedLossError, match=says) as raised:
        session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    assert "Input/output error" in str(raised.value) and failed
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()
    again = session.evaluate({RADIUS: 450.0}, tmp_path / "b", statistics(session.spec))
    assert again.candidate.status == "valid", again.candidate.message


@pytest.mark.parametrize("crashed", ["ddsim", "the worker during an evaluation"])
def test_a_process_that_crashes_on_its_own_fails_its_task(
    tmp_path: Path,
    doc: dict[str, Any],
    session_of: Opener,
    monkeypatch: pytest.MonkeyPatch,
    crashed: str,
) -> None:
    # a crash signal is the code's own: its task fails, recorded, as an exit status would
    problem = write_problem(tmp_path / "probe.yaml", doc, ("p",))
    if crashed == "ddsim":
        stack.install(monkeypatch, **{"a.gamma": {"crash": True}})
        probe(monkeypatch)
    else:
        stack.install(monkeypatch)
        probe(monkeypatch, **{"a.p": {"crash": True}})
    session = session_of(2, problem)
    outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    assert outcome.candidate.status == "failed"
    summary = verified(outcome)
    task = (
        summary["samples"]["gamma"]["stages"]["simulation"]
        if crashed == "ddsim"
        else summary["samples"]["gamma"]["evaluations"]["p"]
    )
    assert task["status"] == "failed" and "SIGSEGV" in task["message"]
    assert "lost" not in task


def test_a_worker_that_died_while_idle_is_replaced_without_failing_a_task(
    tmp_path: Path, session_of: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    stack.install(monkeypatch)
    session = session_of(2)
    (idle,) = stack.workers()  # the one the session started when it opened
    os.kill(idle, signal.SIGKILL)
    assert eventually(lambda: not alive(idle))
    outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    assert outcome.candidate.status == "valid", outcome.candidate.message


# --- stopping ---------------------------------------------------------------------------------


@pytest.mark.parametrize("closed", ["the evaluations", "the session"])
def test_closing_stops_every_worker_and_simulation_still_running(
    tmp_path: Path,
    marks: Path,
    session_of: Opener,
    monkeypatch: pytest.MonkeyPatch,
    closed: str,
) -> None:
    stack.install(monkeypatch, marks, **{"b.gamma": {"sleep": 600}, "b.pion": {"sleep": 600}})
    session = session_of(3)
    evaluations = session.evaluate_each(
        [
            RunRequest({RADIUS: 450.0}, tmp_path / "a", BOTH),
            RunRequest({RADIUS: 460.0}, tmp_path / "b", BOTH),
        ]
    )
    _, outcome = next(evaluations)
    assert isinstance(outcome, RunOutcome) and outcome.candidate.status == "valid"
    assert eventually(lambda: any(run.startswith("b.") for run in stack.started(marks)))
    sleeping = [pid for run, pid in stack.started(marks).items() if run.startswith("b.")]
    running = stack.workers()
    assert running
    if closed == "the session":
        session.close()
        assert stack.workers() == [] and not any(alive(pid) for pid in running)
    else:
        evaluations.close()
    assert eventually(lambda: not any(alive(pid) for pid in sleeping))
    assert not (tmp_path / "b" / SUMMARY_NAME).exists()
    assert list(evaluations) == []
    # a closed session starts new workers when it evaluates again
    assert (
        session.evaluate({RADIUS: 450.0}, tmp_path / "c", statistics(session.spec)).candidate.status
        == "valid"
    )


@pytest.mark.parametrize(
    "signum",
    [pytest.param(signal.SIGINT, id="SIGINT"), pytest.param(signal.SIGTERM, id="SIGTERM")],
)
def test_interrupting_the_command_leaves_no_worker_nor_simulation(
    tmp_path: Path,
    problem: Path,
    marks: Path,
    monkeypatch: pytest.MonkeyPatch,
    signum: signal.Signals,
) -> None:
    stack.install(monkeypatch, marks, **{"*": {"sleep": 600}})
    path = os.pathsep.join(
        [str(stack.FAKE_STACK / "python"), str(REPO), os.environ.get("PYTHONPATH", "")]
    )
    command = [*K4OPT, "evaluate", str(evaluation_study(problem))]
    command += [
        "--evaluator",
        f"test.cell_count={CELL_COUNT}",
        "--param",
        f"{RADIUS}=450",
        "--workers",
        "2",
    ]
    command += ["--output", str(tmp_path / "a")]
    process = subprocess.Popen(
        command, env=os.environ | {"PYTHONPATH": path}, stderr=subprocess.PIPE
    )
    try:
        assert eventually(lambda: len(stack.started(marks)) == 2), process.stderr
        running = stack.workers(process.pid)
        sleeping = list(stack.started(marks).values())
        assert len(running) == 2
        process.send_signal(signum)
        process.wait(timeout=30)
    finally:
        process.kill()
        process.wait()
        assert process.stderr is not None
        process.stderr.close()
    assert eventually(lambda: not any(alive(pid) for pid in [*running, *sleeping]))
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()


def test_the_command_evaluates_with_several_workers(
    tmp_path: Path,
    problem: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    stack.install(monkeypatch, **{"pion": {"allocate": 300}})
    output = tmp_path / "a"
    argv = [
        "evaluate",
        str(evaluation_study(problem)),
        "--evaluator",
        f"test.cell_count={CELL_COUNT}",
        "--param",
        f"{RADIUS}=450",
    ]
    assert main([*argv, "--workers", "2", "--output", str(output)]) == 0, capsys.readouterr().err
    if sys.platform.startswith("linux"):  # the task that needs most: the pions' ddsim
        line = next(x for x in capsys.readouterr().out.splitlines() if x.startswith("memory:"))
        assert " per task (estimate), for pion/simulation (k4opt " in line and ", ddsim 3" in line
    summary = json.loads((output / SUMMARY_NAME).read_text())
    assert summary["environment"]["observed"]["execution"] == {
        "backend": "process",
        "workers": 2,
    }
    assert stack.workers() == []  # the command's session closed its workers
    assert main([*argv, "--workers", "0", "--output", str(tmp_path / "b")]) == 1
    assert (
        "workers must be a positive integer, 'auto' or 'inline', got 0" in capsys.readouterr().err
    )


# --- what the workers must share with the session ---------------------------------------------


def test_a_worker_runs_with_what_the_session_identified_not_what_a_library_set_beneath_it(
    problem: Path,
) -> None:
    from tests.support.common import set_beneath_python

    # ROOT's interpreter sets CLING_PREBUILT_MODULE_PATH so, once the coordinator used it; a
    # session starts one worker when it opens, which refuses another environment than its own
    with set_beneath_python("CLING_PREBUILT_MODULE_PATH", "/cvmfs/root/lib:"):
        EvaluationSession.open(problem, [cell_count()], workers=2).close()


def test_a_worker_whose_evaluator_sets_a_variable_when_imported_refuses_to_start(
    tmp_path: Path, problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = REPO / "tests" / "support" / "cell_count.py"
    module = tmp_path / "count_setting_a_variable.py"
    setting = 'import os\nos.environ["IMPORTED_IN"] = str(os.getpid())\n'
    module.write_text(setting + source.read_text())
    monkeypatch.setenv("IMPORTED_IN", "")  # restored after the test, whatever the import sets
    implementation = load_evaluator(f"{module}:CellCount")  # here, with this process's id
    message = "once it loaded the evaluators: its software differs: .* differs in IMPORTED_IN"
    with pytest.raises(RunError, match=message):
        EvaluationSession.open(problem, [implementation], workers=2)
    assert stack.workers() == []


def test_a_worker_rebuilds_the_session_from_plain_data(
    problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "path", list(sys.path))  # which a worker takes the session's of
    with EvaluationSession.open(problem, [cell_count()]) as session:
        environment = session.identity()["environment"]
        assert isinstance(environment, dict)
        described = _worker.session_spec(
            session._context,
            session._binding.evaluations,
            environment,
            session._baseline.software,
        )
    told: list[int] = []
    rebuilt = _worker.Session.of(pickle.loads(pickle.dumps(described)), started=told.append)
    assert rebuilt.context == session._context
    assert rebuilt.bound == dict(session._binding.evaluations)
    for stages in rebuilt.context.contexts.values():  # what only a worker's stages do
        assert stages.started == told.append and stages.die_with_parent
    assert not any(stages.die_with_parent for stages in session._context.contexts.values())


def test_a_worker_that_cannot_be_made_to_end_with_the_session_refuses_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_worker, "_PR_SET_PDEATHSIG", 0x7FFF)  # no option of prctl(2)
    refused = _worker._die_with(os.getppid())
    if sys.platform.startswith("linux"):
        assert refused is not None
        assert "cannot be made to end with the session (prctl: Invalid argument)" in refused
    ours, theirs = multiprocessing.Pipe()
    ours.send("the session")
    assert _worker.serve(theirs, "why not") == 1
    assert ours.recv() == ("refused", "why not")


# an evaluator file whose import hangs in a worker of this process once a marker file exists
HANGING = """\
import os, time
from pathlib import Path

if os.getppid() == {parent} and Path({marker!r}).exists():
    time.sleep(600)
"""


CRASHING = """\
import os, signal
from pathlib import Path

if os.getppid() == {parent} and Path({marker!r}).exists():
    Path({marker!r}).unlink()  # once: the next worker sets up
    os.kill(os.getpid(), signal.SIGSEGV)
"""


def test_a_worker_that_crashes_while_it_sets_up_loses_its_attempt_and_fails_nothing(
    tmp_path: Path, problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # a library that crashes as a worker loads the session (on this node, this time) crashed
    # before anything of the task ran: a crash signal then says nothing about the candidate,
    # as one during the task would. The attempt is lost and the task runs again
    stack.install(monkeypatch)
    marker = tmp_path / "crash"
    crashing = tmp_path / "crashing_count.py"
    source = (REPO / "tests" / "support" / "cell_count.py").read_text()
    crashing.write_text(CRASHING.format(parent=os.getpid(), marker=str(marker)) + source)
    implementation = load_evaluator(f"{crashing}:CellCount")
    with EvaluationSession.open(problem, [implementation], workers=2) as session:
        marker.touch()  # the second worker starts once both simulations are ready, and crashes
        outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
        assert outcome.candidate.status == "valid", outcome.candidate.message
        assert not marker.exists()  # a worker did crash as it was set up
        (lost,) = _lost_in(verified(outcome))
        assert lost["cause"] == "unexplained"
        assert "SIGSEGV" in lost["message"] and "while it was set up" in lost["message"]
    assert stack.workers() == []


@pytest.mark.parametrize("hangs", ["the first worker", "a later worker"])
def test_a_worker_that_hangs_while_it_sets_up_is_stopped(
    tmp_path: Path, problem: Path, monkeypatch: pytest.MonkeyPatch, hangs: str
) -> None:
    stack.install(monkeypatch)
    marker = tmp_path / "hang"
    hanging = tmp_path / "hanging_count.py"
    source = (REPO / "tests" / "support" / "cell_count.py").read_text()
    hanging.write_text(HANGING.format(parent=os.getpid(), marker=str(marker)) + source)
    implementation = load_evaluator(f"{hanging}:CellCount")
    message = r"a worker process did not set up the session within 2 s .* and was stopped"
    if hangs == "the first worker":
        marker.touch()
        monkeypatch.setattr(_process, "_SETUP", 2.0)
        with pytest.raises(RunError, match=message):
            EvaluationSession.open(problem, [implementation], workers=2)
        assert stack.workers() == []
        return
    with EvaluationSession.open(problem, [implementation], workers=2) as session:
        marker.touch()  # the second worker starts once both simulations are ready
        monkeypatch.setattr(_process, "_SETUP", 2.0)
        # a worker that never sets up says nothing about the candidate: it is stopped, the
        # attempt it was to run is lost, and its task runs again, on the worker that works
        outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
        assert outcome.candidate.status == "valid", outcome.candidate.message
        lost = [each for each in _lost_in(verified(outcome)) if re.search(message, each["message"])]
        assert lost and all(each["cause"] == "unexplained" for each in lost)
        assert len(stack.workers()) == 1  # the one that set up; the hung one was stopped
    assert stack.workers() == []


def _lost_in(value: Any) -> list[dict[str, Any]]:
    """Every lost attempt a summary names, of whichever task."""
    if isinstance(value, dict):
        own = value.get("lost", []) if isinstance(value.get("lost"), list) else []
        return [*own, *(each for item in value.values() for each in _lost_in(item))]
    if isinstance(value, list):
        return [each for item in value for each in _lost_in(item)]
    return []


def test_a_task_that_cannot_be_sent_whole_stops_its_candidate_and_its_worker(
    tmp_path: Path, session_of: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    stack.install(monkeypatch)
    session = session_of(2)
    (ready,) = stack.workers()  # set up when the session opened
    sent = Connection.send

    def stalled(self: Connection, message: Any) -> None:
        if isinstance(message, tuple) and isinstance(message[0], TaskSpec):
            # the header of a message whose rest never comes: the worker waits for it, and
            # the send times out (SO_SNDTIMEO)
            os.write(self.fileno(), struct.pack("!i", 1000))
            raise BlockingIOError(errno.EAGAIN, "Resource temporarily unavailable")
        sent(self, message)

    monkeypatch.setattr(Connection, "send", stalled)
    message = r"geometry could not be sent to its worker process \(.*\); the worker was stopped"
    with pytest.raises(RunError, match=message):
        session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    assert not alive(ready)  # never written to again, and stopped
    monkeypatch.setattr(Connection, "send", sent)
    assert (
        session.evaluate({RADIUS: 450.0}, tmp_path / "b", statistics(session.spec)).candidate.status
        == "valid"
    )


def test_a_worker_that_sends_part_of_an_answer_is_stopped_with_its_candidate(
    tmp_path: Path,
    doc: dict[str, Any],
    session_of: Opener,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    problem = write_problem(tmp_path / "probe.yaml", doc, ("p",))
    stack.install(monkeypatch)
    probe(monkeypatch, **{"a.p": {"stall": True}})
    monkeypatch.setattr(_process, "_MESSAGE", 1.0)  # taken by each worker as it starts
    session = session_of(2, problem)
    message = r"gamma/p: a worker process sent part of an answer and nothing more for 1 s"
    with pytest.raises(RunError, match=message):
        session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()
    assert (
        session.evaluate({RADIUS: 450.0}, tmp_path / "b", statistics(session.spec)).candidate.status
        == "valid"
    )


def test_a_worker_found_dead_as_its_setup_deadline_passes_is_ended_once(tmp_path: Path) -> None:
    backend = _process.ProcessBackend(None, 2)  # type: ignore[arg-type]  # starts no worker
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait()
    ours, theirs = socket.socketpair()
    theirs.close()  # what the worker's death leaves: the end of the stream
    worker = _process._Worker(process, Connection(ours.detach()), setup=time.monotonic() - 1)
    task = Task(stage_task("simulation", "gamma"), directory="samples/gamma/simulation")
    worker.running = (_backends.Handle("w", task.id), TaskSpec("w", task))
    backend._workers.append(worker)
    ((handle, outcome, _),) = backend.wait(0)  # died, read first; the deadline then skips it
    assert handle.task == task.id
    # it died before it was set up: nothing of the task ran, so the attempt is lost, not failed
    assert isinstance(outcome, UnexplainedLossError)
    assert "died (exit status 0) while it was set up" in str(outcome)
    assert backend._workers == []


@pytest.mark.parametrize("workers", [1, 2, "auto"])
def test_an_evaluator_a_worker_cannot_load_again_is_refused_when_the_session_opens(
    problem: Path, workers: int | str
) -> None:
    # never evaluated inline instead: the session runs where it was asked to, or not at all
    with pytest.raises(RunError, match=r"was not loaded that way by k4opt\.evaluation.*inline"):
        EvaluationSession.open(problem, implementations(cell_count()()), workers=workers)  # type: ignore[arg-type]
    assert stack.workers() == []


def test_an_evaluator_given_as_it_is_evaluates_inline(
    tmp_path: Path, problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stack.install(monkeypatch)
    with EvaluationSession.open(problem, implementations(cell_count()())) as session:
        outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    assert outcome.candidate.status == "valid", outcome.candidate.message
    assert outcome.summary["environment"]["observed"]["execution"] == {
        "backend": "inline",
    }  # type: ignore[index]
    assert stack.workers() == []


@pytest.mark.parametrize(
    "differs", ["evaluator file", "evaluator helper", "k4opt code", "KEY4HEP_STACK", "a variable"]
)
def test_a_worker_that_would_not_run_what_the_session_runs_refuses_to_start(
    tmp_path: Path,
    problem: Path,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
    differs: str,
) -> None:
    source = REPO / "tests" / "support" / "cell_count.py"
    # one name per file: a module is imported once per path, and a test's directory may be
    # another's again once that one passed
    edited = tmp_path / f"edited_count_{differs.replace(' ', '_')}.py"
    helper = tmp_path / f"count_helper_{differs.replace(' ', '_')}.py"
    helper.write_text("value = 1\n")
    edited.write_text(f"import {helper.stem}\n" + source.read_text())
    request.addfinalizer(lambda: sys.modules.pop(helper.stem, None))
    implementation = load_evaluator(f"{edited}:CellCount")
    changed = rf"evaluator {edited}:CellCount: {edited} or a module it imports changed after the"
    if differs == "evaluator file":
        edited.write_text(edited.read_text() + "# edited after it was loaded\n")
        message = changed
    elif differs == "evaluator helper":
        helper.write_text("value = 2\n")
        message = changed
    elif differs == "k4opt code":
        monkeypatch.setattr(_worker, "code_fingerprint", lambda: "another checkout")
        message = "a worker process runs other k4opt code than the session"
    elif differs == "a variable":  # a worker launched otherwise than the session, as it were
        described = _session.session_spec
        monkeypatch.setattr(
            _session,
            "session_spec",
            lambda *args: described(
                *args[:3],
                replace(args[3], variables={**args[3].variables, "MY_SCALE": "0" * 64}),
            ),
        )
        message = "a worker process does not run as the session: its software .* in MY_SCALE"
    else:
        described = _session.session_spec
        monkeypatch.setattr(
            _session,
            "session_spec",
            lambda *args: described(
                *args[:2], {**args[2], "KEY4HEP_STACK": "/other/stack"}, args[3]
            ),
        )
        message = "does not run as the session: KEY4HEP_STACK is .*, not '/other/stack'"
    with pytest.raises(RunError, match=message):
        EvaluationSession.open(problem, [implementation], workers=2)
    assert stack.workers() == []


def test_workers_refuse_an_evaluator_whose_code_here_is_not_known(
    tmp_path: Path, problem: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    # imported here through a hook (perhaps from a cached .pyc), a worker would load it from its
    # source: the same hash, perhaps other code
    module = "count_through_a_hook"
    request.addfinalizer(lambda: sys.modules.pop(module, None))
    file = tmp_path / f"{module}.py"
    file.write_bytes((REPO / "tests" / "support" / "cell_count.py").read_bytes())
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(sys, "meta_path", [FromFile(module, file), *sys.meta_path])
    implementation = load_evaluator(f"{module}:CellCount")
    with pytest.raises(RunError, match="the code it runs here is not known to be the source"):
        EvaluationSession.open(problem, [implementation], workers=2)
    assert stack.workers() == []


# --- what candidates under way share: the files only their geometry names --------------------


@pytest.mark.parametrize("first", ["a", "b", None])
def test_concurrent_candidates_that_read_one_reference_alike_are_both_recorded_else_one(
    tmp_path: Path,
    doc: dict[str, Any],
    marks: Path,
    session_of: Opener,
    monkeypatch: pytest.MonkeyPatch,
    first: str | None,
) -> None:
    """Candidate ``b`` starts once the simulation of ``a`` did, after ``${CAD}/b.stl`` changed
    (unless ``first`` is ``None``); each simulation then puts back what its candidate read and
    waits as told, so that ``first`` ends first: the other is refused, whichever it is."""
    cad = tmp_path / "cad"
    cad.mkdir()
    model = cad / "b.stl"
    model.write_text("solid one")
    monkeypatch.setenv("CAD", str(cad))
    problem = write_problem(tmp_path / "cad.yaml", doc)
    data = yaml.safe_load(problem.read_text())
    choices = ["cad/support.stl", "${CAD}/b.stl"]
    data["parameters"]["support"] = {
        "targets": {"geometry": SUPPORT},
        "type": "categorical",
        "choices": choices,
    }
    problem.write_text(yaml.safe_dump(data))
    summary = {name: str(tmp_path / name / SUMMARY_NAME) for name in "ab"}
    told: dict[str, Any] = {
        "a": {
            "a.gamma": {"await": ["b.gamma.started"], "write": {str(model): "solid one"}},
            "b.gamma": {"await": [summary["a"]], "write": {str(model): "solid two"}},
        },
        "b": {"a.gamma": {"await": [summary["b"]], "write": {str(model): "solid one"}}},
        None: {"a.gamma": {"await": ["b.gamma.started"]}},
    }[first]
    stack.install(monkeypatch, marks, **told)
    candidate = {RADIUS: 450.0, "support": "${CAD}/b.stl"}

    def requests() -> Iterator[RunRequest]:
        yield RunRequest(candidate, tmp_path / "a", BOTH)
        # refused at once, so the session asks again: how to wait without holding it up
        while "a.gamma" not in stack.started(marks):
            yield RunRequest({RADIUS: 1000.0}, tmp_path / "never", BOTH)
        if first is not None:
            model.write_text("solid two")
        # the same reference, another radius: its own simulation (the same one would wait for a's)
        yield RunRequest(candidate | {RADIUS: 460.0}, tmp_path / "b", BOTH)

    with session_of(2, problem).evaluate_each(requests()) as evaluations:
        ended = {
            Path(request.output).name: outcome
            for request, outcome in evaluations
            if not isinstance(outcome, CandidateError)
        }
    assert sorted(ended) == ["a", "b"]
    if first is None:
        assert all(isinstance(outcome, RunOutcome) for outcome in ended.values())
        return
    second = "b" if first == "a" else "a"
    assert isinstance(ended[first], RunOutcome)
    assert verified(ended[first])["geometry"]["candidate_externals"]  # what it read
    refused = ended[second]
    assert isinstance(refused, RunError)
    assert "does not read the files it read for an earlier candidate" in str(refused)
    assert not (tmp_path / second / SUMMARY_NAME).exists()


def test_concurrent_candidates_each_run_with_their_own_stage_options(
    tmp_path: Path, marks: Path, doc: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    # the radius sets the geometry and a ddsim option: each worker runs each simulation with the
    # option of the candidate it belongs to, never another's, whatever ran in it before
    stack.install(monkeypatch, marks, **{"*": {"await": 2}})
    path = write_problem(tmp_path / "problem.yaml", doc)
    bound = yaml.safe_load(path.read_text())
    add_targets(
        bound["parameters"][RADIUS],
        simulation={"option": "physics.rangecut", "samples": ["gamma", "pion"]},
    )
    path.write_text(yaml.safe_dump(bound))
    radii = {"a": 300.0, "b": 400.0, "c": 500.0, "d": 350.0}
    requests = [RunRequest({RADIUS: r}, tmp_path / n, BOTH, {"name": n}) for n, r in radii.items()]
    with (  # unobserved: the fake ddsim waits for the other by listing a directory it changes
        EvaluationSession.open(path, [cell_count()], workers=2, observe="none") as session,
        session.evaluate_each(requests) as evaluations,
    ):
        ended = list(evaluations)
    assert stack.workers() == []
    assert len(ended) == len(radii)
    for request, outcome in ended:
        assert isinstance(outcome, RunOutcome), outcome
        radius = radii[request.run["name"]]  # type: ignore[index]
        summary = verified(outcome)
        for sample in ("gamma", "pion"):
            stage = summary["samples"][sample]["stages"]["simulation"]
            assert stage["definition"]["physics.rangecut"] == f"{radius!r}*mm"
            assert [a for a in stage["argv"] if a.startswith("--physics.rangecut")] == [
                f"--physics.rangecut={radius!r}*mm"
            ]


# --- a source of candidates that waits for one to end (WAIT) -----------------------------------


def test_a_source_that_waits_is_asked_again_only_once_a_candidate_ended(
    tmp_path: Path, marks: Path, session_of: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    stack.install(monkeypatch, marks)
    asked: list[str] = []
    ended: list[str] = []

    def source() -> Iterator[RunRequest | Wait]:
        asked.append("a")
        yield RunRequest({RADIUS: 300.0}, tmp_path / "a", BOTH, {"name": "a"})
        asked.append("wait")
        yield WAIT  # a slot is idle while a makes its geometry: nothing more until a ended
        assert ended == ["a"]
        asked.append("b")
        yield RunRequest({RADIUS: 400.0}, tmp_path / "b", BOTH, {"name": "b"})

    with session_of(2).evaluate_each(source()) as evaluations:
        for request, outcome in evaluations:
            assert isinstance(outcome, RunOutcome), outcome
            ended.append(request.run["name"])  # type: ignore[index]
    assert asked == ["a", "wait", "b"] and ended == ["a", "b"]


def test_closing_while_the_source_waits_stops_what_runs(
    tmp_path: Path, marks: Path, session_of: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    stack.install(monkeypatch, marks)

    def source() -> Iterator[RunRequest | Wait]:
        yield RunRequest({RADIUS: 300.0}, tmp_path / "a", BOTH, {"name": "a"})
        yield RunRequest({RADIUS: 400.0}, tmp_path / "b", BOTH, {"name": "b"})
        while True:
            yield WAIT

    with session_of(2).evaluate_each(source()) as evaluations:
        request, outcome = next(evaluations)
        assert isinstance(outcome, RunOutcome), outcome
    # the first that ended was yielded; the other one was stopped, and has no record
    finished = [name for name in "ab" if (tmp_path / name / SUMMARY_NAME).is_file()]
    assert finished == [request.run["name"]]  # type: ignore[index]


def test_an_error_of_a_waiting_source_stops_the_evaluation_after_what_ended(
    tmp_path: Path, marks: Path, session_of: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    stack.install(monkeypatch, marks)

    def source() -> Iterator[RunRequest | Wait]:
        yield RunRequest({RADIUS: 300.0}, tmp_path / "a", BOTH)
        yield WAIT
        raise ValueError("the optimizer broke")

    ended: list[object] = []
    with (
        pytest.raises(ValueError, match="the optimizer broke"),
        session_of(2).evaluate_each(source()) as evaluations,
    ):
        ended.extend(outcome for _, outcome in evaluations)
    # it ended, and was published, before the source was asked again
    assert [type(outcome) for outcome in ended] == [RunOutcome]
    assert (tmp_path / "a" / SUMMARY_NAME).is_file()


def test_a_candidate_held_for_the_record_of_another_still_counts_as_proposed(
    tmp_path: Path, doc: dict[str, Any], session_of: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    """a's last evaluation runs on after b, which reused a's simulations, ended: b is held until
    a is published. With two slots no third candidate is taken meanwhile, though a slot is idle:
    the source never has more than two candidates without an outcome."""
    path = write_problem(tmp_path / "problem.yaml", doc, probes=("slow",))
    release = tmp_path / "release"
    probe(monkeypatch, **{"a.slow": {"await": [str(release)]}})
    stack.install(monkeypatch)
    taken: list[str] = []
    told: list[str] = []
    under_way = [0]

    def requests() -> Iterator[RunRequest]:
        for name in ("a", "b", "c", "d"):
            assert len(taken) - len(told) < 2, f"{taken} proposed, only {told} told"
            taken.append(name)
            yield RunRequest({RADIUS: 450.0}, tmp_path / name, BOTH)

    def watch(now: Any) -> None:
        if under_way[0] == 2 and now.candidates == 1 and not release.exists():
            release.write_text("")  # b ended, held for a, whose evaluation goes on now
        under_way[0] = now.candidates

    session = session_of(2, path)
    with session.evaluate_each(requests(), activity=watch) as evaluations:
        outcomes = {}
        for request, outcome in evaluations:
            told.append(Path(request.output).name)
            outcomes[told[-1]] = outcome
    assert release.exists() and told[:2] == ["a", "b"]  # b handed on after a
    summaries = {name: verified(outcome) for name, outcome in outcomes.items()}  # type: ignore[arg-type]
    simulated = summaries["b"]["samples"]["gamma"]["stages"]["simulation"]
    assert simulated["reused"]["record"] == summaries["a"]["id"]
