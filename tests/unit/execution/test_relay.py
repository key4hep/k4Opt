"""A k4opt in a container asks the machine that started it to run Slurm's commands (the relay):
the same manager, the same answers, the commands found and run on that machine alone; what it
refuses to run; and a relay that is gone, slow or out of step, which is a scheduler that does not
answer. Over the fake Slurm of :mod:`tests.support.fake_slurm`."""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import textwrap
import threading
import time
from collections.abc import Iterator, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from k4opt.execution import _entry, _restart
from k4opt.execution.batch import (
    Batch,
    JobState,
    NotSubmittedError,
    SchedulerError,
    _mounts,
    _relay,
    slurm,
)
from k4opt.execution.batch.slurm import SlurmJobs, SlurmSettings
from k4opt.execution.errors import RunError
from k4opt.execution.profiles import Profile
from k4opt.software.identity import compared_variables
from tests.support import stack
from tests.support.batch import launch_of
from tests.support.common import scientific
from tests.support.fake_slurm import FakeSlurm
from tests.support.problems import evaluated
from tests.support.stack import eventually
from tests.unit.execution.test_batch import OWNER, local, mini_k4geo, problem, sessions
from tests.unit.execution.test_parallel import RADIUS, probe, verified
from tests.unit.execution.test_slurm import OWNER as SLURM_OWNER
from tests.unit.execution.test_slurm import ended, request
from tests.unit.execution.test_slurm_batch import on_slurm

REPO = Path(__file__).resolve().parents[3]

__all__ = ["mini_k4geo", "problem", "sessions"]  # the fixtures of the batch backend's tests


@pytest.fixture
def fake(tmp_path: Path) -> Iterator[FakeSlurm]:
    made = FakeSlurm(tmp_path / "slurm")
    yield made
    made.shutdown()


@pytest.fixture
def relayed(
    fake: FakeSlurm, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[socket.socket, list[str]]]:
    """This process as a k4opt in a container, with a relay to a host served by a thread of
    its own: what the host was asked to run, by program, and its end, to cut. Nothing of
    Slurm is found or run here but in that thread."""
    here, there = socket.socketpair()
    ran: list[str] = []
    real_path = slurm.command_path

    def found_on_the_host(program: str, named: str | None) -> str:
        assert threading.current_thread().name == "k4opt-relay", "found in the container"
        ran.append(program)
        return real_path(program, named)

    monkeypatch.setattr(slurm, "command_path", found_on_the_host)
    allowed = {None, str(fake.bin)}
    _relay.serve(here, {"slurm": lambda asked: slurm.answer(asked, allowed)})
    monkeypatch.setattr(_relay, "_CURRENT", [_relay.Relay(there)])
    yield here, ran
    there.close()


def manager(fake: FakeSlurm, tmp_path: Path, **settings: Any) -> SlurmJobs:
    given = SlurmSettings(tmp_path / "ops", commands=str(fake.bin), timeout=20.0, **settings)
    return SlurmJobs(given, 3600, "scan")


def test_a_manager_in_a_container_runs_slurm_on_the_host_as_it_runs_it_there(
    tmp_path: Path, fake: FakeSlurm, relayed: tuple[socket.socket, list[str]]
) -> None:
    _, ran = relayed
    jobs = manager(fake, tmp_path)
    jobs.reachable()
    job = jobs.submit(request("a1", ("/bin/sh", "-c", "sleep 30")))
    assert [info.id for info in jobs.find(SLURM_OWNER)] == [job]  # live, found through the relay
    jobs.remove([job])
    assert ended(jobs, job).state is JobState.REMOVED
    other = jobs.submit(request("a2"))
    assert ended(jobs, other).exit_code == 0
    assert {"sbatch", "squeue", "sacct"} <= set(ran)
    submitted, _ = [call for call in fake.calls("sbatch") if "--parsable" in call["args"]]
    assert "--export=NIL" in submitted["args"]
    # what Slurm's commands are given is built on the host, as it is there: no credential, nothing
    # of SBATCH_ or SLURM_ but what k4opt sets
    given = submitted["env"]
    assert given["LC_ALL"] == "C" and given["SLURM_TIME_FORMAT"] == "standard"
    assert not [name for name in given if name.startswith("SBATCH_") or "KRB5" in name]


@pytest.mark.parametrize(
    ("asked", "said"),
    [
        ({"program": "rm", "args": ["-rf", "/"]}, "none of Slurm's commands"),
        ({"program": "sbatch", "args": "--wrap=id"}, "no list of words"),
        ({"program": "sbatch", "args": [], "commands": "/elsewhere/bin"}, "no Slurm that"),
        ({"program": "squeue", "args": [], "timeout": -1}, "no time a command"),
    ],
)
def test_the_host_runs_no_other_command_and_no_other_slurm(
    relayed: tuple[socket.socket, list[str]], asked: dict[str, Any], said: str
) -> None:
    relay = _relay.current()
    assert relay is not None
    with pytest.raises(SchedulerError, match=said):
        relay.ask("slurm", {"commands": None, "timeout": 10.0, **asked}, 10.0)
    with pytest.raises(SchedulerError, match="runs no commands of 'htcondor'"):
        relay.ask("htcondor", {}, 10.0)
    assert relayed[1] == []  # nothing was looked for


def test_a_relay_that_is_gone_is_a_scheduler_that_does_not_answer_and_is_asked_no_more(
    tmp_path: Path, fake: FakeSlurm, relayed: tuple[socket.socket, list[str]]
) -> None:
    here, _ = relayed
    jobs = manager(fake, tmp_path)
    here.close()
    with pytest.raises(SchedulerError, match="lost the connection"):
        jobs.find(SLURM_OWNER)
    with pytest.raises(SchedulerError, match="lost the connection"):
        jobs.submit(request("a1"))
    assert fake.calls("sbatch") == []


