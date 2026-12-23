"""The HTCondor job manager, without HTCondor: what it submits, how it reads the schedd's answers,
and how it bounds the helper process that talks to the schedd (a stub interpreter here)."""

from __future__ import annotations

import ast
import enum
import io
import json
import os
import signal
import stat
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from k4opt.execution.batch import (
    JobRequest,
    JobState,
    JobTags,
    SchedulerError,
    htcondor,
    manager_for,
)
from k4opt.execution.batch import _htcondor_client as client
from k4opt.execution.batch._mounts import local_paths
from k4opt.execution.batch.htcondor import (
    HISTORY_MARGIN,
    PERIODIC_REMOVE,
    HTCondorJobs,
    HTCondorSettings,
    arguments,
    extras,
    quoted,
)
from k4opt.execution.errors import RunError

TAGS = JobTags("study-0123", "ws-4567", "gamma/simulation", "00000000000000a1")
USER = "someone"


@pytest.fixture
def jobs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> HTCondorJobs:
    monkeypatch.setattr(htcondor, "_user", lambda: USER)
    return HTCondorJobs(HTCondorSettings(tmp_path / "ops", flavour="longlunch"))


def request(tmp_path: Path, **more: Any) -> JobRequest:
    command = ("/usr/bin/python3", "-I", "-S", "/x/launcher.py", "-c", "import sys; print('a b')")
    return JobRequest(TAGS, command, tmp_path / "attempt.log", **more)


# --- what is submitted


def test_a_job_is_described_for_a_shared_filesystem_with_its_tags_and_resources(
    tmp_path: Path, jobs: HTCondorJobs
) -> None:
    described = jobs.description(request(tmp_path, cpus=4, memory=3 * 10**9, disk=10**10))
    logs = tmp_path / "ops" / "jobs" / TAGS.owner
    assert described["executable"] == "/usr/bin/python3"
    assert described["arguments"] == "\"-I -S /x/launcher.py -c 'import sys; print(''a b'')'\""
    assert described["should_transfer_files"] == "NO"
    assert described["transfer_executable"] == "false"
    assert described["request_cpus"] == "4"
    assert described["request_memory"] == "2862"  # MiB, rounded up from 3 GB
    assert described["request_disk"] == "9765625"  # KiB
    assert described["MY.K4OptAttempt"] == f'"{TAGS.attempt}"'
    assert described["MY.K4OptTask"] == '"gamma/simulation"'
    assert described["MY.SendCredential"] == "true"
    assert described["MY.JobFlavour"] == '"longlunch"'
    assert described["allowed_job_duration"] == "7200"  # whatever the site makes of the flavour
    assert described["periodic_remove"] == PERIODIC_REMOVE
    assert described["log"] == str(logs / f"{TAGS.attempt}.log")
    assert described["initialdir"] == str(logs)
    assert not any(key.startswith("max_retries") for key in described)
    assert "batch_name" not in described  # no study named it


def test_the_jobs_of_a_study_are_one_line_in_condor_q(tmp_path: Path, jobs: HTCondorJobs) -> None:
    # each job used to be a batch of its own in condor_q: a line each, none saying whose
    named = HTCondorJobs(HTCondorSettings(tmp_path / "ops"), "ecal smoke/2026")
    assert named.description(request(tmp_path))["batch_name"] == "k4opt-ecal_smoke_2026"


def test_the_command_the_batch_backend_submits_can_be_described(
    tmp_path: Path, jobs: HTCondorJobs
) -> None:
    # the launcher's own command, as BatchBackend hands it over: it used to carry a program of
    # several lines, which no HTCondor job's arguments can hold, so nothing could be submitted
    from k4opt.execution.batch._job import job_command
    from k4opt.software.recipe import Recipe, launcher

    recipe = Recipe(("export EXAMPLE=ok",)).write(tmp_path / "batch")
    log = tmp_path / "run" / "attempts" / "a.log"
    command = launcher(recipe, tmp_path, job_command(tmp_path / "a.job"), log)
    described = jobs.description(JobRequest(TAGS, tuple(command), log))
    assert described["executable"] == "/usr/bin/python3"
    assert str(log) in described["arguments"] and "\n" not in described["arguments"]
    assert described["MY.TransferOutput"] == '""'  # nothing of the scratch directory comes back


def test_a_description_takes_paths_to_the_letter(tmp_path: Path, jobs: HTCondorJobs) -> None:
    # $ begins a macro in a submit description, also inside quotes: a path that holds one
    # reached the job as another path
    assert htcondor.literal("/eos/$(Cluster)/$ENV(HOME)") == (
        "/eos/$(DOLLAR)(Cluster)/$(DOLLAR)ENV(HOME)"
    )
    # two in a row: two $(DOLLAR) leave the second unexpanded (x$$(DOLLAR)y reached HTCondor's
    # own expansion); a job on CERN received x$$y, $$(Arch) and $$$ written this way
    assert htcondor.literal("x$$y") == "x$$(DOLLARDOLLAR)y"
    assert htcondor.literal("$$(Arch)") == "$$(DOLLARDOLLAR)(Arch)"
    assert htcondor.literal("$$$") == "$$(DOLLARDOLLAR)$(DOLLAR)"
    command = ("/usr/bin/python3", "/eos/run-$(Cluster)/a.job")
    described = jobs.description(JobRequest(TAGS, command, tmp_path / "log"))
    assert described["arguments"] == '"/eos/run-$(DOLLAR)(Cluster)/a.job"'
    with pytest.raises(ValueError, match="one line"):
        htcondor.literal("a\nexecutable = /bin/evil")


def test_arguments_are_quoted_as_htcondor_reads_them() -> None:
    assert arguments(["a", "b c", "it's", 'say "x"', ""]) == (
        "\"a 'b c' 'it''s' 'say \"\"x\"\"' ''\""
    )
    with pytest.raises(ValueError, match="no newline"):
        arguments(["import os\nprint()"])


def test_classad_strings_are_escaped_and_tags_hold_nothing_to_escape(
    tmp_path: Path, jobs: HTCondorJobs
) -> None:
    assert quoted('a"b\\c') == '"a\\"b\\\\c"'
    with pytest.raises(ValueError, match="control character"):
        quoted("a\nb")
    sly = JobTags('x" || true || "', TAGS.workspace, TAGS.task, TAGS.attempt)
    with pytest.raises(ValueError, match="no tag"):
        jobs.description(JobRequest(sly, ("/bin/true",), tmp_path / "log"))


