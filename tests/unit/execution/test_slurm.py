"""Slurm as k4opt's batch system: :class:`~k4opt.execution.batch.slurm.SlurmJobs`, run against
the fake Slurm commands of :mod:`tests.support.fake_slurm` (each a program of its own, which
translates to the fake batch system of :mod:`tests.support.batch`), and what it reads of Slurm's
answers, on their own."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from k4opt.execution.batch import (
    JobInfo,
    JobRequest,
    JobState,
    JobTags,
    NotSubmittedError,
    SchedulerError,
    Timing,
    manager_for,
    remove_owned,
)
from k4opt.execution.batch import slurm as slurm_module
from k4opt.execution.batch.slurm import (
    JOB_SCRIPT,
    SlurmJobs,
    SlurmSettings,
    _refusal,
    _Row,
    duration,
    job_name,
    mebibytes,
    moment,
    name_parts,
    pattern,
    size,
    version,
)
from k4opt.execution.errors import RunError
from tests.support.fake_slurm import FakeSlurm
from tests.support.stack import eventually

OWNER = "0f8e2c1a-1b2c-4d5e-8f90-123456789abc"  # a study's id
SECRET = "k4opt-submitter-secret-7c1e"


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeSlurm]:
    # what the shell k4opt is started in may hold: none of it may reach Slurm's commands
    monkeypatch.setenv("KRB5CCNAME", f"FILE:/tmp/krb5cc_{SECRET}")
    monkeypatch.setenv("SBATCH_ACCOUNT", "someone-else")
    monkeypatch.setenv("SLURM_MEM_PER_CPU", "1000")
    monkeypatch.setenv("SLURM_JOB_ID", "4242")
    made = FakeSlurm(tmp_path / "slurm")
    yield made
    made.shutdown()


def manager(
    fake: FakeSlurm, tmp_path: Path, runtime: int | None = 3600, **settings: Any
) -> SlurmJobs:
    given = SlurmSettings(tmp_path / "ops", commands=str(fake.bin), timeout=20.0, **settings)
    return SlurmJobs(given, runtime, "scan")


def request(
    attempt: str, command: tuple[str, ...] = ("/bin/sh", "-c", "exit 0"), **more: Any
) -> JobRequest:
    tags = JobTags(OWNER, "w", "gamma/simulation", attempt)
    return JobRequest(tags, command, Path("/dev/null"), **more)


def ended(jobs: SlurmJobs, job: str, timeout: float = 30.0) -> JobInfo:
    """What the manager says of ``job`` once it says it ended."""
    found: list[JobInfo] = []

    def done() -> bool:
        info = jobs.query([job]).get(job)
        found[:] = [info] if info is not None else []
        return info is not None and info.state in (JobState.ENDED, JobState.REMOVED)

    assert eventually(done, timeout), found
    return found[0]


# --- what k4opt reads and writes of Slurm, on its own


def test_a_job_s_name_reads_back_as_its_owner_and_attempt_or_is_none_of_k4opt_s() -> None:
    name = job_name(OWNER, "0123456789abcdef")
    assert name == f"k4opt.{OWNER}.0123456789abcdef.end"
    assert name_parts(name) == (OWNER, "0123456789abcdef")
    for owner, attempt in (("a.b", "c"), ("", "c"), ("a", "x" * 65), ("a b", "c"), ("a", "c/d")):
        with pytest.raises(ValueError, match="no id k4opt names a Slurm job by"):
            job_name(owner, attempt)
    # cut short anywhere, or another's: never a job of an owner, and one cut short may be k4opt's
    for cut in range(1, len(name)):
        assert name_parts(name[:cut]) is None and slurm_module.ours(name[:cut])
    for other in (f"{name}.x", "k4opt..a.end", f"x{name}", "batch", ""):
        assert name_parts(other) is None
    assert not any(map(slurm_module.ours, (f"x{name}", "batch", "k4optimal", "")))
    assert name_parts(f"evaluate-0123456789abcdef.{name}") is None


def test_what_a_job_asks_for_is_never_less_than_it_needs() -> None:
    assert duration(1) == "0-00:01:00" and duration(60) == "0-00:01:00"
    assert duration(61) == "0-00:02:00" and duration(3600) == "0-01:00:00"
    assert duration(2 * 86400 + 1) == "2-00:01:00" and duration(7 * 86400) == "7-00:00:00"
    assert mebibytes(4 * 10**9) == "3815M"  # 3814.7 MiB, rounded up
    assert mebibytes(1) == "1M" and mebibytes(2 * 1024**3) == "2048M"
    assert pattern(Path("/scratch/100%/jobs")) == "/scratch/100%%/jobs"


def test_sizes_times_and_versions_are_read_as_slurm_writes_them() -> None:
    assert size("4000M") == 4000 * 1024**2 and size("3.5G") == int(3.5 * 1024**3)
    assert size("2000Mn") == 2000 * 1024**2 and size("2000Mc", 4) == 8000 * 1024**2
    assert size("2000Mc") is None  # per processor, of a job whose processors are not known
    assert size("6291456K", unit="") == 6 * 1024**3 and size("0", unit="") == 0
    assert size("") is None and size("N/A") is None
    assert moment("2026-12-13T10:00:00") == 1797156000.0
    assert moment("Unknown") is None and moment("None") is None
    assert version("slurm 23.11.4") == (23, 11, 4) and version("slurm-wlm 22.05") == (22, 5, 0)
    assert version("nothing") is None


@pytest.mark.parametrize(
    ("given", "says"),
    [
        ({"account": "-A other"}, "account must be one line that is no option"),
        ({"qos": "shared\n#SBATCH --exclusive"}, "qos must be one line"),
        ({"partition": ""}, "partition must be one line"),
        ({"cluster": "a b"}, "cluster 'a b' is no name of a cluster"),
        ({"timeout": 0}, "timeout must be a positive number"),
        ({"directory": Path("/scratch/a\\b")}, "holds a backslash"),
    ],
)
def test_settings_that_slurm_would_read_otherwise_are_refused(
    tmp_path: Path, given: dict[str, Any], says: str
) -> None:
    with pytest.raises(RunError, match=says):
        SlurmSettings(**({"directory": tmp_path} | given))


def row(state: str, reason: str = "None", started: float | None = 100.0, **more: Any) -> _Row:
    return _Row("17", job_name(OWNER, "a1"), state, reason, 50.0, started, "nid001", **more)


@pytest.mark.parametrize(
    ("state", "reason", "expected", "exceeded"),
    [
        ("PENDING", "Priority", JobState.QUEUED, None),
        ("PENDING", "JobHeldAdmin", JobState.HELD, None),
        ("PENDING", "QOSMaxWallDurationPerJobLimit", JobState.HELD, None),
        ("PENDING", "PartitionNodeLimit", JobState.QUEUED, None),  # its nodes down: it waits
        ("CONFIGURING", "None", JobState.QUEUED, None),
        ("RUNNING", "None", JobState.RUNNING, None),
        ("SUSPENDED", "None", JobState.RUNNING, None),
        ("COMPLETING", "None", JobState.RUNNING, None),
        ("COMPLETED", "None", JobState.ENDED, None),
        ("FAILED", "None", JobState.ENDED, None),
        ("OUT_OF_MEMORY", "None", JobState.REMOVED, "memory"),
        ("TIMEOUT", "None", JobState.REMOVED, "runtime"),
        ("CANCELLED by 1234", "None", JobState.REMOVED, None),
        ("NODE_FAIL", "None", JobState.REMOVED, None),
        ("PREEMPTED", "None", JobState.REMOVED, None),
        ("BOOT_FAIL", "None", JobState.REMOVED, None),
        ("REQUEUED", "None", JobState.QUEUED, None),
        ("REQUEUE_HOLD", "None", JobState.HELD, None),
        ("SPECIAL_EXIT", "None", JobState.HELD, None),  # requeued and held: no end
    ],
)
def test_each_state_of_slurm_is_read_as_k4opt_reads_a_job(
    tmp_path: Path, state: str, reason: str, expected: JobState, exceeded: str | None
) -> None:
    jobs = SlurmJobs(SlurmSettings(tmp_path))
    info = jobs._info(row(state, reason, exit_code=3))
    assert (info.state, info.exceeded) == (expected, exceeded)
    if state.startswith("REQUEUE") or state == "SPECIAL_EXIT":
        assert info.starts == 2  # started again by Slurm: the backend runs a new attempt
    if state == "COMPLETING":
        assert info.started is None  # ending: no task's limit is enforced on it now
    if state.startswith("CANCELLED"):
        assert info.reason == "cancelled by 1234"
    if state == "FAILED":
        assert info.exit_code == 3
    if reason.startswith("QOS"):
        assert "never start it" in (info.reason or "")


def test_a_job_seen_running_that_waits_again_was_started_again(tmp_path: Path) -> None:
    jobs = SlurmJobs(SlurmSettings(tmp_path))
    assert jobs._info(row("PENDING")).starts == 0
    assert jobs._info(row("RUNNING")).starts == 1
    assert jobs._info(row("PENDING")).starts == 2  # requeued, whatever --no-requeue said
    assert jobs._info(row("FAILED"), oom=True).exceeded == "memory"  # a step ran out of it


# --- against Slurm's commands


def test_a_job_is_submitted_with_what_it_needs_and_nothing_of_the_shell(
    tmp_path: Path, fake: FakeSlurm
) -> None:
    jobs = manager(fake, tmp_path, account="m1234", qos="shared", constraint="cpu")
    command = ("/bin/sh", "-c", 'exit "$0"', "0", "a path/with spaces", "$HOME")
    job = jobs.submit(request("a1", command, cpus=4, memory=4 * 10**9))
    assert job.isdigit()
    ((call,),) = [[each for each in fake.calls("sbatch") if "--parsable" in each["args"]]]
    args = call["args"]
    script = str(jobs._script())
    assert args[args.index(script) + 1 :] == list(command)  # to the letter, spaces and all
    options = args[: args.index(script)]
    assert (
        f"--job-name=k4opt.{OWNER}.a1.end" in options
        and "--comment=scan w gamma/simulation" in options
    )
    assert {"--nodes=1", "--ntasks=1", "--cpus-per-task=4", "--no-requeue", "--mem=3815M"} <= set(
        options
    )
    assert "--time=0-01:00:00" in options and "--export=NIL" in options
    assert {"--account=m1234", "--qos=shared", "--constraint=cpu"} <= set(options)
    assert not any(option.startswith(("--exclusive", "--tmp", "--clusters")) for option in options)
    assert Path(script).read_text() == JOB_SCRIPT
    # nothing of the shell's: no credential, no option of its SBATCH_* or SLURM_*
    for each in fake.calls():
        env = each["env"]
        assert SECRET not in json.dumps(env), each["command"]
        assert not any(name.startswith("SBATCH_") for name in env)
        assert {name for name in env if name.startswith("SLURM_")} <= {
            "SLURM_TIME_FORMAT",
            "SLURM_CONF",
        }
        assert env["LC_ALL"] == "C" and env["TZ"] == "UTC"
    info = ended(jobs, job)
    assert (info.state, info.exit_code) == (JobState.ENDED, 0)
    assert info.tags == JobTags(OWNER, "w", "gamma/simulation", "a1")


def test_before_slurm_23_02_3_a_job_gets_what_k4opt_gives_its_commands_alone(
    tmp_path: Path, fake: FakeSlurm
) -> None:
    fake.configure(version="slurm 23.02.2")
    jobs = manager(fake, tmp_path)
    job = jobs.submit(request("a1"))
    ((call,),) = [[each for each in fake.calls("sbatch") if "--parsable" in each["args"]]]
    assert "--export=ALL" in call["args"]  # NIL is not there yet: a list would load a login
    assert SECRET not in json.dumps(call["env"])  # ALL of an environment with no credential
    assert ended(jobs, job).state is JobState.ENDED


def test_a_short_job_asks_for_its_own_run_time_and_one_with_none_for_the_partition_s(
    tmp_path: Path, fake: FakeSlurm
) -> None:
    jobs = manager(fake, tmp_path)
    jobs.submit(request("a1", runtime=600.0))
    unlimited = manager(fake, tmp_path, runtime=None)
    unlimited.submit(request("a2"))
    first, second = [each["args"] for each in fake.calls("sbatch") if "--parsable" in each["args"]]
    assert "--time=0-00:10:00" in first
    assert not any(arg.startswith("--time") for arg in second)


def test_an_ended_job_is_taken_as_the_accounting_says_it_ended_its_steps_included(
    tmp_path: Path, fake: FakeSlurm
) -> None:
    # the queue says the job failed, and only a moment later does the accounting say one of its
    # steps ran out of memory (Slurm's cgroup killed a program of it): until the accounting has
    # recorded it, the job is said to be ending, never ended without its steps
    fake.configure(step_oom=["gamma/simulation"], accounting_delay=2.0)
    jobs = manager(fake, tmp_path)
    job = jobs.submit(request("a1", ("/bin/sh", "-c", "exit 1")))
    assert eventually(lambda: fake.jobs.all()[0].state is JobState.ENDED)
    early = jobs.query([job])[job]
    assert early.state is JobState.RUNNING and early.started is None
    assert "accounting has not recorded it yet" in (early.reason or "")
    info = ended(jobs, job)
    assert (info.state, info.exit_code, info.exceeded) == (JobState.ENDED, 1, "memory")
    assert info.peak == 6 * 1024**3 and info.reason == "a step of it ran out of memory"
    assert jobs.query([job])[job] == info  # as the accounting said it: final


def test_a_job_s_exit_status_is_its_script_s_once_the_accounting_recorded_its_steps(
    tmp_path: Path, fake: FakeSlurm
) -> None:
    # seen on Slurm 22.05: the accounting says a job FAILED with exit status 0:0, and only a
    # moment later records its .batch step with the 3 its script ended with. The 0 was taken,
    # once and for all
    fake.configure(steps_delay=2.0)
    jobs = manager(fake, tmp_path)
    job = jobs.submit(request("a1", ("/bin/sh", "-c", "exit 3")))
    assert eventually(lambda: fake.jobs.all()[0].state is JobState.ENDED)
    assert jobs.query([job])[job].state is JobState.RUNNING  # ending: not recorded in full
    info = ended(jobs, job)
    assert (info.state, info.exit_code) == (JobState.ENDED, 3)


def test_the_queue_s_word_is_taken_once_the_accounting_kept_silent_long_enough(
    tmp_path: Path, fake: FakeSlurm, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(slurm_module, "ACCOUNTING_WAIT", 1.0)
    fake.configure(accounting_delay=3600.0)
    jobs = manager(fake, tmp_path)
    job = jobs.submit(request("a1", ("/bin/sh", "-c", "exit 2")))
    assert eventually(lambda: fake.jobs.all()[0].state is JobState.ENDED)
    assert jobs.query([job])[job].state is JobState.RUNNING
    time.sleep(1.1)
    info = jobs.query([job])[job]
    assert info.state is JobState.ENDED and info.exceeded is None


def test_a_job_gone_from_the_queue_is_read_from_the_accounting_and_unknown_without_it(
    tmp_path: Path, fake: FakeSlurm
) -> None:
    fake.configure(min_job_age=0)
    jobs = manager(fake, tmp_path)
    job = jobs.submit(request("a1"))
    assert ended(jobs, job).exit_code == 0
    later = manager(fake, tmp_path)  # one that knows nothing of it yet
    later._tags[job] = JobTags(OWNER, "w", "gamma/simulation", "a1")
    fake.configure(accounting=False)
    assert later.query([job]) == {}  # neither the queue nor the accounting: unknown, not ended
    fake.configure(calls={"sacct": ["down"] * 50}, accounting=True)  # whichever call is next
    assert later.query([job]) == {}


def test_a_reused_id_is_never_the_job_k4opt_knows_under_it(tmp_path: Path, fake: FakeSlurm) -> None:
    other = job_name(OWNER, "b2")
    fake.configure(unrelated=[{"id": 77, "name": other, "state": "RUNNING"}])
    jobs = manager(fake, tmp_path)
    jobs._tags["77"] = JobTags(OWNER, "w", "gamma/simulation", "a1")  # submitted as a1
    assert jobs.query(["77"]) == {}  # the queue's 77 runs b2: not this job


def test_live_jobs_of_an_owner_are_found_however_long_ago_they_were_submitted(
    tmp_path: Path, fake: FakeSlurm
) -> None:
    # a coordinator that died days ago left a job running: a new one finds it in the queue (no
    # window of time bounds the queue), and removes it; a job of the same name another user
    # runs is neither found nor cancelled
    jobs = manager(fake, tmp_path)
    job = jobs.submit(request("a1", ("/bin/sleep", "60")))
    assert eventually(lambda: fake.jobs.all()[0].state is JobState.RUNNING)
    state_file = fake.root / "state.json"
    state = json.loads(state_file.read_text())
    state["jobs"][job]["submitted"] -= 3 * 86400
    state_file.write_text(json.dumps(state))
    fake.configure(
        unrelated=[
            {"id": 99, "user": "someone-else", "name": job_name(OWNER, "a1"), "state": "RUNNING"}
        ]
    )
    where = jobs.where
    assert where == {
        "kind": "slurm", "user": fake.user, "cluster": "fakecluster", "commands": str(fake.bin),
    }  # fmt: skip
    for later in (manager(fake, tmp_path), manager_for(where)):  # the latter, as a resume makes it
        found = later.find(OWNER)
        assert [info.id for info in found] == [job] and found[0].state is JobState.RUNNING
    remove_owned(manager(fake, tmp_path), OWNER, Timing(poll=0.2, grace=0.5))
    assert not fake.jobs.live() and fake.cancelled_unrelated() == []
    (cancel,) = fake.calls("scancel")
    assert cancel["args"] == ["--quiet", f"--user={fake.user}", job]  # by its id, as this user


@pytest.mark.parametrize("name", ["k4", "k4opt", "k4opt.sh", "k4opt.study.sh"])
def test_a_job_the_user_named_after_k4opt_is_no_job_of_a_study(
    tmp_path: Path, fake: FakeSlurm, name: str
) -> None:
    fake.configure(unrelated=[{"id": 987, "name": name, "state": "RUNNING"}])
    jobs = manager(fake, tmp_path)
    assert jobs.find(OWNER) == []
    job = jobs.submit(request("a1", ("/bin/sleep", "60")))
    assert [info.id for info in jobs.find(OWNER)] == [job]
    remove_owned(jobs, OWNER, Timing(poll=0.2, grace=0.5))
    assert not fake.jobs.live() and fake.cancelled_unrelated() == []


# a line of too few fields, and one of a squeue that does not heed the format asked for
MALFORMED = [{"malformed": "12345\x1fk4opt."}, {"malformed": "12345 cpu k4opt.ab me R 0:01"}]


# k4opt.<owner>.<attempt>.end is 63 characters long: cut in its owner, its attempt,
# at its end's dot or in its end (a review found the first and the third taken for no job, and
# for another attempt's)
@pytest.mark.parametrize(
    "change", [*({"truncate": cut} for cut in (12, 20, 48, 59, 62)), *MALFORMED]
)
def test_names_that_cannot_be_read_in_full_never_say_an_owner_s_jobs_are_gone(
    tmp_path: Path, fake: FakeSlurm, change: dict[str, Any]
) -> None:
    jobs = manager(fake, tmp_path)
    job = jobs.submit(request("0123456789abcdef", ("/bin/sleep", "60")))
    fake.configure(**change)
    with pytest.raises(SchedulerError, match="cannot be read in full"):
        jobs.find(OWNER)
    with pytest.raises(SchedulerError):
        remove_owned(jobs, OWNER, Timing(poll=0.1, grace=0.2))
    assert job in {info.id for info in fake.jobs.live()}  # nothing was cancelled blindly


def test_a_submission_without_an_answer_is_found_by_its_attempt_and_a_refused_one_said(
    tmp_path: Path, fake: FakeSlurm
) -> None:
    fake.configure(calls={"sbatch": [None, "ambiguous", "reject", "late"]})
    jobs = manager(fake, tmp_path)
    jobs._export_mode()  # sbatch --version: the first call
    with pytest.raises(SchedulerError, match="Socket timed out"):
        jobs.submit(request("a1"))
    (found,) = jobs.find(OWNER, "a1")  # made all the same: found, never made again
    assert found.tags.attempt == "a1"
    with pytest.raises(SchedulerError, match=r"Slurm refused the job .*account"):
        jobs.submit(request("a2"))
    assert jobs.find(OWNER, "a2") == []
    with pytest.raises(SchedulerError):
        jobs.submit(request("a3"))
    time.sleep(0.4)
    assert len(jobs.find(OWNER, "a3")) == 1  # made late: found by its attempt


def test_a_submission_that_failed_before_slurm_was_asked_for_the_job_says_so(
    tmp_path: Path, fake: FakeSlurm
) -> None:
    fake.configure(calls={"scontrol": ["down"], "sbatch": [None, "ambiguous"]})
    jobs = manager(fake, tmp_path)
    with pytest.raises(NotSubmittedError, match="cluster name"):
        jobs.submit(request("a1"))
    (tmp_path / "ops").write_text("")  # in the way of the directory of the logs
    with pytest.raises(NotSubmittedError, match="logs cannot be made"):
        jobs.submit(request("a1"))
    (tmp_path / "ops").unlink()
    with pytest.raises(SchedulerError) as unanswered:  # sbatch itself: its job may be there
        jobs.submit(request("a1"))
    assert not isinstance(unanswered.value, NotSubmittedError)


_POLICY = (
    "sbatch: error: Batch job submission failed: Job violates accounting/QOS policy (job submit "
    "limit, user's size and/or time limits)"
)


@pytest.mark.parametrize(
    ("said", "passes", "says"),
    [
        # as many jobs as the account may have: the limit named after or before
        (f"{_POLICY}\nsbatch: error: AssocGrpSubmitJobsLimit", True, "AssocGrpSubmitJobsLimit"),
        (f"sbatch: error: QOSMaxSubmitJobPerUserLimit\n{_POLICY}", True, "PerUserLimit"),
        (_POLICY, "unknown", "job submit limit"),  # that limit, or another
        # a job larger than any may be, and what the site does not know
        (f"sbatch: error: QOSMaxCpuPerJobLimit\n{_POLICY}", False, "QOSMaxCpuPerJobLimit"),
        (
            "sbatch: error: Batch job submission failed: Invalid account or account/partition "
            "combination specified",
            False,
            "check the slurm: settings of the profile",
        ),
        # no answer: its job may be there
        ("sbatch: error: Batch job submission failed: Socket timed out", "no answer", ""),
        ("sbatch: error: Batch job submission failed: Unspecified error", "no answer", ""),
    ],
)
def test_a_submission_slurm_refused_is_told_from_one_without_an_answer(
    said: str, passes: bool | str, says: str
) -> None:
    refused = _refusal(said)
    found = "no answer" if refused is None else refused.passes
    assert ("unknown" if found is None else found) == passes
    assert refused is None or says in str(refused)


def test_a_job_that_waits_for_something_else_than_its_turn_says_what(tmp_path: Path) -> None:
    jobs = SlurmJobs(SlurmSettings(tmp_path))
    for reason in ("Priority", "Resources", "None"):
        assert jobs._info(row("PENDING", reason)).reason is None
    info = jobs._info(row("PENDING", "ReqNodeNotAvail, UnavailableNodes:n[1-3]"))
    assert (info.state, info.reason, info.refused) == (JobState.QUEUED, "ReqNodeNotAvail", False)
    assert jobs._info(row("PENDING", "InvalidQOS")).refused  # and held: never waited for


def test_a_command_that_does_not_answer_is_killed_in_its_time(
    tmp_path: Path, fake: FakeSlurm
) -> None:
    fake.configure(calls={"squeue": ["hang"]}, hang=60.0)
    jobs = SlurmJobs(SlurmSettings(tmp_path / "ops", commands=str(fake.bin), timeout=2.0))
    began = time.monotonic()
    with pytest.raises(SchedulerError, match="did not answer within 2 s"):
        jobs.find(OWNER)
    assert time.monotonic() - began < 10
    hung = subprocess.run(["pgrep", "-f", f"{fake.root} squeue"], capture_output=True, text=True)
    assert hung.stdout.strip() == ""  # killed, with what it started
    assert jobs.find(OWNER) == []  # and the next call answers


def test_a_job_another_user_or_name_runs_is_never_removed(tmp_path: Path, fake: FakeSlurm) -> None:
    fake.configure(
        unrelated=[
            {"id": 501, "name": "my-own-analysis", "state": "RUNNING"},
            {"id": 502, "user": "someone-else", "name": job_name(OWNER, "zz"), "state": "RUNNING"},
        ]
    )
    jobs = manager(fake, tmp_path)
    jobs.remove(["501", "502", "123456"])  # not k4opt's, another's, gone: nothing to cancel
    assert fake.calls("scancel") == [] and fake.cancelled_unrelated() == []


def test_a_job_that_ends_as_it_is_removed_is_removed(tmp_path: Path, fake: FakeSlurm) -> None:
    jobs = manager(fake, tmp_path)
    job = jobs.submit(request("a1", ("/bin/sleep", "60")))
    assert eventually(lambda: fake.jobs.all()[0].state is JobState.RUNNING)
    state = json.loads((fake.root / "state.json").read_text())
    del state["jobs"][job]  # gone from Slurm between the look and the cancel
    (fake.root / "state.json").write_text(json.dumps(state))
    jobs.remove([job])  # nothing to cancel any more: no error
    fake.jobs.shutdown()


def test_a_cluster_recorded_elsewhere_is_asked_by_its_name(tmp_path: Path, fake: FakeSlurm) -> None:
    jobs = SlurmJobs(
        SlurmSettings(tmp_path / "ops", commands=str(fake.bin), timeout=20.0), cluster="other"
    )
    jobs.find(OWNER)
    (squeue,) = fake.calls("squeue")
    assert "--clusters=other" in squeue["args"]
    same = SlurmJobs(
        SlurmSettings(tmp_path / "ops", commands=str(fake.bin), timeout=20.0), cluster="fakecluster"
    )
    same.find(OWNER)
    assert "--clusters=fakecluster" not in fake.calls("squeue")[-1]["args"]


def test_a_manager_of_another_user_s_jobs_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(slurm_module, "_user", lambda: "me")
    with pytest.raises(RunError, match="submitted by you-know-who, not by me"):
        manager_for({"kind": "slurm", "user": "you-know-who"})


def test_what_is_checked_before_anything_is_submitted_says_what_to_do(
    tmp_path: Path, fake: FakeSlurm, monkeypatch: pytest.MonkeyPatch
) -> None:
    # no Slurm here, whatever this machine has: no command on the PATH, none a shell said
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    monkeypatch.delenv(slurm_module.CLIENT, raising=False)
    nowhere = SlurmJobs(SlurmSettings(tmp_path / "ops", commands=str(tmp_path / "none")))
    with pytest.raises(RunError, match=r"Slurm's sbatch is not in .*none, where the profile says"):
        nowhere.reachable()
    with pytest.raises(RunError, match=r"Slurm's sbatch is not found here: .*slurm: \{commands"):
        SlurmJobs(SlurmSettings(tmp_path / "ops")).reachable()
    jobs = manager(fake, tmp_path)
    jobs.reachable()
    fake.configure(accounting=False)
    with pytest.raises(RunError, match=r"accounting cannot be read here .*sacct"):
        manager(fake, tmp_path).reachable()
    fake.configure(calls={"squeue": ["down"] * 50}, accounting=True)
    with pytest.raises(RunError, match="Slurm does not answer here"):
        manager(fake, tmp_path).reachable()
    jobs.admits(4 * 10**9)
    (test,) = [each for each in fake.calls("sbatch") if "--test-only" in each["args"]]
    assert "--mem=3815M" in test["args"] and "--time=0-01:00:00" in test["args"]
    assert not fake.jobs.all()  # nothing was submitted
    fake.configure(calls={"squeue": [], "sbatch": ["reject"] * 50})
    with pytest.raises(RunError, match="Slurm would not take a job of this profile"):
        manager(fake, tmp_path).admits(None)


def test_the_slurm_first_found_is_kept_however_often_k4opt_starts_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A recipe may put another site's Slurm on ``PATH``: the one that was checked submits."""
    for place in ("site", "system"):
        for command in slurm_module.COMMANDS:
            path = tmp_path / place / command
            path.parent.mkdir(exist_ok=True)
            path.write_text("#!/bin/sh\n")
            path.chmod(0o755)
    monkeypatch.delenv(slurm_module.CLIENT, raising=False)
    monkeypatch.setenv("PATH", f"{tmp_path / 'site'}:/usr/bin:/bin")
    for _ in range(2):  # in the profile's software, then under the jobs' recipe
        for name, value in slurm_module.client().items():
            monkeypatch.setenv(name, value)
        monkeypatch.setenv("PATH", f"{tmp_path / 'system'}:/usr/bin:/bin")
    jobs = SlurmJobs(SlurmSettings(tmp_path / "ops"))
    assert jobs._command("sbatch") == str(tmp_path / "site" / "sbatch")


