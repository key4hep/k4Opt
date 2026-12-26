"""The batch backend: each attempt of a task runs as a job of a batch system, here the fake one of
:mod:`tests.support.batch`, which runs the very job, recipe and worker a real one would, as
processes of this machine, and injects the faults a real one has."""

from __future__ import annotations

import errno
import json
import os
import socket
import subprocess
import sys
from collections.abc import Collection, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from k4opt.execution import (
    Activity,
    EvaluationSession,
    RunError,
    RunOutcome,
    RunRequest,
    _drive,
    _session,
)
from k4opt.execution._backends import LEFT, Handle, InlineBackend
from k4opt.execution._tasks import Observations
from k4opt.execution.batch import Batch, JobRequest, JobState, JobTags, Timing
from k4opt.execution.batch import _backend as _batch
from k4opt.execution.batch._job import FENCED, job_command
from k4opt.execution.errors import LostError, UnexplainedLossError, UnfencedLossError
from k4opt.record import SUMMARY_NAME
from k4opt.software.recipe import Recipe
from tests.support import stack
from tests.support.batch import SECRET, FakeJobs, recipe_for_this_process
from tests.support.common import accepted, scientific
from tests.support.geometry import MINI_GEO
from tests.support.problems import evaluated, statistics
from tests.unit.execution.test_parallel import (
    GAMMA_CELLS,
    RADIUS,
    classes_of,
    probe,
    verified,
    write_problem,
)

FAST = Timing(poll=0.05, patience=3.0, grace=0.5, overrun=60.0)
"""The clocks of a batch backend, short enough for a test."""

OWNER = "test-study"


@pytest.fixture(autouse=True)
def mini_k4geo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("K4GEO", str(MINI_GEO))


@pytest.fixture
def problem(tmp_path: Path, doc: dict[str, Any]) -> Path:
    return write_problem(tmp_path / "probe.yaml", doc, ("p",))


@pytest.fixture
def jobs(tmp_path: Path) -> Iterator[FakeJobs]:
    fake = FakeJobs(tmp_path / "schedd")
    yield fake
    fake.shutdown()


@pytest.fixture
def sessions() -> Iterator[list[EvaluationSession]]:
    opened: list[EvaluationSession] = []
    yield opened
    for session in opened:
        session.close()


def on_batch(
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    recipe: Recipe | None = None,
    **batch: Any,
) -> EvaluationSession:
    """A session of ``problem`` whose tasks run as jobs of ``jobs``."""
    given = Batch(
        jobs,
        recipe or recipe_for_this_process(),
        batch.pop("capacity", 2),
        jobs.schedd.parent / "batch",
        timing=batch.pop("timing", FAST),
        preflight=batch.pop("preflight", False),  # no job but the tasks', unless a test asks
        **batch,
    )
    session = EvaluationSession.open(
        problem, classes_of(problem), judgings=[GAMMA_CELLS], workers=given, observe="none"
    )
    sessions.append(session)
    return session


def local(problem: Path, sessions: list[EvaluationSession]) -> EvaluationSession:
    session = EvaluationSession.open(
        problem, classes_of(problem), judgings=[GAMMA_CELLS], workers=2, observe="none"
    )
    sessions.append(session)
    return session


