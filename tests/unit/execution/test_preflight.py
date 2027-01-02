"""What a batch session settles before any task is submitted: that its jobs would see what it
reads and fit the run time a job is given, one short job that checks where the jobs run, and the
batch systems a study remembers it submitted to (the fake batch system of
:mod:`tests.support.batch`)."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from k4opt.execution import EvaluationSession, RunError, RunOutcome
from k4opt.execution._tasks import Observations
from k4opt.execution.batch import (
    SCHEDULERS_NAME,
    JobRequest,
    JobState,
    SchedulerError,
    Timing,
    _schedulers,
    register_manager,
)
from k4opt.execution.batch import _backend as _batch
from tests.support import stack
from tests.support.batch import FakeJobs
from tests.support.geometry import MINI_GEO
from tests.support.problems import evaluated
from tests.unit.execution.test_batch import (  # noqa: F401 - scripted is a fixture
    FAST,
    OWNER,
    _attempt,
    local,
    on_batch,
    scripted,
)
from tests.unit.execution.test_parallel import RADIUS, probe, write_problem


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


class Held:
    """A study's lock, as a session's authority."""

    held = True

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)


# --- one job checks where the jobs run


def test_one_short_job_checks_where_the_jobs_run_before_any_task_is_submitted(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stack.install(monkeypatch)
    probe(monkeypatch)
    session = on_batch(problem, jobs, sessions, preflight=True, memory=3 * 10**9, disk=10**10)
    said: list[str] = []
    (tmp_path / "out").mkdir()
    with session.owned(
        None, OWNER, read=[problem.parent], write=tmp_path / "out", status=said.append
    ):
        (first,) = jobs.submitted  # before anything of a candidate
        assert first.tags.task == "preflight" and first.tags.owner == OWNER
        assert first.runtime == _batch.PREFLIGHT_RUNTIME and first.cpus == 1
        # it opens the session as a job does: it asks what a job is given
        assert (first.memory, first.disk) == (3 * 10**9, 10**10)
        outcome = evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    assert isinstance(outcome, RunOutcome) and outcome.candidate.status == "valid"
    assert jobs.submitted[0].tags.task == "preflight"
    (report,) = (tmp_path / "batch").glob("preflight-*[0-9a-f].json")
    answer = json.loads(report.read_text())
    assert answer["failed"] == [] and answer["host"]
    assert list((tmp_path / "out").iterdir()) == []  # what it tried there is gone
    assert not jobs.live()


@pytest.mark.parametrize(
    ("fault", "message"),
    [
        ("unreadable", "cannot be read here: No such file or directory"),
        ("unwritable", "cannot be written here"),
        ("software", "jobs cannot run on"),
    ],
)
def test_a_machine_that_could_not_run_the_jobs_refuses_the_study_before_any_task(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
    message: str,
) -> None:
    # what the machine that submits cannot see of those that run: a path not there, a
    # directory that cannot be written, another software. Said once, with the job's log,
    # instead of by every task's job in turn
    stack.install(monkeypatch)
    probe(monkeypatch)
    read, write = [problem.parent], tmp_path / "out"
    write.mkdir()
    if fault == "unreadable":
        read = [tmp_path / "not-there"]
    elif fault == "unwritable":
        write = tmp_path / "no-directory"
    else:
        jobs.faults = {"preflight": [{"node": {"HOME": "/nowhere"}}]}
    session = on_batch(problem, jobs, sessions, preflight=True)
    with (
        pytest.raises(RunError, match=message) as raised,
        session.owned(None, OWNER, read=read, write=write),
    ):
        pytest.fail("nothing is evaluated")
    assert "Its log:" in str(raised.value) and "preflight-" in str(raised.value)
    assert [request.tags.task for request in jobs.submitted] == ["preflight"]
    assert not jobs.live()
    with session.owned(None, OWNER, read=[problem.parent], write=tmp_path / "out"):
        pass  # owned by no one after a refusal: it can be asked again


def test_a_check_that_ends_without_an_answer_or_is_never_known_refuses_the_study(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stack.install(monkeypatch)
    probe(monkeypatch)
    session = on_batch(problem, jobs, sessions, preflight=True)
    with monkeypatch.context() as patched:  # a check that dies before it says anything
        patched.setattr(_batch, "preflight_command", lambda request: ["/bin/false"])
        with (
            pytest.raises(RunError, match="without an answer: exit status 1"),
            session.owned(None, OWNER),
        ):
            pytest.fail("nothing is evaluated")
    # the batch system does not answer the submission: the job may be there, and is the
    # owner's, removed with its others
    jobs.calls = {"submit": [None, "ambiguous"]}  # its second submission
    with pytest.raises(RunError, match="could not be submitted"), session.owned(None, OWNER):
        pytest.fail("nothing is evaluated")
    assert not jobs.live()
    # held: removed, and said with the batch system's reason
    jobs.faults = {"preflight": [{}, {}, {"hold": 0.0}]}  # its third
    with pytest.raises(RunError, match="was held"), session.owned(None, OWNER):
        pytest.fail("nothing is evaluated")
    assert not jobs.live()


def test_an_interrupted_check_leaves_no_job(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stack.install(monkeypatch)
    probe(monkeypatch)
    session = on_batch(problem, jobs, sessions, preflight=True)
    jobs.faults = {"preflight": [{"delay": 60.0}]}

    def interrupted(message: str) -> None:
        assert "checking where jobs run: job" in message and "queued" in message
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt), session.owned(None, OWNER, status=interrupted):
        pytest.fail("nothing is evaluated")
    assert jobs.submitted and not jobs.live()


def test_a_job_known_to_be_short_asks_htcondor_for_no_more(tmp_path: Path) -> None:
    from k4opt.execution.batch import JobTags, htcondor
    from k4opt.execution.batch.htcondor import HTCondorJobs, HTCondorSettings

    tags = JobTags("study-1", "preflight", "preflight", "0" * 16)
    short = JobRequest(tags, ("/usr/bin/python3", "x"), tmp_path / "log", runtime=600.0)
    task = JobRequest(tags, ("/usr/bin/python3", "x"), tmp_path / "log")
    patched = pytest.MonkeyPatch()
    patched.setattr(htcondor, "_user", lambda: "someone")
    try:
        day = HTCondorJobs(HTCondorSettings(tmp_path, flavour="workday"))
        assert day.description(short)["MY.JobFlavour"] == '"espresso"'
        assert day.description(short)["allowed_job_duration"] == "1200"
        assert day.description(task)["MY.JobFlavour"] == '"workday"'
        long = JobRequest(tags, ("/usr/bin/python3", "x"), tmp_path / "log", runtime=86400.0)
        assert day.description(long)["MY.JobFlavour"] == '"workday"'  # never beyond the profile
        timed = HTCondorJobs(HTCondorSettings(tmp_path, max_runtime=7200))
        assert timed.description(short)["MY.MaxRuntime"] == "600"
        assert timed.description(task)["MY.MaxRuntime"] == "7200"
        free = HTCondorJobs(HTCondorSettings(tmp_path))
        assert free.description(short)["MY.MaxRuntime"] == "600"
        assert "MY.MaxRuntime" not in free.description(task)
        assert "flavour: tomorrow" in (day.longer(10 * 3600) or "")
        assert "no flavour allows" in (day.longer(30 * 86400) or "")
        assert "max_runtime: 9000" in (timed.longer(9000) or "")
    finally:
        patched.undo()


# --- what its jobs would not see, or could not finish


def test_a_session_whose_files_the_jobs_would_not_see_does_not_open(
    tmp_path: Path, problem: Path, jobs: FakeJobs, sessions: list[EvaluationSession]
) -> None:
    jobs.unreachable_paths = {problem.parent: f"{problem.parent} lies on /tmp (tmpfs)"}
    with pytest.raises(RunError, match=r"lies on /tmp \(tmpfs\)"):
        on_batch(problem, jobs, sessions)
    assert not (tmp_path / "batch").exists()  # nothing was written for jobs that cannot run


def test_an_output_the_jobs_would_not_see_is_refused_as_the_session_is_owned(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    probe(monkeypatch)
    session = on_batch(problem, jobs, sessions)
    jobs.unreachable_paths = {
        tmp_path / "out": f"{tmp_path / 'out'} lies on a disk of this machine"
    }
    with (
        pytest.raises(RunError, match="lies on a disk of this machine"),
        session.owned(None, OWNER, write=tmp_path / "out"),
    ):
        pytest.fail("nothing is evaluated")
    assert not jobs.submitted


def test_a_task_that_may_outlast_a_job_is_refused_and_one_without_a_limit_is_not_warned_of(
    tmp_path: Path, problem: Path, jobs: FakeJobs, sessions: list[EvaluationSession]
) -> None:
    # the geometry may take 10 min and a job is left 60 s beyond a task's limit (FAST): a job
    # that may run 660 s holds it, one of 659 s would be removed first
    jobs.runtime = 659.0
    said = r"the geometry may run for 10 min \(its timeout\), and its job 1 min beyond .* 659 s"
    with pytest.raises(RunError, match=said):
        on_batch(problem, jobs, sessions)
    jobs.runtime = 660.0
    # the measurements have no timeout: the run time the person chose for a job bounds them,
    # nothing they could act on
    assert not [w for w in on_batch(problem, jobs, sessions).warnings if "timeout" in w]


# --- the batch systems a study submitted to


def test_a_study_keeps_where_it_submitted_until_no_job_of_it_is_left_there(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stack.install(monkeypatch)
    probe(monkeypatch)
    lock = Held(tmp_path / "study")
    session = on_batch(problem, jobs, sessions)
    seen: list[Any] = []
    jobs.before = lambda request: seen.append(_schedulers.active(lock.directory))
    with session.owned(lock, OWNER):
        evaluated(session, {RADIUS: 450.0}, tmp_path / "study" / "a")
    # active before the first job was submitted there, cleared once none was left
    assert seen and all(where == [jobs.where] for where in seen)
    assert _schedulers.active(lock.directory) == []
    kept = json.loads((lock.directory / SCHEDULERS_NAME).read_text())
    assert kept["schedulers"] == [{"where": jobs.where, "owner": OWNER, "state": "cleared"}]


def test_jobs_a_start_killed_before_it_wrote_its_id_left_are_removed_by_the_next_start(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # killed while its first job checked where the jobs run, before study.json said its id: the
    # next start in the directory draws another id, and finds the first's job by what it kept
    stack.install(monkeypatch)
    probe(monkeypatch)
    register_manager("fake", lambda where: FakeJobs(Path(where["schedd"])))
    lock = Held(tmp_path / "study")
    _schedulers.mark(lock.directory, jobs.where, "active", "killed-start")
    jobs.submit(JobRequest(_tags("killed-start"), ("/bin/sleep", "60"), tmp_path / "left.log"))
    jobs.submit(JobRequest(_tags("another-study"), ("/bin/sleep", "60"), tmp_path / "other.log"))
    session = on_batch(problem, jobs, sessions)
    with session.owned(lock, OWNER):
        assert {job.tags.owner for job in jobs.live()} == {"another-study"}
    kept = json.loads((lock.directory / SCHEDULERS_NAME).read_text())["schedulers"]
    assert sorted((each["owner"], each["state"]) for each in kept) == [
        ("killed-start", "cleared"),
        (OWNER, "cleared"),
    ]


def test_jobs_left_on_another_batch_system_are_removed_before_anything_runs_anywhere(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # a coordinator that died left jobs where it submitted: a session that resumes the study
    # on another batch system, or on this machine alone, finds them by what the study kept
    stack.install(monkeypatch)
    probe(monkeypatch)
    register_manager("fake", lambda where: FakeJobs(Path(where["schedd"])))
    lock = Held(tmp_path / "study")
    _schedulers.mark(lock.directory, jobs.where, "active", OWNER)  # as its coordinator left it
    jobs.submit(JobRequest(_tags(OWNER), ("/bin/sleep", "60"), tmp_path / "left.log"))
    jobs.submit(JobRequest(_tags("another-study"), ("/bin/sleep", "60"), tmp_path / "other.log"))
    assert len(jobs.live()) == 2

    said: list[str] = []
    here = local(problem, sessions)
    with here.owned(lock, OWNER, status=said.append):
        (other,) = jobs.live()  # the owner's alone were removed
        assert other.tags.owner == "another-study"
    assert said == [f"removing the jobs the study left on fake {jobs.schedd}"]
    assert _schedulers.active(lock.directory) == []


def test_a_batch_system_that_cannot_be_cleaned_refuses_the_study_and_says_how_by_hand(
    tmp_path: Path, problem: Path, sessions: list[EvaluationSession]
) -> None:
    lock = Held(tmp_path / "study")
    where = {"kind": "htcondor", "schedd": "bigbird99.cern.ch", "user": "someone"}
    _schedulers.mark(lock.directory, where, "active", OWNER)

    class Down:
        def find(self, owner: str, attempt: str | None = None) -> list[Any]:
            raise SchedulerError("the schedd did not answer")

        def close(self) -> None:
            closed.append(1)

    closed: list[int] = []
    register_manager("htcondor", lambda where: Down())  # type: ignore[arg-type,return-value]
    try:
        here = local(problem, sessions)
        patched = pytest.MonkeyPatch()
        patched.setattr(_schedulers, "Timing", lambda: Timing(poll=0.01, grace=0.05))
        with pytest.raises(RunError) as raised, here.owned(lock, OWNER):
            pytest.fail("nothing is evaluated")
        patched.undo()
    finally:
        from k4opt.execution.batch import htcondor

        register_manager("htcondor", htcondor._from_where)
    message = str(raised.value)
    assert "could not be removed (the schedd did not answer), so nothing is started" in message
    assert f"condor_rm -name bigbird99.cern.ch -constraint 'K4OptOwner == \"{OWNER}\"'" in message
    assert closed and _schedulers.active(lock.directory) == [where]
    (lock.directory / SCHEDULERS_NAME).write_text("{}")
    with pytest.raises(RunError, match="is no list of the batch systems"), here.owned(lock, OWNER):
        pytest.fail("nothing is evaluated")


def _tags(owner: str) -> Any:
    from k4opt.execution.batch import JobTags

    return JobTags(owner, "left-behind", "left", os.urandom(8).hex())


def test_the_jobs_of_a_batch_system_are_counted_from_their_submission(
    scripted: tuple[Any, Any, Any],  # noqa: F811 - the fixture imported above
) -> None:
    # until the batch system was asked (a look every 10 s here), a job just submitted counted
    # as none: a study that waits in the queue looked as if it did nothing
    backend, _, _ = scripted
    assert backend.counts() == {"queued": 0, "running": 0, "held": 0}
    backend.submit(_attempt(1), Observations())
    backend.submit(_attempt(2), Observations())
    assert backend.counts() == {"queued": 2, "running": 0, "held": 0}


def test_what_runs_says_how_many_jobs_wait_and_run(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from k4opt.execution import RunRequest
    from tests.support.problems import statistics

    stack.install(monkeypatch)
    probe(monkeypatch)
    told: list[Any] = []
    session = on_batch(problem, jobs, sessions)
    request = RunRequest({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    with (
        session.owned(None, OWNER),
        session.evaluate_each([request], activity=told.append) as evaluations,
    ):
        outcomes = list(evaluations)
    assert len(outcomes) == 1 and told
    assert all(set(activity.jobs) == {"queued", "running", "held"} for activity in told)
    assert any(activity.jobs["queued"] + activity.jobs["running"] for activity in told)
    here = local(problem, sessions)  # on this machine: no jobs to count
    seen: list[Any] = []
    request = RunRequest({RADIUS: 450.0}, tmp_path / "b", statistics(here.spec))
    with here.evaluate_each([request], activity=seen.append) as evaluations:
        list(evaluations)
    assert seen and all(activity.jobs is None for activity in seen)
    assert JobState.QUEUED.value == "queued" and FAST.poll < 1.0


def test_what_runs_says_how_far_each_kind_of_task_got_and_where_it_waits(
    tmp_path: Path,
    problem: Path,
    jobs: FakeJobs,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from k4opt.execution import RunRequest
    from tests.support.problems import statistics

    stack.install(monkeypatch)
    probe(monkeypatch)
    told: list[Any] = []
    session = on_batch(problem, jobs, sessions)
    request = RunRequest({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    with (
        session.owned(None, OWNER),
        session.evaluate_each([request], activity=told.append) as evaluations,
    ):
        list(evaluations)
    first, last = next(a.stages for a in told if a.stages), told[-1].stages
    assert first[0].name == "geometry"
    assert all(stage.done == 0 for stage in first) and first[0].total == 1
    assert all(stage.done == stage.total for stage in last)  # everything ran
    assert {stage.name for stage in last} >= {"geometry", "simulation"}
    # the geometry was waiting as a job, and said so, before anything else of it ran
    assert any(
        stage.name == "geometry" and stage.queued + stage.running == 1
        for activity in told
        for stage in activity.stages
    )