def test_a_submission_whose_answer_was_lost_is_uncertain_and_its_job_found(
    tmp_path: Path, fake: FakeSlurm, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The host ran sbatch, which made the job, and is gone before it answered."""
    here, there = socket.socketpair()
    allowed = {None, str(fake.bin)}

    def submits_then_goes(asked: Mapping[str, Any]) -> dict[str, Any]:
        said = slurm.answer(asked, allowed)
        if asked.get("program") == "sbatch" and "--parsable" in asked["args"]:
            here.shutdown(socket.SHUT_RDWR)
        return said

    _relay.serve(here, {"slurm": submits_then_goes})
    monkeypatch.setattr(_relay, "_CURRENT", [_relay.Relay(there)])
    jobs = manager(fake, tmp_path)
    with pytest.raises(SchedulerError, match="a submission under way may have been made"):
        jobs.submit(request("a1"))
    (made,) = fake.jobs.all()
    monkeypatch.setattr(_relay, "_CURRENT", [None])
    direct = manager(fake, tmp_path)  # as the backend looks for it: by its tags, never again
    assert [info.id for info in direct.find(SLURM_OWNER, "a1")] in ([made.id], [])
    assert len(fake.jobs.all()) == 1


def test_a_host_that_stalled_is_asked_again_and_its_late_answer_is_no_other_s(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    here, there = socket.socketpair()
    stalled, asked = threading.Event(), []

    def host(request: Mapping[str, Any]) -> dict[str, Any]:
        asked.append(request["what"])
        if request["what"] == "first":
            stalled.wait(30.0)
        return {"answers": request["what"]}

    _relay.serve(here, {"slurm": host})
    monkeypatch.setattr(_relay, "MARGIN", 0.1)
    relay = _relay.Relay(there)
    for what in ("first", "second"):  # it stalls still: nothing is left there to be done later
        with pytest.raises(SchedulerError, match="did not answer") as said:
            relay.ask("slurm", {"what": what}, 0.1)
        # a job asked for in the second is not there, and may be asked for again
        assert isinstance(said.value, NotSubmittedError) == (what == "second")
    stalled.set()
    assert relay.ask("slurm", {"what": "third"}, 10.0)["answers"] == "third"
    assert asked == ["first", "third"]
    there.close()


def test_an_answer_read_as_k4opt_was_interrupted_is_not_waited_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    here, there = socket.socketpair()
    _relay.serve(here, {"slurm": lambda request: {"answers": request["what"]}})
    relay, loads = _relay.Relay(there), json.loads

    def interrupted(line: bytes) -> Any:
        if threading.current_thread() is threading.main_thread():
            raise KeyboardInterrupt
        return loads(line)

    with monkeypatch.context() as patch:
        patch.setattr(json, "loads", interrupted)
        with pytest.raises(KeyboardInterrupt):
            relay.ask("slurm", {"what": "first"}, 10.0)
    monkeypatch.setattr(_relay, "MARGIN", 0.1)
    assert relay.ask("slurm", {"what": "remove"}, 5.0)["answers"] == "remove"
    there.close()


def test_answers_are_matched_to_their_request(tmp_path: Path) -> None:
    here, there = socket.socketpair()
    relay = _relay.Relay(there)

    def answer() -> None:
        line = here.recv(65536)
        number = json.loads(line)["id"]
        here.sendall(json.dumps({"id": number - 1, "code": 9}).encode() + b"\n")
        here.sendall(json.dumps({"id": number, "code": 0}).encode() + b"\n")

    threading.Thread(target=answer).start()
    assert relay.ask("slurm", {}, 5.0)["code"] == 0
    here.close()
    there.close()


def test_the_relay_goes_through_a_start_again_and_to_nothing_a_study_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    here, there = socket.socketpair()
    descriptor = there.detach()  # the relay's own, as an inherited one is
    os.set_inheritable(descriptor, True)
    monkeypatch.setenv(_relay.RELAY, str(descriptor))
    monkeypatch.setattr(_relay, "_CURRENT", [])
    monkeypatch.setattr(_relay, "_CLAIMED", [])
    watched: list[int] = []
    monkeypatch.setattr(_relay, "_watch", watched.append)  # this process is pytest's
    assert f"{_relay.RELAY}={descriptor}" in _restart.kept()
    assert _relay.RELAY not in compared_variables()
    relay = _relay.current()
    assert relay is not None
    _relay.claim()
    assert _relay.RELAY not in os.environ
    assert not os.get_inheritable(descriptor)
    assert _relay.current() is relay
    assert eventually(lambda: len(watched) == 1)  # it stops once the host is gone
    assert watched[0] != descriptor  # a descriptor of its own: closing the relay's leaves it
    os.close(watched[0])
    relay._connection.close()
    here.close()


def test_a_relay_that_a_setup_closed_is_said_to_be_so(monkeypatch: pytest.MonkeyPatch) -> None:
    read, write = os.pipe()
    monkeypatch.setenv(_relay.RELAY, str(read))
    monkeypatch.setattr(_relay, "_CURRENT", [])
    with pytest.raises(SchedulerError, match="may have closed it"):
        _relay.current()
    os.close(read)
    os.close(write)


def test_the_host_runs_the_slurm_of_the_profile_and_of_the_jobs_a_study_left() -> None:
    profile = Profile("p", "slurm", settings={"commands": Path("/site/bin")})
    left = [{"kind": "slurm", "commands": "/old/bin"}, {"kind": "htcondor", "commands": "/x"}]
    assert _entry.commands_of(profile, left) == {None, "/site/bin", "/old/bin"}


# --- a study's jobs in a container


RUNTIME = textwrap.dedent("""\
    #!/bin/sh
    # a container that runs what follows it, and says it did
    echo "$1" >> {log}
    exec "$@"
    """)


def test_each_job_runs_its_launcher_in_the_container_and_the_coordinator_none(
    tmp_path: Path,
    problem: Path,
    fake: FakeSlurm,
    sessions: list[Any],
    monkeypatch: pytest.MonkeyPatch,
    relayed: tuple[socket.socket, list[str]],
) -> None:
    monkeypatch.setattr(_mounts, "local_paths", lambda paths, mountinfo=None: [])
    stack.install(monkeypatch, gamma={"hits": [[1, 2], [3], [4, 5, 6]]})
    probe(monkeypatch)
    log = tmp_path / "runtime.log"
    runtime = tmp_path / "runtime"
    runtime.write_text(RUNTIME.format(log=log))
    runtime.chmod(0o755)
    here = evaluated(local(problem, sessions), {RADIUS: 450.0}, tmp_path / "here")
    session = on_slurm(problem, fake, sessions, container=(str(runtime),))
    with session.owned(None, OWNER, read=[problem.parent], write=tmp_path):
        there = evaluated(session, {RADIUS: 450.0}, tmp_path / "there")
    assert there.candidate.status == "valid", there.candidate.message
    assert scientific(verified(here)) == scientific(verified(there))
    submitted = [call for call in fake.calls("sbatch") if "--parsable" in call["args"]]
    launched = log.read_text().splitlines()
    assert len(launched) == len(submitted)  # the preflight and every task: each in it, once
    assert set(launched) == {"/usr/bin/python3"}
    assert {job.state for job in fake.jobs.all()} == {JobState.ENDED}


def test_a_batch_on_a_profile_with_a_container_gives_it_to_its_jobs(tmp_path: Path) -> None:
    from k4opt.execution.profiles import batch_of

    profile = Profile(
        "p",
        "slurm",
        jobs=2,
        environment=("true",),
        settings={"directory": tmp_path},
        runtime=60,
        container=("/usr/bin/apptainer", "exec", "i.sif"),
    )
    made = batch_of(profile, 2)
    assert isinstance(made, Batch)
    assert made.container == ("/usr/bin/apptainer", "exec", "i.sif")


def test_a_k4opt_in_a_container_stops_once_the_host_is_gone(tmp_path: Path) -> None:
    """As a terminal's Ctrl-C stops it: the host killed outright tells it nothing."""
    here, there = socket.socketpair()
    stopped = tmp_path / "stopped"
    code = textwrap.dedent(f"""\
        import signal, sys, time
        from k4opt.execution.batch import _relay
        def stop(signum, frame):
            open({str(stopped)!r}, "w").close()
            sys.exit(0)
        signal.signal(signal.SIGTERM, stop)
        _relay.claim()
        print("ready", flush=True)
        time.sleep(60)
        """)
    env = {**os.environ, _relay.RELAY: str(there.fileno())}
    env["PYTHONPATH"] = os.pathsep.join([str(Path(_relay.__file__).parents[3]), *sys.path[1:]])
    inside = subprocess.Popen(
        [sys.executable, "-c", code], env=env, pass_fds=(there.fileno(),), stdout=subprocess.PIPE
    )
    there.close()
    assert inside.stdout is not None and inside.stdout.readline() == b"ready\n"
    time.sleep(0.3)
    assert inside.poll() is None  # the host is there: it runs on
    here.close()  # as the host's end goes with the host
    assert inside.wait(timeout=10) == 0
    inside.stdout.close()
    assert stopped.exists()


# --- what the review of #224 found


def test_the_relay_s_commands_keep_their_exit_status_while_the_container_is_supervised(
    tmp_path: Path,
) -> None:
    """The host adopts what the container leaves, through a reaper of its own: never the status
    of the commands it runs for the container (an squeue that failed read as one that found no
    job)."""
    code = textwrap.dedent("""\
        import sys, threading, time
        from k4opt.execution._supervise import supervise
        from k4opt.execution.batch.slurm import run_command
        got = []
        def relay():
            time.sleep(0.3)
            for _ in range(12):  # each closes its output first: both would wait for it
                command = ["-c", "exec >&- 2>&-; sleep 0.13; exit 17"]
                got.append(run_command("squeue", "/bin/sh", command, {"PATH": "/bin"}, 10)[0])
        threading.Thread(target=relay, daemon=True).start()
        status = supervise(["/bin/sh", "-c", "sleep 4"], sys.stderr)
        print(status, sorted(set(got)), len(got))
        """)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(REPO), *sys.path[1:]])}
    done = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60
    )
    assert done.stdout.split(maxsplit=1) == ["0", "[17] 12\n"], done.stderr