def test_a_candidate_whose_tasks_ran_as_batch_jobs_has_the_record_of_one_a_worker_ran(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stack.install(monkeypatch, **{"gamma": {"hits": [[1, 2], [3], [4, 5, 6]]}})
    probe(monkeypatch)
    here = evaluated(local(problem, sessions), {RADIUS: 450.0}, tmp_path / "here")
    session = on_batch(problem, jobs, sessions)
    with session.owned(None, OWNER):
        there = evaluated(session, {RADIUS: 450.0}, tmp_path / "there")
    assert isinstance(here, RunOutcome) and isinstance(there, RunOutcome)
    assert there.candidate.status == "valid", there.candidate.message
    # the same configuration, results and statuses: only how and where it ran differ
    assert scientific(verified(here)) == scientific(verified(there))
    summary = json.loads(there.summary_path.read_text())
    assert summary["environment"]["observed"]["execution"]["backend"] == "batch"
    # every task that writes ran as a job, from a file only its owner reads, as the one accepted
    ran = [task for task in there.candidate.plan.tasks if task.directory is not None]
    assert len(jobs.submitted) == len(ran) >= 4
    assert all(request.tags.owner == OWNER for request in jobs.submitted)
    for task in ran:
        assert task.directory is not None
        attempt = accepted(tmp_path / "there", task.directory)
        assert (attempt.parent / f"{attempt.name}.job").stat().st_mode & 0o777 == 0o600
    # what every job runs is written once, beside the recipe, and named by each job file
    (session,) = (tmp_path / "batch").glob("session-*.pickle")
    assert session.stat().st_mode & 0o777 == 0o600
    # the node's own variables reached nothing: no shell start-up file ran, and every job ended
    assert not jobs.poisoned.exists()
    assert {job.state for job in jobs.all()} == {JobState.ENDED}
    assert not jobs.live()


def _task(summary: dict[str, Any], label: str) -> dict[str, Any]:
    """The part of ``summary`` of the task ``label`` (``geometry``, ``gamma/simulation``,
    ``gamma/p``)."""
    if label == "geometry":
        return summary["geometry"]  # type: ignore[no-any-return]
    sample, name = label.split("/")
    part = summary["samples"][sample]
    found = part["stages"].get(name) or part["evaluations"][name]
    return found  # type: ignore[no-any-return]


def evaluate_with(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    name: str = "a",
    **batch: Any,
) -> RunOutcome:
    session = on_batch(problem, jobs, sessions, **batch)
    with session.owned(None, OWNER):
        outcome = evaluated(session, {RADIUS: 450.0}, tmp_path / name)
    assert isinstance(outcome, RunOutcome)
    return outcome


@pytest.mark.parametrize(
    ("label", "fault", "says"),
    [
        ("gamma/simulation", {"evict": 0.0, "restart": True}, "was evicted"),
        ("gamma/simulation", {"evict": 0.0}, "was removed (evicted)"),
        ("gamma/p", {"hold": 0.0, "reason": "memory over request"}, "held (memory over request)"),
        ("gamma/simulation", {"kill": True}, "without an outcome"),
        ("gamma/p", {"lose": True}, "without an outcome"),
        ("gamma/simulation", {"truncate": True}, "cannot be read"),
        ("geometry", {"node": {"HOME": "/nowhere"}}, "HOME"),
    ],
)
def test_an_attempt_the_infrastructure_lost_runs_again_and_its_record_names_it(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
    label: str,
    fault: dict[str, Any],
    says: str,
) -> None:
    # evicted, held, killed after its claim, an outcome lost or cut short, a node whose software
    # differs: no verdict on the candidate, whose task runs again as a new attempt; the record is
    # that of a clean run, and names the attempt lost
    stack.install(monkeypatch)
    probe(monkeypatch)
    clean = evaluated(local(problem, sessions), {RADIUS: 450.0}, tmp_path / "clean")
    jobs.faults = {label: [fault]}
    outcome = evaluate_with(tmp_path, problem, jobs, sessions)
    assert outcome.candidate.status == "valid", outcome.candidate.message
    summary = verified(outcome)
    assert scientific(summary) == scientific(verified(clean))
    (lost,) = _task(summary, label)["lost"]
    assert says in lost["message"], lost
    assert lost["cause"] == ("environment" if "node" in fault else "infrastructure")
    run_dir = tmp_path / "a"
    directory = next(t.directory for t in outcome.candidate.plan.tasks if t.id.label == label)
    assert directory is not None
    assert accepted(run_dir, directory).name != lost["attempt"]  # never the one given up
    left = run_dir / directory / "attempts" / f"{lost['attempt']}.outcome.json"
    if "kill" in fault or "node" in fault:  # it ran, and failed: where, and what it said
        log = left.with_name(f"{lost['attempt']}.log")
        assert f"on {socket.gethostname()}" in lost["message"]
        assert f"its log: {log})" in lost["message"]
    if "truncate" not in fault:  # given up in its outcome file, which no job can write since
        assert "abandoned" in json.loads(left.read_text()) or "refused" in left.read_text()
    assert [r.tags.task for r in jobs.submitted].count(label) == 2
    assert not jobs.live()


def test_a_duplicate_execution_of_a_job_writes_nothing_and_loses_no_attempt(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stack.install(monkeypatch)
    probe(monkeypatch)
    jobs.faults = {"gamma/simulation": [{"duplicate": True}]}
    outcome = evaluate_with(tmp_path, problem, jobs, sessions)
    assert outcome.candidate.status == "valid"
    assert "lost" not in _task(verified(outcome), "gamma/simulation")
    assert [r.tags.task for r in jobs.submitted].count("gamma/simulation") == 1


@pytest.mark.parametrize("how", ["ambiguous", "hang"])
def test_a_submission_without_an_answer_that_made_its_job_is_found_and_never_made_again(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
    how: str,
) -> None:
    # the job exists, but its submission raised: found by its attempt's tag, it is the attempt's
    stack.install(monkeypatch)
    probe(monkeypatch)
    jobs.calls = {"submit": ["ambiguous" if how == "ambiguous" else None]}
    if how == "hang":  # the first submission blocks to its bound, after making the job
        jobs.calls = {"submit": ["ambiguous"]}
        jobs.call_timeout = 0.5
    outcome = evaluate_with(tmp_path, problem, jobs, sessions)
    assert outcome.candidate.status == "valid"
    first = jobs.submitted[0]
    assert len(jobs.find(OWNER, first.tags.attempt)) == 1  # one job, never submitted again
    summary = verified(outcome)
    assert all("lost" not in _task(summary, label) for label in ("geometry", "gamma/simulation"))


@pytest.mark.parametrize("how", ["down", "late"])
def test_a_submission_without_an_answer_that_made_no_job_runs_as_a_new_attempt(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
    how: str,
) -> None:
    # not found by its tag, twice: a new attempt, never the same submitted again; a job that
    # appears late for the old tag is removed, and nothing of it is ever taken
    stack.install(monkeypatch)
    probe(monkeypatch)
    jobs.calls = {"submit": [how]}
    timing = Timing(poll=0.05, patience=3.0, grace=0.1, overrun=60.0)
    outcome = evaluate_with(tmp_path, problem, jobs, sessions, timing=timing)
    assert outcome.candidate.status == "valid"
    first = jobs.submitted[0]
    assert first.tags.attempt != jobs.submitted[1].tags.attempt
    summary = verified(outcome)
    (lost,) = _task(summary, first.tags.task)["lost"]
    assert lost["attempt"] == first.tags.attempt and "had no answer" in lost["message"]
    assert not jobs.live()  # a late one was removed, at the latest once the owner was disowned


def test_a_batch_system_unreachable_for_a_while_loses_nothing(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stack.install(monkeypatch)
    probe(monkeypatch)
    jobs.calls = {"query": ["down"] * 6 + ["hang"] * 2}  # within patience: nothing is lost
    jobs.call_timeout = 0.2
    outcome = evaluate_with(tmp_path, problem, jobs, sessions)
    assert outcome.candidate.status == "valid"
    summary = verified(outcome)
    assert not any("lost" in _task(summary, t) for t in ("geometry", "gamma/simulation", "gamma/p"))


def test_a_batch_system_unreachable_past_patience_loses_the_attempts_under_way(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stack.install(monkeypatch)
    probe(monkeypatch)
    jobs.faults = {"geometry": [{"delay": 1.0}]}  # under way while the batch system is down
    jobs.calls = {"query": ["down"] * 8}  # just past patience
    timing = Timing(poll=0.05, patience=0.3, grace=0.2, overrun=60.0)
    outcome = evaluate_with(tmp_path, problem, jobs, sessions, timing=timing)
    assert outcome.candidate.status == "valid"
    lost = _task(verified(outcome), "geometry")["lost"]  # its retry, too, if the outage lasted
    assert lost and all("could not be reached" in each["message"] for each in lost)


def test_a_task_lost_every_time_stops_its_candidate_without_a_record(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stack.install(monkeypatch)
    probe(monkeypatch)
    jobs.faults = {"gamma/p": [{"node": {"HOME": "/nowhere"}}] * 3}
    session = on_batch(problem, jobs, sessions)
    with session.owned(None, OWNER), pytest.raises(LostError) as raised:
        evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    assert raised.value.cause == "environment" and "the 2 before it lost too" in str(raised.value)
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()
    assert not jobs.live()


def test_a_recipe_that_does_not_make_the_session_s_software_is_refused_when_it_opens(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # every job would refuse: refused here, at once, naming the variable but never its value
    stack.install(monkeypatch)
    monkeypatch.setenv("MY_SCALE", "1.25-a-value-never-shown")
    recipe = recipe_for_this_process()
    lines = tuple(line for line in recipe.commands if not line.startswith("export MY_SCALE="))
    with pytest.raises(RunError, match="MY_SCALE") as raised:
        on_batch(problem, jobs, sessions, recipe=Recipe(lines))
    assert "never-shown" not in str(raised.value)
    with pytest.raises(RunError, match="recipe fails here"):
        on_batch(problem, jobs, sessions, recipe=Recipe((*lines, "false")))
    assert jobs.submitted == []


def test_a_recipe_that_makes_what_cannot_trace_programs_is_refused_when_it_opens(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # the coordinator traces programs, what the recipe makes cannot (a strace that may not trace
    # there): every stage would be lost, so the session is refused when it opens
    stack.install(monkeypatch)
    forbidden = tmp_path / "forbidden"
    forbidden.mkdir()
    strace = forbidden / "strace"
    strace.write_text('#!/bin/sh\necho "strace: test: Operation not permitted" >&2\nexit 1\n')
    strace.chmod(0o755)
    monkeypatch.setenv("PATH", f"{forbidden}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(_session, "_observation", lambda asked: (asked, None))
    given = Batch(
        jobs, recipe_for_this_process(), 2, tmp_path / "batch", timing=FAST, preflight=False
    )
    with pytest.raises(RunError, match=r"Operation not permitted.*--observe libraries"):
        sessions.append(
            EvaluationSession.open(
                problem, classes_of(problem), judgings=[GAMMA_CELLS], workers=given, observe="files"
            )
        )
    assert jobs.submitted == []


def test_jobs_are_submitted_only_for_an_owner_whose_stray_jobs_go_first(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stack.install(monkeypatch)
    probe(monkeypatch)
    session = on_batch(problem, jobs, sessions)
    with pytest.raises(RunError, match="only for an owner"):
        evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    # a job a dead coordinator of the owner left, still queued: removed before anything is
    # submitted; one of another owner is left alone

    stray = jobs.submit(
        JobRequest(JobTags(OWNER, "w", "t", "0" * 16), ("sleep", "600"), tmp_path / "x.log")
    )
    other = jobs.submit(
        JobRequest(JobTags("other", "w", "t", "1" * 16), ("sleep", "600"), tmp_path / "y.log")
    )
    with session.owned(None, OWNER):
        assert stray not in {job.id for job in jobs.live()}
        outcome = evaluated(session, {RADIUS: 450.0}, tmp_path / "b")
    assert outcome.candidate.status == "valid"
    assert {job.id for job in jobs.live()} == {other}


def test_no_credential_or_value_of_the_environment_is_written_anywhere(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # the coordinator's credentials, and the node's, reach no file k4opt writes: records, job
    # files (pickles, read as bytes), the recipe, logs, outcomes, nor a command a job was given
    mine = "k4opt-coordinator-secret-77c2"
    monkeypatch.setenv("KRB5CCNAME", f"FILE:/tmp/krb5cc_{mine}")
    monkeypatch.setenv("MY_API_TOKEN", mine)
    monkeypatch.setenv("X509_USER_PROXY", f"/tmp/x509up_{mine}")
    stack.install(monkeypatch)
    probe(monkeypatch)
    outcome = evaluate_with(tmp_path, problem, jobs, sessions)
    assert outcome.candidate.status == "valid"
    written = [
        path
        for where in (tmp_path / "a", tmp_path / "batch")
        for path in where.rglob("*")
        if path.is_file()
    ]
    assert written
    for path in written:
        data = path.read_bytes()
        assert mine.encode() not in data and SECRET.encode() not in data, path
    for request in jobs.submitted:
        assert all(mine not in arg and SECRET not in arg for arg in request.command)
    # the fake's own record of each job holds the node's environment: the batch system's, not
    # k4opt's; what k4opt gave it holds neither
    assert os.environ["MY_API_TOKEN"] == mine


def test_a_cancelled_candidate_leaves_no_job_and_no_process(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Ctrl-C while a job runs: the candidate is given up, its jobs removed, and nothing of what
    # they started survives
    stack.install(monkeypatch, **{"gamma": {"sleep": 600}, "pion": {"sleep": 600}})
    probe(monkeypatch)
    session = on_batch(problem, jobs, sessions)
    request = RunRequest({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))

    def interrupt(now: Activity) -> None:
        running = lambda: any(j.state is JobState.RUNNING for j in jobs.all())  # noqa: E731
        if now.busy and stack.eventually(running):
            raise KeyboardInterrupt

    with (
        session.owned(None, OWNER),
        pytest.raises(KeyboardInterrupt),
        session.evaluate_each([request], activity=interrupt) as evaluations,
    ):
        list(evaluations)
    assert not jobs.live()
    runs = [json.loads(path.read_text()) for path in jobs.jobs.glob("*.run.json")]
    pids = [pid for run in runs for pid in (run["pid"], *run.get("payloads", []))]
    assert pids and stack.eventually(lambda: not any(stack.alive(pid) for pid in pids))
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()


def test_candidates_interrupted_together_are_given_up_in_one_removal(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # a batch system is slow to answer: asked for each candidate, Ctrl-C would take minutes
    stack.install(monkeypatch, **{"gamma": {"sleep": 600}, "pion": {"sleep": 600}})
    probe(monkeypatch)
    session = on_batch(problem, jobs, sessions, capacity=3)
    requests = [
        RunRequest({RADIUS: radius}, tmp_path / name, statistics(session.spec))
        for name, radius in (("a", 450.0), ("b", 500.0), ("c", 550.0))
    ]
    removals: list[int] = []

    def remove(ids: Collection[str]) -> None:
        removals.append(len(ids))
        FakeJobs.remove(jobs, ids)

    monkeypatch.setattr(jobs, "remove", remove)

    def interrupt(now: Activity) -> None:
        running = lambda: sum(j.state is JobState.RUNNING for j in jobs.all()) == 3  # noqa: E731
        if now.candidates == 3 and now.busy == 3 and stack.eventually(running):
            raise KeyboardInterrupt

    with session.owned(None, OWNER):
        with (
            pytest.raises(KeyboardInterrupt),
            session.evaluate_each(requests, activity=interrupt) as evaluations,
        ):
            list(evaluations)
        assert removals == [3]
        assert not jobs.live()


class Stale:
    """A backend (around the session's own, in its process) that loses the first attempt of the
    geometry, then, once the task ran again, hands back a completion of that first attempt as
    well: a late one, of an attempt given up."""

    capacity = 1
    retries = 1

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.first: Any = None
        self.late: list[Any] = []

    def cost(self, cpus: int) -> int:
        return 1

    def open(self, workspace: Any) -> None:
        self.inner.open(workspace)

    def submit(self, spec: Any, seen: Any) -> Any:
        if spec.task.id.label == "geometry" and self.first is None:
            self.first = Handle(spec.workspace, spec.task.id, spec.attempt)
            self.late.append(
                (self.first, UnexplainedLossError("killed from outside"), Observations())
            )
            return self.first
        handle = self.inner.submit(spec, seen)
        if spec.task.id.label == "geometry":  # the late completion of the first, after the second
            self.late.append((self.first, LEFT, Observations()))
        return handle

    def wait(self, timeout: float) -> list[Any]:
        late, self.late = self.late, []
        return late + self.inner.wait(timeout)

    def cancel(self, handles: Any) -> None:
        self.inner.cancel(handles)

    def close_workspace(self, workspace: str) -> None:
        self.inner.close_workspace(workspace)

    def close(self) -> None:
        self.inner.close()


def test_a_completion_of_an_attempt_given_up_is_never_taken(
    tmp_path: Path,
    problem: Path,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:

    stack.install(monkeypatch)
    probe(monkeypatch)
    session = EvaluationSession.open(problem, classes_of(problem), judgings=[GAMMA_CELLS])
    sessions.append(session)
    stale = Stale(InlineBackend(session._context, dict(session._binding.evaluations)))
    session._backend = stale  # type: ignore[assignment]
    outcome = evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    assert outcome.candidate.status == "valid", outcome.candidate.message
    (lost,) = verified(outcome)["geometry"]["lost"]
    assert lost["attempt"] == stale.first.attempt
    assert accepted(tmp_path / "a", "geometry").name != stale.first.attempt
    given_up = tmp_path / "a" / "geometry" / "attempts" / f"{stale.first.attempt}.outcome.json"
    assert json.loads(given_up.read_text())["abandoned"]["cause"] == "unexplained"


def test_a_job_the_batch_system_cannot_say_anything_of_is_lost_after_its_patience(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # its id is known, but the queue no longer holds it and the search by its tag keeps failing:
    # nothing is known of it, for patience at most; then it is lost and its task runs again
    stack.install(monkeypatch, **{"gamma": {"sleep": 3}})
    probe(monkeypatch)
    jobs.faults = {"gamma/simulation": [{"hide": True}]}
    jobs.calls = {"find": [None] + ["down"] * 25}  # the owner's sweep answers; then none does
    timing = Timing(poll=0.05, patience=0.5, grace=0.2, overrun=60.0)
    outcome = evaluate_with(tmp_path, problem, jobs, sessions, timing=timing)
    assert outcome.candidate.status == "valid", outcome.candidate.message
    # while the searches fail nothing more is asked in a look, so the attempt that follows may
    # wait out its own patience too: the first is the one whose job could not be found
    lost = _task(verified(outcome), "gamma/simulation")["lost"]
    assert "could not say what became of its job" in lost[0]["message"]
    assert all(each["cause"] == "infrastructure" for each in lost)
    assert not jobs.live()


@pytest.mark.parametrize("damage", ["incomplete", "unreadable", "unresolved"])
def test_an_outcome_that_is_incomplete_or_cannot_be_read_loses_its_attempt(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
    damage: str,
) -> None:
    # its JSON and its identity hold, but not all an outcome holds; or the filesystem fails as
    # it is read, or as where its files lead is looked at: none says anything of the
    # candidate, whose task runs again (an unresolved one used to end the candidate's trial)
    stack.install(monkeypatch)
    probe(monkeypatch)
    if damage == "incomplete":
        jobs.faults = {"geometry": [{"incomplete": True}]}
    elif damage == "unresolved":
        from k4opt.execution import _attempts

        resolve, unresolved = _attempts.realpath, []

        def realpath(path: Any) -> str:
            if "geometry" in Path(path).parts and not unresolved:
                unresolved.append(path)
                raise OSError(errno.EIO, "Input/output error")
            return resolve(path)

        monkeypatch.setattr(_attempts, "realpath", realpath)
    else:
        real, failed = Path.read_bytes, []

        def read_bytes(self: Path) -> bytes:
            if self.name.endswith(".outcome.json") and "geometry" in self.parts and not failed:
                failed.append(self)
                raise OSError(5, "Input/output error")  # a shared filesystem, for a moment
            return real(self)

        monkeypatch.setattr(Path, "read_bytes", read_bytes)
    outcome = evaluate_with(tmp_path, problem, jobs, sessions)
    assert outcome.candidate.status == "valid", outcome.candidate.message
    (lost,) = verified(outcome)["geometry"]["lost"]
    assert lost["cause"] == "infrastructure"
    assert ("is incomplete" if damage == "incomplete" else "Input/output error") in lost["message"]
    assert accepted(tmp_path / "a", "geometry").name != lost["attempt"]


def test_a_job_that_starts_after_its_attempt_was_given_up_runs_nothing(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # a submission whose answer never came makes its job long after: after the attempt was
    # given up, the task ran again, the candidate ended and the owner's jobs were removed. The
    # late job claims nothing and runs nothing
    stack.install(monkeypatch)
    probe(monkeypatch)
    jobs.calls = {"submit": ["late"]}
    jobs.late_after = 12.0
    timing = Timing(poll=0.05, patience=3.0, grace=0.1, overrun=60.0)
    outcome = evaluate_with(tmp_path, problem, jobs, sessions, timing=timing)
    assert outcome.candidate.status == "valid"
    first = jobs.submitted[0].tags
    assert jobs.find(OWNER, first.attempt) == []  # not yet: the session ended without it

    def ended() -> bool:
        found = jobs.find(OWNER, first.attempt)
        return len(found) == 1 and found[0].state is JobState.ENDED

    assert stack.eventually(ended, timeout=60)
    (late,) = jobs.find(OWNER, first.attempt)
    assert late.exit_code == FENCED
    directory = next(t.directory for t in outcome.candidate.plan.tasks if t.id.label == first.task)
    assert directory is not None
    attempts = tmp_path / "a" / directory / "attempts"
    assert not (attempts / f"{first.attempt}.claim").exists()
    assert not (attempts / first.attempt).exists()


def test_a_loss_that_cannot_be_given_up_in_its_outcome_file_stays_a_loss(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # the job's outcome is lost, and the run directory then fails as the attempt is given up:
    # still a loss (its candidate is evaluated again), never the filesystem's error in its
    # place, which would end the candidate's trial for good; and no new attempt is written there
    stack.install(monkeypatch)
    probe(monkeypatch)
    jobs.faults = {"geometry": [{"lose": True}]}

    def failing(root: Path, spec: Any, lost: LostError) -> None:
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(_drive, "abandon", failing)
    session = on_batch(problem, jobs, sessions)
    with session.owned(None, OWNER), pytest.raises(UnfencedLossError) as raised:
        evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    assert isinstance(raised.value, LostError) and raised.value.cause == "infrastructure"
    assert "without an outcome" in str(raised.value)  # what was lost, first
    assert "could not be given up" in str(raised.value) and "Input/output" in str(raised.value)
    assert [request.tags.task for request in jobs.submitted] == ["geometry"]  # not tried again
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()


def test_an_outcome_that_is_there_and_never_found_is_a_loss_after_a_few_looks(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # no outcome to read, and one there as the attempt is given up: a view of a shared
    # filesystem that stays stale. It was looked for without end (a RecursionError)
    stack.install(monkeypatch)
    probe(monkeypatch)
    jobs.faults = {"geometry": [{"lose": True}]}
    asked = []

    def there(root: Path, spec: Any, lost: LostError) -> None:
        asked.append(spec.attempt)
        raise FileExistsError(errno.EEXIST, "File exists")

    monkeypatch.setattr(_drive, "abandon", there)
    monkeypatch.setattr(_drive, "OUTCOME_LOOKS", (0.0, 0.0, 0.0))
    outcome = evaluate_with(tmp_path, problem, jobs, sessions)
    # given up as its job was lost, then looked for three times, and run as a new attempt, as
    # any loss is
    assert len(asked) == 4 and len(set(asked)) == 1
    assert outcome.candidate.status == "valid"
    (lost,) = verified(outcome)["geometry"]["lost"]
    assert "is there, and cannot be found" in json.dumps(lost)


def test_an_outcome_file_the_filesystem_cannot_say_is_there_is_looked_for_again(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stack.install(monkeypatch)
    probe(monkeypatch)
    real, failed = _batch.exists, []

    def exists(path: Any, **more: Any) -> bool:
        if os.fspath(path).endswith(".outcome.json") and len(failed) < 3:
            failed.append(path)
            raise OSError(5, "Input/output error")
        return real(path, **more)

    monkeypatch.setattr(_batch, "exists", exists)
    outcome = evaluate_with(tmp_path, problem, jobs, sessions)
    assert outcome.candidate.status == "valid" and len(failed) == 3
    assert "lost" not in verified(outcome)["geometry"]


def test_an_attempt_interrupted_as_it_is_submitted_is_given_up_and_its_late_job_runs_nothing(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Ctrl-C while the batch system is asked to run an attempt: its job file is written, the
    # backend never came to know its job. It is given up in its outcome file all the same, so
    # that a job the batch system makes of it later runs nothing
    stack.install(monkeypatch)
    probe(monkeypatch)
    asked: list[JobRequest] = []

    def interrupt(request: JobRequest) -> None:
        asked.append(request)
        if len(asked) == 2:
            raise KeyboardInterrupt

    jobs.before = interrupt
    session = on_batch(problem, jobs, sessions)
    with session.owned(None, OWNER), pytest.raises(KeyboardInterrupt):
        evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    interrupted = asked[1].tags
    directory = "geometry" if interrupted.task == "geometry" else None
    if directory is None:
        sample, name = interrupted.task.split("/")
        directory = f"samples/{sample}/{name}"
    attempts = tmp_path / "a" / directory / "attempts"
    held = json.loads((attempts / f"{interrupted.attempt}.outcome.json").read_text())
    assert "abandoned" in held and held["attempt"] == interrupted.attempt
    # its job, made late by a batch system that had taken the submission after all
    late = subprocess.run(
        job_command(attempts / f"{interrupted.attempt}.job"), capture_output=True, text=True
    )
    assert late.returncode == FENCED, late.stderr
    assert not (attempts / f"{interrupted.attempt}.claim").exists()
    assert not jobs.live()


def test_a_job_that_cannot_be_written_asks_nothing_of_the_batch_system_and_fails_nothing(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # the run directory fails as the job of an attempt is written: nothing is submitted, and the
    # candidate stops without a record or a verdict, as one whose directory cannot be written
    stack.install(monkeypatch)
    probe(monkeypatch)

    def failing(path: Path, job: Any) -> None:
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(_batch, "write_job", failing)
    session = on_batch(problem, jobs, sessions)
    refused = pytest.raises(UnfencedLossError, match="could not be written")
    with session.owned(None, OWNER), refused:
        evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    assert jobs.submitted == [] and not (tmp_path / "a" / SUMMARY_NAME).exists()


# --- the backend's own bookkeeping, against a batch system that only answers ---


class Scripted:
    """A batch system that runs nothing: it names the jobs it is given, counts what it is asked
    and answers as the test says (``down``: it cannot be reached)."""

    name = "scripted"
    where = {"kind": "scripted"}
    runtime: float | None = 3600.0

    def __init__(self) -> None:
        self.down = False
        self.asked: list[tuple[str, Any]] = []
        self.known: dict[str, _batch.JobInfo] = {}
        self.removed: list[str] = []
        self.requests: list[JobRequest] = []

    def unreachable(self, paths: Any) -> list[str]:
        return []

    def longer(self, seconds: float) -> str | None:
        return None

    def close(self) -> None:
        pass

    def _ask(self, call: str, of: Any) -> None:
        self.asked.append((call, of))
        if self.down:
            raise _batch.SchedulerError("the batch system cannot be reached")

    def submit(self, request: JobRequest) -> str:
        self.requests.append(request)
        job = str(len(self.requests))  # never one given before
        self.known[job] = _batch.JobInfo(job, request.tags, JobState.RUNNING)
        return job

    def query(self, ids: Any) -> dict[str, _batch.JobInfo]:
        self._ask("query", sorted(ids))
        return {job: self.known[job] for job in ids if job in self.known}

    def find(self, owner: str, attempt: str | None = None) -> list[_batch.JobInfo]:
        self._ask("find", attempt)
        return [
            job
            for job in self.known.values()
            if job.tags.owner == owner and attempt in (None, job.tags.attempt)
        ]

    def remove(self, ids: Any) -> None:
        self._ask("remove", sorted(ids))
        self.removed += sorted(ids)

    def count(self, call: str) -> int:
        return sum(1 for asked, _ in self.asked if asked == call)


class Clock:
    """The time a backend reads, moved by the test alone."""

    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def scripted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> tuple[Any, Scripted, Clock]:
    """A batch backend over a :class:`Scripted` batch system, owned, on a clock of its own, with
    the workspace ``w`` open in ``tmp_path/run``; its jobs ask for the memory the test's parameter
    gives (``indirect``), if any."""
    from k4opt.execution._tasks import Workspace

    clock, system = Clock(), Scripted()
    monkeypatch.setattr(_batch, "time", clock)
    timing = Timing(poll=10.0, patience=100.0, grace=20.0, overrun=600.0)
    memory = getattr(request, "param", None)
    batch = Batch(
        system,
        Recipe(("true",)),
        4,
        tmp_path / "batch",
        timing=timing,
        memory=memory,
        preflight=False,
    )
    backend = _batch.BatchBackend("session", batch, None, {})  # type: ignore[arg-type]
    backend.own(OWNER)
    backend.open(Workspace("w", tmp_path / "run"))
    system.asked.clear()
    return backend, system, clock


def _attempt(number: int) -> Any:
    """The description of attempt ``number`` of a simulation, as the coordinator hands it out."""
    from k4opt.execution._tasks import TaskSpec
    from k4opt.problem.plan import Task as Planned
    from k4opt.problem.plan import stage_task

    task = Planned(stage_task("simulation", "gamma"), (), "samples/gamma/simulation")
    return TaskSpec("w", task, attempt=f"{number:016x}")


def test_an_outage_costs_each_attempt_its_own_patience_never_every_retry_at_once(
    scripted: tuple[Any, Scripted, Clock],
) -> None:
    # the batch system stays unreachable: the attempt under way is lost once its patience ran
    # out, and the new attempt of its task, handed out during the outage, has a patience of its
    # own from its first look. It used to be lost at that look, on the first one's clock, so
    # that every retry of a task went within seconds of the patience running out
    backend, system, clock = scripted
    first = backend.submit(_attempt(1), Observations())
    system.down = True
    assert backend._poll() == []
    clock.now += 99.0
    assert backend._poll() == []  # within its patience: nothing is lost
    clock.now += 1.0
    ((handle, lost, _),) = backend._poll()
    assert handle == first and isinstance(lost, LostError) and lost.cause == "infrastructure"
    assert "could not be reached for 100 s" in str(lost)
    system.down = False  # the submission of its retry gets through; then nothing does again
    second = backend.submit(_attempt(2), Observations())
    system.down = True
    for _ in range(9):  # the looks of the next 90 s: its own patience, not the first one's
        clock.now += 10.0
        assert backend._poll() == []
    clock.now += 10.0  # 100 s after its first look that could say nothing
    assert backend._poll() == []
    clock.now += 10.0
    ((handle, lost, _),) = backend._poll()
    assert handle == second and "could not be reached" in str(lost)


def test_a_batch_system_that_answers_again_stops_the_clock_of_what_it_answers_for(
    scripted: tuple[Any, Scripted, Clock],
) -> None:
    backend, system, clock = scripted
    backend.submit(_attempt(1), Observations())
    system.down = True
    assert backend._poll() == []
    clock.now += 90.0
    system.down = False
    assert backend._poll() == []  # it runs: its clock stops
    system.down = True
    clock.now += 90.0  # 180 s after the first outage began, 0 s into the second
    assert backend._poll() == []
    clock.now += 99.0
    assert backend._poll() == []
    clock.now += 1.0
    assert len(backend._poll()) == 1  # a patience after the second outage began


def test_a_job_the_batch_system_lost_sight_of_for_a_moment_leaves_its_outcome_its_grace(
    scripted: tuple[Any, Scripted, Clock],
) -> None:
    # the job is missing from one answer (the batch system rolling its history over), then runs
    # on for long: once it ended, its outcome still has its grace to be seen. It used to be lost
    # at once, the grace counted from the moment it went missing
    backend, system, clock = scripted
    backend.submit(_attempt(1), Observations())
    (job,) = system.known
    info = system.known.pop(job)
    assert backend._poll() == []  # missing: its outcome is awaited from now
    clock.now += 10.0
    system.known[job] = info  # running again
    assert backend._poll() == []
    clock.now += 1000.0
    system.known[job] = _batch.JobInfo(job, info.tags, JobState.ENDED, exit_code=0)
    assert backend._poll() == []  # ended: its outcome may take a while to be seen
    clock.now += 10.0
    assert backend._poll() == []
    clock.now += 10.0
    ((_, lost, _),) = backend._poll()  # none after its grace: lost
    assert isinstance(lost, LostError)


def test_the_jobs_of_attempts_given_up_are_looked_for_with_one_search_however_many(
    scripted: tuple[Any, Scripted, Clock],
) -> None:
    # a long study gives up thousands of attempts: each look asks the batch system once for the
    # owner's jobs, never once for every attempt given up since the session began
    backend, system, clock = scripted
    handles = [backend.submit(_attempt(number), Observations()) for number in range(1, 41)]
    under_way = backend.submit(_attempt(99), Observations())
    backend.cancel(handles)  # given up: their jobs are removed, and their tags looked for
    assert sorted(system.removed) == sorted(str(number) for number in range(1, 41))
    system.asked.clear()
    system.removed.clear()
    # a job of an attempt given up appears late (a submission whose answer never came)
    late = JobTags(OWNER, "w", "gamma/simulation", f"{7:016x}")
    system.known["late"] = _batch.JobInfo("late", late, JobState.QUEUED)
    for _ in range(5):
        clock.now += 10.0
        assert backend._poll() == []  # the one under way runs on
    assert system.count("find") == 5 and all(
        of is None for call, of in system.asked if call == "find"
    )
    assert "late" in system.removed and str(41) not in system.removed
    assert under_way in backend._attempts
    # and never more than once per look, whatever else tidies (a candidate that stops)
    system.asked.clear()
    backend.cancel([])
    backend.cancel([])
    assert system.count("find") == 0


def test_jobs_gone_from_the_queue_are_looked_for_with_one_search_per_look(
    scripted: tuple[Any, Scripted, Clock],
) -> None:
    # a batch system that lists only the jobs in its queue: every job that ended is looked for
    # by its tag, with one search of the owner's jobs per look, never one per job
    backend, system, clock = scripted
    for number in range(1, 9):
        backend.submit(_attempt(number), Observations())
    query = system.query

    def queued(ids: Any) -> dict[str, _batch.JobInfo]:
        query(ids)
        return {}

    system.query = queued  # type: ignore[method-assign]
    system.asked.clear()
    clock.now += 10.0
    assert backend._poll() == []  # found running, by their tags
    assert system.count("find") == 1


def test_an_outage_costs_one_unanswered_submission_per_look_never_one_per_slot(
    scripted: tuple[Any, Scripted, Clock],
) -> None:
    # each submission may take the batch system's whole call timeout to fail: once one had no
    # answer, the next are deferred to the next look instead of each waiting as long in turn
    backend, system, clock = scripted
    asked: list[str] = []
    submit = system.submit

    def unanswered(request: JobRequest) -> str:
        asked.append(request.tags.attempt)
        if system.down:
            raise _batch.SchedulerError("no answer")
        return submit(request)

    system.submit = unanswered  # type: ignore[method-assign]
    system.down = True
    for number in range(1, 5):
        backend.submit(_attempt(number), Observations())
    assert asked == [_attempt(1).attempt]  # the other three wait for the next look
    clock.now += 10.0
    assert backend._poll() == []  # unreachable: nothing more is asked
    assert len(asked) == 1
    system.down = False
    clock.now += 10.0
    assert backend._poll() == []  # the three are submitted, the first looked for by its tag
    assert asked == [_attempt(number).attempt for number in (1, 2, 3, 4)]
    assert sorted(attempt.job for attempt in backend._attempts.values() if attempt.job) == [
        "1",
        "2",
        "3",
    ]
    # one asked per look while none is answered: what waited a whole patience without being
    # asked is lost, and nothing of it is looked for later (no job of it can be)
    system.down = True
    for number in range(5, 21):
        backend.submit(_attempt(number), Observations())
    system.down = False  # it answers every look, never a submission

    def refused(request: JobRequest) -> str:
        asked.append(request.tags.attempt)
        raise _batch.SchedulerError("no answer")

    system.submit = refused  # type: ignore[method-assign]
    lost: list[Any] = []
    for _ in range(11):
        clock.now += 10.0
        lost += backend._poll()
    never = {
        handle.attempt
        for handle, left, _ in lost
        if "could not be submitted for 100 s" in str(left)
    }
    assert never and all(isinstance(left, LostError) for _, left, _ in lost)
    assert len(asked) == 4 + 1 + 11  # the first, then one per look
    assert not never & set(asked) and not never & backend._sweep


def test_deferred_attempts_wait_their_patience_while_the_owner_s_jobs_cannot_be_searched(
    scripted: tuple[Any, Scripted, Clock],
) -> None:
    # a submission had no answer, the next are deferred, and the search of the owner's jobs
    # fails from then on: nothing more is submitted, and each deferred attempt is lost once its
    # own patience ran out. They used to wait for as long as the search failed, never looked at
    backend, system, clock = scripted
    asked: list[str] = []

    def unanswered(request: JobRequest) -> str:
        asked.append(request.tags.attempt)
        raise _batch.SchedulerError("no answer")

    def unsearchable(owner: str, attempt: str | None = None) -> list[_batch.JobInfo]:
        raise _batch.SchedulerError("the owner's jobs cannot be searched")

    system.submit = unanswered  # type: ignore[method-assign]
    system.find = unsearchable  # type: ignore[method-assign]
    handles = [backend.submit(_attempt(number), Observations()) for number in range(1, 5)]
    deferred = {handle.attempt for handle in handles[1:]}
    assert asked == [_attempt(1).attempt]
    for _ in range(10):  # the looks of the first 100 s: within everyone's patience
        clock.now += 10.0
        assert backend._poll() == []
    clock.now += 10.0  # 100 s after the first look that could say nothing of them
    lost = backend._poll()
    assert {handle for handle, _, _ in lost} == set(handles)
    assert all(isinstance(left, LostError) for _, left, _ in lost)
    never = {
        handle.attempt
        for handle, left, _ in lost
        if "could not be submitted for 100 s" in str(left)
    }
    assert never == deferred and asked == [_attempt(1).attempt]  # none of them was asked for
    assert not never & backend._sweep and backend._attempts == {}


def test_a_job_whose_python_is_not_where_it_runs_is_lost_to_its_environment(
    scripted: tuple[Any, Scripted, Clock],
) -> None:
    # the launcher's shell finds no interpreter at the coordinator's path: every job would end
    # so, which the loss says, naming the interpreter
    backend, system, clock = scripted
    backend.submit(_attempt(1), Observations())
    (job,) = system.known
    tags = system.known[job].tags
    system.known[job] = _batch.JobInfo(job, tags, JobState.ENDED, exit_code=127)
    assert backend._poll() == []  # its outcome has its grace
    clock.now += 20.0
    ((_, lost, _),) = backend._poll()
    assert isinstance(lost, LostError) and lost.cause == "environment"
    assert sys.executable in str(lost) and "exit status 127" in str(lost)


def test_the_removal_of_the_owner_s_jobs_is_waited_for_while_the_batch_system_reflects_it(
    scripted: tuple[Any, Scripted, Clock],
) -> None:
    # a job a dead coordinator of the owner left is removed as the session starts, and every
    # job of the owner as it ends; a batch system takes a while to show a removal in what it
    # finds (and may not answer for a while): waited for, within the grace (20 s here), not
    # three looks a second apart
    backend, system, clock = scripted
    left = JobTags(OWNER, "v", "gamma/simulation", f"{5:016x}")
    system.known["left"] = _batch.JobInfo("left", left, JobState.QUEUED)
    reflected: list[float] = []
    remove, find = system.remove, system.find

    def slowly(ids: Any) -> None:
        remove(ids)
        reflected.append(clock.now + 5.0)  # shown as removed 5 s after it was asked

    def later(owner: str, attempt: str | None = None) -> list[_batch.JobInfo]:
        found = find(owner, attempt)
        if reflected and clock.now >= reflected[0]:
            found = [
                replace(job, state=JobState.REMOVED) if job.id == "left" else job for job in found
            ]
        return found

    system.remove, system.find = slowly, later  # type: ignore[method-assign]
    started = clock.now
    backend.disown()
    assert "left" in system.removed and 5.0 <= clock.now - started < 20.0
    # never reflected: an error once the grace passed, not before
    reflected.clear()
    system.remove = remove  # type: ignore[method-assign]
    system.known["left"] = _batch.JobInfo("left", left, JobState.QUEUED)
    system.asked.clear()
    started = clock.now
    with pytest.raises(RunError, match="cannot be removed"):
        backend.own(OWNER)
    assert clock.now - started >= 20.0 and system.count("find") >= 3
    # unreachable for a while as it is asked: asked again, within the grace
    reflected.clear()
    system.asked.clear()
    system.down = True
    at = clock.now

    def back(ids: Any) -> None:
        system.down = False
        slowly(ids)

    def answers(owner: str, attempt: str | None = None) -> list[_batch.JobInfo]:
        if clock.now - at >= 3.0:
            system.down = False
        return later(owner, attempt)

    system.remove, system.find = back, answers  # type: ignore[method-assign]
    backend.own(OWNER)
    assert system.count("find") >= 4


def test_an_outcome_the_filesystem_cannot_look_for_waits_for_patience_not_grace(
    scripted: tuple[Any, Scripted, Clock], monkeypatch: pytest.MonkeyPatch
) -> None:
    # the job ended, and whether it left an outcome cannot be seen (a stale handle): nothing is
    # lost for the grace an outcome has to be seen, as it would be if the look said "none";
    # the attempt waits for the filesystem, for its patience, and the grace runs once it answers
    backend, system, clock = scripted
    handle = backend.submit(_attempt(1), Observations())
    system.known["1"] = replace(system.known["1"], state=JobState.ENDED, exit_code=0)
    stat = os.stat

    def failing(path: Any, *args: Any, **more: Any) -> Any:
        if os.fspath(path).endswith(".outcome.json"):
            raise OSError(errno.ESTALE, "Stale file handle", os.fspath(path))
        return stat(path, *args, **more)

    with monkeypatch.context() as patched:
        patched.setattr(os, "stat", failing)
        assert backend._poll() == []
        clock.now += 50.0  # well past the grace: nothing is lost while nothing can be seen
        assert backend._poll() == []
    assert backend._poll() == []  # seen: no outcome, and the grace runs from here
    clock.now += 19.0
    assert backend._poll() == []
    clock.now += 1.0
    ((ended, lost, _),) = backend._poll()
    assert ended == handle and isinstance(lost, LostError) and lost.cause == "infrastructure"
    assert "ended without an outcome: exit status 0" in str(lost)
    # and a filesystem that never answers loses the attempt once its patience ran out
    other = backend.submit(_attempt(2), Observations())
    system.known["2"] = replace(system.known["2"], state=JobState.ENDED, exit_code=0)
    with monkeypatch.context() as patched:
        patched.setattr(os, "stat", failing)
        assert backend._poll() == []
        clock.now += 99.0
        assert backend._poll() == []
        clock.now += 1.0
        ((ended, lost, _),) = backend._poll()
    assert ended == other and "could not be seen for 100 s" in str(lost)
    assert "Stale file handle" in str(lost)


def _left(tmp_path: Path, number: int) -> None:
    """Leave the outcome file of attempt ``number`` (:func:`_attempt`), as a job that ended does."""
    path = tmp_path / "run" / "samples/gamma/simulation" / "attempts"
    path.mkdir(parents=True, exist_ok=True)
    (path / f"{number:016x}.outcome.json").write_text("{}")


@pytest.mark.parametrize("state", [JobState.RUNNING, JobState.QUEUED])
def test_a_job_started_again_after_an_eviction_is_removed_and_its_attempt_runs_anew(
    scripted: tuple[Any, Scripted, Clock], state: JobState
) -> None:
    # HTCondor starts an evicted job again under the same id, or queues it to: the backend
    # removes it at its first look, whether it already runs again or still waits, and the task
    # runs as a new attempt; the claim of the attempt forbids a second execution anyway
    backend, system, _ = scripted
    handle = backend.submit(_attempt(1), Observations())
    starts = 2 if state is JobState.RUNNING else 1
    system.known["1"] = replace(system.known["1"], state=state, starts=starts, host="node7")
    ((ended, lost, _),) = backend._poll()
    assert ended == handle and isinstance(lost, LostError) and lost.cause == "infrastructure"
    assert "its job 1 on node7 was evicted" in str(lost)
    backend._tidy()
    assert "1" in system.removed


def test_a_job_started_again_that_left_an_outcome_leaves_it(
    scripted: tuple[Any, Scripted, Clock], tmp_path: Path
) -> None:
    # one execution of it ran to its end, before or after an eviction: what it left is the
    # attempt's outcome, as of any job
    backend, system, _ = scripted
    handle = backend.submit(_attempt(1), Observations())
    system.known["1"] = replace(system.known["1"], state=JobState.ENDED, exit_code=0, starts=2)
    _left(tmp_path, 1)
    assert backend._poll() == [(handle, LEFT, Observations())]


def test_a_job_neither_queue_nor_history_knows_is_lost_only_after_its_patience(
    scripted: tuple[Any, Scripted, Clock], tmp_path: Path
) -> None:
    # the batch system answers every look, and knows the job no more: that is no end of it. The
    # attempt waits for its patience, which a look that answers without the job does not reset,
    # and is lost then; an outcome the job left before is its outcome all the same
    backend, system, clock = scripted
    handle = backend.submit(_attempt(1), Observations())
    del system.known["1"]
    for _ in range(9):
        assert backend._poll() == []
        clock.now += 10.0
    assert backend._poll() == []  # 90 s: within its patience
    clock.now += 10.0
    ((ended, lost, _),) = backend._poll()
    assert ended == handle and isinstance(lost, LostError) and lost.cause == "infrastructure"
    assert "neither the queue nor the history" in str(lost) and "for 100 s" in str(lost)
    other = backend.submit(_attempt(2), Observations())
    del system.known["2"]
    assert backend._poll() == []
    _left(tmp_path, 2)
    clock.now += 10.0
    assert backend._poll() == [(other, LEFT, Observations())]


@pytest.mark.parametrize("scripted", [None, 3 * 10**9], indirect=True)
def test_a_job_beyond_its_memory_stops_the_study_with_what_it_used_and_what_to_give(
    scripted: tuple[Any, Scripted, Clock],
) -> None:
    # how much memory a job may use is the person's to say (--memory): nothing raises it behind
    # their back. A job that went beyond it stops its study, saying what it used and the option
    # that gives every job enough, which a resume may change
    from k4opt.execution.errors import ResourceLossError

    backend, system, _ = scripted
    profile = backend._batch.memory
    backend.submit(_attempt(1), Observations())
    assert system.requests[-1].memory == profile
    held = {"state": JobState.HELD, "exceeded": "memory", "memory": 3 * 10**9, "peak": 6 * 10**9}
    system.known["1"] = replace(system.known["1"], **held)  # type: ignore[arg-type]
    ((_, lost, _),) = backend._poll()
    assert isinstance(lost, ResourceLossError) and lost.final and lost.cause == "resources"
    assert "used 6.0 GB of 3.0 GB" in str(lost)
    assert "k4opt optimize --resume --memory 9GB" in str(lost)  # half as much again as it used
    assert ("the batch system's default" in str(lost)) == (profile is None)
    # never the profile's memory: a resume keeps the study's, whatever the profile says now
    assert "profile" not in str(lost)
    backend.submit(_attempt(2), Observations())
    assert system.requests[-1].memory == profile  # never raised by itself


def _ended_with(tmp_path: Path, number: int, kind: str) -> None:
    """Leave the outcome file of attempt ``number`` as a job that ended so writes it:
    ``unexplained`` (a program it ran was killed from outside), ``failed`` (a stage that
    failed), ``success``."""
    from k4opt.execution._attempts import OUTCOME_SCHEMA

    said: dict[str, Any] = {"schema": OUTCOME_SCHEMA}
    if kind == "unexplained":
        error = "k4opt.execution.errors.UnexplainedLossError"
        said["error"] = {"type": error, "message": "ddsim was killed (SIGKILL)", "traceback": ""}
    else:
        said["outcome"] = {"status": "failed" if kind == "failed" else "done"}
    path = tmp_path / "run" / "samples/gamma/simulation" / "attempts"
    path.mkdir(parents=True, exist_ok=True)
    (path / f"{number:016x}.outcome.json").write_text(json.dumps(said))


@pytest.mark.parametrize("kind", ["unexplained", "failed"])
def test_an_outcome_that_is_no_success_waits_for_the_batch_system_to_say_a_limit_was_why(
    scripted: tuple[Any, Scripted, Clock], tmp_path: Path, kind: str
) -> None:
    # Slurm's cgroup kills one program of a job at its memory limit: the job writes an outcome
    # that says it was killed, and leaves the queue; the accounting says OUT_OF_MEMORY only a
    # look later. The outcome used to be taken at once, and the limit never said
    from k4opt.execution._backends import Exceeded

    backend, system, clock = scripted
    handle = backend.submit(_attempt(1), Observations())
    info = system.known.pop("1")  # gone from the queue, not in the accounting yet
    _ended_with(tmp_path, 1, kind)
    assert backend._poll() == []  # waits for the batch system's word
    clock.now += 10.0
    system.known["1"] = replace(info, state=JobState.ENDED, exit_code=0, exceeded="memory")
    ((ended, left, _),) = backend._poll()
    assert ended == handle and isinstance(left, Exceeded)
    assert left.lost.cause == "resources" and "--memory" in str(left.lost)


def test_an_outcome_is_taken_as_it_is_once_the_batch_system_said_nothing_within_its_grace(
    scripted: tuple[Any, Scripted, Clock], tmp_path: Path
) -> None:
    backend, system, clock = scripted
    first = backend.submit(_attempt(1), Observations())
    del system.known["1"]
    _ended_with(tmp_path, 1, "unexplained")
    assert backend._poll() == []
    clock.now += 19.0
    assert backend._poll() == []  # within its grace
    clock.now += 1.0
    assert backend._poll() == [(first, LEFT, Observations())]
    # a success is never held back: nothing the batch system says changes it
    second = backend.submit(_attempt(2), Observations())
    del system.known["2"]
    _ended_with(tmp_path, 2, "success")
    clock.now += 10.0
    assert backend._poll() == [(second, LEFT, Observations())]
    # an ended job the batch system says went beyond a limit: said with its outcome, whatever
    third = backend.submit(_attempt(3), Observations())
    ended = {"state": JobState.ENDED, "exit_code": 0, "exceeded": "memory"}
    system.known["3"] = replace(system.known["3"], **ended)  # type: ignore[arg-type]
    _ended_with(tmp_path, 3, "success")
    clock.now += 10.0
    ((handle, left, _),) = backend._poll()
    assert handle == third and left is not LEFT and isinstance(left, type(LEFT))


def test_a_limit_takes_precedence_over_an_outcome_only_where_the_outcome_is_no_success() -> None:
    # what the batch system says of a limit never turns a result into a loss, nor a loss of
    # another kind (an environment, a provenance error) into one of resources; it is why a
    # program was killed, and no verdict is taken on a run that went beyond it
    from k4opt.execution._drive import _over
    from k4opt.execution._tasks import TaskOutcome
    from k4opt.execution._worker import TaskError
    from k4opt.execution.errors import (
        EnvironmentLossError,
        InfrastructureLossError,
        ProvenanceError,
        ResourceLossError,
    )
    from k4opt.problem.plan import stage_task

    lost = ResourceLossError("its job went beyond its memory")
    task = stage_task("simulation", "gamma")
    made = TaskOutcome(task, "done")
    assert _over(lost, made) is made
    invalid = TaskOutcome(task, "invalid")
    assert _over(lost, invalid) is invalid
    assert _over(lost, UnexplainedLossError("ddsim was killed (SIGKILL)")) is lost
    failed = _over(lost, TaskOutcome(task, "failed", message="k4run exited with 134"))
    assert isinstance(failed, ResourceLossError) and failed.final
    assert "went beyond its memory" in str(failed) and "k4run exited with 134" in str(failed)
    raised = _over(lost, TaskError("ValueError: no hits"))
    assert isinstance(raised, ResourceLossError) and "ValueError: no hits" in str(raised)
    for kept in (
        EnvironmentLossError("another environment"),
        InfrastructureLossError("its node failed"),
        ProvenanceError("a file changed"),
    ):
        assert _over(lost, kept) is kept


@pytest.mark.parametrize("outcome", [None, "unexplained"])
def test_a_job_started_again_that_went_beyond_its_memory_is_lost_to_its_memory(
    scripted: tuple[Any, Scripted, Clock], tmp_path: Path, outcome: str | None
) -> None:
    # the accounting says the job was requeued, then ran out of memory: its limit is why, as for
    # any job; it used to be taken as an eviction (retried with as little memory) or, with an
    # outcome, as that outcome whatever it said
    from k4opt.execution._backends import Exceeded
    from k4opt.execution.errors import ResourceLossError

    backend, system, _ = scripted
    handle = backend.submit(_attempt(1), Observations())
    gone = {"state": JobState.REMOVED, "starts": 2, "exceeded": "memory"}
    system.known["1"] = replace(system.known["1"], **gone)  # type: ignore[arg-type]
    if outcome is not None:
        _ended_with(tmp_path, 1, outcome)
    ((ended, left, _),) = backend._poll()
    assert ended == handle
    if outcome is None:
        assert isinstance(left, ResourceLossError) and "--memory" in str(left)
    else:
        assert isinstance(left, Exceeded) and "--memory" in str(left.lost)


def test_an_answer_about_an_id_another_attempt_s_job_holds_now_is_no_answer(
    scripted: tuple[Any, Scripted, Clock],
) -> None:
    # a batch system that reuses ids: the job under this attempt's id is another attempt's now.
    # What it says of that job is never taken for this attempt's (an end, a limit)
    backend, system, clock = scripted
    backend.submit(_attempt(1), Observations())
    other = JobTags(OWNER, "w", "gamma/simulation", f"{9:016x}")
    gone = {"exit_code": 0, "exceeded": "memory"}
    system.known["1"] = _batch.JobInfo("1", other, JobState.REMOVED, **gone)  # type: ignore[arg-type]
    assert backend._poll() == []  # unknown: waited for, as any job no one knows
    clock.now += 99.0
    assert backend._poll() == []  # its patience, never the other job's limit
    clock.now += 1.0
    ((_, lost, _),) = backend._poll()
    assert lost.cause == "infrastructure" and "neither the queue nor the history" in str(lost)


def test_an_outcome_seen_only_after_its_limit_was_said_is_judged_by_the_same_rule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the batch system says a job went beyond its memory while its outcome cannot be seen yet
    # (a shared filesystem shows it late): the loss is handed on, and the outcome is there when
    # the coordinator gives the attempt up. It used to be taken as it was, a failure the
    # verdict of a run that went beyond its memory
    from types import SimpleNamespace

    from k4opt.execution._tasks import TaskOutcome
    from k4opt.execution.errors import ResourceLossError
    from k4opt.problem.plan import stage_task

    task_id = stage_task("simulation", "gamma")
    lost = ResourceLossError("its job went beyond its memory")

    def there(*given: Any) -> None:
        raise FileExistsError("its outcome is there")

    monkeypatch.setattr(_drive, "abandon", there)
    failed = TaskOutcome(task_id, "failed", message="k4run exited with 134")
    made = TaskOutcome(task_id, "done")
    for written in (failed, made, UnexplainedLossError("ddsim was killed (SIGKILL)")):
        monkeypatch.setattr(_drive, "_taken", lambda *given, w=written: (w, Observations()))
        run = SimpleNamespace(
            specs={task_id: SimpleNamespace(attempt="0" * 16)},
            workspace=SimpleNamespace(root=tmp_path),
            outcomes={task_id: "0" * 64},
            ran={task_id: {"host": "node1"}},
        )
        task = SimpleNamespace(id=task_id, directory="samples/gamma/simulation")
        taken, _ = _drive._left(run, task, lost, Observations())  # type: ignore[arg-type]
        if written is made:
            assert taken is made and run.outcomes  # a success stands, and is accepted
        else:
            assert isinstance(taken, ResourceLossError) and "beyond its memory" in str(taken)
            assert not run.outcomes and not run.ran  # nothing of it is accepted


@pytest.mark.parametrize(
    ("exceeded", "says"),
    [
        ("memory", "--memory"),
        ("disk", "resources: disk"),
        (
            "runtime",
            "allows of 3600 s; give every job longer: k4opt optimize --resume --runtime 2h",
        ),
    ],
)
def test_a_job_beyond_a_limit_no_new_attempt_can_meet_is_not_tried_again(
    scripted: tuple[Any, Scripted, Clock], exceeded: str, says: str
) -> None:
    from k4opt.execution.errors import ResourceLossError

    backend, system, _ = scripted
    backend.submit(_attempt(1), Observations())
    state = JobState.HELD if exceeded != "runtime" else JobState.REMOVED
    system.known["1"] = replace(system.known["1"], state=state, exceeded=exceeded)  # type: ignore[arg-type]
    ((_, lost, _),) = backend._poll()
    assert isinstance(lost, ResourceLossError) and lost.final and says in str(lost)
    # a resume keeps the study's memory and run time, whatever the profile says now (its disk
    # is the profile's): only the options change them
    assert exceeded == "disk" or "profile" not in str(lost)


def test_the_jobs_under_way_are_counted_by_where_they_are(
    scripted: tuple[Any, Scripted, Clock],
) -> None:
    backend, system, _ = scripted
    for number in range(1, 5):
        backend.submit(_attempt(number), Observations())
    system.known["1"] = replace(system.known["1"], state=JobState.QUEUED)
    system.known["2"] = replace(system.known["2"], state=JobState.QUEUED)
    assert backend._poll() == []
    assert backend.counts() == {"queued": 2, "running": 2, "held": 0}


def test_a_job_the_batch_system_takes_no_more_of_for_now_waits_however_long_and_is_no_loss(
    scripted: tuple[Any, Scripted, Clock],
) -> None:
    # a site lets a person have two jobs in the queue: a third is refused, which says that no job
    # of it is there. It is asked for again as the others end, once per look, however long that
    # takes, and no attempt is lost for it
    backend, system, clock = scripted
    asked: list[str] = []
    submit = system.submit

    def limited(request: JobRequest) -> str:
        asked.append(request.tags.attempt)
        if len(system.known) >= 2:
            raise _batch.SubmissionRefusedError("no more jobs for now", passes=True)
        return submit(request)

    system.submit = limited  # type: ignore[method-assign]
    handles = [backend.submit(_attempt(number), Observations()) for number in range(1, 6)]
    names = [handle.attempt for handle in handles]
    assert asked == names[:3]  # the first that was refused: the next wait for a look
    assert backend.waits() == ("no more jobs for now",)
    for _ in range(50):  # five times the patience of 100 s
        clock.now += 10.0
        assert backend._poll() == []
    assert asked == names[:3] + 50 * [names[2]]
    assert list(backend.states().values()).count("queued") == 3
    backend.cancel([handles[0]])  # a place in the queue
    del system.known["1"]
    clock.now += 10.0
    assert backend._poll() == []
    assert asked[-2:] == names[2:4]  # taken, and the next refused
    backend.cancel(handles[1:])  # what was never taken leaves no job to look for
    assert not set(names[3:]) & backend._sweep and backend.waits() == ()


def test_a_job_that_cannot_be_asked_for_waits_as_for_a_batch_system_that_is_down(
    scripted: tuple[Any, Scripted, Clock], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # HTCondor takes a job only with the user's Kerberos ticket, and the service that keeps the
    # tickets may be down while the queue answers: no job of the attempt is there to look for
    from k4opt.execution.batch.htcondor import HTCondorJobs, HTCondorSettings

    backend, system, clock = scripted
    htcondor = HTCondorJobs(HTCondorSettings(tmp_path / "ops"))
    submit, down = system.submit, True

    def call(op: str, given: Any) -> Any:
        if op == "credential" and down:
            raise _batch.SchedulerError("no credential service")
        return {"cluster": 1}

    def asked(request: JobRequest) -> str:
        htcondor.submit(request)
        return submit(request)

    monkeypatch.setattr(htcondor, "_call", call)
    system.submit = asked  # type: ignore[method-assign]
    first, second = (backend.submit(_attempt(number), Observations()) for number in (1, 2))
    for _ in range(9):  # 90 s of a patience of 100 s
        clock.now += 10.0
        assert backend._poll() == []
    assert backend.waits() == (
        "HTCondor could not be given your Kerberos ticket (no credential service)",
    )
    down = False
    assert backend._poll() == [] and len(system.known) == 2 and backend.waits() == ()
    # submitted: an outage that starts now has the whole patience
    system.down = True
    for _ in range(9):
        clock.now += 10.0
        assert backend._poll() == []
    system.down, down = False, True
    backend.cancel([first, second])
    htcondor._credential = float("-inf")
    third = backend.submit(_attempt(3), Observations())
    clock.now += 100.0
    ((handle, lost, _),) = backend._poll()
    assert handle == third and not lost.final
    assert "could not be submitted for 100 s: HTCondor could not be given" in str(lost)


def test_a_refusal_that_may_never_pass_is_waited_for_while_a_job_could_make_room_and_no_longer(
    scripted: tuple[Any, Scripted, Clock],
) -> None:
    # one text for every limit: too many jobs for now, or a job larger than any may be
    from k4opt.execution.errors import RefusedLossError

    backend, system, clock = scripted
    submit = system.submit

    def limited(request: JobRequest) -> str:
        if system.known:
            raise _batch.SubmissionRefusedError("beyond a limit", passes=None)
        return submit(request)

    system.submit = limited  # type: ignore[method-assign]
    first, second = (backend.submit(_attempt(number), Observations()) for number in (1, 2))
    for _ in range(50):  # five times the patience of 100 s
        clock.now += 10.0
        assert backend._poll() == []
    backend.cancel([first])  # under way no more, and refused all the same: another's jobs, perhaps
    for _ in range(10):
        clock.now += 10.0
        assert backend._poll() == []
    assert backend.waits() == ("beyond a limit",)
    clock.now += 10.0
    ((handle, lost, _),) = backend._poll()
    assert handle == second and isinstance(lost, RefusedLossError) and lost.final
    assert "beyond a limit, and has taken none for 100 s" in str(lost)


def test_a_job_the_batch_system_never_takes_ends_its_attempt_and_is_not_tried_again(
    scripted: tuple[Any, Scripted, Clock],
) -> None:
    from k4opt.execution.errors import RefusedLossError

    backend, system, clock = scripted
    submit = system.submit

    def refusing(request: JobRequest) -> str:
        raise _batch.SubmissionRefusedError("no such account", passes=False)

    system.submit = refusing  # type: ignore[method-assign]
    first = backend.submit(_attempt(1), Observations())
    ((handle, lost, _),) = backend.wait(0)
    assert handle == first and isinstance(lost, RefusedLossError) and lost.final
    assert "no such account" in str(lost) and not backend._sweep
    # queued, and then said never to start: the same
    system.submit = submit  # type: ignore[method-assign]
    second = backend.submit(_attempt(2), Observations())
    never = {"state": JobState.HELD, "refused": True, "reason": "InvalidAccount"}
    system.known["1"] = replace(system.known["1"], **never)  # type: ignore[arg-type]
    clock.now += 10.0
    ((handle, lost, _),) = backend._poll()
    assert handle == second and isinstance(lost, RefusedLossError) and "InvalidAccount" in str(lost)


def test_what_queued_jobs_wait_for_besides_their_turn_is_said(
    scripted: tuple[Any, Scripted, Clock],
) -> None:
    backend, system, clock = scripted
    for number in range(1, 4):
        backend.submit(_attempt(number), Observations())
    for job, reason in (("1", None), ("2", "Licenses"), ("3", "Licenses")):
        system.known[job] = replace(system.known[job], state=JobState.QUEUED, reason=reason)
    assert backend._poll() == []
    assert backend.waits() == ("jobs wait in the queue (Licenses)",)
    system.known = {
        job: replace(info, state=JobState.RUNNING) for job, info in system.known.items()
    }
    clock.now += 10.0
    assert backend._poll() == [] and backend.waits() == ()


def test_a_submission_that_takes_long_to_fail_still_defers_the_next(
    scripted: tuple[Any, Scripted, Clock],
) -> None:
    # a call may take the batch system's whole timeout, longer than the time between looks:
    # the next submissions wait for a look from when it failed, not from when it was asked.
    # They used to be asked at once, each taking as long, before anything was looked at
    backend, system, clock = scripted
    asked: list[str] = []

    def slow(request: JobRequest) -> str:
        asked.append(request.tags.attempt)
        clock.now += 60.0  # six times the poll of 10 s
        raise _batch.SchedulerError("no answer")

    system.submit = slow  # type: ignore[method-assign]
    for number in range(1, 5):
        backend.submit(_attempt(number), Observations())
    assert asked == [_attempt(1).attempt]


def test_several_submissions_without_an_answer_cost_one_failed_search_per_look(
    scripted: tuple[Any, Scripted, Clock],
) -> None:
    # each search may take the whole timeout to fail: once one did, the others of the look
    # are not asked. Each used to be
    backend, system, clock = scripted
    submit = system.submit

    def unanswered(request: JobRequest) -> str:
        raise _batch.SchedulerError("no answer")

    system.submit = unanswered  # type: ignore[method-assign]
    for number in range(1, 4):
        backend.submit(_attempt(number), Observations())
        clock.now += 10.0
        backend._submit_deferred(clock.now, asking=True)
    assert sum(1 for attempt in backend._attempts.values() if attempt.job is None) == 3
    system.submit = submit  # type: ignore[method-assign]
    system.down = True
    system.asked.clear()
    assert backend._poll() == []
    assert [call for call, _ in system.asked].count("find") == 1


def test_a_failed_search_is_the_only_one_of_its_look_whoever_asks(
    scripted: tuple[Any, Scripted, Clock],
) -> None:
    # a job the queue no longer lists (searched among the owner's) and a submission without an
    # answer (searched by its tag) in one look: one failed search, where each used to make its
    # own, a whole timeout apart; and a search the sweep failed is not followed by any other
    backend, system, clock = scripted
    backend.submit(_attempt(1), Observations())
    del system.known["1"]  # gone from the answer to query: looked for among the owner's jobs
    submit = system.submit

    def unanswered(request: JobRequest) -> str:
        raise _batch.SchedulerError("no answer")

    system.submit = unanswered  # type: ignore[method-assign]
    clock.now += 10.0
    backend.submit(_attempt(2), Observations())
    system.submit = submit  # type: ignore[method-assign]
    find = system.find

    def failing(owner: str, attempt: str | None = None) -> list[_batch.JobInfo]:
        system.asked.append(("find", attempt))
        raise _batch.SchedulerError("the batch system cannot be reached")

    system.find = failing  # type: ignore[method-assign]
    system.asked.clear()
    clock.now += 10.0
    assert backend._poll() == []
    assert system.count("find") == 1
    # the sweep's search fails first: neither the jobs' states nor any tag are asked after it
    backend._sweep.add("0" * 16)
    backend._swept = 0.0
    system.asked.clear()
    clock.now += 10.0
    assert backend._poll() == []
    assert [call for call, _ in system.asked] == ["find"]
    system.find = find  # type: ignore[method-assign]


def test_a_submission_without_an_answer_is_given_up_in_its_run_directory_or_said(
    scripted: tuple[Any, Scripted, Clock], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # its job may appear after the owner's jobs were removed: what stops it then is its
    # attempt given up in its run directory. The backend writes that itself, and a cleanup
    # that could not says so; it used to end as if nothing could still run
    backend, system, clock = scripted

    def unanswered(request: JobRequest) -> str:
        raise _batch.SchedulerError("no answer")

    system.submit = unanswered  # type: ignore[method-assign]
    handle = backend.submit(_attempt(1), Observations())
    backend.cancel([handle])
    attempts = tmp_path / "run" / "samples/gamma/simulation" / "attempts"
    fence = json.loads((attempts / f"{1:016x}.outcome.json").read_text())
    assert "abandoned" in fence
    backend.disown()  # given up: nothing of it can run
    backend.own(OWNER)
    clock.now += 10.0  # a look later: asked of the batch system, not deferred
    other = backend.submit(_attempt(2), Observations())
    assert backend._attempts[other].request is None  # asked, without an answer

    def failing(*args: Any, **more: Any) -> None:
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(_batch, "abandon", failing)
    backend.cancel([other])
    with pytest.raises(RunError, match=rf"may still appear and run.*attempt {2:016x}"):
        backend.disown()


def test_nothing_is_removed_in_a_look_whose_search_failed(
    scripted: tuple[Any, Scripted, Clock],
) -> None:
    # each call may take the whole timeout to fail: a removal after a failed search, or a
    # query after a failed removal, spent another
    backend, system, clock = scripted
    backend.submit(_attempt(1), Observations())
    backend._sweep.add("0" * 16)
    gone = JobTags(OWNER, "w", "gamma/simulation", "f" * 16)
    system.known["77"] = _batch.JobInfo("77", gone, JobState.RUNNING)
    backend._remove["77"] = gone.attempt
    system.down = True
    system.asked.clear()
    clock.now += 10.0
    assert backend._poll() == []
    assert [call for call, _ in system.asked] == ["find"]
    backend._sweep.clear()
    system.down = False
    remove = system.remove

    def unanswered(ids: Any) -> None:
        system.asked.append(("remove", sorted(ids)))
        raise _batch.SchedulerError("no answer")

    system.remove = unanswered  # type: ignore[method-assign]
    system.asked.clear()
    clock.now += 10.0
    assert backend._poll() == []
    assert [call for call, _ in system.asked] == ["find", "remove"]  # failed: no query after it
    system.remove = remove  # type: ignore[method-assign]
    clock.now += 10.0
    assert backend._poll() == [] and "77" in system.removed


def test_a_job_given_up_is_never_removed_once_its_id_names_another_attempt_s_job(
    scripted: tuple[Any, Scripted, Clock],
) -> None:
    # attempt 1 was given up while the batch system could not be reached; it then gave job 1's
    # id to a job of another attempt. The removal waiting for job 1 used to remove that one: an
    # id alone named it, and the batch system answered for the job under it now
    backend, system, clock = scripted
    first = backend.submit(_attempt(1), Observations())
    system.down = True
    backend.cancel([first])
    assert backend._remove == {"1": _attempt(1).attempt} and system.removed == []
    system.down = False
    other = JobTags(OWNER, "w", "gamma/simulation", _attempt(2).attempt)
    system.known["1"] = _batch.JobInfo("1", other, JobState.RUNNING)  # the id, reused
    clock.now += 10.0
    backend._poll()
    assert system.removed == [] and backend._remove == {}  # nothing more waits to be removed
    # the job of the attempt given up, still there under its id, is removed as before
    given_up = backend.submit(_attempt(3), Observations())
    (job,) = [info.id for info in system.known.values() if info.tags.attempt == _attempt(3).attempt]
    system.down = True
    backend.cancel([given_up])
    system.down = False
    clock.now += 10.0
    backend._poll()
    assert system.removed == [job]


def test_a_submission_without_an_answer_that_is_lost_is_given_up_by_the_backend_too(
    scripted: tuple[Any, Scripted, Clock], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # never found for its grace: lost, and its coordinator may never hear of it (its candidate
    # stopped in the same look). The backend gives it up itself, as the loss it is, and says so
    # at cleanup if it could not; only a cancelled one used to be
    backend, system, clock = scripted

    def unanswered(request: JobRequest) -> str:
        raise _batch.SchedulerError("no answer")

    system.submit = unanswered  # type: ignore[method-assign]
    backend.submit(_attempt(1), Observations())
    lost: list[Any] = []
    for _ in range(4):
        clock.now += 10.0
        lost += backend._poll()
    ((_, error, _),) = lost
    assert "was never found" in str(error)
    assert "had no answer (no answer)" in str(error)  # as the batch system said it
    attempts = tmp_path / "run" / "samples/gamma/simulation" / "attempts"
    fence = json.loads((attempts / f"{1:016x}.outcome.json").read_text())
    assert fence["abandoned"]["message"] == str(error)  # what the coordinator would write
    backend.disown()
    backend.own(OWNER)
    clock.now += 10.0
    backend.submit(_attempt(2), Observations())

    def failing(*args: Any, **more: Any) -> None:
        raise OSError(errno.EIO, "Input/output error")

    with monkeypatch.context() as patched:
        patched.setattr(_batch, "abandon", failing)
        for _ in range(4):
            clock.now += 10.0
            backend._poll()
        with pytest.raises(RunError, match=rf"may still appear and run.*attempt {2:016x}"):
            backend.disown()
        # a fence that could be written since (the filesystem is back): nothing to say
        backend.own(OWNER)
        clock.now += 10.0
        backend.submit(_attempt(3), Observations())
        for _ in range(4):
            clock.now += 10.0
            backend._poll()
        assert f"{3:016x}" in backend._unfenced
    backend.disown()
    assert (attempts / f"{3:016x}.outcome.json").exists()


def test_a_search_or_a_removal_that_failed_ends_what_is_asked_until_the_next_look(
    scripted: tuple[Any, Scripted, Clock],
) -> None:
    backend, system, clock = scripted
    # a cancel whose search of the owner's jobs fails asks for no removal after it
    handle = backend.submit(_attempt(1), Observations())
    backend._sweep.add("0" * 16)
    backend._swept = 0.0
    system.down = True
    system.asked.clear()
    backend.cancel([handle])
    assert [call for call, _ in system.asked] == ["find"]
    # a look whose removal fails submits nothing that was deferred
    system.down = False
    submit = system.submit

    def unanswered(request: JobRequest) -> str:
        raise _batch.SchedulerError("no answer")

    system.submit = unanswered  # type: ignore[method-assign]
    clock.now += 10.0
    backend.submit(_attempt(2), Observations())  # no answer: the next is deferred
    backend.submit(_attempt(3), Observations())
    system.submit = submit  # type: ignore[method-assign]
    remove = system.remove

    def failing(ids: Any) -> None:
        system.asked.append(("remove", sorted(ids)))
        raise _batch.SchedulerError("the batch system cannot be reached")

    system.remove = failing  # type: ignore[method-assign]
    backend._sweep.clear()
    # only the deferred one is left: nothing else of the look says the batch system is down
    unanswered_one = next(h for h, a in backend._attempts.items() if a.request is None)
    backend._attempts.pop(unanswered_one)
    gone = JobTags(OWNER, "w", "gamma/simulation", "f" * 16)
    system.known["77"] = _batch.JobInfo("77", gone, JobState.RUNNING)
    backend._remove["77"] = gone.attempt
    system.asked.clear()
    clock.now += 10.0
    backend._poll()
    assert [call for call, _ in system.asked] == ["find", "remove"] and len(system.requests) == 1
    # closing asks again, whatever the last look could not reach
    system.remove = remove  # type: ignore[method-assign]
    system.asked.clear()
    backend.close()
    assert system.count("remove") == 1


def test_fences_are_tried_again_whether_or_not_the_batch_system_answers(
    scripted: tuple[Any, Scripted, Clock], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the filesystem is back, the batch system is not: the attempt is given up in its run
    # directory all the same, before the cleanup says what it could not remove
    backend, system, clock = scripted

    def unanswered(request: JobRequest) -> str:
        raise _batch.SchedulerError("the credential service was not found")

    system.submit = unanswered  # type: ignore[method-assign]
    handle = backend.submit(_attempt(1), Observations())

    def failing(*args: Any, **more: Any) -> None:
        raise OSError(errno.EIO, "Input/output error")

    with monkeypatch.context() as patched:
        patched.setattr(_batch, "abandon", failing)
        backend.cancel([handle])
    assert f"{1:016x}" in backend._unfenced
    system.down = True
    with pytest.raises(RunError, match="could not all be removed"):
        backend.disown()
    attempts = tmp_path / "run" / "samples/gamma/simulation" / "attempts"
    assert (attempts / f"{1:016x}.outcome.json").exists() and backend._unfenced == {}
    # and an attempt lost while nothing could be asked says why its submission had no answer
    system.down = False
    backend.own(OWNER)
    clock.now += 10.0
    backend.submit(_attempt(2), Observations())
    system.submit = Scripted.submit.__get__(system)  # type: ignore[method-assign]
    clock.now += 10.0
    backend.submit(_attempt(3), Observations())  # a job that is known: its state is asked
    system.down = True
    lost: list[Any] = []
    for _ in range(12):
        clock.now += 10.0
        lost += backend._poll()
    said = {str(error) for _, error, _ in lost}
    assert any("the credential service was not found" in each for each in said)