@pytest.mark.parametrize(
    "key",
    [
        "executable",
        "Arguments",
        "+Cmd",
        "MY.Iwd",
        "log",
        "+UserLog",
        "should_transfer_files",
        "+ShouldTransferFiles",
        "transfer_output_files",
        "+PeriodicRemove",
        "periodic_hold",
        "on_exit_remove",
        "+OnExitHold",
        "max_retries",
        "+LeaveJobInQueue",
        "request_memory",
        "+RequestMemory",
        "MY.requestcpus",
        "environment",
        "getenv",
        "+JobFlavour",
        "+MaxRuntime",
        "+AllowedJobDuration",
        "MY.SendCredential",
        "+K4OptAttempt",
        "queue",
        "universe",
        "hold",
        "rank",
        "+JobMaxRetries",
        "MY.JobMaxRetries",
        "+Requirements",
        "MY.requirements",
        "+NumJobStarts",  # an idle job would be taken for one that started again, and removed
        "MY.JobStatus",
        "+ExitCode",
        "+HoldReasonCode",
        "MY.Owner",
        "+ClusterId",
    ],
)
def test_a_profile_never_sets_what_k4opt_sets_however_it_is_spelled(key: str) -> None:
    with pytest.raises(RunError, match="not for a profile to set"):
        extras({key: "x"})


@pytest.mark.parametrize(
    "key", ["MY.X = 1\nexecutable", "+foo\nexecutable", "+ Executable", "", "+", "a b", "+X\rY"]
)
def test_a_submit_key_is_a_name_and_nothing_else(key: str) -> None:
    # a key of several lines gave the job another executable
    with pytest.raises(RunError, match="no name of a submit command"):
        extras({key: "/bin/evil"})


def test_a_submit_value_is_one_line() -> None:
    for value in ("a\nexecutable = /bin/evil", "a\rb"):
        with pytest.raises(RunError, match="one line"):
            extras({"+X": value})
    assert extras({"Requirements": "Arch == 1"}) == {"requirements": "Arch == 1"}