def test_jobs_are_looked_for_as_the_account_slurm_knows_on_the_host(
    tmp_path: Path,
    fake: FakeSlurm,
    relayed: tuple[socket.socket, list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A container has its own account database: the same user id may name another account."""
    real = slurm._own_user

    def own_user() -> str:
        if threading.current_thread().name != "k4opt-relay":
            return "the-container-s-name"
        return real()

    monkeypatch.setattr(slurm, "_own_user", own_user)
    jobs = manager(fake, tmp_path)
    assert jobs.where["user"] == fake.user
    job = jobs.submit(request("a1", ("/bin/sh", "-c", "sleep 30")))
    assert [info.id for info in jobs.find(SLURM_OWNER)] == [job]
    jobs.remove([job])


def test_what_slurm_checks_before_submitting_it_reads_where_its_jobs_are(
    tmp_path: Path, fake: FakeSlurm, relayed: tuple[socket.socket, list[str]]
) -> None:
    """Not in this process's /tmp, which a container may have of its own."""
    jobs = manager(fake, tmp_path)
    jobs.admits(4 * 10**9)
    (checked,) = [call for call in fake.calls("sbatch") if "--test-only" in call["args"]]
    script = next(arg for arg in checked["args"] if arg.endswith(".sh"))
    assert Path(script).parent == tmp_path / "ops"


def _container(tmp_path: Path, body: str) -> tuple[str, ...]:
    runtime = tmp_path / "runtime"
    runtime.write_text(f"#!{sys.executable}\nimport os, sys\n{body}\n")
    runtime.chmod(0o755)
    return (str(runtime),)


def test_a_container_that_drops_what_k4opt_passes_is_said_before_any_slurm_study(
    tmp_path: Path,
) -> None:
    """``setup.sh --container`` runs it: the relay's socket through the launcher and the recipe."""
    from k4opt.software.recipe import Recipe

    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "python").symlink_to(sys.executable)
    recipe = Recipe(
        (
            f"export PATH={bin_}:$PATH",
            f"export LD_LIBRARY_PATH={os.environ.get('LD_LIBRARY_PATH', '')}",
        )
    ).write(tmp_path / "entry")
    keeps = _container(tmp_path, "os.execv(sys.argv[1], sys.argv[1:])")
    _entry.check_relay(keeps, recipe, tmp_path)
    drops = _container(
        tmp_path,
        "os.closerange(3, 1024)\nos.execv(sys.argv[1], sys.argv[1:])",
    )
    with pytest.raises(RunError, match="does not pass on what k4opt gives it"):
        _entry.check_relay(drops, recipe, tmp_path)


def test_setup_says_that_a_container_without_strace_keeps_others_from_reusing(
    tmp_path: Path,
) -> None:
    from k4opt.software.recipe import Recipe

    through = _container(tmp_path, "os.execv(sys.argv[1], sys.argv[1:])")

    def said(name: str, strace: str | None) -> str | None:
        bin_ = tmp_path / name
        bin_.mkdir()
        (bin_ / "python3").symlink_to(sys.executable)
        (bin_ / "true").symlink_to("/usr/bin/true")
        if strace is not None:
            (bin_ / "strace").write_text(f"#!/bin/sh\n{strace}\n")
            (bin_ / "strace").chmod(0o755)
        packages = os.pathsep.join(path for path in sys.path if path)
        recipe = Recipe(
            (
                "echo Key4hep is set up",
                f"export PATH={bin_}",
                f"export PYTHONPATH={packages}",
                f"export LD_LIBRARY_PATH={os.environ.get('LD_LIBRARY_PATH', '')}",
            )
        ).write(tmp_path / "entry")
        return _entry.unobserved(through, recipe, tmp_path)

    none = said("none", None)
    assert none is not None and "strace is not installed" in none and _entry.IMAGE in none
    assert "other studies cannot reuse the simulations" in none
    assert "needs --observe libraries (or none)" in none  # refused otherwise: no promise it runs
    forbidden = said("forbidden", "echo not permitted >&2; exit 1")
    assert forbidden is not None and "not permitted" in forbidden and _entry.IMAGE not in forbidden
    # -o FILE is the directory the traces go to
    works = 'while [ "$1" != -o ]; do shift; done; echo > "$2.1"'
    assert said("works", works) is None


@pytest.mark.parametrize("unobserved", [None, "no strace"])
@pytest.mark.parametrize("unrelayed", [None, "no socket"])
def test_setup_says_all_a_study_goes_without_in_the_container(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, unobserved: str | None, unrelayed: str | None
) -> None:
    def check_relay(*given: object) -> None:
        if unrelayed is not None:
            raise RunError(unrelayed)

    made = tmp_path / "payload"
    made.mkdir()
    monkeypatch.setattr(_entry, "payload", lambda: made)
    monkeypatch.setattr(_entry, "check_container", lambda *given: [])
    monkeypatch.setattr(_entry, "unobserved", lambda *given: unobserved)
    monkeypatch.setattr(_entry, "check_relay", check_relay)
    passes = str(_container(tmp_path, "sys.exit(0)")[0])
    expected = [why for why in (unobserved, unrelayed) if why is not None]
    assert _entry.try_container(passes) == expected


@pytest.mark.parametrize(
    ("body", "why"),
    [
        ("sys.exit('no image here')", "no image here"),
        ("sys.exit(3)", "it ended with status 3"),
        ("print('Key4hep is set up')", "it ended with status 0"),
        ("import time; time.sleep(60)", "it did not answer within"),
    ],
)
def test_a_check_of_strace_that_did_not_run_is_no_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str, why: str
) -> None:
    from k4opt.software.recipe import Recipe

    if "sleep" in body:
        monkeypatch.setattr(_entry, "START_WAIT", 1.0)
    recipe = Recipe(("true",)).write(tmp_path / "entry")
    said = _entry.unobserved(_container(tmp_path, body), recipe, tmp_path)
    assert said is not None and "could not be checked" in said and why in said