def test_slurm_needs_nothing_of_htcondor_and_the_restart_finds_its_commands(
    tmp_path: Path, fake: FakeSlurm, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", f"{fake.bin}:/usr/bin:/bin")
    monkeypatch.setenv("SLURM_CONF", "/etc/slurm/site.conf")
    told = slurm_module.client()
    assert json.loads(told[slurm_module.CLIENT]) == {
        "commands": str(fake.bin),
        "SLURM_CONF": "/etc/slurm/site.conf",
    }
    # a k4opt started again under a recipe: its PATH no longer has them, the client says where
    script = f"""
import sys
sys.modules["k4opt.execution.batch.htcondor"] = None  # HTCondor cannot even be imported
from pathlib import Path
from k4opt.execution.batch import manager_for, scheduler_for
jobs = manager_for({{"kind": "slurm", "user": {fake.user!r}}})
print(jobs.find("someone"), scheduler_for("slurm").title, jobs.where["cluster"])
"""
    env = {**os.environ, "PATH": "/usr/bin:/bin", **told}
    env.pop("SLURM_CONF")
    done = subprocess.run(
        [sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=120
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == ["[]", "Slurm", "fakecluster"]
    (squeue,) = fake.calls("squeue")
    assert squeue["env"]["SLURM_CONF"] == "/etc/slurm/site.conf"


# --- what every job manager does, the fake batch system's and Slurm's alike


@pytest.fixture(params=["fake", "slurm"])
def any_jobs(request: pytest.FixtureRequest, tmp_path: Path, fake: FakeSlurm) -> Any:
    """A job manager: the fake batch system itself, or Slurm's commands translating to it."""
    if request.param == "fake":
        return fake.jobs
    return manager(fake, tmp_path)


def test_a_job_manager_finds_queries_and_removes_by_owner_and_attempt(any_jobs: Any) -> None:
    sleeping = any_jobs.submit(request("a1", ("/bin/sleep", "60")))
    done = any_jobs.submit(request("a2"))
    assert eventually(lambda: any_jobs.query([done]).get(done) is not None)
    assert eventually(
        lambda: (
            any_jobs.query([done])[done].state is JobState.ENDED
            and any_jobs.query([sleeping])[sleeping].state is JobState.RUNNING
        )
    )
    assert any_jobs.query([done])[done].exit_code == 0
    # the live jobs of an owner, and every job of one attempt of it
    assert [info.id for info in any_jobs.find(OWNER)] == [sleeping]
    assert [info.id for info in any_jobs.find(OWNER, "a2")] == [done]
    assert any_jobs.find("another-owner") == [] and any_jobs.find(OWNER, "zz") == []
    any_jobs.remove([sleeping])
    assert eventually(lambda: any_jobs.find(OWNER) == [])
    assert any_jobs.query([sleeping])[sleeping].state is JobState.REMOVED
    any_jobs.remove([sleeping, done])  # as often as asked, whatever became of them


# --- what a real Slurm answered (22.05.11, a single-node cluster with its accounting)

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "execution" / "slurm"


def test_what_a_real_slurm_answered_is_read_in_full(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    jobs = SlurmJobs(SlurmSettings(tmp_path))
    jobs._user = "root"  # whose jobs they were
    jobs._born = moment("2026-12-13T17:30:00") or 0.0  # made as they ran: none too old for it
    answers = {
        "squeue": (FIXTURES / "22.05-squeue.txt").read_text(),
        "sacct": (FIXTURES / "22.05-sacct.txt").read_text(),
        "scontrol": "ClusterName = k4test\n",
    }
    monkeypatch.setattr(jobs, "_run", lambda program, args: (0, answers[program], ""))
    rows, cut, unread = jobs._queue()
    assert rows and not cut and not unread  # every job of k4opt's read in full
    assert all(row.name.startswith("k4opt.") and row.submitted for row in rows.values())
    found = {job: record.info for job, record in jobs._sacct([], 0.0, None).items()}
    allocations = {
        line.split("\x1f")[0]
        for line in answers["sacct"].splitlines()
        if "\x1fk4opt." in line and "." not in line.split("\x1f")[0]
    }
    assert set(found) == allocations
    smoke = next(info for info in found.values() if info.tags.owner == "smoke")
    assert (smoke.state, smoke.exit_code) == (JobState.ENDED, 3)  # its .batch step's status
    ended = [info for info in found.values() if info.state is JobState.ENDED]
    assert ended and all(info.starts == 1 and info.host == "k4slurm" for info in ended)
    assert all(info.memory for info in found.values())  # ReqMem, whatever its unit
    removed = [info for info in found.values() if info.state is JobState.REMOVED]
    assert all(info.reason == "cancelled by 0" for info in removed)


# --- what a review found (k4Opt#221): each as it was reproduced


def test_a_submission_found_by_its_attempt_once_it_ended_is_read_as_query_reads_it(
    tmp_path: Path, fake: FakeSlurm
) -> None:
    # sbatch made the job and its answer never came; the job ran out of memory in a step and
    # ended before the backend looked for it by its attempt. The queue's FAILED, with no exit
    # status and no limit, does not win over the accounting's OUT_OF_MEMORY step
    fake.configure(calls={"sbatch": [None, "ambiguous"]}, step_oom=["gamma/simulation"])
    jobs = manager(fake, tmp_path)
    jobs._export_mode()
    with pytest.raises(SchedulerError):
        jobs.submit(request("a1", ("/bin/sh", "-c", "exit 3")))
    assert eventually(lambda: fake.jobs.all()[0].state is JobState.ENDED)
    (found,) = jobs.find(OWNER, "a1")
    assert (found.state, found.exit_code, found.exceeded) == (JobState.ENDED, 3, "memory")
    assert jobs.query([found.id])[found.id] == found  # one reading, whichever asks
    # and while the accounting has not recorded it, it is ending there too
    fake.configure(calls={"sbatch": ["ambiguous"] * 10}, accounting_delay=3600.0)
    with pytest.raises(SchedulerError):
        jobs.submit(request("a2", ("/bin/sh", "-c", "exit 3")))
    assert eventually(lambda: len([j for j in fake.jobs.all() if j.state is JobState.ENDED]) == 2)
    (ending,) = jobs.find(OWNER, "a2")
    assert ending.state is JobState.RUNNING and "accounting has not recorded" in str(ending.reason)


def test_the_jobs_of_a_hidden_partition_are_found_and_removed(
    tmp_path: Path, fake: FakeSlurm
) -> None:
    # squeue leaves out partitions hidden from the user's groups unless asked for all of them:
    # their jobs were never found, and a resume said the scheduler was cleared while they ran
    fake.configure(hidden=["gamma/simulation"])
    jobs = manager(fake, tmp_path)
    job = jobs.submit(request("a1", ("/bin/sleep", "60")))
    assert eventually(lambda: fake.jobs.all()[0].state is JobState.RUNNING)
    assert [info.id for info in manager(fake, tmp_path).find(OWNER)] == [job]
    remove_owned(manager(fake, tmp_path), OWNER, Timing(poll=0.2, grace=0.5))
    assert not fake.jobs.live()
    assert all("--all" in call["args"] for call in fake.calls("squeue"))


SACCT = "\x1f".join(
    [
        "{id}",
        "{name}",
        "root",
        "{state}",
        "{exit}",
        "{submitted}",
        "{start}",
        "{node}",
        "4000M",
        "1",
        "",
    ]
)


def accounting(*lines: dict[str, str]) -> str:
    """Lines of sacct's answer, as a real one writes them (see the fixtures above)."""
    filled, now = [], time.time()
    for line in lines:
        step = line["id"].endswith((".batch", ".extern"))
        name = line.get("name", "batch" if step else "")
        submitted = now - float(line.get("ago", 60))  # within the manager's window
        text = SACCT.format(
            id=line["id"],
            name=name,
            state=line["state"],
            exit=line.get("exit", "0:0"),
            node=line.get("node", "nid001"),
            submitted=(
                when := datetime.fromtimestamp(submitted, UTC).strftime("%Y-%m-%dT%H:%M:%S")
            ),
            start=line.get("start", when),  # Unknown: never started
        )
        filled.append(text.replace("\x1froot\x1f", "\x1f\x1f") if step else text)
    return "\n".join(filled) + "\n"


def test_the_steps_of_an_id_slurm_gave_another_job_before_are_never_this_job_s(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # an id Slurm reused: the earlier job's record and the steps listed after it are its own.
    # Its OUT_OF_MEMORY step is not taken for the new job's, a failure read as a memory loss
    jobs = SlurmJobs(SlurmSettings(tmp_path))
    jobs._user = "root"
    mine, theirs = job_name(OWNER, "a1"), job_name("an-earlier-study", "b2")
    answer = accounting(
        {"id": "17", "name": theirs, "state": "OUT_OF_MEMORY", "exit": "0:125", "ago": 600},
        {"id": "17.batch", "state": "OUT_OF_MEMORY", "exit": "0:125"},
        {"id": "17", "name": mine, "state": "FAILED", "exit": "3:0"},
        {"id": "17.batch", "state": "FAILED", "exit": "3:0"},
    )
    monkeypatch.setattr(jobs, "_run", lambda program, args: (0, answer, ""))
    info, complete, _ = jobs._sacct([], 0.0, {"17"})["17"]
    assert complete and info.tags.attempt == "a1"
    assert (info.state, info.exit_code, info.exceeded) == (JobState.ENDED, 3, None)


def test_a_new_job_under_an_id_known_before_has_nothing_of_the_old_one(
    tmp_path: Path, fake: FakeSlurm
) -> None:
    jobs = manager(fake, tmp_path)
    stale = JobInfo("1", JobTags(OWNER, "w", "t", "old"), JobState.ENDED, exit_code=9)
    jobs._final["1"], jobs._ending["1"] = stale, 0.0
    jobs._ran.add("1")
    job = jobs.submit(request("a1", ("/bin/sleep", "60")))
    assert job == "1" and "1" not in jobs._final and "1" not in jobs._ending
    assert "1" not in jobs._ran
    assert eventually(lambda: jobs.query([job])[job].state is JobState.RUNNING)
    fake.jobs.shutdown()


@pytest.mark.parametrize(("exit_", "code"), [("0:9", None), ("0:0", 0), ("3:0", 3)])
def test_a_script_ended_by_a_signal_has_no_status_and_is_no_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exit_: str, code: int | None
) -> None:
    jobs = SlurmJobs(SlurmSettings(tmp_path))
    jobs._user = "root"
    said = accounting(
        {"id": "23", "name": job_name(OWNER, "a1"), "state": "FAILED", "exit": exit_},
        {"id": "23.batch", "state": "FAILED", "exit": exit_},
    )
    monkeypatch.setattr(jobs, "_run", lambda program, args: (0, said, ""))
    info, _, _ = jobs._accounting(["23"])["23"]
    assert (info.state, info.exit_code) == (JobState.ENDED, code)


def test_a_limit_the_accounting_says_is_taken_at_once_and_an_unfinished_record_not_forever(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # a record that says the job ran out of time needs no .batch step to say it: it is not left
    # aside until that step comes, which it never does once the job left the queue
    jobs = SlurmJobs(SlurmSettings(tmp_path))
    jobs._user = "root"
    name = job_name(OWNER, "a1")
    timed_out = accounting({"id": "21", "name": name, "state": "TIMEOUT", "exit": "0:15"})
    monkeypatch.setattr(jobs, "_run", lambda program, args: (0, timed_out, ""))
    info, complete, _ = jobs._accounting(["21"])["21"]
    assert complete and (info.state, info.exceeded) == (JobState.REMOVED, "runtime")
    # a record that says the script ended, without its .batch step: ending for a while,
    # whether the queue lists it or not, then as the record says it
    failed = accounting({"id": "22", "name": name, "state": "FAILED", "exit": "0:0"})
    monkeypatch.setattr(jobs, "_run", lambda program, args: (0, failed, ""))
    record = jobs._accounting(["22"])["22"]
    assert record[1] is False
    assert jobs._settled("22", None, record, 100.0).state is JobState.RUNNING  # type: ignore[union-attr]
    assert jobs._settled("22", None, record, 100.0 + 299).state is JobState.RUNNING  # type: ignore[union-attr]
    late = jobs._settled("22", None, record, 100.0 + 300)
    assert late is not None and late.state is JobState.ENDED
    # one cancelled while it waited (no node, no step): complete as it is
    pending = accounting(
        {"id": "23", "name": name, "state": "CANCELLED by 0", "node": "None assigned"}
    )
    monkeypatch.setattr(jobs, "_run", lambda program, args: (0, pending, ""))
    assert jobs._accounting(["23"])["23"][1] is True


# --- what a second review found (k4Opt#221)


def test_a_job_slurm_requeued_and_held_is_found_and_removed_never_taken_for_ended(
    tmp_path: Path, fake: FakeSlurm
) -> None:
    # SPECIAL_EXIT: requeued and held until someone releases it (a site's RequeueExitHold). Read
    # as an end, it was left out of the owner's live jobs, never cancelled, and could be
    # released and run long after the study said its jobs were gone
    jobs = manager(fake, tmp_path)
    job = jobs.submit(request("a1", ("/bin/sleep", "60")))
    assert eventually(lambda: fake.jobs.all()[0].state is JobState.RUNNING)
    fake.configure(states={"gamma/simulation": "SPECIAL_EXIT"})
    (found,) = manager(fake, tmp_path).find(OWNER)
    assert (found.id, found.state, found.starts) == (job, JobState.HELD, 2)
    remove_owned(manager(fake, tmp_path), OWNER, Timing(poll=0.2, grace=0.5))
    assert not fake.jobs.live() and [call["args"][-1] for call in fake.calls("scancel")] == [job]


def test_a_job_whose_nodes_are_down_for_a_while_waits_for_them(
    tmp_path: Path, fake: FakeSlurm
) -> None:
    # PartitionNodeLimit also says the nodes a job needs are down or drained: it is not held and
    # removed, a study's first check failing, or its retries spent, through a maintenance
    fake.configure(faults={"gamma/simulation": [{"delay": 60.0}]})
    fake.configure(reasons={"gamma/simulation": "PartitionNodeLimit"})
    jobs = manager(fake, tmp_path)
    job = jobs.submit(request("a1"))
    assert eventually(lambda: jobs.query([job]).get(job) is not None)
    assert jobs.query([job])[job].state is JobState.QUEUED
    fake.jobs.shutdown()


def test_a_job_found_by_its_attempt_under_a_reused_id_has_nothing_of_the_earlier_job(
    tmp_path: Path, fake: FakeSlurm
) -> None:
    # Slurm gave a new job the id of one this manager knew ended; the new one's submission had
    # no answer, so it is found by its attempt. None of the earlier job's end, tags and starts
    # is taken for it, the owner's search names it its own attempt's, and it can be cancelled
    fake.configure(calls={"sbatch": [None, "ambiguous"]})
    jobs = manager(fake, tmp_path)
    jobs._export_mode()
    old = JobInfo("1", JobTags(OWNER, "w", "t", "old"), JobState.ENDED, exit_code=9)
    jobs._final["1"], jobs._tags["1"] = old, old.tags
    jobs._ran.add("1")
    with pytest.raises(SchedulerError):
        jobs.submit(request("a1", ("/bin/sleep", "60")))
    assert eventually(lambda: fake.jobs.all()[0].state is JobState.RUNNING)
    (found,) = jobs.find(OWNER, "a1")
    assert (found.id, found.tags.attempt, found.state, found.exit_code) == (
        "1",
        "a1",
        JobState.RUNNING,
        None,
    )
    (live,) = jobs.find(OWNER)
    assert live.tags.attempt == "a1"
    jobs.remove(["1"])
    assert eventually(lambda: not fake.jobs.live())


def test_slurm_s_commands_a_profile_names_are_where_a_resume_finds_them(
    tmp_path: Path, fake: FakeSlurm, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Slurm reached through slurm: {commands: ...} alone, off every PATH: the manager a resume
    # makes of where the study's jobs are (schedulers.json) does not look for them on its PATH
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.delenv(slurm_module.CLIENT, raising=False)
    jobs = manager(fake, tmp_path)
    job = jobs.submit(request("a1", ("/bin/sleep", "60")))
    where = jobs.where
    assert where["commands"] == str(fake.bin)
    again = manager_for(json.loads(json.dumps(where)))
    assert [info.id for info in again.find(OWNER)] == [job]
    assert f"{fake.bin}/scancel" in slurm_module._by_hand(where, OWNER)
    remove_owned(again, OWNER, Timing(poll=0.2, grace=0.5))
    assert not fake.jobs.live()


# --- what a third review found (k4Opt#221)


def test_a_job_found_in_the_accounting_alone_under_a_reused_id_has_nothing_of_the_earlier_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # as above, but the new job left the queue before it was looked for: its accounting record
    # is read with its own tags, not the earlier job's, so its memory loss is its own attempt's
    # (not dropped as another's, the submission taken for uncertain instead)
    jobs = SlurmJobs(SlurmSettings(tmp_path))
    jobs._user = "root"
    old = JobInfo("1", JobTags(OWNER, "w", "t", "old"), JobState.ENDED, exit_code=9)
    jobs._final["1"], jobs._tags["1"] = old, old.tags
    jobs._ran.add("1")
    answers = {
        "squeue": "",
        "sacct": accounting(
            {"id": "1", "name": job_name(OWNER, "new"), "state": "OUT_OF_MEMORY", "exit": "0:125"},
            {"id": "1.batch", "state": "OUT_OF_MEMORY", "exit": "0:125"},
        ),
        "scontrol": "ClusterName = k4test\n",
    }
    monkeypatch.setattr(jobs, "_run", lambda program, args: (0, answers[program], ""))
    (found,) = jobs.find(OWNER, "new")
    assert (found.id, found.tags.attempt, found.state, found.exceeded) == (
        "1",
        "new",
        JobState.REMOVED,
        "memory",
    )
    assert jobs.query(["1"])["1"] == found  # and so from then on


def test_slurm_s_commands_a_profile_names_are_the_only_ones_used(
    tmp_path: Path, fake: FakeSlurm, monkeypatch: pytest.MonkeyPatch
) -> None:
    # a directory that holds some of Slurm's commands: the others are not taken from the PATH,
    # maybe another Slurm's, which would submit to one cluster and look at another
    partial = tmp_path / "partial"
    partial.mkdir()
    (partial / "sbatch").symlink_to(fake.bin / "sbatch")
    monkeypatch.setenv("PATH", f"{fake.bin}{os.pathsep}/usr/bin:/bin")
    jobs = SlurmJobs(SlurmSettings(tmp_path / "ops", commands=str(partial), timeout=20.0))
    with pytest.raises(RunError, match=rf"Slurm's squeue is not in {partial}, where the profile"):
        jobs.reachable()
    with pytest.raises(SchedulerError, match=r"is not in .*partial"):
        jobs.find(OWNER)
    assert fake.calls("squeue") == []
    # without a directory of its own, the PATH's are used
    SlurmJobs(SlurmSettings(tmp_path / "ops", timeout=20.0)).reachable()


# --- what a fourth review found (k4Opt#221)


def test_a_run_before_a_requeue_never_says_how_the_latest_ended(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # a job requeued once, whose latest run failed: its record said FAILED 0:0 before its .batch
    # step was recorded, and the earlier REQUEUED record made that read final, kept so: the
    # step's OUT_OF_MEMORY that came next was never read. A TIMEOUT the queue said was lost so too
    jobs = SlurmJobs(SlurmSettings(tmp_path))
    jobs._user = "root"
    name = job_name(OWNER, "a1")
    # each run of a requeued job says when the job was submitted: the latest is the last listed
    earlier = {"id": "5", "name": name, "state": "REQUEUED", "exit": "0:0"}
    latest = {"id": "5", "name": name, "state": "FAILED", "exit": "0:0"}
    cluster = "ClusterName = k4test\n"
    answers = {"squeue": "", "sacct": accounting(earlier, latest), "scontrol": cluster}
    monkeypatch.setattr(jobs, "_run", lambda program, args: (0, answers[program], ""))
    ending = jobs.query(["5"])["5"]
    # ending: the backend waits for how, never takes it for an eviction meanwhile
    assert (ending.state, ending.starts, ending.exceeded) == (JobState.RUNNING, 1, None)
    answers["sacct"] = accounting(
        earlier, latest, {"id": "5.batch", "state": "OUT_OF_MEMORY", "exit": "0:125"}
    )
    ended = jobs.query(["5"])["5"]
    assert (ended.state, ended.exceeded) == (JobState.ENDED, "memory") and ended.starts == 2
    # the queue says the latest run went beyond its run time; the accounting has not recorded it
    later = SlurmJobs(SlurmSettings(tmp_path))
    later._user = "root"
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S")
    queue = "\x1f".join(["5", "root", "TIMEOUT", now, now, "nid001", "None", name]) + "\n"
    answers = {"squeue": queue, "sacct": accounting(earlier, latest), "scontrol": cluster}
    monkeypatch.setattr(later, "_run", lambda program, args: (0, answers[program], ""))
    assert later.query(["5"])["5"].exceeded == "runtime"


@pytest.mark.parametrize(
    ("said", "exceeded"), [("TIMEOUT", "runtime"), ("OUT_OF_MEMORY", "memory")]
)
def test_a_limit_the_queue_says_stands_while_the_accounting_has_only_a_run_before_a_requeue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, said: str, exceeded: str
) -> None:
    # the accounting has not recorded the latest run at all, only the one before its requeue:
    # that record, still waiting, was taken over the queue's word, and the limit for an eviction
    jobs = SlurmJobs(SlurmSettings(tmp_path))
    jobs._user = "root"
    name = job_name(OWNER, "a1")
    earlier = {"id": "5", "name": name, "state": "REQUEUED", "exit": "0:0", "ago": 600}
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S")
    queue = "\x1f".join(["5", "root", said, now, now, "nid001", "None", name]) + "\n"
    answers = {
        "squeue": queue,
        "sacct": accounting(earlier),
        "scontrol": "ClusterName = k4test\n",
    }
    monkeypatch.setattr(jobs, "_run", lambda program, args: (0, answers[program], ""))
    info = jobs.query(["5"])["5"]
    assert (info.state, info.exceeded) == (JobState.REMOVED, exceeded)
    # once the queue no longer lists it, the record before the requeue says it started again
    answers["squeue"] = ""
    gone = SlurmJobs(SlurmSettings(tmp_path))
    gone._user = "root"
    monkeypatch.setattr(gone, "_run", lambda program, args: (0, answers[program], ""))
    again = gone.query(["5"])["5"]
    assert again.state is JobState.QUEUED and again.starts >= 2


# --- what an independent review found (k4Opt#221)


@pytest.mark.parametrize("queue", ["B", ""])
def test_a_job_found_by_its_name_under_an_id_given_to_another_since_changes_nothing_of_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, queue: str
) -> None:
    # attempt A's submission had no answer; its job 100 ran and left the queue, and Slurm gave
    # 100 to attempt B's job, submitted since. Found by A's name, A's job is not registered
    # under 100: B's tags and what is known of it stay, and B can still be read
    jobs = SlurmJobs(SlurmSettings(tmp_path))
    jobs._user = "root"
    b = JobTags(OWNER, "w", "t", "B")
    jobs._register("100", OWNER, "B", b, fresh=True)
    jobs._submitted["100"] = time.time() - 60
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S")
    rows = [["100", "root", "RUNNING", now, now, "nid001", "None", job_name(OWNER, "B")]]
    answers = {
        "squeue": "".join("\x1f".join(row) + "\n" for row in rows) if queue else "",
        "sacct": accounting(
            {"id": "100", "name": job_name(OWNER, "A"), "state": "COMPLETED", "ago": 3600},
            {"id": "100.batch", "state": "COMPLETED", "ago": 3600},
        ),
        "scontrol": "ClusterName = k4test\n",
    }
    monkeypatch.setattr(jobs, "_run", lambda program, args: (0, answers[program], ""))
    (found,) = jobs.find(OWNER, "A")
    assert (found.id, found.tags.attempt, found.state, found.exit_code) == (
        "100",
        "A",
        JobState.ENDED,
        0,
    )
    assert jobs._tags["100"] is b and "100" not in jobs._final  # B's, as it was
    assert "100" in jobs._submitted


def test_the_job_script_is_named_by_what_it_holds(tmp_path: Path) -> None:
    # another k4opt, older or newer, writes its own script beside it: each script has a name of
    # its own, so a k4opt whose script differs never fails to submit beside it
    jobs = SlurmJobs(SlurmSettings(tmp_path))
    (tmp_path / "slurm-job.sh").write_text("#!/bin/sh\n# an older k4opt's\n")
    script = jobs._script()
    assert script.name.startswith("slurm-job-") and script.read_text() == JOB_SCRIPT
    assert jobs._script() == script  # written once


def test_a_job_found_by_its_name_under_an_id_given_to_another_since_is_waited_for_on_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # as above, B gone from the queue too. A job of A that never started (cancelled while it
    # waited: no start) was taken for B's newer one, and one whose record was not whole yet
    # was said ended at once, from its first record, never waited for
    jobs = SlurmJobs(SlurmSettings(tmp_path))
    jobs._user = "root"
    b = JobTags(OWNER, "w", "t", "B")
    jobs._register("100", OWNER, "B", b, fresh=True)
    jobs._submitted["100"] = time.time() - 60
    a = job_name(OWNER, "A")
    never = {"id": "100", "name": a, "state": "CANCELLED by 0", "ago": 3600}
    answers = {
        "squeue": "",
        "sacct": accounting(never | {"node": "None assigned", "start": "Unknown"}),
        "scontrol": "ClusterName = k4test\n",
    }
    monkeypatch.setattr(jobs, "_run", lambda program, args: (0, answers[program], ""))
    (found,) = jobs.find(OWNER, "A")
    assert (found.tags.attempt, found.state, found.started) == ("A", JobState.REMOVED, None)
    assert jobs._tags["100"] is b and "100" not in jobs._final
    # a run of A whose record says it failed before its .batch step is recorded: ending, then
    # as the step says, all of it kept apart from B's
    ran = {"id": "100", "name": a, "state": "FAILED", "exit": "0:0", "ago": 3600}
    answers["sacct"] = accounting(ran)
    other = SlurmJobs(SlurmSettings(tmp_path))
    other._user = "root"
    other._register("100", OWNER, "B", b, fresh=True)
    other._submitted["100"] = time.time() - 60
    monkeypatch.setattr(other, "_run", lambda program, args: (0, answers[program], ""))
    (ending,) = other.find(OWNER, "A")
    assert ending.state is JobState.RUNNING and "100" not in other._ending
    answers["sacct"] = accounting(
        ran, {"id": "100.batch", "state": "FAILED", "exit": "3:0", "ago": 3600}
    )
    (ended,) = other.find(OWNER, "A")
    assert (ended.state, ended.exit_code, ended.tags.attempt) == (JobState.ENDED, 3, "A")
    assert other._tags["100"] is b and "100" not in other._final and "100" not in other._ending


def test_the_fake_sbatch_reads_memory_as_slurm_does() -> None:
    from tests.support.fake_slurm import _mebibytes

    assert [_mebibytes(each) for each in ("4G", "4096", "4096M", "512K", "1T")] == [
        4096,
        4096,
        4096,
        1,
        1024**2,
    ]
