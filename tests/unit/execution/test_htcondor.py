"""The HTCondor job manager, without HTCondor: what it submits, how it reads the schedd's answers,
and how it bounds the helper process that talks to the schedd (a stub interpreter here)."""

from __future__ import annotations

import ast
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
    monkeypatch.setattr(htcondor.getpass, "getuser", lambda: USER)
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
    assert described["periodic_remove"] == PERIODIC_REMOVE
    assert described["log"] == str(logs / f"{TAGS.attempt}.log")
    assert described["initialdir"] == str(logs) and logs.is_dir()
    assert not any(key.startswith("max_retries") for key in described)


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
        "MY.SendCredential",
        "+K4OptAttempt",
        "queue",
        "universe",
        "hold",
        "rank",
    ],
)
def test_a_profile_never_sets_what_k4opt_sets_however_it_is_spelled(key: str) -> None:
    with pytest.raises(RunError, match="not for a profile to set"):
        extras({key: "x"})


def test_a_profile_adds_custom_attributes_an_accounting_group_and_requirements(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(htcondor.getpass, "getuser", lambda: USER)
    submit = {"+WantOS": '"el9"', "accounting_group": "group_u_X", "requirements": "Arch == 1"}
    jobs = HTCondorJobs(HTCondorSettings(tmp_path, max_runtime=600, submit=submit))
    described = jobs.description(request(tmp_path))
    assert described["MY.WantOS"] == '"el9"'
    assert described["accounting_group"] == "group_u_X"
    assert described["requirements"] == "Arch == 1"
    assert described["MY.MaxRuntime"] == "600" and "MY.JobFlavour" not in described
    assert jobs.runtime == 600.0


def test_settings_are_checked_when_made(tmp_path: Path) -> None:
    with pytest.raises(RunError, match="not both"):
        HTCondorSettings(tmp_path, flavour="espresso", max_runtime=60)
    with pytest.raises(RunError, match="unknown flavour"):
        HTCondorSettings(tmp_path, flavour="ristretto")
    with pytest.raises(RunError, match="not for a profile"):
        HTCondorSettings(tmp_path, submit={"+Iwd": "/"})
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
        (ad(3, RemoveReason="k4opt: given up after wall time exceeded"), JobState.REMOVED, {}),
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
            {**ad(4, ExitCode=0), "ClusterId": 13, "K4OptAttempt": "another"},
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
    assert 'Owner == "someone"' in history["constraint"] and history["match"] == 2
    cutoff = int(history["since"].removeprefix("EnteredCurrentStatus < "))
    assert before - HISTORY_MARGIN - 1 <= cutoff <= time.time() - HISTORY_MARGIN


def test_a_job_this_process_never_submitted_is_never_looked_for_in_the_history(
    jobs: HTCondorJobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    helper = Helper(jobs, monkeypatch)
    assert jobs.query(["99.0"]) == {}
    assert jobs.find(TAGS.owner, "0" * 16) == []
    assert [op for op, _ in helper.asked] == ["query", "query"]


def test_the_owner_s_live_jobs_come_from_the_queue_and_an_attempt_from_both(
    jobs: HTCondorJobs, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    helper = Helper(jobs, monkeypatch)
    jobs.settings = HTCondorSettings(tmp_path / "ops", credential=False)
    helper.answers["submit"] = [SchedulerError("no answer")]
    with pytest.raises(SchedulerError):
        jobs.submit(request(tmp_path))  # it may have made its job all the same
    helper.answers["query"] = [[ad(2), {**ad(4, ExitCode=0), "ClusterId": 11}], []]
    assert [job.id for job in jobs.find(TAGS.owner)] == ["12.0"]  # live alone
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
    jobs.remove(["13.0", "12.0", "13.0"])
    jobs.remove([])
    assert helper.asked == [("remove", {"ids": ["12.0", "13.0"], "reason": "k4opt: given up"})]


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


@pytest.mark.parametrize(
    ("body", "says"),
    [
        ('echo \'{"error": "no HTCondor bindings here"}\'', "no HTCondor bindings"),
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
    env = htcondor._environment()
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
        "import subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, {str(child)!r}])\n"
        "time.sleep(1.5)\n"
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

    class ClassAd(dict):  # type: ignore[type-arg]
        def eval(self, name: str) -> Any:
            return self[name]

    def __init__(self) -> None:
        self.submitted: list[dict[str, str]] = []
        self.removed: list[Any] = []
        bindings = self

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
                return [FakeBindings.ClassAd(ClusterId=1, JobStatus=2, Other=3)]

            def history(self, **given: Any) -> list[Any]:
                assert given["since"].startswith("EnteredCurrentStatus <")
                return [FakeBindings.ClassAd(ClusterId=2, JobStatus=4)]

            def act(self, action: Any, ids: list[str], reason: str) -> Any:
                bindings.removed.append((ids, reason))
                return FakeBindings.ClassAd(TotalSuccess=len(ids))

        class JobAction:
            Remove = "remove"

        self.htcondor2 = type(
            "htcondor2", (), {"Submit": Submit, "JobAction": JobAction, "Schedd": Schedd}
        )
        self.classad2 = type("classad2", (), {"ClassAd": FakeBindings.ClassAd})
        self.schedd = Schedd()


def test_the_helper_answers_each_request_on_a_line_of_its_own() -> None:
    fake = FakeBindings()
    requests = [
        {"op": "submit", "description": {"executable": "/bin/true"}},
        {"op": "query", "constraint": "true", "projection": ["ClusterId", "JobStatus"]},
        {
            "op": "history",
            "constraint": "true",
            "projection": ["ClusterId"],
            "match": 1,
            "since": "EnteredCurrentStatus < 1",
        },
        {"op": "remove", "ids": ["1.0"], "reason": "k4opt: given up"},
        {"op": "nonsense"},
        {"op": "quit"},
        {"op": "query"},
    ]
    out = io.StringIO()
    client.serve(
        (fake.htcondor2, fake.classad2),
        fake.schedd,
        io.StringIO("".join(json.dumps(r) + "\n" for r in requests)),
        out,
    )
    said = [json.loads(line) for line in out.getvalue().splitlines()]
    assert said[0] == {"ok": {"cluster": 77}}
    assert said[1] == {"ok": [{"ClusterId": 1, "JobStatus": 2}]}
    assert said[2] == {"ok": [{"ClusterId": 2}]}
    assert said[3] == {"ok": {"TotalSuccess": 1}}
    assert "unknown request" in said[4]["error"]
    assert len(said) == 5  # nothing after quit
    assert fake.submitted == [{"executable": "/bin/true"}]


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
    made = manager_for({"kind": "htcondor", "schedd": "bigbird9", "user": USER, "python": "/p"})
    assert isinstance(made, HTCondorJobs)
    assert made.settings.schedd == "bigbird9" and made.settings.python == "/p"
    with pytest.raises(SchedulerError, match="no batch system of kind 'slurm'"):
        manager_for({"kind": "slurm"})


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