# --- what the second review of #224 found


def test_the_check_of_the_relay_neither_hangs_on_what_a_container_says_nor_on_one_that_hangs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.software.recipe import Recipe

    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "python").symlink_to(sys.executable)
    recipe = Recipe(
        (
            f"export PATH={bin_}:$PATH",
            f"export LD_LIBRARY_PATH={os.environ.get('LD_LIBRARY_PATH', '')}",
        )
    ).write(tmp_path / "entry")
    chatty = _container(  # more than a pipe holds, before anything else
        tmp_path, "sys.stderr.write('runtime says ' * 100000)\nos.execv(sys.argv[1], sys.argv[1:])"
    )
    _entry.check_relay(chatty, recipe, tmp_path)
    stuck = _container(tmp_path, "import time\ntime.sleep(60)")
    started = time.monotonic()
    with monkeypatch.context() as patch:
        patch.setattr(_entry, "START_WAIT", 1.0)
        with pytest.raises(RunError, match="did not end within"):
            _entry.check_relay(stuck, recipe, tmp_path)
    assert time.monotonic() - started < 15
    # the socket arrived, but the container then failed, or did not end: no pass either
    run = (
        "pid = os.fork()\n"
        "if pid == 0:\n"
        "    os.execv(sys.argv[1], sys.argv[1:])\n"
        "os.waitpid(pid, 0)\n"
    )
    failed = _container(tmp_path, run + "sys.exit(3)")
    with pytest.raises(RunError, match="ended with status 3"):
        _entry.check_relay(failed, recipe, tmp_path)
    lingers = _container(tmp_path, run + "import time\ntime.sleep(60)")
    with monkeypatch.context() as patch:
        patch.setattr(_entry, "START_WAIT", 1.0)
        with pytest.raises(RunError, match="did not end within"):
            _entry.check_relay(lingers, recipe, tmp_path)


def test_a_signal_while_the_reaper_starts_reaches_the_container(tmp_path: Path) -> None:
    code = textwrap.dedent("""\
        import os, signal, subprocess, sys
        from k4opt.execution import _supervise
        real = subprocess.Popen
        def starting(*args, **kwargs):  # told to stop as it starts the reaper
            os.kill(os.getpid(), signal.SIGTERM)
            return real(*args, **kwargs)
        _supervise.subprocess.Popen = starting
        sys.exit(_supervise.supervise(["/bin/sh", "-c", "sleep 30"], sys.stderr))
        """)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(REPO), *sys.path[1:]])}
    started = time.monotonic()
    done = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 128 + signal.SIGTERM, done.stderr
    assert time.monotonic() - started < 20
    assert "NameError" not in done.stderr


