"""An attempt of a task runs from a job file, in a process of its own, independently of the
coordinator that described it, and leaves what a worker of the coordinator would have left."""

from __future__ import annotations

import hashlib
import json
import os
import pickle
import stat
import subprocess
from collections.abc import Collection, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from k4opt.evaluation import EvaluationContractError
from k4opt.execution import EvaluationSession, RunError, RunOutcome
from k4opt.execution._attempts import new_attempt
from k4opt.execution._backends import LEFT, Completion, Handle
from k4opt.execution._process import ProcessBackend
from k4opt.execution._tasks import Observations, TaskSpec, Workspace
from k4opt.execution._worker import RemoteTraceback, SessionSpec
from k4opt.execution.batch._job import (
    FENCED,
    TERMINATED,
    Job,
    job_command,
    write_job,
    write_session,
)
from k4opt.record import SUMMARY_NAME
from tests.support import stack
from tests.support.common import accepted, scientific, tree_digest
from tests.support.geometry import MINI_GEO
from tests.support.problems import evaluated
from tests.unit.execution.test_parallel import (
    GAMMA_CELLS,
    RADIUS,
    classes_of,
    probe,
    verified,
    write_problem,
)


class Jobs:
    """A backend that runs each attempt as a job: written to a file, run from it in a process of
    its own, and taken back from the outcome the job wrote beside the attempt. A task that writes
    nothing, and so runs as no attempt, runs on ``local``, a worker of the session."""

    capacity = 1

    def __init__(self, session: SessionSpec, local: ProcessBackend, directory: Path) -> None:
        self.session, self.local, self.directory = session, local, directory
        self.roots: dict[str, Path | None] = {}
        self.ended: list[Completion] = []
        self.files: list[Path] = []

    def job(self, spec: TaskSpec, root: Path, seen: Observations) -> Job:
        """The job of the attempt ``spec`` of a task, naming the session's file."""
        session, sha256 = write_session(self.directory, self.session)
        return Job(session, sha256, spec, root, seen)

    def cost(self, cpus: int) -> int:
        return 1

    def open(self, workspace: Workspace) -> None:
        self.roots[workspace.id] = workspace.root
        self.local.open(workspace)

    def submit(self, spec: TaskSpec, seen: Observations) -> Handle:
        root, directory = self.roots[spec.workspace], spec.task.directory
        if spec.attempt is None or root is None or directory is None:
            return self.local.submit(spec, seen)
        path = self.directory / f"{spec.attempt}.job"
        write_job(path, self.job(spec, root, seen))
        self.files.append(path)
        done = subprocess.run(job_command(path), capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        handle = Handle(spec.workspace, spec.task.id, spec.attempt)
        self.ended.append((handle, LEFT, Observations()))  # what the job left, alone, in its file
        return handle

    def wait(self, timeout: float) -> list[Completion]:
        if self.ended:
            ended, self.ended = self.ended, []
            return ended
        return self.local.wait(timeout)

    def cancel(self, handles: Collection[Handle]) -> None:
        self.local.cancel(handles)

    def close_workspace(self, workspace: str) -> None:
        self.local.close_workspace(workspace)

    def close(self) -> None:
        self.local.close()


@pytest.fixture(autouse=True)
def mini_k4geo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("K4GEO", str(MINI_GEO))


@pytest.fixture
def problem(tmp_path: Path, doc: dict[str, Any]) -> Path:
    return write_problem(tmp_path / "probe.yaml", doc, ("p",))


@pytest.fixture
def sessions(problem: Path) -> Iterator[list[EvaluationSession]]:
    opened: list[EvaluationSession] = []
    yield opened
    for session in opened:
        session.close()
    assert stack.workers() == []


def opened(problem: Path, sessions: list[EvaluationSession]) -> EvaluationSession:
    session = EvaluationSession.open(
        problem, classes_of(problem), judgings=[GAMMA_CELLS], workers=1, observe="none"
    )
    sessions.append(session)
    return session


def as_jobs(session: EvaluationSession, directory: Path) -> Jobs:
    """``session``, its tasks run as :class:`Jobs` from files in ``directory``."""
    directory.mkdir()
    local = session._backend
    assert isinstance(local, ProcessBackend)
    jobs = Jobs(local._spec, local, directory)
    session._backend = jobs  # type: ignore[assignment]
    return jobs


def test_a_candidate_whose_tasks_ran_as_jobs_has_the_record_of_one_a_worker_ran(
    tmp_path: Path,
    problem: Path,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stack.install(monkeypatch, **{"gamma": {"hits": [[1, 2], [3], [4, 5, 6]]}})
    here = evaluated(opened(problem, sessions), {RADIUS: 450.0}, tmp_path / "here")
    remote = opened(problem, sessions)
    jobs = as_jobs(remote, tmp_path / "jobs")
    there = evaluated(remote, {RADIUS: 450.0}, tmp_path / "there")
    assert isinstance(here, RunOutcome) and isinstance(there, RunOutcome)
    # the same configuration, results and statuses; only how and where it ran differ
    assert scientific(verified(here)) == scientific(verified(there))
    assert there.candidate.status == "valid"
    # every task that writes ran as a job, from a file only its owner can read
    ran = [task for task in there.candidate.plan.tasks if task.directory is not None]
    assert len(jobs.files) == len(ran) >= 4
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in jobs.files)
    # each task's accepted attempt is the job's, with the outcome the job wrote
    for task in ran:
        directory = task.directory
        assert directory is not None
        named = json.loads((tmp_path / "there" / directory / "accepted.json").read_text())
        assert (jobs.directory / f"{named['attempt']}.job") in jobs.files
        left = accepted(tmp_path / "there", directory).with_suffix(".outcome.json")
        assert hashlib.sha256(left.read_bytes()).hexdigest() == named["outcome"]


def test_a_second_execution_of_a_job_writes_nothing(
    tmp_path: Path,
    problem: Path,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stack.install(monkeypatch)
    session = opened(problem, sessions)
    jobs = as_jobs(session, tmp_path / "jobs")
    evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    before = tree_digest(tmp_path / "a")
    for path in jobs.files:  # a batch system that starts each job again, under its id
        again = subprocess.run(job_command(path), capture_output=True, text=True)
        # its attempt ended: it has its outcome, so the job runs nothing (one started again
        # while the attempt has none yet, after an eviction, finds its claim: CLAIMED)
        assert again.returncode == FENCED, again.stderr
    assert tree_digest(tmp_path / "a") == before


def test_an_attempt_nobody_accepted_changes_no_record_and_is_never_reused(
    tmp_path: Path,
    problem: Path,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stack.install(monkeypatch)
    first = evaluated(opened(problem, sessions), {RADIUS: 450.0}, tmp_path / "a")
    recorded = (tmp_path / "a" / SUMMARY_NAME).read_text()
    # an execution that went on after it was given up: another attempt of the simulation, with
    # other events and an outcome of its own, beside the accepted one
    simulated = accepted(tmp_path / "a", "samples/gamma/simulation")
    stale = simulated.parent / ("f" * 16)
    stale.mkdir()
    (stale / "events.edm4hep.root").write_bytes(b"not these events")
    stale.with_suffix(".outcome.json").write_text("{}")
    assert (tmp_path / "a" / SUMMARY_NAME).read_text() == recorded
    verified(first)
    # a later session (resuming the study it is part of) reuses the accepted output, never the
    # stale one
    later = opened(problem, sessions)
    assert later.reuse([tmp_path / "a"], resumed=True) > 0
    again = evaluated(later, {RADIUS: 450.0}, tmp_path / "b")
    reused = verified(again)["samples"]["gamma"]["stages"]["simulation"]["reused"]
    assert (
        reused["path"] == f"samples/gamma/simulation/attempts/{simulated.name}/events.edm4hep.root"
    )
    assert os.path.exists(tmp_path / "a" / reused["path"])


PROBED = "samples/gamma/evaluators/p"


class Delivers(Jobs):
    """:class:`Jobs` that, for the evaluation ``p``, delivers ``outcome`` as what its job left
    instead of running it (a batch system that hands back the wrong job's file), changed by
    ``forge`` first."""

    outcome: dict[str, Any] | None = None
    forge: dict[str, Any] = {}

    def submit(self, spec: TaskSpec, seen: Observations) -> Handle:
        root = self.roots[spec.workspace]
        if spec.task.directory != PROBED or self.outcome is None or root is None:
            return super().submit(spec, seen)
        assert spec.attempt is not None
        path = root / PROBED / "attempts" / f"{spec.attempt}.outcome.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({**self.outcome, **self.forge}))
        handle = Handle(spec.workspace, spec.task.id, spec.attempt)
        self.ended.append((handle, LEFT, Observations()))
        return handle


@pytest.mark.parametrize("forged", [False, True])
def test_the_outcome_of_another_candidate_s_attempt_is_never_taken(
    tmp_path: Path,
    problem: Path,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
    forged: bool,
) -> None:
    stack.install(monkeypatch)
    session = opened(problem, sessions)
    jobs = as_jobs(session, tmp_path / "jobs")
    jobs.__class__ = Delivers
    assert isinstance(jobs, Delivers)
    evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    left = accepted(tmp_path / "a", PROBED).with_suffix(".outcome.json")
    jobs.outcome = json.loads(left.read_text())

    def forge(spec: TaskSpec, seen: Observations) -> Handle:  # names b's attempt, a's files
        if spec.task.directory == PROBED:
            jobs.forge = {"workspace": spec.workspace, "attempt": spec.attempt}
        return Delivers.submit(jobs, spec, seen)

    if forged:
        monkeypatch.setattr(jobs, "submit", forge)
    with pytest.raises(RunError) as raised:
        evaluated(session, {RADIUS: 500.0}, tmp_path / "b")
    expected = "not in its attempt's directory" if forged else "an outcome of another attempt"
    assert expected in str(raised.value)
    assert not (tmp_path / "b" / SUMMARY_NAME).exists()
    assert not (tmp_path / "b" / PROBED / "accepted.json").exists()


def test_an_error_raised_where_a_job_ran_reaches_the_coordinator_as_itself(
    tmp_path: Path,
    problem: Path,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stack.install(monkeypatch)
    probe(monkeypatch, p={"contract": "the probe breaks its contract"})
    session = opened(problem, sessions)
    as_jobs(session, tmp_path / "jobs")
    with pytest.raises(EvaluationContractError, match="the probe breaks its contract") as raised:
        evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    # with the traceback the job wrote, from where the evaluator raised it
    cause = raised.value.__cause__
    assert isinstance(cause, RemoteTraceback) and "worker_probe.py" in str(cause)
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()


class Written(Jobs):
    """:class:`Jobs` that writes the job of the evaluation ``p`` (``written``) and stops its
    candidate there, leaving the job for the test to run as a batch system would."""

    written: Path | None = None

    def submit(self, spec: TaskSpec, seen: Observations) -> Handle:
        root = self.roots[spec.workspace]
        if spec.task.directory != PROBED or root is None:
            return super().submit(spec, seen)
        self.written = self.directory / f"{spec.attempt}.job"
        write_job(self.written, self.job(spec, root, seen))
        raise RuntimeError("handed to the batch system")


def test_a_job_sent_sigterm_stops_what_its_task_started_and_writes_no_outcome(
    tmp_path: Path,
    problem: Path,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stack.install(monkeypatch)
    started = tmp_path / "child.pid"
    probe(monkeypatch, p={"child": str(started), "sleep": 600})
    session = opened(problem, sessions)
    jobs = as_jobs(session, tmp_path / "jobs")
    jobs.__class__ = Written
    assert isinstance(jobs, Written)
    with pytest.raises(RuntimeError, match="handed to the batch system"):
        evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    assert jobs.written is not None
    # the attempt whose submission stopped the candidate was given up with it, so its own job
    # would run nothing; a batch system runs the task as another attempt, which nobody gave up
    given_up = pickle.loads(jobs.written.read_bytes())
    attempt = new_attempt()
    running = tmp_path / "jobs" / f"{attempt}.job"
    write_job(running, replace(given_up, spec=replace(given_up.spec, attempt=attempt)))
    refused = subprocess.run(job_command(jobs.written), capture_output=True, text=True)
    assert refused.returncode == FENCED, refused.stderr
    job = subprocess.Popen(job_command(running), text=True, stderr=subprocess.PIPE)
    try:
        assert stack.eventually(lambda: started.exists() and started.read_text().strip() != "")
        child = int(started.read_text())
        assert stack.alive(child)
        job.terminate()  # an eviction, a cancellation, the batch system's time limit
        _, stderr = job.communicate(timeout=60)
    finally:
        if job.poll() is None:
            job.kill()
    assert job.returncode == TERMINATED, stderr
    assert stack.eventually(lambda: not stack.alive(child), timeout=10)
    attempts = tmp_path / "a" / PROBED / "attempts"
    assert [path.name for path in attempts.glob("*.claim")] == [f"{attempt}.claim"]  # it ran
    assert not (attempts / f"{attempt}.outcome.json").exists()  # and left no outcome
    left = json.loads((attempts / f"{given_up.spec.attempt}.outcome.json").read_text())
    assert "abandoned" in left  # the one given up, which no job can run or write any more


def _again(path: Path, directory: Path) -> tuple[Path, Job]:
    """The job in ``path`` as a new attempt of its task, in a file of its own."""
    job = pickle.loads(path.read_bytes())
    fresh = replace(job, spec=replace(job.spec, attempt=new_attempt()))
    made = directory / f"{fresh.spec.attempt}.job"
    write_job(made, fresh)
    return made, fresh


def _outcome(job: Job) -> Path:
    assert job.spec.task.directory is not None
    return job.root / job.spec.task.directory / "attempts" / f"{job.spec.attempt}.outcome.json"


def _no_worker(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record every worker a :class:`ProcessBackend` would start, starting none."""
    started: list[str] = []

    def spawn(self: ProcessBackend) -> Any:
        started.append("worker")
        raise OSError("no worker is started in this test")

    monkeypatch.setattr(ProcessBackend, "_spawn", spawn)
    return started


def test_a_job_that_cannot_claim_its_attempt_writes_nothing(
    tmp_path: Path,
    problem: Path,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # the filesystem fails the claim (EOS answers a link with EIO, and cannot be looked at):
    # another execution may hold it. This one holds nothing of the attempt, so it must not
    # write its outcome either: it used to, giving up the attempt of the execution that ran
    from k4opt.execution.batch import _job
    from k4opt.execution.batch._job import UNCLAIMED, run_job
    from k4opt.execution.errors import UnfencedLossError

    stack.install(monkeypatch)
    session = opened(problem, sessions)
    jobs = as_jobs(session, tmp_path / "jobs")
    evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    path, job = _again(jobs.files[-1], tmp_path / "jobs")

    def failing(*args: Any, **more: Any) -> None:
        raise UnfencedLossError("the attempt cannot be claimed: Input/output error")

    monkeypatch.setattr(_job, "claim", failing)
    started = _no_worker(monkeypatch)
    assert run_job(path) == UNCLAIMED
    assert not _outcome(job).exists() and started == []


def test_a_job_whose_attempt_is_given_up_as_it_starts_runs_nothing(
    tmp_path: Path,
    problem: Path,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # the coordinator gives the attempt up after the job looked for its outcome and before it
    # claimed (it was reading the session's file): the job looks again once the claim is its
    # own, and stops. It used to run the task for nothing
    from k4opt.execution._attempts import abandon
    from k4opt.execution.batch import _job
    from k4opt.execution.errors import LostError

    stack.install(monkeypatch)
    session = opened(problem, sessions)
    jobs = as_jobs(session, tmp_path / "jobs")
    evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    path, job = _again(jobs.files[-1], tmp_path / "jobs")
    read = _job.read_session

    def slowly(file: Path, sha256: str) -> Any:
        abandon(job.root, job.spec, LostError("given up meanwhile"))
        return read(file, sha256)

    monkeypatch.setattr(_job, "read_session", slowly)
    started = _no_worker(monkeypatch)
    assert _job.run_job(path) == FENCED
    assert "abandoned" in json.loads(_outcome(job).read_text())  # the coordinator's, alone
    # no worker was started, and nothing of the attempt was made but its claim
    assert started == []
    assert job.spec.task.directory is not None
    attempts = job.root / job.spec.task.directory / "attempts"
    assert not (attempts / str(job.spec.attempt)).exists()
    assert (attempts / f"{job.spec.attempt}.claim").exists()