def test_a_profile_adds_custom_attributes_an_accounting_group_and_requirements(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(htcondor, "_user", lambda: USER)
    submit = {"+WantOS": '"el9"', "accounting_group": "group_u_X", "requirements": "Arch == 1"}
    settings = HTCondorSettings(tmp_path, max_runtime=600, submit=submit, same_platform=None)
    described = HTCondorJobs(settings).description(request(tmp_path))
    assert described["MY.WantOS"] == '"el9"'
    assert described["accounting_group"] == "group_u_X"
    assert described["requirements"] == "Arch == 1"
    assert described["MY.MaxRuntime"] == "600" and "MY.JobFlavour" not in described
    assert HTCondorJobs(settings).runtime == 600.0


def test_the_run_time_is_asked_for_in_the_attribute_the_site_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(htcondor, "_user", lambda: USER)
    settings = HTCondorSettings(tmp_path, max_runtime=86400, runtime_attribute="RequestRuntime")
    described = HTCondorJobs(settings).description(request(tmp_path))
    assert described["MY.RequestRuntime"] == described["allowed_job_duration"] == "86400"
    assert "MY.MaxRuntime" not in described
    unlimited = HTCondorJobs(HTCondorSettings(tmp_path)).description(request(tmp_path))
    assert not {"MY.MaxRuntime", "allowed_job_duration"} & set(unlimited)


@pytest.mark.parametrize("key", ["+SiteWalltime", "MY.SiteWalltime", "+sitewalltime"])
def test_a_submit_command_never_sets_another_run_time_than_the_settings(
    tmp_path: Path, key: str
) -> None:
    submit = {key: "10"}
    with pytest.raises(RunError, match="not for a profile to set"):
        HTCondorSettings(
            tmp_path, max_runtime=7200, runtime_attribute="SiteWalltime", submit=submit
        )
    HTCondorSettings(tmp_path, max_runtime=7200, submit=submit)  # any attribute, at this site


@pytest.mark.parametrize("name", ["RequestMemory", "Cmd", "", "a b", "MY.MaxRuntime", "X\nRuntime"])
def test_a_runtime_attribute_names_a_run_time(tmp_path: Path, name: str) -> None:
    with pytest.raises(RunError, match="is no name of a job attribute for the run time"):
        HTCondorSettings(tmp_path, runtime_attribute=name)


def test_closing_never_leaves_a_helper_that_does_not_end(tmp_path: Path) -> None:
    # it ignores what it is asked: killed once the wait is over, however the wait ends
    body = 'echo \'{"ok": {"schedd": "s1"}}\'; read line; echo \'{"ok": 1}\'; sleep 60'
    jobs = HTCondorJobs(HTCondorSettings(tmp_path / "ops", python=stub(tmp_path, body), timeout=5))
    assert jobs._call("query", {}) == 1
    helper = jobs._helper
    assert helper is not None
    jobs.close()
    assert helper.returncode is not None and helper.stdout is not None and helper.stdout.closed


def test_closing_interrupted_never_leaves_the_helper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Ctrl-C while the helper is waited for: it used to stay, and its pipes open
    body = 'echo \'{"ok": {"schedd": "s1"}}\'; read line; echo \'{"ok": 1}\'; sleep 60'
    jobs = HTCondorJobs(HTCondorSettings(tmp_path / "ops", python=stub(tmp_path, body), timeout=5))
    assert jobs._call("query", {}) == 1
    helper = jobs._helper
    assert helper is not None
    wait, calls = helper.wait, []

    def interrupted(timeout: float | None = None) -> int:
        calls.append(timeout)
        if len(calls) == 1:
            raise KeyboardInterrupt
        return wait(timeout)

    monkeypatch.setattr(helper, "wait", interrupted)
    with pytest.raises(KeyboardInterrupt):
        jobs.close()
    assert helper.returncode is not None and jobs._helper is None


def test_jobs_are_searched_as_the_account_that_runs_k4opt_whatever_its_shell_says(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # LOGNAME left as another's (su, a job's environment): the jobs of this account were
    # searched under that name, found to be none, and never removed
    import pwd

    monkeypatch.setenv("LOGNAME", "someone-else")
    monkeypatch.setenv("USER", "someone-else")
    jobs = HTCondorJobs(HTCondorSettings(tmp_path / "ops"))
    account = pwd.getpwuid(os.getuid()).pw_name
    assert jobs.where["user"] == account != "someone-else"
    assert f'Owner == "{account}"' in jobs._mine()


def test_settings_are_checked_when_made(tmp_path: Path) -> None:
    with pytest.raises(RunError, match="not both"):
        HTCondorSettings(tmp_path, flavour="espresso", max_runtime=60)
    with pytest.raises(RunError, match="unknown flavour"):
        HTCondorSettings(tmp_path, flavour="ristretto")
    with pytest.raises(RunError, match="not for a profile"):
        HTCondorSettings(tmp_path, submit={"+Iwd": "/"})
    for timeout in (0, -1, float("inf"), float("nan"), True):
        with pytest.raises(RunError, match="timeout must be a positive number"):
            HTCondorSettings(tmp_path, timeout=timeout)
    assert HTCondorJobs(HTCondorSettings(tmp_path, flavour="espresso")).runtime == 1200.0


# --- what the schedd says


def ad(status: int, **more: Any) -> dict[str, Any]:
    found: dict[str, Any] = {
        "ClusterId": 12,
        "ProcId": 0,
        "Owner": USER,
        "JobStatus": status,
        "K4OptOwner": TAGS.owner,
        "K4OptWorkspace": TAGS.workspace,
        "K4OptTask": TAGS.task,
        "K4OptAttempt": TAGS.attempt,
    }
    return found | more


@pytest.mark.parametrize(
    ("given", "state", "expected"),
    [
        (ad(1), JobState.QUEUED, {}),
        (ad(2, RemoteHost="slot1_3@b9p1.cern.ch"), JobState.RUNNING, {"host": "b9p1.cern.ch"}),
        (ad(6), JobState.RUNNING, {}),
        (ad(7), JobState.RUNNING, {}),
        (ad(4, ExitCode=3, ExitBySignal=False), JobState.ENDED, {"exit_code": 3}),
        (ad(4, ExitBySignal=True, ExitCode=0), JobState.ENDED, {"exit_code": None}),
        (
            ad(5, HoldReasonCode=34, HoldReasonSubCode=102, HoldReason="memory"),
            JobState.HELD,
            {"exceeded": "memory", "reason": "memory"},
        ),
        (ad(5, HoldReasonCode=34, HoldReasonSubCode=104), JobState.HELD, {"exceeded": "disk"}),
        (ad(5, HoldReasonCode=46), JobState.HELD, {"exceeded": "runtime"}),
        (ad(5, HoldReasonCode=47), JobState.HELD, {"exceeded": "runtime"}),
        (ad(5, HoldReasonCode=26, HoldReason="policy"), JobState.HELD, {"exceeded": None}),
        (
            ad(
                3,
                RemoveReason="Job removed by SYSTEM_PERIODIC_REMOVE due to wall time exceeded "
                "allowed max.",
            ),
            JobState.REMOVED,
            {"exceeded": "runtime"},
        ),
        (
            ad(3, RemoveReason="k4opt: given up after wall time exceeded"),
            JobState.REMOVED,
            {"exceeded": None},
        ),
        (ad(3, RemoveReason="cleanup: wall time exceeded?"), JobState.REMOVED, {"exceeded": None}),
        (
            ad(3, RemoveReason=f"The job attribute PeriodicRemove expression '{PERIODIC_REMOVE}'"),
            JobState.REMOVED,
            {"exceeded": None},
        ),
        (
            ad(2, RequestMemory=3000, MemoryUsage=4096, NumJobStarts=2, JobCurrentStartDate=7),
            JobState.RUNNING,
            {"memory": 3000 * 1024**2, "peak": 4096 * 1024**2, "starts": 2, "started": 7.0},
        ),
        (
            ad(4, ExitCode=0, LastRemoteHost="slot1_9@b9g4.cern.ch"),
            JobState.ENDED,
            {"host": "b9g4.cern.ch"},
        ),
    ],
)
def test_what_the_schedd_says_of_a_job_is_read_as_k4opt_needs_it(
    given: dict[str, Any], state: JobState, expected: dict[str, Any]
) -> None:
    info = htcondor._info(given, USER)
    assert info is not None and info.id == "12.0" and info.tags == TAGS
    assert info.state is state
    for name, value in expected.items():
        assert getattr(info, name) == value, name


@pytest.mark.parametrize(
    "given",
    [
        ad(4),  # ended, without saying how
        ad(9),  # no state k4opt knows
        {**ad(2), "Owner": "another"},
        {**ad(2), "K4OptAttempt": None},
        {**ad(2), "ClusterId": "12"},
    ],
)
def test_an_ad_that_says_too_little_or_is_not_ours_is_unknown(given: dict[str, Any]) -> None:
    assert htcondor._info(given, USER) is None


class Helper:
    """What the helper process answers, call by call, and what it was asked."""

    def __init__(self, jobs: HTCondorJobs, monkeypatch: pytest.MonkeyPatch) -> None:
        self.asked: list[tuple[str, dict[str, Any]]] = []
        self.answers: dict[str, list[Any]] = {}
        monkeypatch.setattr(jobs, "_call", self.call)

    def call(self, op: str, given: dict[str, Any]) -> Any:
        self.asked.append((op, given))
        answers = self.answers.get(op, [])
        answer = answers.pop(0) if answers else []
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_jobs_gone_from_the_queue_are_read_from_a_bounded_history_by_their_ids(
    jobs: HTCondorJobs, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    helper = Helper(jobs, monkeypatch)
    helper.answers["submit"] = [{"cluster": 12}, {"cluster": 13}]
    jobs.settings = HTCondorSettings(tmp_path / "ops", credential=False)
    before = time.time()
    assert jobs.submit(request(tmp_path)) == "12.0"
    assert jobs.submit(request(tmp_path)) == "13.0"
    # 12 runs; 13 left the queue between the two looks (in the history, twice: the latest wins)
    helper.answers["query"] = [[ad(2)]]
    helper.answers["history"] = [
        [
            {**ad(4, ExitCode=1), "ClusterId": 13, "EnteredCurrentStatus": 5},
            {**ad(4, ExitCode=0), "ClusterId": 13, "EnteredCurrentStatus": 9},
            # another job under that id (another k4opt tag), the latest of all: never taken
            {
                **ad(4, ExitCode=5),
                "ClusterId": 13,
                "K4OptAttempt": "another",
                "EnteredCurrentStatus": 99,
            },
        ]
    ]
    found = jobs.query(["12.0", "13.0", "14.0"])
    assert found["12.0"].state is JobState.RUNNING
    assert found["13.0"].state is JobState.ENDED and found["13.0"].exit_code == 0
    assert "14.0" not in found  # neither queue nor history: unknown, never ended
    op, history = helper.asked[-1]
    assert op == "history"
    assert (
        "(ClusterId == 13 && ProcId == 0) || (ClusterId == 14 && ProcId == 0)"
        in (history["constraint"])
    )
    assert 'Owner == "someone"' in history["constraint"] and history["match"] == 4
    cutoff = int(history["since"].removeprefix("EnteredCurrentStatus < "))
    assert before - HISTORY_MARGIN - 1 <= cutoff <= time.time() - HISTORY_MARGIN


def test_a_history_that_cannot_be_read_leaves_what_the_queue_said(
    jobs: HTCondorJobs, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # the queue answers, the history does not: every job was "unreached", so one that visibly
    # ran was lost after patience, and what a finished one left was never looked at
    helper = Helper(jobs, monkeypatch)
    helper.answers["submit"] = [{"cluster": 12}, {"cluster": 13}]
    jobs.settings = HTCondorSettings(tmp_path / "ops", credential=False)
    jobs.submit(request(tmp_path))
    jobs.submit(request(tmp_path))
    helper.answers["query"] = [[ad(2)], []]
    helper.answers["history"] = [SchedulerError("no answer"), SchedulerError("no answer")]
    found = jobs.query(["12.0", "13.0"])
    assert list(found) == ["12.0"] and found["12.0"].state is JobState.RUNNING
    assert jobs.query(["12.0", "13.0"]) == {}  # unknown, each of them: never ended
    assert [op for op, _ in helper.asked[2:]] == ["query", "history", "query", "history"]


def test_an_attempt_the_queue_has_is_found_whatever_the_history_says(
    jobs: HTCondorJobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    helper = Helper(jobs, monkeypatch)
    helper.answers["query"] = [[ad(2)], []]
    helper.answers["history"] = [SchedulerError("no answer"), SchedulerError("no answer")]
    (found,) = jobs.find(TAGS.owner, TAGS.attempt)
    assert found.id == "12.0" and found.state is JobState.RUNNING
    # in neither, as far as is known: that is no "never submitted"
    with pytest.raises(SchedulerError, match="no answer"):
        jobs.find(TAGS.owner, TAGS.attempt)


def test_the_directory_of_a_job_s_logs_is_absolute_however_it_is_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the schedd reads it from the job's initialdir and the helper from /: as given from where
    # k4opt runs, it named other directories to each
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(htcondor, "_user", lambda: USER)
    settings = HTCondorSettings(Path("ops"))
    assert settings.directory == tmp_path / "ops"
    described = HTCondorJobs(settings).description(request(tmp_path))
    assert described["initialdir"] == str(tmp_path / "ops" / "jobs" / TAGS.owner)
    assert described["log"].startswith(described["initialdir"] + "/")


def test_a_job_this_manager_did_not_submit_is_looked_for_no_further_back_than_it_began(
    jobs: HTCondorJobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    helper = Helper(jobs, monkeypatch)
    assert jobs.query(["99.0"]) == {}
    assert jobs.find(TAGS.owner, "0" * 16) == []
    # the jobs looked at: the credential service is given the ticket first, at most hourly
    asked = [(op, said) for op, said in helper.asked if op != "credential"]
    assert [op for op, _ in helper.asked].count("credential") <= 1
    assert [op for op, _ in asked] == ["query", "history", "query", "history"]
    for _, history in asked[1::2]:
        cutoff = int(history["since"].removeprefix("EnteredCurrentStatus < "))
        assert cutoff == int(jobs._born - HISTORY_MARGIN)


def test_a_job_found_after_a_submission_without_an_answer_is_read_from_the_history_too(
    jobs: HTCondorJobs, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # the submission's answer never came, the job is found by its attempt's tag, runs, and
    # leaves the queue (removed for its run time): its id was never looked for in the
    # history, so the batch system "knew no job" of it, and what it exceeded was never said
    helper = Helper(jobs, monkeypatch)
    jobs.settings = HTCondorSettings(tmp_path / "ops", credential=False)
    helper.answers["submit"] = [SchedulerError("no answer")]
    with pytest.raises(SchedulerError):
        jobs.submit(request(tmp_path))
    jobs._born -= 100_000  # long before: the attempt's own submission is what bounds
    helper.answers["query"] = [[ad(2)], []]
    (found,) = jobs.find(TAGS.owner, TAGS.attempt)
    assert found.id == "12.0"
    assert jobs._tags["12.0"] == TAGS
    assert jobs._submitted["12.0"] == jobs._submitted[f"attempt:{TAGS.attempt}"]
    reason = "Job removed by SYSTEM_PERIODIC_REMOVE due to wall time exceeded allowed max."
    helper.answers["history"] = [[ad(3, RemoveReason=reason)]]
    known = jobs.query(["12.0"])
    assert known["12.0"].exceeded == "runtime"
    op, history = helper.asked[-1]
    assert op == "history" and "(ClusterId == 12 && ProcId == 0)" in history["constraint"]
    cutoff = int(history["since"].removeprefix("EnteredCurrentStatus < "))
    assert cutoff == int(jobs._submitted["12.0"] - HISTORY_MARGIN) > jobs._born


def test_the_owner_s_live_jobs_come_from_the_queue_and_an_attempt_from_both(
    jobs: HTCondorJobs, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    helper = Helper(jobs, monkeypatch)
    jobs.settings = HTCondorSettings(tmp_path / "ops", credential=False)
    helper.answers["submit"] = [SchedulerError("no answer")]
    with pytest.raises(SchedulerError):
        jobs.submit(request(tmp_path))  # it may have made its job all the same
    wall = "Job removed by SYSTEM_PERIODIC_REMOVE due to wall time exceeded allowed max."
    being_removed = {**ad(3, RemoveReason=wall), "ClusterId": 10}
    helper.answers["query"] = [
        [ad(2), {**ad(4, ExitCode=0), "ClusterId": 11}, being_removed],
        [],
    ]
    # live alone; one the queue still lists as removed may not have stopped yet (on CERN a
    # removed job stayed listed for a second while find() already said there was none)
    live = jobs.find(TAGS.owner)
    assert [job.id for job in live] == ["12.0", "10.0"]
    assert all(job.state is JobState.RUNNING and job.exceeded is None for job in live)
    helper.answers["history"] = [[ad(4, ExitCode=0)]]
    (found,) = jobs.find(TAGS.owner, TAGS.attempt)
    assert found.state is JobState.ENDED
    op, history = helper.asked[-1]
    assert op == "history" and history["match"] == 2
    assert f'K4OptAttempt == "{TAGS.attempt}"' in history["constraint"]
    assert f'K4OptOwner == "{TAGS.owner}"' in history["constraint"]


def test_a_removal_names_k4opt_and_is_asked_once_per_job(
    jobs: HTCondorJobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    helper = Helper(jobs, monkeypatch)
    helper.answers["remove"] = [{"TotalSuccess": 1, "TotalNotFound": 1, "TotalError": 0}]
    jobs.remove(["13.0", "12.0", "13.0"])  # one already gone: removed all the same
    jobs.remove([])
    assert helper.asked == [("remove", {"ids": ["12.0", "13.0"], "reason": "k4opt: given up"})]
    helper.answers["remove"] = [{"TotalSuccess": 0, "TotalError": 1}]
    with pytest.raises(SchedulerError, match="did not remove every job"):
        jobs.remove(["12.0"])  # asked again at a later look
    helper.answers["remove"] = [None]
    with pytest.raises(SchedulerError, match="answered a removal with None"):
        jobs.remove(["12.0"])


def test_the_user_s_credential_is_given_before_submitting_at_most_hourly(
    jobs: HTCondorJobs, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    helper = Helper(jobs, monkeypatch)
    helper.answers["submit"] = [{"cluster": 1}, {"cluster": 2}]
    jobs.submit(request(tmp_path))
    jobs.submit(request(tmp_path))
    assert [op for op, _ in helper.asked] == ["credential", "submit", "submit"]


# --- the helper process


def stub(tmp_path: Path, body: str) -> str:
    """An interpreter that runs ``body`` (shell) instead of the helper."""
    path = tmp_path / "python"
    path.write_text(f"#!/bin/bash\n{body}\n")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


def test_a_helper_that_does_not_answer_is_killed_and_another_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pids = tmp_path / "pids"
    body = (
        f'echo $$ >> {pids}; echo \'{{"ok": {{"schedd": "s1"}}}}\'; '
        'while read line; do case "$line" in *query*) sleep 60;; '
        "*) echo '{\"ok\": []}';; esac; done"
    )
    jobs = HTCondorJobs(HTCondorSettings(tmp_path / "ops", python=stub(tmp_path, body), timeout=1))
    started = time.monotonic()
    with pytest.raises(SchedulerError, match="did not answer within 1 s"):
        jobs._call("query", {})
    assert time.monotonic() - started < 5
    first = int(pids.read_text().split()[0])
    with pytest.raises(ProcessLookupError):
        os.kill(first, 0)  # killed, never left waiting
    assert jobs._call("history", {}) == []  # a new helper, which reaches the same schedd
    assert len(pids.read_text().split()) == 2
    assert jobs.where["schedd"] == "s1"
    jobs.close()


def test_an_interrupted_call_never_leaves_its_answer_to_the_next(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Ctrl-C while a history search is under way; the cleanup that follows asks for the
    # owner's live jobs. It used to read the interrupted call's answer (none) as its own, and
    # take every job for removed
    body = (
        'echo \'{"ok": {"schedd": "s1"}}\'; while read line; do case "$line" in '
        "*history*) sleep 1; echo '{\"ok\": []}';; "
        '*) echo \'{"ok": [{"live": 1}]}\';; esac; done'
    )
    jobs = HTCondorJobs(HTCondorSettings(tmp_path / "ops", python=stub(tmp_path, body), timeout=9))
    answer = jobs._answer
    calls = {"n": 0}

    def interrupted(deadline: float) -> Any:
        calls["n"] += 1
        if calls["n"] == 2:  # the helper said which schedd; now the history's answer is awaited
            raise KeyboardInterrupt
        return answer(deadline)

    monkeypatch.setattr(jobs, "_answer", interrupted)
    with pytest.raises(KeyboardInterrupt):
        jobs._call("history", {})
    assert jobs._helper is None  # gone with its unread answer
    assert jobs._call("query", {}) == [{"live": 1}]
    jobs.close()


def test_a_helper_that_stops_reading_never_holds_a_call_beyond_its_deadline(
    tmp_path: Path,
) -> None:
    body = 'echo \'{"ok": {"schedd": "s1"}}\'; sleep 60'
    jobs = HTCondorJobs(HTCondorSettings(tmp_path / "ops", python=stub(tmp_path, body), timeout=1))
    started = time.monotonic()
    with pytest.raises(SchedulerError, match="did not take a request within 1 s"):
        jobs._call("query", {"constraint": "x" * 5_000_000})  # more than a pipe holds
    assert time.monotonic() - started < 5
    jobs.close()


def test_a_helper_that_ended_is_not_signaled_once_it_was_reaped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # its process id may be another process's by then
    body = 'echo \'{"ok": {"schedd": "s1"}}\'; read line; echo \'{"ok": 1}\'; exit 0'
    jobs = HTCondorJobs(HTCondorSettings(tmp_path / "ops", python=stub(tmp_path, body), timeout=5))
    assert jobs._call("query", {}) == 1
    helper = jobs._helper
    assert helper is not None
    deadline = time.monotonic() + 5
    while helper.poll() is None and time.monotonic() < deadline:  # ended, and reaped here
        time.sleep(0.01)
    assert helper.returncode == 0
    signaled: list[int] = []
    monkeypatch.setattr(os, "killpg", lambda pid, sig: signaled.append(pid))
    assert jobs._call("query", {}) == 1  # the next call finds it ended, and starts another
    assert jobs._helper is not helper
    assert helper.pid not in signaled  # the one that ended was abandoned without a signal
    monkeypatch.undo()
    jobs.close()


def test_a_directory_for_htcondor_s_logs_that_cannot_be_made_is_a_scheduler_s_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # nothing was asked of the schedd; it used to end the study as an error of its own
    monkeypatch.setattr(htcondor, "_user", lambda: USER)
    blocked = tmp_path / "file"
    blocked.write_text("")
    jobs = HTCondorJobs(HTCondorSettings(blocked / "ops", credential=False))
    helper = Helper(jobs, monkeypatch)
    with pytest.raises(SchedulerError, match="logs cannot be made"):
        jobs.submit(request(tmp_path))
    assert helper.asked == []


@pytest.mark.parametrize(
    ("body", "says"),
    [
        ('echo \'{"error": "no HTCondor bindings here"}\'', "no HTCondor bindings"),
        ("echo '{\"ok\": 3}'; read line; echo '[1]'", "cannot be read"),
        ("exit 3", "ended without an answer"),
        ("echo 'not json'", "cannot be read"),
        ("head -c 17000000 /dev/zero | tr '\\0' 'x'", "too long"),
    ],
)
def test_a_helper_that_fails_raises_a_scheduler_error(tmp_path: Path, body: str, says: str) -> None:
    jobs = HTCondorJobs(HTCondorSettings(tmp_path / "ops", python=stub(tmp_path, body), timeout=5))
    with pytest.raises(SchedulerError, match=says):
        jobs._call("query", {})
    jobs.close()


def test_the_helper_is_given_a_later_schedd_by_name_and_asked_to_quit(tmp_path: Path) -> None:
    said = tmp_path / "said"
    body = (
        f'echo "$@" >> {said}; echo \'{{"ok": {{"schedd": "bigbird9"}}}}\'; '
        f'while read line; do echo "$line" >> {said}; echo \'{{"ok": 1}}\'; done'
    )
    jobs = HTCondorJobs(HTCondorSettings(tmp_path / "ops", python=stub(tmp_path, body)))
    assert jobs._call("query", {}) == 1
    jobs.close()
    jobs._call("query", {})
    jobs.close()
    lines = said.read_text().splitlines()
    assert '"schedd": null' in lines[0] and '"schedd": "bigbird9"' in lines[3]
    assert lines[2] == '{"op": "quit"}'
    assert os.stat(tmp_path / "ops" / "htcondor-client.log").st_mode & 0o077 == 0


def test_the_helper_s_environment_holds_no_software_stack(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LD_LIBRARY_PATH", "/cvmfs/stack/lib")
    monkeypatch.setenv("PYTHONPATH", "/cvmfs/stack/python")
    monkeypatch.setenv("KRB5CCNAME", "FILE:/tmp/krb5cc_1")
    monkeypatch.setenv("_CONDOR_SCHEDD_HOST", "bigbird")
    env = htcondor.helper_environment()
    assert "LD_LIBRARY_PATH" not in env and "PYTHONPATH" not in env
    assert env["KRB5CCNAME"] == "FILE:/tmp/krb5cc_1" and env["_CONDOR_SCHEDD_HOST"] == "bigbird"
    assert env["PATH"] == "/usr/bin:/bin"


def test_the_helper_dies_with_its_parent(tmp_path: Path) -> None:
    # the helper's first act: SIGKILL when its parent dies, even within a native call
    import subprocess

    child = tmp_path / "child.py"
    child.write_text(
        "import os, sys, time\n"
        f"sys.path.insert(0, {str(Path(client.__file__).parent)!r})\n"
        "import _htcondor_client as c\n"
        "c._die_with_parent(os.getppid())\n"
        f"open({str(tmp_path / 'pid')!r}, 'w').write(str(os.getpid()))\n"
        "time.sleep(60)\n"
    )
    parent = tmp_path / "parent.py"
    parent.write_text(
        "import os, subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, {str(child)!r}])\n"
        "deadline = time.monotonic() + 20\n"
        f"while not os.path.exists({str(tmp_path / 'pid')!r}) and time.monotonic() < deadline:\n"
        "    time.sleep(0.05)\n"
        "time.sleep(0.2)\n"
    )
    subprocess.run([sys.executable, str(parent)], check=True, timeout=30)
    pid = int((tmp_path / "pid").read_text())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    os.kill(pid, signal.SIGKILL)
    pytest.fail("the helper outlived its parent")


class FakeBindings:
    """``htcondor2`` and ``classad2`` as far as the helper uses them."""

    class Value(enum.IntEnum):
        """What an attribute that is ``error`` or ``undefined`` evaluates to: integers, as the
        real bindings' are."""

        Error = 1
        Undefined = 2

    class ClassAd(dict):  # type: ignore[type-arg]
        def eval(self, name: str) -> Any:
            return self[name]

    class ExprTree:
        def __init__(self, text: str) -> None:
            self.text = text

    def __init__(self) -> None:
        self.submitted: list[dict[str, str]] = []
        self.removed: list[Any] = []
        self.credentials: list[Any] = []
        bindings = self

        class Credd:
            def __init__(self, location: Any = "this machine's") -> None:
                self.location = location

            def add_user_cred(self, kind: Any, credential: Any) -> None:
                bindings.credentials.append(self.location)

        class Submit(dict):  # type: ignore[type-arg]
            pass

        class Result:
            def cluster(self) -> int:
                return 77

        class Schedd:
            def submit(self, description: dict[str, str], count: int) -> Result:
                bindings.submitted.append(dict(description))
                return Result()

            def query(self, constraint: str, projection: list[str]) -> list[Any]:
                undefined, error = FakeBindings.Value.Undefined, FakeBindings.Value.Error
                return [
                    FakeBindings.ClassAd(
                        ClusterId=1, JobStatus=2, Other=3, NumJobStarts=undefined, ExitCode=error
                    )
                ]

            def history(self, **given: Any) -> list[Any]:
                # an expression: bindings before 25.0.8 take a string for "CLUSTER.PROC" only
                assert isinstance(given["since"], FakeBindings.ExprTree)
                assert given["since"].text.startswith("EnteredCurrentStatus <")
                return [FakeBindings.ClassAd(ClusterId=2, JobStatus=4)]

            def act(self, action: Any, ids: list[str], reason: Any) -> Any:
                assert isinstance(reason, tuple)  # the bindings drop a reason given as a string
                bindings.removed.append((ids, reason[0]))
                return FakeBindings.ClassAd(TotalSuccess=len(ids))

        class JobAction:
            Remove = "remove"

        self.htcondor2 = type(
            "htcondor2",
            (),
            {
                "Submit": Submit,
                "JobAction": JobAction,
                "Schedd": Schedd,
                "Credd": Credd,
                "CredType": type("CredType", (), {"Kerberos": "kerberos"}),
            },
        )
        self.classad2 = type(
            "classad2",
            (),
            {
                "ClassAd": FakeBindings.ClassAd,
                "Value": FakeBindings.Value,
                "ExprTree": FakeBindings.ExprTree,
            },
        )
        self.schedd = Schedd()


def test_the_helper_answers_each_request_on_a_line_of_its_own() -> None:
    fake = FakeBindings()
    requests = [
        {"op": "submit", "description": {"executable": "/bin/true"}},
        {
            "op": "query",
            "constraint": "true",
            "projection": ["ClusterId", "JobStatus", "NumJobStarts", "ExitCode"],
        },
        {
            "op": "history",
            "constraint": "true",
            "projection": ["ClusterId"],
            "match": 1,
            "since": "EnteredCurrentStatus < 1",
        },
        {"op": "remove", "ids": ["1.0"], "reason": "k4opt: given up"},
        {"op": "nonsense"},
        {"op": "credential"},
        {"op": "quit"},
        {"op": "query"},
    ]
    out = io.StringIO()
    client.serve(
        (fake.htcondor2, fake.classad2),
        fake.schedd,
        io.StringIO("".join(json.dumps(r) + "\n" for r in requests)),
        out,
        {"MyAddress": "the-schedd's-credd"},
    )
    said = [json.loads(line) for line in out.getvalue().splitlines()]
    assert said[0] == {"ok": {"cluster": 77}}
    # undefined and error are no numbers: a job that never started again is not one that did
    assert said[1] == {
        "ok": [{"ClusterId": 1, "JobStatus": 2, "NumJobStarts": None, "ExitCode": None}]
    }
    assert fake.removed == [(["1.0"], "k4opt: given up")]
    assert said[2] == {"ok": [{"ClusterId": 2}]}
    assert said[3] == {"ok": {"TotalSuccess": 1}}
    assert "unknown request" in said[4]["error"]
    assert said[5] == {"ok": True}
    assert fake.credentials == [{"MyAddress": "the-schedd's-credd"}]  # never another credd
    assert len(said) == 6  # nothing after quit

    # a schedd asked for by name whose credential service is not found: said, never given to
    # this machine's instead; and nothing else of the helper needs it
    def unreachable() -> Any:
        raise LookupError("no collector")

    for missing in (None, lambda: None, unreachable):
        out = io.StringIO()
        asked = [{"op": "credential"}, {"op": "query", "constraint": "x", "projection": []}]
        client.serve(
            (fake.htcondor2, fake.classad2),
            fake.schedd,
            io.StringIO("".join(json.dumps(r) + "\n" for r in asked)),
            out,
            missing,
        )
        first, second = (json.loads(line) for line in out.getvalue().splitlines())
        assert "not found" in first["error"] or "no collector" in first["error"]
        assert "ok" in second
    assert len(fake.credentials) == 1
    out = io.StringIO()
    client.serve(
        (fake.htcondor2, fake.classad2),
        fake.schedd,
        io.StringIO(json.dumps({"op": "credential"}) + "\n"),
        out,
        client.DEFAULT_CREDD,
    )
    assert fake.credentials[-1] == "this machine's"
    # found again each time it is used: a service that could not be asked for once is no
    # failure of every later submission (it used to be kept for the helper's life)
    answers: list[Any] = [LookupError("the collector timed out"), {"MyAddress": "back"}]

    def found() -> Any:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    out = io.StringIO()
    client.serve(
        (fake.htcondor2, fake.classad2),
        fake.schedd,
        io.StringIO((json.dumps({"op": "credential"}) + "\n") * 2),
        out,
        found,
    )
    first, second = (json.loads(line) for line in out.getvalue().splitlines())
    assert "timed out" in first["error"] and second == {"ok": True}
    assert fake.credentials[-1] == {"MyAddress": "back"}
    assert fake.submitted == [{"executable": "/bin/true"}]


@pytest.mark.parametrize(
    ("settings", "says"),
    [
        ({"schedd": "no-such-schedd", "pool": None}, "the collector knows no schedd"),
        ({"schedd": None, "pool": "other-pool"}, "schedd-of-other-pool"),
        # this machine's: by the name the collector knows it by, which its configuration
        # (SCHEDD_HOST, here another spelling) need not be, and may not say at all
        ({"schedd": None, "pool": None, "own": True}, "schedd-of-None"),
        ({"schedd": "known", "pool": None}, "advertised-as-known"),
        # a later helper of this machine's own schedd, asked for by the name the first found
        ({"schedd": "known", "pool": None, "own": True, "credd": None}, "advertised-as-known"),
        ({"schedd": "known", "pool": None, "credd": None}, "advertised-as-known"),
    ],
)
def test_the_helper_reaches_the_schedd_it_was_asked_for_or_none(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    settings: dict[str, Any],
    says: str,
) -> None:
    # a name the collector does not know used to reach this machine's default schedd, under
    # the name asked for; a pool asked for used to be tried after the local default
    class Collector:
        def __init__(self, pool: str | None = None) -> None:
            self.pool = pool

        def locate(self, kind: Any, name: str | None = None) -> Any:
            if kind == "credd":
                credds.append(name)
                return {"MyAddress": f"credd-of-{name}"} if "credd" not in settings else None
            if name == "known":
                return {"Name": "advertised-as-known"}
            if name is not None:
                return None  # as the bindings answer for a name it does not know
            return {"Name": f"schedd-of-{self.pool}"}

    class Schedd:
        def __init__(self, located: Any = None) -> None:
            assert located is not None  # never this machine's default in place of the one asked

    credds: list[str | None] = []

    fake = type(
        "htcondor2",
        (),
        {
            "Collector": Collector,
            "Schedd": Schedd,
            "DaemonType": type("DaemonType", (), {"Schedd": "schedd", "Credd": "credd"}),
            "param": {"SCHEDD_HOST": "another-spelling"},
        },
    )
    monkeypatch.setitem(sys.modules, "htcondor2", fake)
    monkeypatch.setitem(sys.modules, "classad2", type("classad2", (), {}))
    monkeypatch.setattr(client, "_die_with_parent", lambda parent: None)
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    served: list[Any] = []
    monkeypatch.setattr(client, "serve", lambda *given: served.append(given[-1]))
    client.main([str(os.getpid()), json.dumps(settings)])
    assert says in capsys.readouterr().out
    if "knows no schedd" not in says:  # the credential service of the schedd reached, by name
        (find,) = served
        assert credds == []  # looked for when a credential is given, not before
        where = find()
        assert credds == [says]
        if "credd" not in settings:
            assert where == {"MyAddress": f"credd-of-{says}"}
        elif settings.get("own"):  # none of its name: this machine's own schedd has this machine's
            assert where is client.DEFAULT_CREDD
        else:  # a schedd asked for by name: never this machine's in its place
            assert where is None


def test_the_helper_is_python_3_9() -> None:
    # the system's Python of CERN's machines runs it
    source = Path(client.__file__).read_text(encoding="utf-8")
    ast.parse(source, feature_version=(3, 9))
    imported = {
        alias.name.split(".")[0]
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Import | ast.ImportFrom)
        for alias in (
            node.names if isinstance(node, ast.Import) else [ast.alias(node.module or "")]
        )
    }
    assert imported <= {
        "__future__",
        "contextlib",
        "ctypes",
        "json",
        "os",
        "signal",
        "sys",
        "typing",
        "htcondor2",
        "classad2",
    }


def test_importing_k4opt_and_its_batch_api_needs_no_htcondor_bindings() -> None:
    import subprocess

    code = (
        "import sys, importlib.abc\n"
        "class No(importlib.abc.MetaPathFinder):\n"
        "    def find_spec(self, name, path, target=None):\n"
        "        if name.split('.')[0] in ('htcondor2', 'classad2', 'htcondor', 'classad'):\n"
        "            raise ImportError(name)\n"
        "sys.meta_path.insert(0, No())\n"
        "import k4opt, k4opt.execution, k4opt.optimization, k4opt.execution.batch.htcondor\n"
        "print('ok')\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.stdout.strip() == "ok", done.stderr


def test_a_manager_is_made_again_from_where_it_submitted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(htcondor, "_user", lambda: USER)  # whose jobs they are: this user's
    made = manager_for({"kind": "htcondor", "schedd": "bigbird9", "user": USER, "python": "/p"})
    assert isinstance(made, HTCondorJobs)
    assert made.settings.schedd == "bigbird9" and made.settings.python == "/p"
    with pytest.raises(SchedulerError, match="no batch system of kind 'pbs'"):
        manager_for({"kind": "pbs"})


MOUNTINFO = r"""22 1 253:0 / / rw - xfs /dev/root rw
30 22 253:1 / /k4test-home rw - xfs /dev/home rw
31 22 0:40 / /k4test-afs rw - afs AFS rw
32 22 0:41 / /k4test-eos rw - fuse.eosxd eosxd rw
33 22 0:42 / /k4test-cvmfs rw - fuse cvmfs2 rw
34 22 0:43 / /k4test-tmp rw - tmpfs tmpfs rw
35 31 0:44 / /k4test-afs/my\040dir rw - xfs /dev/x rw
"""


def test_paths_on_a_disk_of_this_machine_are_named(tmp_path: Path) -> None:
    venv = tmp_path / "venv"
    (venv / "bin").mkdir(parents=True)
    python = venv / "bin" / "python"
    python.symlink_to("/k4test-cvmfs/python3")
    found = local_paths(
        [Path("/k4test-eos/j/x"), Path("/k4test-afs/x"), Path("/k4test-cvmfs/x")], MOUNTINFO
    )
    assert found == []
    (why,) = local_paths([Path("/k4test-home/j/venv/bin/python")], MOUNTINFO)
    assert "lies on /k4test-home (xfs)" in why
    assert local_paths([Path("/k4test-afs/my dir/x")], MOUNTINFO)  # the longest mount, unescaped
    assert local_paths([Path("/k4test-tmp/x")], MOUNTINFO)
    # a link into CVMFS that itself lies on a local disk still counts where the link is
    (why,) = local_paths([python], MOUNTINFO)
    assert "lies on / (xfs)" in why


def test_a_link_on_a_local_disk_in_the_middle_of_a_shared_path_is_named(tmp_path: Path) -> None:
    # shared -> a link on this machine's disk -> shared again: a job cannot follow it. Only the
    # first place and the last used to be looked at
    info = MOUNTINFO + f"40 22 0:50 / {tmp_path}/shared rw - afs AFS rw\n"
    shared, local = tmp_path / "shared", tmp_path / "local"
    (shared / "real").mkdir(parents=True)
    local.mkdir()
    (shared / "real" / "python").write_text("")
    (local / "hop").symlink_to(shared / "real")
    (shared / "venv").symlink_to(local / "hop")
    (why,) = local_paths([shared / "venv" / "python"], info)
    assert "lies on / (xfs)" in why
    assert local_paths([shared / "real" / "python"], info) == []


def test_a_path_is_looked_at_as_it_is_written(tmp_path: Path) -> None:
    # link/.. is where the link leads, then up; "." stays where it is. The path used to be
    # normalized first, which looked at another place
    info = MOUNTINFO + f"40 22 0:50 / {tmp_path}/shared rw - afs AFS rw\n"
    shared, local = tmp_path / "shared", tmp_path / "local"
    (shared / "a").mkdir(parents=True)
    (local / "deep").mkdir(parents=True)
    (local / "file").write_text("")
    (shared / "a" / "out").symlink_to(local / "deep")
    assert local_paths([shared / "a" / "out" / ".." / "file"], info)  # through the local disk
    # "." in what a link names (a Path drops its own): where the link is, not its parent
    (shared / "b").mkdir()
    (shared / "b" / "here").symlink_to("./../a/out/../file")
    assert local_paths([shared / "b" / "here"], info)
    (shared / "b" / "near").symlink_to("./.././b")
    assert local_paths([shared / "b" / "near"], info) == []


def test_a_job_held_for_its_memory_used_what_the_starter_measured_last() -> None:
    # MemoryUsage lags: it said 1.2 GB where the starter stopped the job at 5980 MB, and the
    # study was told the job used 1.3 GB of 3.1 GB
    reason = (
        "Error from slot1_3@b9p08p1817.cern.ch: Job has gone over cgroup memory limit of 3000 "
        "megabytes. Last measured usage: 5980 megabytes.  Consider resubmitting with a higher "
        "request_memory."
    )
    info = htcondor._info(
        ad(
            5,
            HoldReasonCode=34,
            HoldReasonSubCode=102,
            HoldReason=reason,
            MemoryUsage=1200,
            RequestMemory=3000,
        ),
        USER,
    )
    assert info is not None and info.exceeded == "memory"
    assert info.peak == 5980 * 1024**2 and info.memory == 3000 * 1024**2


def test_what_a_job_looked_for_on_its_own_disks_is_not_checked_on_another_machine() -> None:
    # the simulation of a job looked for /opt/rh/gcc-toolset-12, which the batch machine has
    # not and lxplus has: checked here, it "appeared", and the candidate's record was refused at
    # the end of the study. Only what both machines see alike is checked
    import socket

    from k4opt.execution._publish import seen_here
    from k4opt.software.observe import MISSING

    looked = {
        ("/k4test-root-only/rh/gcc-toolset-12", MISSING),
        ("/k4test-tmp/scratch", MISSING),
        ("/k4test-eos/j/override.json", MISSING),
        ("/k4test-afs/j/.rootrc", MISSING),
    }
    elsewhere = {"host": "b9g02p5012.cern.ch", "job": "13832119.0"}
    assert seen_here(looked, elsewhere, MOUNTINFO) == {
        ("/k4test-eos/j/override.json", MISSING),
        ("/k4test-afs/j/.rootrc", MISSING),
    }
    here = {"host": socket.gethostname()}
    assert seen_here(looked, here, MOUNTINFO) == looked  # on this machine: all of it
    assert seen_here(looked, None, MOUNTINFO) == looked  # where it ran is not said: all of it
    # a stage that reused an output says no host: elsewhere, where its session ran its jobs
    assert seen_here(looked, None, MOUNTINFO, elsewhere=True) == seen_here(
        looked, elsewhere, MOUNTINFO
    )


def test_a_change_of_what_a_stage_looked_for_is_said_for_a_person(tmp_path: Path) -> None:
    from k4opt.software.observe import MISSING, THERE, changes

    appeared, gone = tmp_path / "appeared", tmp_path / "gone"
    appeared.write_text("")
    assert changes([(str(appeared), MISSING), (str(gone), THERE)]) == [
        f"{appeared}: was not there, is there now",
        f"{gone}: was there, is gone now",
    ]
    many = [(str(appeared), MISSING)] * 1 + [(str(tmp_path / f"g{i}"), THERE) for i in range(7)]
    said = changes(many)
    assert len(said) == 6 and said[-1] == "and 3 more"


def test_the_compilers_of_red_hat_s_toolsets_are_the_system_s() -> None:
    from k4opt.software.observe import _undeclared

    assert not _undeclared("/opt/rh/gcc-toolset-13/root/usr/bin/gcc")
    assert _undeclared("/opt/mytool/bin/x")  # the rest of /opt: installed by hand


def test_the_jobs_another_user_left_are_never_said_to_be_gone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # their search would find none of this user's: the study's record of where they are was
    # marked cleared while they still ran
    monkeypatch.setattr(htcondor, "_user", lambda: "someone")
    with pytest.raises(RunError, match="submitted by colleague, not by someone"):
        htcondor._from_where({"kind": "htcondor", "user": "colleague", "schedd": "s"})


def test_what_a_stage_of_another_machine_read_is_checked_where_both_see_it_alike() -> None:
    # its system's files (another release: RHEL here, AlmaLinux there) and its own disks hold
    # other files than this machine's: every output a job made was refused for reuse
    import socket

    from k4opt.execution._reuse import checkable_here

    assert checkable_here({"host": socket.gethostname()}, MOUNTINFO) is None  # this machine's
    assert checkable_here(None, MOUNTINFO) is None  # no host said: all of it
    here = checkable_here({"host": "b9g02p5012.cern.ch"}, MOUNTINFO)
    assert here is not None
    assert here("/k4test-eos/j/calibration.root") and here("/k4test-afs/j/.rootrc")
    assert not here("/usr/lib64/libc.so.6")  # the system's: another release there
    assert not here("/k4test-tmp/scratch")  # a disk of this machine's own


def test_a_stage_that_reused_an_output_says_where_that_one_ran(tmp_path: Path) -> None:
    # it said no host: what it looked for was checked as if found on the machine that checks
    from k4opt.execution._reuse import REUSED, Source

    made = Source(
        tmp_path / "events.root", 1, "a" * 64, "r", "gamma/simulation", tmp_path,
        ran={"host": "b9g02p5012.cern.ch"},
    )  # fmt: skip
    said = made.provenance(tmp_path)[REUSED]
    assert dict(said["ran"]) == {"host": "b9g02p5012.cern.ch"}