def test_the_entered_k4opt_uses_the_paths_the_host_resolved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Where HOME and the working directory are others in the container."""
    from k4opt.execution.profiles import load_profiles

    path = tmp_path / "profiles.yaml"
    path.write_text(
        "schema_version: k4opt.profiles/v1alpha1\nprofiles:\n"
        "  hpc: {backend: slurm, container: sh, slurm: {commands: ~/bin, directory: jobs}}\n"
    )
    monkeypatch.setenv("HOME", str(tmp_path / "host"))
    monkeypatch.chdir(tmp_path)
    profile = load_profiles(path)["hpc"]
    entry = _entry.write_entry(profile, ("/bin/sh",), None, tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "inside"))
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")
    taken = _entry.taken({_entry.ENTRY: str(entry)})
    assert taken is not None and taken.profile.settings is not None
    assert taken.profile.settings["commands"] == tmp_path / "host" / "bin"
    assert taken.profile.settings["directory"] == tmp_path / "jobs"
    assert _entry.commands_of(taken.profile, []) == _entry.commands_of(profile, [])


# --- what the third review of #224 found


def test_the_host_going_is_watched_on_a_descriptor_no_other_file_can_take(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A request that went unanswered closes the relay's socket: its number may be reused."""
    here, there = socket.socketpair()
    descriptor = there.detach()
    monkeypatch.setenv(_relay.RELAY, str(descriptor))
    monkeypatch.setattr(_relay, "_CURRENT", [])
    monkeypatch.setattr(_relay, "_CLAIMED", [])
    stopped: list[int] = []
    monkeypatch.setattr(os, "kill", lambda pid, signum: stopped.append(signum))
    _relay.claim()
    relay = _relay.current()
    assert relay is not None
    relay._connection.close()  # as ask() does when it gave up
    reused, peer = socket.socketpair()  # likely under the number the relay's had
    peer.close()
    time.sleep(0.3)
    assert stopped == []  # what hung up is another file
    here.close()  # the host goes
    assert eventually(lambda: stopped == [signal.SIGTERM])
    reused.close()
    _relay.claim()  # once only: no second watch
    assert stopped == [signal.SIGTERM]


def test_a_study_run_here_keeps_its_relay_to_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A study on this machine in a container, with a relay (to remove a killed study's jobs)."""
    from k4opt.execution import _placement, _restart, _where
    from k4opt.execution.cli import placed

    here, there = socket.socketpair()
    descriptor = there.detach()
    os.set_inheritable(descriptor, True)
    monkeypatch.setenv(_relay.RELAY, str(descriptor))
    monkeypatch.setattr(_relay, "_CURRENT", [])
    monkeypatch.setattr(_relay, "_CLAIMED", [])
    monkeypatch.setattr(_relay, "_watch", lambda descriptor: None)
    study = tmp_path / "study.yaml"
    study.write_text("a study\n")
    profile = replace(_placement.here(2), environment=("true",), container=("/bin/sh",))
    launch = _placement.write_launch(launch_of(profile, None), tmp_path)
    monkeypatch.setattr(_where, "_CONTAINER", [()])
    monkeypatch.setenv(_placement.LAUNCH, str(launch))
    monkeypatch.setenv(_restart.UNDER, profile.recipe.sha256)
    import argparse

    args = argparse.Namespace(
        study=str(study), on="p", workers=None, jobs=None, runtime=None, memory=None
    )
    args.output, args.resume = str(tmp_path / "runs" / "s"), True
    assert placed(args, "inline") == 2
    assert _relay.RELAY not in os.environ
    assert not os.get_inheritable(descriptor)
    relay = _relay.current()
    assert relay is not None
    relay._connection.close()
    here.close()


def test_what_slurm_checks_first_reads_the_directory_settled_for_the_jobs(
    tmp_path: Path, fake: FakeSlurm, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not the one a home of the container's own would give: the one the jobs will have."""
    import argparse

    from k4opt.execution import cli

    monkeypatch.setattr(_mounts, "local_paths", lambda paths, mountinfo=None: [])
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PATH", f"{fake.bin}:{os.environ['PATH']}")
    monkeypatch.setenv("KEY4HEP_STACK", "/cvmfs/stack/setup.sh")
    profiles = tmp_path / "profiles.yaml"
    profiles.write_text(
        "schema_version: k4opt.profiles/v1alpha1\nprofiles:\n"
        "  hpc: {backend: slurm, jobs: 2, runtime: 1h, resources: {memory: 4GB}}\n"
    )
    monkeypatch.setenv("K4OPT_PROFILES", str(profiles))
    asked: list[Any] = []

    class CheckedError(Exception):
        pass

    def admitted(profile: Any) -> None:
        asked.append(dict(profile.settings))
        raise CheckedError

    monkeypatch.setattr(cli, "_admitted", admitted)
    study = tmp_path / "study.yaml"
    study.write_text("a study\n")
    args = argparse.Namespace(
        study=str(study), on="hpc", workers=None, jobs=None, runtime=None, memory=None
    )
    args.output = str(tmp_path / "runs" / "s")
    with pytest.raises(CheckedError):
        cli.placed(args, "inline")
    assert asked[0]["directory"] == tmp_path / "home" / ".cache" / "k4opt" / "slurm"


@pytest.mark.copies
def test_a_resume_in_a_container_leaves_the_tickets_to_the_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import argparse

    from k4opt.execution import _placement, _restart, _snapshot, _where
    from k4opt.execution import cli as execution_cli
    from k4opt.terminal import Steps

    profile = Profile(
        "batch",
        "slurm",
        jobs=1,
        environment=("true",),
        settings={"directory": Path("/afs/cern.ch/user/s/someone/ops")},
        runtime=3600,
    )
    output = tmp_path / "s"
    output.mkdir()
    (tmp_path / "helper.py").touch()
    code = _snapshot.make("workspace", {"helper.py": tmp_path / "helper.py"}, tmp_path / "copies")
    copy = _placement.Copied(tmp_path / "copies", code.name, (), tmp_path / "gone", {})
    (output / "launch.json").write_text(json.dumps(launch_of(profile, 1, copy)))
    _where.contained(("/usr/bin/apptainer",))
    asked: list[bool] = []
    monkeypatch.setattr(_placement, "ensure_credentials", lambda afs: asked.append(afs))
    monkeypatch.setattr(_placement, "write_launch", lambda launch, directory: tmp_path / "l")
    monkeypatch.setattr(execution_cli, "_started", lambda *args: None)
    monkeypatch.setattr(_restart, "restart", lambda *args: None)
    study = tmp_path / "study.yaml"
    study.write_text("a study\n")
    args = argparse.Namespace(command="optimize", study=str(study), output=str(output), resume=True)
    try:
        execution_cli._started_here(args, 2, sys.stderr, Steps(sys.stderr))
    finally:
        _where.contained(())
    assert asked == []


def test_a_container_being_checked_is_stopped_with_the_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ctrl-C reaches k4opt, not the container, which runs in a session of its own."""
    from k4opt.software.recipe import Recipe

    recipe = Recipe(("true",)).write(tmp_path / "entry")
    pid = tmp_path / "pid"
    sleeps = _container(
        tmp_path, f"open({str(pid)!r}, 'w').write(str(os.getpid()))\nimport time\ntime.sleep(60)"
    )

    def interrupt(signum: int, frame: object) -> None:
        raise KeyboardInterrupt

    before = signal.signal(signal.SIGALRM, interrupt)
    signal.alarm(2)
    try:
        with pytest.raises(KeyboardInterrupt):
            _entry.check_relay(sleeps, recipe, tmp_path)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, before)
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid.read_text()), 0)


# --- HTCondor in a container


def _python(tmp_path: Path, name: str, status: int) -> str:
    path = tmp_path / name
    path.write_text(f"#!/bin/sh\nexit {status}\n")
    path.chmod(0o755)
    return str(path)


def test_the_python_with_htcondor_s_bindings_is_found_on_the_machine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not assumed to be the system's: the first of k4opt's own, the first on PATH and the
    system's that has them (exit 3: none), once."""
    from k4opt.execution import _placement

    without, with_ = _python(tmp_path, "without", 3), _python(tmp_path, "with", 0)
    monkeypatch.setattr(_placement, "_BINDINGS", [])
    monkeypatch.setattr(_placement, "candidates", lambda: [without, with_])
    assert _placement.bindings_python() == with_
    monkeypatch.setattr(_placement, "candidates", lambda: [without])
    assert _placement.bindings_python() == with_  # looked for once
    monkeypatch.setattr(_placement, "_BINDINGS", [])
    assert _placement.bindings_python() is None
    # one whose bindings cannot read the configuration is the one: its check says why
    unconfigured = _python(tmp_path, "unconfigured", 1)
    monkeypatch.setattr(_placement, "_BINDINGS", [])
    monkeypatch.setattr(_placement, "candidates", lambda: [without, unconfigured])
    assert _placement.bindings_python() == unconfigured
    # the k4opt a shell started again under its software's recipe, whose PATH and Python have
    # no bindings: the one the shell found is looked for first, and passed on again
    from k4opt.execution.batch import htcondor

    monkeypatch.setattr(_placement, "_BINDINGS", [])
    monkeypatch.setenv(_placement.FOUND_PYTHON, with_)
    monkeypatch.setattr(_placement, "candidates", lambda: [without])
    assert _placement.bindings_python() == with_
    assert htcondor._client()[_placement.FOUND_PYTHON] == with_
    assert f"{_placement.FOUND_PYTHON}={with_}" in _restart.kept()
    monkeypatch.setattr(_placement, "_BINDINGS", [])  # started again, and not looked for
    assert htcondor._client()[_placement.FOUND_PYTHON] == with_


def test_a_machine_without_htcondor_s_bindings_says_what_to_do(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.execution import _placement
    from k4opt.execution.batch import htcondor

    monkeypatch.setattr(_placement, "_BINDINGS", [None])
    with pytest.raises(RunError, match=r"name the Python that has them in a profile"):
        htcondor._check({}, None, None)


def test_the_htcondor_helper_of_a_k4opt_in_a_container_runs_on_the_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With a Python the host found, which the manager in the container learns and records."""
    from k4opt.execution import _placement
    from k4opt.execution.batch import htcondor
    from k4opt.execution.batch.htcondor import HTCondorJobs, HTCondorSettings

    helper = tmp_path / "helper-python"
    helper.write_text(
        "#!/bin/bash\n"
        'echo \'{"ok": {"schedd": "bigbird99"}}\'\n'
        'while read line; do echo "{\\"ok\\": [\\"$(id -un)\\"]}"; done\n'
    )
    helper.chmod(0o755)
    monkeypatch.setattr(_placement, "_BINDINGS", [str(helper)])
    here, there = socket.socketpair()
    _relay.serve(here, {"htcondor": lambda asked: htcondor.answer(asked, {None}, tmp_path)})
    monkeypatch.setattr(_relay, "_CURRENT", [_relay.Relay(there)])
    try:
        jobs = HTCondorJobs(HTCondorSettings(tmp_path / "inside"))
        assert "python" not in jobs.where  # not looked for in the container
        assert jobs._call("query", {}) == [htcondor._own_user()]
        assert jobs.where["python"] == str(helper)
        assert jobs.where["schedd"] == "bigbird99"
        refused = HTCondorJobs(HTCondorSettings(tmp_path / "inside", python="/elsewhere/python"))
        with pytest.raises(SchedulerError, match="no Python that the profile or the study named"):
            refused._call("query", {})
    finally:
        monkeypatch.setattr(_relay, "_CURRENT", [None])
        there.close()
        for kept in htcondor._HELPERS.values():
            kept.close()
        htcondor._HELPERS.clear()


def test_htcondor_jobs_in_a_container_ask_for_the_architecture_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The container brings its system: the machine's major version is no longer the jobs'."""
    import platform

    from k4opt.execution.batch import htcondor

    monkeypatch.setattr(platform, "machine", lambda: "x86_64")  # on any machine the tests run on
    monkeypatch.setattr(_relay, "_CURRENT", [None])
    native = htcondor.platform_requirement()
    monkeypatch.setattr(_relay, "_CURRENT", [object()])
    contained = htcondor.platform_requirement()
    assert contained is not None and "OpSysMajorVer" not in contained
    assert contained.startswith("(Arch == ")
    assert native is None or "OpSysMajorVer" in native


# --- what the review of #225 found: one manager, by what was configured, across calls


def _helper(tmp_path: Path, starts: Path, hang: Path | None = None) -> str:
    """A fake helper (the Python that runs it): logs how it was started (its schedd, its pool,
    whether the schedd is the machine's own), reaches ``s1``, answers every request; hangs on
    its first query while ``hang`` exists."""
    path = tmp_path / "helper-python"
    hung = f'[ -e "{hang}" ] && {{ rm -f "{hang}"; sleep 60; }}; ' if hang else ""
    path.write_text(
        "#!/bin/bash\n"
        f'echo "$4" >> "{starts}"\n'
        'echo \'{"ok": {"schedd": "s1"}}\'\n'
        "while read line; do\n"
        '  case "$line" in\n'
        f"    *query*) {hung}echo '{{\"ok\": []}}' ;;\n"
        '    *submit*) echo \'{"ok": {"cluster": 5}}\' ;;\n'
        "    *) echo '{\"ok\": null}' ;;\n"
        "  esac\n"
        "done\n"
    )
    path.chmod(0o755)
    return str(path)


@pytest.fixture
def htcondor_relay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[set[str | None], Path]]:
    """This process as a k4opt in a container whose host runs HTCondor's helper: the Pythons the
    host takes (None: the one found there, a fake helper), and where the helper logs its starts."""
    from k4opt.execution import _placement
    from k4opt.execution.batch import htcondor

    starts = tmp_path / "starts"
    found = _helper(tmp_path, starts)
    monkeypatch.setattr(_placement, "_BINDINGS", [found])
    pythons: set[str | None] = {None}
    here, there = socket.socketpair()
    _relay.serve(here, {"htcondor": lambda asked: htcondor.answer(asked, pythons, tmp_path)})
    monkeypatch.setattr(_relay, "_CURRENT", [_relay.Relay(there)])
    yield pythons, starts
    monkeypatch.setattr(_relay, "_CURRENT", [None])
    there.close()
    for kept in htcondor._HELPERS.values():
        kept.close()
    htcondor._HELPERS.clear()


def _started(starts: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in starts.read_text().splitlines()]


def test_a_manager_in_a_container_keeps_one_helper_on_its_own_schedd_across_calls(
    tmp_path: Path, htcondor_relay: tuple[set[str | None], Path]
) -> None:
    """The Python found on the host and the schedd it reached are learned, and asked again by
    what was configured: the same helper, reaching the machine's own schedd (and its credential
    service) for every call."""
    from k4opt.execution.batch.htcondor import HTCondorJobs, HTCondorSettings

    _, starts = htcondor_relay
    jobs = HTCondorJobs(HTCondorSettings(tmp_path / "inside"))
    assert jobs._call("query", {}) == []
    assert jobs._call("credential", {}) is None
    assert jobs._call("submit", {"description": {}}) == {"cluster": 5}
    assert jobs._call("query", {}) == []
    (started,) = _started(starts)
    assert started["own"] is True and started["schedd"] is None
    assert jobs.where["schedd"] == "s1"
    assert jobs.where["python"] == str(tmp_path / "helper-python")


def test_a_helper_that_timed_out_is_started_again_on_the_schedd_it_reached(
    tmp_path: Path, htcondor_relay: tuple[set[str | None], Path]
) -> None:
    from k4opt.execution.batch.htcondor import HTCondorJobs, HTCondorSettings

    _, starts = htcondor_relay
    hang = tmp_path / "hang"
    hang.touch()
    _helper(tmp_path, starts, hang)
    jobs = HTCondorJobs(HTCondorSettings(tmp_path / "inside", timeout=1.0))
    with pytest.raises(SchedulerError, match="did not answer within 1 s"):
        jobs._call("query", {})
    assert jobs._call("query", {}) == []
    first, again = _started(starts)
    assert (first["schedd"], first["own"]) == (None, True)
    assert (again["schedd"], again["own"]) == ("s1", True)  # as a helper here is started again


def test_the_jobs_a_study_left_are_looked_for_through_the_relay_as_where_says(
    tmp_path: Path, htcondor_relay: tuple[set[str | None], Path]
) -> None:
    """A resume reaches the schedd and the Python its study recorded, over several calls."""
    from k4opt.execution.batch import htcondor

    pythons, starts = htcondor_relay
    recorded = str(tmp_path / "helper-python")
    where = {"kind": "htcondor", "user": htcondor._own_user(), "python": recorded, "schedd": "s1"}
    pythons |= _entry.pythons_of(Profile("p", "local"), [where])
    jobs = htcondor._from_where(where)
    assert jobs.find("someone") == []  # the queue, then the history
    assert jobs.find("someone") == []
    (started,) = _started(starts)
    assert started["schedd"] == "s1"


def test_a_python_whose_bindings_are_broken_gives_way_to_one_whose_bindings_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.execution import _placement

    broken, working = _python(tmp_path, "broken", 1), _python(tmp_path, "working", 0)
    missing = _python(tmp_path, "missing", 3)
    monkeypatch.setattr(_placement, "_BINDINGS", [])
    monkeypatch.setattr(_placement, "candidates", lambda: [broken, missing, working])
    assert _placement.bindings_python() == working
    monkeypatch.setattr(_placement, "_BINDINGS", [])
    monkeypatch.setattr(_placement, "candidates", lambda: [missing, broken])
    assert _placement.bindings_python() == broken  # none works: the one whose check says why


def test_the_helpers_end_with_the_container_even_while_a_call_hangs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A call to a schedd that does not answer holds no exit: its helper is killed instead."""
    import subprocess
    import threading
    import time

    from k4opt.execution.batch import htcondor

    helper = subprocess.Popen(["sleep", "60"], start_new_session=True)
    hung = type("Hung", (), {"_helper": helper, "close": lambda self: pytest.fail("waited")})()
    monkeypatch.setattr(htcondor, "_HELPERS", {("p", "d", None, None, 60.0): hung})
    monkeypatch.setattr(htcondor, "CLOSE_WAIT", 0.2)
    calling, done = threading.Event(), threading.Event()

    def call() -> None:  # as answer() holds the lock through a call
        with htcondor._HELPERS_LOCK:
            calling.set()
            done.wait(10)

    holder = threading.Thread(target=call, daemon=True)
    holder.start()
    assert calling.wait(5)
    started = time.monotonic()
    try:
        htcondor.closed_helpers()
        assert time.monotonic() - started < 5
        assert helper.wait(5) == -9  # killed
        assert list(htcondor._HELPERS.values()) == [hung]  # left to the call that uses it
    finally:
        done.set()
        holder.join(5)  # the lock is free again for the tests that follow
        if helper.poll() is None:
            helper.kill()
            helper.wait()


def test_a_failed_call_through_the_relay_keeps_the_schedd_it_reached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A first submit that times out after the helper reached its schedd: a resume asks there."""
    from k4opt.execution.batch import htcondor

    answers = iter(
        [{"user": "me"}, {"failed": "no answer in time", "schedd": "bigbird99", "python": "/p"}]
    )

    class Relay:
        def ask(self, client: str, request: Mapping[str, Any], timeout: float) -> dict[str, Any]:
            return next(answers)

    monkeypatch.setattr(_relay, "_CURRENT", [Relay()])
    jobs = htcondor.HTCondorJobs(htcondor.HTCondorSettings(tmp_path), "s")
    with pytest.raises(SchedulerError, match="no answer in time"):
        jobs._call("submit", {})
    assert (jobs._schedd, jobs._python) == ("bigbird99", "/p")


def test_a_python_that_is_no_text_is_refused_by_the_host(tmp_path: Path) -> None:
    from k4opt.execution.batch import htcondor

    asked = {"op": "query", "request": {}, "helper": {"python": ["x"], "timeout": 1}}
    said = htcondor.answer(asked, {None}, tmp_path)
    assert "is no Python that the profile or the study named" in said["error"]


def test_what_the_container_asks_cannot_change_the_op_the_host_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.execution.batch import htcondor

    jobs = htcondor.HTCondorJobs(
        htcondor.HTCondorSettings(tmp_path, python=sys.executable), "s", here=True
    )
    sent: list[bytes] = []
    monkeypatch.setattr(jobs, "_started", lambda deadline: None)
    monkeypatch.setattr(jobs, "_send", lambda data, deadline: sent.append(data))
    monkeypatch.setattr(jobs, "_answer", lambda deadline: {"ok": []})
    jobs._call("query", {"op": "remove", "constraint": "true"})
    assert json.loads(sent[0])["op"] == "query"


def test_jobs_that_run_for_days_with_nothing_submitted_are_given_new_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The credential service is given the study's ticket, made new, as the jobs are looked at."""
    from k4opt.execution.batch import htcondor

    jobs = htcondor.HTCondorJobs(
        htcondor.HTCondorSettings(tmp_path, python=sys.executable), "s", here=True
    )
    asked: list[str] = []

    def call(op: str, request: Mapping[str, Any]) -> Any:
        asked.append(op)
        return [] if op in ("query", "history") else None

    monkeypatch.setattr(jobs, "_call", call)
    jobs.query(["1.0"])
    jobs.query(["1.0"])
    assert asked.count("credential") == 1  # at most hourly
    jobs._credential -= 3601  # an hour later, nothing submitted since
    jobs.query(["1.0"])
    assert asked.count("credential") == 2


def test_a_credential_service_out_of_reach_does_not_keep_the_jobs_from_being_looked_at(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from k4opt.execution.batch import htcondor

    jobs = htcondor.HTCondorJobs(
        htcondor.HTCondorSettings(tmp_path, python=sys.executable), "s", here=True
    )
    asked: list[str] = []

    def call(op: str, request: Mapping[str, Any]) -> Any:
        asked.append(op)
        if op == "credential":
            raise SchedulerError("the credd does not answer")
        return [] if op in ("query", "history") else None

    monkeypatch.setattr(jobs, "_call", call)
    assert jobs.query(["1.0"]) == {}  # looked at all the same
    assert jobs.query(["1.0"]) == {}
    assert asked.count("credential") == 1  # not at every look: again some minutes later
    assert capsys.readouterr().err.count("credential service was not given") == 1
    # no job is submitted without it, the minutes after a failed look included
    with pytest.raises(SchedulerError, match="credd does not answer"):
        jobs._given_credential(required=True)
    assert asked.count("credential") == 2
    jobs._credential_retry -= htcondor.CREDENTIAL_RETRY  # ten minutes later
    jobs.query(["1.0"])
    assert asked.count("credential") == 3
    assert "credential service" not in capsys.readouterr().err  # said once


def test_a_new_ticket_is_given_to_the_credential_service_within_the_hour(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One with fifteen minutes left was given; the user's kinit since is given at once."""
    from k4opt.execution.batch import htcondor

    cache = tmp_path / "krb5cc"
    cache.write_bytes(b"a ticket that ends soon")
    monkeypatch.setenv("KRB5CCNAME", f"FILE:{cache}")
    jobs = htcondor.HTCondorJobs(
        htcondor.HTCondorSettings(tmp_path, python=sys.executable), "s", here=True
    )
    asked: list[str] = []
    monkeypatch.setattr(jobs, "_call", lambda op, request: asked.append(op))
    jobs._given_credential(required=True)
    jobs._given_credential(required=True)
    assert asked == ["credential"]  # the same ticket: within the hour, not again
    cache.write_bytes(b"a new ticket, made by kinit")
    jobs._given_credential(required=True)
    assert asked == ["credential", "credential"]


def test_in_a_container_the_host_says_when_a_credential_is_due(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The container need not see the ticket (no /tmp of the host's): the host does."""
    from k4opt.execution.batch import htcondor

    cache = tmp_path / "krb5cc"
    cache.write_bytes(b"a ticket")
    monkeypatch.setenv("KRB5CCNAME", f"FILE:{cache}")
    given: list[str] = []
    monkeypatch.setattr(htcondor.HTCondorJobs, "_call", lambda self, op, request: given.append(op))
    asked = {
        "op": "credential",
        "request": {"required": False},
        "helper": {"python": None, "timeout": 60},
    }
    monkeypatch.setattr(htcondor, "_HELPERS", {})
    monkeypatch.setattr(htcondor.HTCondorJobs, "__init__", _bare_init(tmp_path))
    for _ in range(3):
        assert htcondor.answer(asked, {None}, tmp_path)["ok"] is None
    assert given == ["credential"]  # once: the same ticket, within the hour
    cache.write_bytes(b"a new ticket, made by kinit")
    htcondor.answer(asked, {None}, tmp_path)
    assert given == ["credential", "credential"]


def _bare_init(directory: Path) -> Any:
    from k4opt.execution.batch import htcondor

    real = htcondor.HTCondorJobs.__init__

    def init(self: Any, settings: Any, name: Any = None, *, here: bool = False) -> None:
        real(self, htcondor.HTCondorSettings(directory, python=sys.executable), name, here=True)

    return init


def test_a_new_ticket_is_given_though_the_last_one_failed_minutes_ago(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.execution.batch import htcondor

    cache = tmp_path / "krb5cc"
    cache.write_bytes(b"a ticket")
    monkeypatch.setenv("KRB5CCNAME", f"FILE:{cache}")
    jobs = htcondor.HTCondorJobs(
        htcondor.HTCondorSettings(tmp_path, python=sys.executable), "s", here=True
    )
    asked: list[str] = []

    def call(op: str, request: Mapping[str, Any]) -> Any:
        asked.append(op)
        if op == "credential" and len(asked) == 1:
            raise SchedulerError("the credd does not answer")

    monkeypatch.setattr(jobs, "_call", call)
    jobs._given_credential(required=False)  # failed: not again for ten minutes ...
    jobs._given_credential(required=False)
    assert asked == ["credential"]
    cache.write_bytes(b"a new ticket, made by kinit")  # ... unless it is another ticket
    jobs._given_credential(required=False)
    assert asked == ["credential", "credential"]
