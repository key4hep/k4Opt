"""Entering what a profile runs on: the software it names (``software:``) and the container it
runs in (``container:``), as the file says them, the recipe and command that enter them, what the
k4opt so started is given and checks, the startup check of the software in a person's words, the
host that stays the container's parent, and what a study copies and records of it. No Key4hep,
no container runtime: a fake one stands in for it."""

from __future__ import annotations

import argparse
import contextlib
import datetime
import hashlib
import io
import json
import os
import shlex
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

import k4opt
from k4opt.execution import (
    _check_entry,
    _entry,
    _placement,
    _restart,
    _snapshot,
    _where,
    profiles,
)
from k4opt.execution._environment import PACKAGES
from k4opt.execution._supervise import supervise
from k4opt.execution.errors import RunError
from k4opt.execution.profiles import (
    PROFILES,
    SCHEMA_VERSION,
    Key4hep,
    Profile,
    ProfileError,
    load_profiles,
    profile_from_entry,
)
from k4opt.software.errors import SoftwareError
from k4opt.software.identity import compared_variables
from k4opt.software.recipe import RECIPE_FAILED, Recipe, launcher
from tests.support.batch import launch_of
from tests.support.stack import eventually

REPO = Path(k4opt.__file__).resolve().parent.parent


def written(tmp_path: Path, profiles: dict[str, Any]) -> Path:
    path = tmp_path / "profiles.yaml"
    path.write_text(yaml.safe_dump({"schema_version": SCHEMA_VERSION, "profiles": profiles}))
    return path


def one(tmp_path: Path, entry: dict[str, Any]) -> Profile:
    return load_profiles(written(tmp_path, {"p": entry}))["p"]


@pytest.fixture(autouse=True)
def no_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(_entry.ENTRY, raising=False)
    monkeypatch.delenv(PROFILES, raising=False)
    _where.contained(())


# --- what a profile says


def test_a_container_is_its_command_as_words_and_runs_the_nightly_unless_told(
    tmp_path: Path,
) -> None:
    profile = one(
        tmp_path,
        {"backend": "local", "container": "apptainer exec -B '/cvmfs,/my data' /images/el9.sif"},
    )
    assert profile.container == ("apptainer", "exec", "-B", "/cvmfs,/my data", "/images/el9.sif")
    assert profile.software == Key4hep("nightly")
    assert profile.entered
    listed = one(tmp_path, {"backend": "local", "container": ["shifter", "--image=x"]})
    assert listed.container == ("shifter", "--image=x")


@pytest.mark.parametrize(
    ("container", "said"),
    [
        ("apptainer exec -B $SCRATCH /i.sif", "without a shell; write the path out"),
        ("~/bin/run-el9", "without a shell; write the path out"),
        ("", "is empty"),
        ([], "is empty"),
        ("apptainer exec 'unclosed", "cannot be split into words"),
    ],
)
def test_a_container_is_run_as_written_never_through_a_shell(
    tmp_path: Path, container: object, said: str
) -> None:
    with pytest.raises(ProfileError, match=said):
        one(tmp_path, {"backend": "local", "container": container})


def test_software_names_an_official_build_or_the_shell_s(tmp_path: Path) -> None:
    def software(value: object) -> Key4hep | None:
        return one(tmp_path, {"backend": "local", "software": value}).software

    assert software({"key4hep": "nightly"}) == Key4hep("nightly")
    assert software({"key4hep": "nightly", "slot": "Fri"}) == Key4hep("nightly", "Fri")
    assert software({"key4hep": "2026-04-08"}) == Key4hep("2026-04-08")
    assert software("current") is None
    # a date as YAML reads one, unquoted
    path = tmp_path / "dated.yaml"
    path.write_text(
        f"schema_version: {SCHEMA_VERSION}\n"
        "profiles:\n  p: {backend: local, software: {key4hep: 2026-04-08}}\n"
    )
    dated = load_profiles(path)["p"]
    assert dated.software == Key4hep("2026-04-08")
    assert dated.given is not None
    assert json.loads(json.dumps(dated.given))["software"] == {"key4hep": "2026-04-08"}
    assert Key4hep("nightly", "Fri").setup.endswith("key4hep/setup.sh -r Fri")
    assert Key4hep("2026-04-08").setup == "source /cvmfs/sw.hsf.org/key4hep/setup.sh -r 2026-04-08"


@pytest.mark.parametrize(
    ("entry", "said"),
    [
        ({"software": {"key4hep": "2026-04-08", "slot": "Fri"}}, "is for the nightly"),
        ({"software": {"key4hep": "nightly", "slot": "Sun"}}, "is one of Mon"),
        ({"software": {"key4hep": "last week"}}, "is 'nightly' or a release's date"),
        ({"software": {"key4hep": "nightly"}, "environment": ["source x"]}, "give one of them"),
        ({"container": "apptainer exec i.sif", "software": "current"}, "which has none in a"),
        ({"jobs": 3}, "a local profile has workers"),
    ],
)
def test_what_a_profile_cannot_mean_is_refused_by_name(
    tmp_path: Path, entry: dict[str, Any], said: str
) -> None:
    with pytest.raises(ProfileError, match=said):
        one(tmp_path, {"backend": "local", **entry})


def test_a_profile_is_entered_only_where_it_names_what_it_runs_on(tmp_path: Path) -> None:
    assert not one(tmp_path, {"backend": "local", "workers": 4}).entered
    assert not one(tmp_path, {"backend": "local", "software": "current"}).entered
    assert one(tmp_path, {"backend": "local", "environment": ["source x"]}).entered
    batch = {"backend": "slurm", "environment": ["source x"]}
    assert not one(tmp_path, batch).entered  # as today: its recipe is the jobs'
    assert one(tmp_path, {"backend": "slurm", "software": {"key4hep": "nightly"}}).entered


def test_the_entered_k4opt_reads_the_profile_as_the_host_did(tmp_path: Path) -> None:
    profile = one(
        tmp_path,
        {
            "backend": "slurm",
            "jobs": 7,
            "software": {"key4hep": "nightly", "slot": "Tue"},
            "slurm": {"account": "m1234", "directory": str(tmp_path / "jobs")},
        },
    )
    told = json.loads(json.dumps(profile.given))
    again = profile_from_entry("p", told, profile.source, ("/usr/bin/shifter", "--image=x"))
    assert again.container == ("/usr/bin/shifter", "--image=x")
    assert again.software == profile.software
    assert again.settings == profile.settings
    assert again.jobs == 7
    built_in = profile_from_entry("slurm", None, "built in", ())
    assert built_in.backend == "slurm"


# --- the recipe and the command that enter


def test_the_bootstrap_is_key4hep_s_own_setup_then_k4opt_s_payload(tmp_path: Path) -> None:
    lines = _entry.bootstrap(Key4hep("nightly", "Fri"), tmp_path / "pay load")
    assert 'source /cvmfs/sw-nightlies.hsf.org/key4hep/setup.sh -r Fri > "$k4opt_said"' in lines[0]
    assert lines[1] == f"export PYTHONPATH='{tmp_path}/pay load'\"${{PYTHONPATH:+:$PYTHONPATH}}\""


def test_without_a_payload_k4opt_says_how_to_make_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_entry, "checkout", lambda: tmp_path)
    with pytest.raises(RunError, match=r"source setup\.sh --host"):
        _entry.payload()
    made = tmp_path / ".k4opt" / "payload-0123456789ab"
    made.mkdir(parents=True)
    (tmp_path / ".k4opt" / "payload").write_text("payload-0123456789ab\n")
    with pytest.raises(RunError, match=r"source setup\.sh --host"):  # not marked: half made
        _entry.payload()
    (made / _entry.MARKER).touch()
    assert _entry.payload() == made


def test_the_recipe_is_the_study_s_own_on_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_entry, "payload", lambda: tmp_path / "payload")
    plain = Profile("p", "local", environment=())
    contained = Profile("p", "local", container=("apptainer",), software=Key4hep("nightly"))
    lines = ("source /stack/setup.sh", "export PYTHONPATH=/snap")
    started = Profile("p", "slurm", environment=lines)
    recorded = {"environment": _placement.keep_environment(started, lambda paths: [])}
    assert _entry.recipe_of(plain, recorded) == (
        "source /stack/setup.sh",
        "export PYTHONPATH=/snap",
    )
    assert _entry.recipe_of(contained, recorded) == _entry.recipe_of(plain, recorded)
    assert _entry.recipe_of(contained, None)[0].count("key4hep/setup.sh") == 1
    own = Profile("p", "local", environment=("source /mine/setup.sh",))
    assert _entry.recipe_of(own, None) == ("source /mine/setup.sh",)


def test_both_batch_systems_are_reached_from_a_container(tmp_path: Path) -> None:
    for kind in ("htcondor", "slurm"):
        profile = Profile("p", kind, container=("apptainer",), software=Key4hep("nightly"))
        assert _entry.reached(profile, []) == {kind}
    local = Profile("p", "local", container=("apptainer",), software=Key4hep("nightly"))
    assert _entry.reached(local, []) == set()  # no relay for a study on this machine alone


def test_the_container_s_program_is_found_here_once(tmp_path: Path) -> None:
    program, *rest = _entry.resolved_container(("sh", "-c"))
    assert os.path.isabs(program)
    assert program.endswith("/sh")
    assert rest == ["-c"]
    with pytest.raises(ProfileError, match="is not found on this machine"):
        _entry.resolved_container(("no-such-runtime-k4opt",))


def test_the_command_crosses_into_the_container_once_and_tells_what_was_resolved(
    tmp_path: Path,
) -> None:
    profile = Profile("p", "local", container=("apptainer", "exec", "i.sif"))
    container = ("/usr/bin/apptainer", "exec", "i.sif")
    file = _entry.write_entry(profile, container, ("/study.yaml", "ab" * 32), tmp_path)
    given = ["run", "/study.yaml", "--on=p"]
    command = _entry.entry_command(
        file, container, ("source /stack/setup.sh",), tmp_path, tmp_path, given, "Key4hep nightly"
    )
    assert command[:3] == ["/usr/bin/apptainer", "exec", "i.sif"]
    assert command.count("/usr/bin/apptainer") == 1
    assert command[3] == "/usr/bin/python3"  # the launcher, in the container
    told = next(word for word in command if word.startswith(f"{_entry.ENTRY}="))
    assert told == f"{_entry.ENTRY}={file}"
    entry = json.loads(file.read_text())
    assert entry["container"] == ["/usr/bin/apptainer", "exec", "i.sif"]
    assert entry["study"] == ["/study.yaml", "ab" * 32]
    assert command[-6:-3] == [str(_entry.CHECK), "container", "Key4hep nightly"]
    assert command[-3:] == ["run", "/study.yaml", "--on=p"]


# --- the k4opt that entered


def test_what_the_host_gave_is_taken_once_and_never_compared(tmp_path: Path) -> None:
    profile = one(tmp_path, {"backend": "local", "container": "apptainer exec i.sif"})
    told = {
        "protocol": _entry.PROTOCOL,
        "profile": "p",
        "source": str(tmp_path / "profiles.yaml"),
        "given": profile.given,
        "container": ["/usr/bin/apptainer", "exec", "i.sif"],
        "study": None,
        "settings": None,
    }
    file = tmp_path / "entry.json"

    def given(text: str) -> dict[str, str]:
        file.write_text(text)
        return {_entry.ENTRY: str(file)}

    environ = given(json.dumps(told))
    assert "K4OPT_ENTRY" not in compared_variables(dict(environ))
    entry = _entry.taken(environ)
    assert entry is not None
    assert _entry.ENTRY not in environ
    assert not file.exists()
    assert entry.profile.container == ("/usr/bin/apptainer", "exec", "i.sif")
    assert _entry.taken(environ) is None
    with pytest.raises(RunError, match="start both from the same checkout"):
        _entry.taken(given(json.dumps({**told, "protocol": 99})))
    with pytest.raises(RunError, match="cannot be read"):
        _entry.taken(given('{"another": "program\'s file"}'))
    assert file.exists()  # removed only once it proved to be what a k4opt wrote
    with pytest.raises(RunError, match="cannot be read"):
        _entry.taken(given("{not json"))
    with pytest.raises(RunError, match="cannot be read"):
        _entry.taken({_entry.ENTRY: str(tmp_path / "not there")})


def test_a_study_file_not_seen_at_the_same_path_is_said_to_be_so(tmp_path: Path) -> None:
    study = tmp_path / "study.yaml"
    study.write_text("a study\n")
    sha = hashlib.sha256(study.read_bytes()).hexdigest()
    profile = Profile("p", "local", container=("apptainer",))
    _entry.check_seen(_entry.Entry(profile, (str(study), sha)))
    study.write_text("another\n")
    with pytest.raises(RunError, match="the container does not see"):
        _entry.check_seen(_entry.Entry(profile, (str(study), sha)))


def test_the_software_that_cannot_run_k4opt_is_said_in_a_person_s_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _check_entry.problem("Key4hep nightly") is None
    monkeypatch.setattr(sys, "version_info", (3, 11, 2, "final", 0))
    said = _check_entry.problem("Key4hep 2024-03-10")
    assert said is not None
    assert said.startswith("Key4hep 2024-03-10 brings Python 3.11.2, and k4opt needs 3.13.4")
    monkeypatch.undo()
    monkeypatch.setattr(_check_entry, "MODULES", ("k4opt_no_such_module",))
    said = _check_entry.problem("Key4hep 2026-04-08")
    assert said == (
        "Key4hep 2026-04-08 has no Python package k4opt_no_such_module, which k4opt needs"
    )


def test_the_entered_command_runs_k4opt_through_a_container_that_empties_the_environment(
    tmp_path: Path,
) -> None:
    """A fake runtime: logs its call, refuses to be nested, empties the environment (as
    ``--cleanenv``), then runs what follows it."""
    log = tmp_path / "runtime.log"
    runtime = tmp_path / "fake-runtime"
    runtime.write_text(
        textwrap.dedent(f"""\
            #!/bin/sh
            [ -z "$IN_FAKE_CONTAINER" ] || {{ echo "nested" >&2; exit 90; }}
            echo "$@" >> {log}
            exec env -i HOME="$HOME" USER="$USER" IN_FAKE_CONTAINER=1 "$@"
            """)
    )
    runtime.chmod(0o755)
    # the software the recipe sets up: this test's own Python, as it runs here
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "python3").symlink_to(sys.executable)
    path = os.pathsep.join([str(REPO), *(entry for entry in sys.path[1:] if entry)])
    recipe = (
        f"export PATH={shlex.quote(str(bin_))}:$PATH",
        f"export PYTHONPATH={shlex.quote(path)}",
        f"export LD_LIBRARY_PATH={shlex.quote(os.environ.get('LD_LIBRARY_PATH', ''))}",
    )
    profile = Profile("p", "local", container=(str(runtime),), environment=recipe)
    entry = _entry.write_entry(profile, (str(runtime),), None, tmp_path)
    command = _entry.entry_command(
        entry, (str(runtime),), recipe, tmp_path, tmp_path, ["--version"], "the profile's software"
    )
    done = subprocess.run(command, capture_output=True, text=True, timeout=120, check=False)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == f"k4opt {k4opt.__version__}"
    assert len(log.read_text().splitlines()) == 1  # crossed once


# --- the host, the container's parent


SUPERVISED = textwrap.dedent("""\
    import sys
    from k4opt.execution._entry import supervise
    sys.exit(supervise(sys.argv[2:], sys.stderr, wait=float(sys.argv[1])))
    """)


def _supervised(
    tmp_path: Path, setup: str, then: str = "time.sleep(60)", wait: float = 30.0
) -> subprocess.Popen[str]:
    """The host supervising a child that runs ``setup``, says it started, then runs ``then``."""
    started = tmp_path / "started"
    started.unlink(missing_ok=True)
    code = f"import time\n{setup}\nopen({str(started)!r}, 'w').close()\n{then}"
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(REPO), *sys.path[1:]])}
    host = subprocess.Popen(
        [sys.executable, "-c", SUPERVISED, str(wait), sys.executable, "-c", code],
        stderr=subprocess.PIPE,
        text=True,
        env=env,
        start_new_session=True,
    )
    deadline = time.monotonic() + 30
    while not started.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    return host


def test_the_host_passes_a_signal_on_and_ends_as_the_container_did(tmp_path: Path) -> None:
    host = _supervised(tmp_path, "pass")
    host.send_signal(signal.SIGTERM)
    _, err = host.communicate(timeout=30)
    assert host.returncode == 128 + signal.SIGTERM
    assert "killed" not in err
    status = _supervised(tmp_path, "import sys", then="sys.exit(7)")
    status.communicate(timeout=30)
    assert status.returncode == 7


def test_a_container_that_does_not_stop_is_stopped_then_killed(tmp_path: Path) -> None:
    stubborn = "import signal\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)"
    host = _supervised(tmp_path, stubborn, wait=1.0)
    host.send_signal(signal.SIGTERM)  # passed on: ignored
    time.sleep(0.5)
    host.send_signal(signal.SIGTERM)  # told to stop: ignored, killed a second later
    _, err = host.communicate(timeout=30)
    assert host.returncode == 128 + signal.SIGKILL
    assert "stopping the container" in err
    assert "did not stop: killed" in err


def test_ctrl_c_is_left_to_the_terminal_which_reaches_the_container_itself(
    tmp_path: Path,
) -> None:
    child = "import signal, sys\nsignal.signal(signal.SIGINT, lambda *a: sys.exit(5))"
    host = _supervised(tmp_path, child)
    os.killpg(host.pid, signal.SIGINT)  # as a terminal does: the whole group
    host.communicate(timeout=30)
    assert host.returncode == 5  # the container's own answer, not the host's


STOPPING = """\
import signal, sys, time
def stop(signum, frame):  # as k4opt: gives back what it holds, which a second signal interrupts
    print(signal.Signals(signum).name, file=sys.stderr, flush=True)
    if signum == signal.SIGHUP:
        signal.signal(signum, signal.SIG_IGN)
    time.sleep(1)
    sys.exit(5)
for signum in (signal.SIGTERM, signal.SIGHUP):
    if signal.getsignal(signum) is not signal.SIG_IGN:
        signal.signal(signum, stop)
"""


@pytest.mark.parametrize(
    ("signum", "times"), [(signal.SIGTERM, 1), (signal.SIGHUP, 1), (signal.SIGHUP, 2)]
)
def test_a_signal_to_the_whole_group_asks_the_container_to_stop_once(
    tmp_path: Path, signum: signal.Signals, times: int
) -> None:
    # ``timeout`` and ``kill %1`` signal the group; for a terminal that closes, the shell and the
    # kernel both do
    host = _supervised(tmp_path, STOPPING)
    for _ in range(times):
        os.killpg(host.pid, signum)
        time.sleep(0.02)
    _, err = host.communicate(timeout=30)
    assert err.splitlines() == [signum.name]  # neither stopped again nor killed
    assert host.returncode == 5


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGHUP, signal.SIGINT])
def test_a_container_that_left_the_group_is_asked_to_stop_once_too(
    tmp_path: Path, signum: signal.Signals
) -> None:
    # started by a script that ends in ``exec setsid`` or ``exec timeout``
    stopping = STOPPING.replace("signal.SIGHUP):\n    if", "signal.SIGHUP, signal.SIGINT):\n    if")
    host = _supervised(tmp_path, f"import os\nos.setsid()\n{stopping}")
    os.killpg(host.pid, signum)
    _, err = host.communicate(timeout=30)
    assert (host.returncode, err.splitlines()) == (5, [signum.name])


def test_a_signal_to_the_reaper_alone_is_passed_on(tmp_path: Path) -> None:
    host = _supervised(tmp_path, STOPPING)
    children = Path(f"/proc/{host.pid}/task/{host.pid}/children").read_text().split()
    os.kill(int(children[0]), signal.SIGTERM)
    _, err = host.communicate(timeout=30)
    assert (host.returncode, err.splitlines()) == (5, ["SIGTERM"])


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGINT])
def test_a_signal_that_comes_before_the_container_was_started_stops_it(
    signum: signal.Signals,
) -> None:
    code = f"""if True:
        import os, subprocess, sys
        from k4opt.execution import _supervise
        told, tell = os.pipe()
        start = subprocess.Popen
        def late(*args, **kwargs):
            if {signum:d} != {signal.SIGINT:d}:  # the host says that it got it
                os.write(tell, bytes([{signum:d}]))
            os.kill(os.getpid(), {signum:d})
            return start(*args, **kwargs)
        subprocess.Popen = late
        sys.exit(_supervise._reap(["/bin/sleep", "20"], (), told, sys.stderr, 30.0, 1.0))"""
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(REPO), *sys.path[1:]])}
    done = subprocess.run([sys.executable, "-c", code], env=env, timeout=30, check=False)
    assert done.returncode == 128 + signum


def test_a_container_started_with_nohup_outlives_its_terminal(tmp_path: Path) -> None:
    before = signal.signal(signal.SIGHUP, signal.SIG_IGN)  # as nohup does
    try:
        host = _supervised(tmp_path, STOPPING, then="time.sleep(1); sys.exit(7)")
    finally:
        signal.signal(signal.SIGHUP, before)
    os.killpg(host.pid, signal.SIGHUP)
    _, err = host.communicate(timeout=30)
    assert (host.returncode, err) == (7, "")


WRAPPER = """\
import os, signal, subprocess, sys, time
kind, beat, held = sys.argv[1:]
if kind == "wrapper":  # a script that starts the runtime and waits for it, without exec
    subprocess.Popen([sys.executable, __file__, "study", beat, held], start_new_session=True)
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    time.sleep(600)
def stop(signum, frame):  # k4opt gives back what it holds, then ends
    time.sleep(0.3)
    os.unlink(held)
    sys.exit(0)
if not os.environ.get("STUBBORN"):
    signal.signal(signal.SIGTERM, stop)
else:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
open(held, "w").close()
while True:
    with open(beat, "a") as f:
        f.write(".")
    time.sleep(0.05)
"""


@pytest.mark.parametrize("stubborn", [False, True])
def test_what_a_wrapper_started_does_not_outlive_the_study_it_was_stopped_with(
    tmp_path: Path, stubborn: bool
) -> None:
    """A wrapper script that does not pass a signal on ends alone: what it started, in a session
    of its own, is stopped before k4opt says it ended, having given back what it holds."""
    script, beat, held = tmp_path / "wrapper.py", tmp_path / "beat", tmp_path / "held"
    script.write_text(WRAPPER)
    code = (
        "import sys\nfrom k4opt.execution._supervise import supervise\n"
        "sys.exit(supervise(sys.argv[1:], sys.stderr, wait=1.0, settle=0.5))"
    )
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(REPO), *sys.path[1:]])}
    if stubborn:
        env["STUBBORN"] = "1"
    command = [sys.executable, str(script), "wrapper", str(beat), str(held)]
    host = subprocess.Popen(
        [sys.executable, "-c", code, *command], stderr=subprocess.PIPE, text=True, env=env
    )
    deadline = time.monotonic() + 30
    while not (beat.exists() and held.exists()) and time.monotonic() < deadline:
        time.sleep(0.05)
    host.send_signal(signal.SIGTERM)
    _, err = host.communicate(timeout=30)
    assert host.returncode == 128 + signal.SIGTERM
    written_then = beat.stat().st_size
    time.sleep(0.5)
    assert beat.stat().st_size == written_then  # nothing runs any more
    assert held.exists() is stubborn  # given back, unless it had to be killed
    assert ("did not stop: killed" in err) is stubborn


def test_what_a_command_leaves_when_it_ends_by_itself_is_its_own(tmp_path: Path) -> None:
    late = tmp_path / "late"
    started = time.monotonic()
    command = ["/bin/sh", "-c", f"(sleep 1; echo done > '{late}') & exit 3"]
    assert supervise(command, sys.stderr) == 3
    assert time.monotonic() - started < 1
    while not late.exists() and time.monotonic() < started + 20:
        time.sleep(0.05)
    assert late.exists()


def test_orphans_that_ended_do_not_pile_up_while_the_command_runs(tmp_path: Path) -> None:
    counted = tmp_path / "zombies"
    # six orphans that end at once, then a look at the zombies of the host, which adopted them
    command = textwrap.dedent(f"""\
        for i in 1 2 3 4 5 6; do (sleep 0.1 & ); done
        sleep 1.5
        cat /proc/[0-9]*/stat 2> /dev/null | grep -c ") Z $PPID " > '{counted}'
        exit 4
        """)
    code = (
        "import sys\nfrom k4opt.execution._supervise import supervise\n"
        "sys.exit(supervise(sys.argv[1:], sys.stderr))"
    )
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(REPO), *sys.path[1:]])}
    host = [sys.executable, "-c", code, "/bin/sh", "-c", command]
    assert subprocess.run(host, env=env, timeout=60, check=False).returncode == 4
    assert counted.read_text().strip() == "0"


# --- what a study copies and records


def test_a_record_says_which_container_ran_it_and_a_launch_what_its_k4opt_speaks(
    tmp_path: Path,
) -> None:
    assert "container" not in _where.recorded(4)
    _where.contained(("/usr/bin/apptainer", "exec", "i.sif"))
    assert _where.recorded(4)["container"] == ("/usr/bin/apptainer", "exec", "i.sif")
    _where.contained(())
    profile = Profile(
        "p",
        "slurm",
        jobs=3,
        environment=("source /stack/setup.sh",),
        settings={"directory": tmp_path},
        runtime=3600,
    )
    launch = launch_of(profile, 3)
    assert launch["container"] == []
    assert _placement.profile_of(json.loads(json.dumps(launch))).environment == profile.environment


def test_the_date_of_a_release_is_its_text_wherever_it_is_written(tmp_path: Path) -> None:
    assert Key4hep(datetime.date(2026, 4, 8).isoformat()).label == "Key4hep 2026-04-08"


# --- the command line


def _args(study: Path, **given: Any) -> argparse.Namespace:
    base = {"study": str(study), "on": "p", "workers": None, "jobs": None, "runtime": None}
    return argparse.Namespace(**(base | {"memory": None, "output": None} | given))


def test_an_entered_k4opt_runs_on_the_profile_it_was_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.execution.cli import placed

    study = tmp_path / "study.yaml"
    study.write_text("a study\n")
    profile = one(tmp_path, {"backend": "local", "workers": 3, "container": "apptainer x.sif"})
    told = {
        "protocol": _entry.PROTOCOL,
        "profile": "p",
        "source": "a file the entered k4opt never reads",
        "given": profile.given,
        "container": ["/usr/bin/apptainer", "x.sif"],
        "study": [str(study), hashlib.sha256(study.read_bytes()).hexdigest()],
        "settings": None,
    }
    (tmp_path / "entry.json").write_text(json.dumps(told))
    monkeypatch.setenv(_entry.ENTRY, str(tmp_path / "entry.json"))
    monkeypatch.setenv(PROFILES, str(tmp_path / "no-such-profiles.yaml"))  # never read
    assert placed(_args(study), "inline") == 3
    assert _entry.ENTRY not in os.environ
    assert _where.container() == ("/usr/bin/apptainer", "x.sif")


def test_a_study_that_may_have_htcondor_jobs_left_is_resumed_in_a_container_with_a_relay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.execution.batch import _schedulers
    from k4opt.execution.cli import placed

    study = tmp_path / "study.yaml"
    study.write_text("a study\n")
    output = tmp_path / "runs" / "s"
    output.mkdir(parents=True)
    _schedulers.mark(output, {"kind": "htcondor"}, "active", "someone")
    path = written(tmp_path, {"p": {"backend": "local", "container": "sh"}})
    monkeypatch.setenv(PROFILES, str(path))
    entered: list[Any] = []

    def enter(profile: Any, args: Any, argv: Any, err: Any, recorded: Any, left: Any) -> None:
        entered.append(left)
        raise SystemExit(0)

    monkeypatch.setattr(_entry, "enter", enter)
    with pytest.raises(SystemExit):
        placed(_args(study, output=str(output), resume=True, command="run"), "inline")
    assert entered == [[{"kind": "htcondor"}]]  # the relay removes them, through the host


# --- a container that cannot run what k4opt starts in it, and a build that is not there


def _runtime(tmp_path: Path, body: str) -> tuple[str, ...]:
    path = tmp_path / "runtime"
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)
    return (str(path),)


def test_what_a_container_does_not_see_is_said_before_anything_runs_in_it(tmp_path: Path) -> None:
    through = _runtime(tmp_path, 'exec "$@"')
    _entry.check_container("el9", through, [tmp_path])
    with pytest.raises(RunError, match="mount it there") as unseen:
        _entry.check_container("el9", through, [tmp_path, "/no such/place"])
    assert str(unseen.value).splitlines()[1:] == ["/no such/place"]
    # what may be missing is said, not refused
    assert _entry.check_container("el9", through, [tmp_path], ["/no such/place"]) == [
        "/no such/place"
    ]
    assert _entry.check_container("el9", through, [tmp_path], [tmp_path]) == []
    broken = _runtime(tmp_path, "echo 'FATAL: no image' >&2; exit 255")
    with pytest.raises(RunError, match="does not start here:\nFATAL: no image"):
        _entry.check_container("el9", broken, [tmp_path])


@pytest.mark.parametrize(
    ("says", "hint"),
    [
        ("Release 1999-01-01 not found", False),
        ("Unsupported OS: sles 15", True),
        ("a view was sourced in part; export KEY4HEP_STACK=/stack", False),
    ],
)
def test_a_build_that_is_not_set_up_is_said_in_key4hep_s_words(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, says: str, hint: bool
) -> None:
    setup = tmp_path / "setup.sh"
    partly = says.partition("; ")[2]  # what it set before it failed
    setup.write_text(f"echo '{says}'\n{partly}\nreturn 1\n")
    monkeypatch.setattr(profiles, "RELEASES", str(setup))
    recipe = Recipe(_entry.bootstrap(Key4hep("1999-01-01"), tmp_path)).write(tmp_path / "entry")
    done = subprocess.run(
        launcher(recipe, tmp_path, ["/bin/echo", "ran"]),
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == RECIPE_FAILED
    assert done.stdout == ""
    assert done.stderr.splitlines()[:2] == [
        says,
        "k4opt: Key4hep 1999-01-01 could not be set up: see above",
    ]
    assert ("container:" in done.stderr) is hint
    assert "of the recipe failed" not in done.stderr  # nothing of how k4opt does it


def test_a_build_that_is_set_up_says_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup = tmp_path / "setup.sh"
    setup.write_text("echo chatter\nexport KEY4HEP_STACK=/stack/$2\n")
    monkeypatch.setattr(profiles, "RELEASES", str(setup))
    recipe = Recipe(_entry.bootstrap(Key4hep("2026-04-08"), tmp_path)).write(tmp_path / "entry")
    shown = ["/usr/bin/env", "sh", "-c", 'echo "$KEY4HEP_STACK $PYTHONPATH"']
    done = subprocess.run(
        launcher(recipe, tmp_path, shown), capture_output=True, text=True, check=False
    )
    assert (done.stdout, done.stderr) == (f"/stack/2026-04-08 {tmp_path}\n", "")


def test_a_library_the_image_lacks_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "DDG4.py").write_text(
        "raise ImportError('libXm.so.4: cannot open shared object file: No such file')\n"
    )
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.syspath_prepend(str(tmp_path))
    assert _check_entry.missing_library() == "libXm.so.4"
    (tmp_path / "DDG4.py").write_text("raise ImportError('something else')\n")
    assert _check_entry.missing_library() is None  # the program that meets it says it


def test_an_entered_k4opt_finds_the_batch_system_and_the_terminal_of_the_shell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("_CONDOR_SCHEDD_HOST", "bigbird99.cern.ch")
    monkeypatch.setenv("TERM", "xterm-k4opt")
    command = _entry.entry_command(
        tmp_path / "entry.json", (), ("true",), tmp_path, tmp_path, [], "Key4hep nightly"
    )
    assert "TERM=xterm-k4opt" in command
    assert any("bigbird99" in word for word in command if word.startswith("K4OPT_HTCONDOR_CLIENT="))


# --- what a resume, a second start and Python callers must not get wrong


@pytest.mark.parametrize(
    "entry",
    [
        {"backend": "local", "workers": 4, "container": "/does/not/exist"},
        {"backend": "local", "software": {"key4hep": "nightly"}},
        {"backend": "local", "environment": ["source /mine/setup.sh"]},
        {"backend": "slurm", "jobs": 2, "runtime": "1h", "container": "shifter --image=x"},
    ],
)
def test_python_callers_are_refused_a_profile_only_the_command_line_enters(
    tmp_path: Path, entry: dict[str, Any]
) -> None:
    path = written(tmp_path, {"el9": entry})
    with pytest.raises(ProfileError, match=r"only the command line sets up.*--on el9"):
        profiles.resolve("el9", path=path)


@pytest.mark.parametrize("kind", ["htcondor", "slurm"])
def test_the_batch_system_of_the_shell_is_kept_over_two_starts(
    kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A batch profile with ``software:`` is started again twice: in it, then under its jobs'
    recipe. Each start begins from an empty environment."""
    shell = {
        "htcondor": {"CONDOR_CONFIG": "/x/config", "_CONDOR_COLLECTOR_HOST": "pool9"},
        "slurm": {"SLURM_CONF": "/x/slurm.conf"},
    }[kind]
    for name in [*os.environ]:
        if name.startswith(("_CONDOR_", "K4OPT_HTCONDOR", "K4OPT_SLURM")) or name in shell:
            monkeypatch.delenv(name)
    for name, value in shell.items():
        monkeypatch.setenv(name, value)
    variable = f"K4OPT_{kind.upper()}_CLIENT"

    def told() -> dict[str, str]:
        word = next(word for word in _restart.kept() if word.startswith(f"{variable}="))
        found: dict[str, str] = json.loads(word.partition("=")[2])
        return found

    first = told()
    assert first.items() >= shell.items()
    for name in shell:
        monkeypatch.delenv(name)
    monkeypatch.setenv(variable, json.dumps(first))
    assert told() == first


@pytest.fixture
def resumed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, dict[str, Any], list[list[str]]]:
    """A study started as batch jobs whose recipe reads a file of the directory it ran in, about
    to be resumed from another one in a container: its output, its launch, and what is run in the
    container instead of being run."""
    ran_in, given_in = tmp_path / "ran in", tmp_path / "given-in"
    for directory in (ran_in, given_in):
        directory.mkdir()
        (directory / "setup.sh").write_text(f"export SET_UP_FROM={directory.name.split()[0]}\n")
    snapshots = tmp_path / "runs" / ".k4opt" / "snapshots"
    snapshots.mkdir(parents=True)
    module = tmp_path / "helper.py"
    module.write_text("VALUE = 1\n")
    part = _snapshot.make("python", {f"{PACKAGES}/helper.py": module}, snapshots)
    code = _snapshot.make("workspace", {"helper.py": module}, snapshots)
    profile = Profile(
        "batch",
        "slurm",
        jobs=1,
        environment=("source ./setup.sh",),
        settings={"directory": tmp_path / "ops"},
        runtime=3600,
    )
    copy = _placement.Copied(snapshots, code.name, (part.name,), tmp_path, {})
    output = tmp_path / "runs" / "s"
    output.mkdir()
    launch = launch_of(profile, 1, copy, ran_in)
    (output / "launch.json").write_text(json.dumps(launch))
    runtime = _runtime(tmp_path, 'exec "$@"')
    path = written(tmp_path, {"el9": {"backend": "local", "container": list(runtime)}})
    monkeypatch.setenv(PROFILES, str(path))
    monkeypatch.chdir(given_in)
    (given_in / "study.yaml").write_text("a study\n")
    ran: list[list[str]] = []

    def supervised(command: list[str], err: object) -> int:
        ran.append(command)
        return 0

    monkeypatch.setattr(_entry, "supervise", supervised)
    return output, launch, ran


def _resume(output: Path) -> None:
    from k4opt.cli import build_parser
    from k4opt.execution.cli import placed

    args = build_parser().parse_args(["run", "study.yaml", "--on=el9", f"--output={output}"])
    args.resume = True  # as the command finds, by what is in the output
    placed(args, "inline")


def test_who_can_read_on_afs_is_asked_before_the_container_which_may_have_no_fs(
    resumed: tuple[Path, dict[str, Any], list[list[str]]], monkeypatch: pytest.MonkeyPatch
) -> None:
    output, _, ran = resumed
    asked: list[Path] = []

    def readable(directory: Path) -> None:
        asked.append(directory)
        raise RunError("can be read by system:anyuser")

    kept = Path("/afs/nowhere/environments")
    monkeypatch.setattr(_placement, "environments", lambda unreachable: kept)
    monkeypatch.setattr(_placement, "private", readable)
    with pytest.raises(RunError, match="can be read by"):
        _resume(output)
    assert asked == [kept] and ran == []


def test_a_resume_in_a_container_sets_up_from_where_the_study_did(
    resumed: tuple[Path, dict[str, Any], list[list[str]]],
) -> None:
    output, _, ran = resumed
    with pytest.raises(SystemExit):
        _resume(output)
    command = ran[0]
    # the study file is still the one given, from the directory it was given in
    assert str(Path.cwd() / "study.yaml") in command
    inner = next(  # what the launcher runs: after the ticket it may be given first
        at
        for at, word in enumerate(command)
        if word == "/usr/bin/env" and command[at + 1].startswith(f"{_entry.ENTRY}=")
    )
    # its recipe holds the values of the shell's variables: never beside the output
    assert not list((output.parent / ".k4opt" / "entry").glob("recipe-*"))
    shown = [*command[:inner], "/bin/sh", "-c", "echo $SET_UP_FROM"]
    done = subprocess.run(shown, capture_output=True, text=True, check=False)
    assert (done.returncode, done.stdout) == (0, "ran\n"), done.stderr


def test_a_resume_in_a_container_runs_none_of_a_copy_that_changed(
    resumed: tuple[Path, dict[str, Any], list[list[str]]],
) -> None:
    output, launch, ran = resumed
    said = launch["snapshot"]
    copied = Path(said["root"]) / said["software"][0] / PACKAGES / "helper.py"
    copied.chmod(0o644)
    copied.write_text("VALUE = 2\n")
    with pytest.raises(RunError):
        _resume(output)
    assert ran == []


def test_the_check_at_setup_reads_the_container_s_command_as_a_profile_does(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    touched = tmp_path / "touched"
    with pytest.raises(ProfileError, match="without a shell"):
        _entry.try_container(f"apptainer exec $(touch {touched}) i.sif")
    with pytest.raises(ProfileError, match="is not found on this machine"):
        _entry.try_container(f"no-such-runtime-k4opt `touch {touched}` i.sif")
    assert not touched.exists()
    setup = tmp_path / "setup.sh"
    setup.write_text("export KEY4HEP_STACK=/stack\npython() { :; }\n")
    monkeypatch.setattr(profiles, "NIGHTLIES", str(setup))
    made = tmp_path / ".k4opt" / "payload-0"
    made.mkdir(parents=True)
    monkeypatch.setattr(_entry, "payload", lambda: made)
    log = tmp_path / "words.log"
    (runtime,) = _runtime(tmp_path, f'echo "$1" >> {log}; shift; exec "$@"')
    with contextlib.suppress(RunError):  # no python on the recipe's PATH here: not the point
        _entry.try_container(f"{runtime} '--bind=/my data'")
    assert set(log.read_text().splitlines()) == {"--bind=/my data"}


def test_no_command_line_shows_what_a_profile_sets_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A recipe is the person's, kept in private files: ``ps`` shows none of it to others."""
    line = "source /secret-project/setup.sh"
    profile = one(
        tmp_path,
        {"backend": "local", "container": str(_runtime(tmp_path, "")[0]), "environment": [line]},
    )
    ran: list[list[str]] = []
    seen: list[tuple[int, str]] = []

    def supervised(command: list[str], err: object) -> int:
        ran.append(command)
        (named,) = [w.partition("=")[2] for w in command if w.startswith(f"{_entry.ENTRY}=")]
        seen.append((Path(named).stat().st_mode & 0o777, Path(named).read_text()))
        return 0

    monkeypatch.setattr(_entry, "supervise", supervised)
    monkeypatch.setattr(_entry, "check_container", lambda *_: None)
    with pytest.raises(SystemExit):
        _entry.enter(
            profile, _args(tmp_path / "s.yaml", output=str(tmp_path / "o")), [], sys.stderr
        )
    assert "secret-project" not in " ".join(ran[0])
    assert [mode for mode, _ in seen] == [0o600]
    assert json.loads(seen[0][1])["given"]["environment"] == [line]
    assert not [*(tmp_path / ".k4opt" / "entry").glob("entry-*")]  # removed, read or not


@pytest.mark.parametrize("resume", [False, True])
def test_a_profile_with_a_secret_is_refused_before_any_of_it_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, resume: bool
) -> None:
    """Also on a resume, which runs on the study's recipe, not on the profile's."""
    started = Profile("p", "slurm", environment=("true",))
    kept = _placement.keep_environment(started, lambda paths: [])
    recorded = {"environment": kept} if resume else None
    secret = "ghp_" + "a1B2c3D4e5" * 4
    lines = ["true", f"export GITHUB_TOKEN={secret}"]
    runtime = _runtime(tmp_path, 'exec "$@"')
    profile = one(tmp_path, {"backend": "local", "container": list(runtime), "environment": lines})
    output = tmp_path / "runs" / "s"
    args = _args(tmp_path / "s.yaml", output=str(output))
    with pytest.raises(SoftwareError, match="looks like a secret"):
        _entry.enter(profile, args, [], sys.stderr, recorded)
    written_by_k4opt = [p for p in (tmp_path / "runs").rglob("*") if p.is_file()]
    assert not [p for p in written_by_k4opt if secret in p.read_text()]


def test_a_container_that_is_refused_leaves_nothing_of_the_profile_behind(tmp_path: Path) -> None:
    broken = _runtime(tmp_path, "exit 1")
    profile = one(
        tmp_path, {"backend": "local", "container": list(broken), "environment": ["true"]}
    )
    args = _args(tmp_path / "s.yaml", output=str(tmp_path / "runs" / "s"))
    with pytest.raises(RunError, match="does not start here"):
        _entry.enter(profile, args, [], sys.stderr)
    assert not [p for p in (tmp_path / "runs").rglob("*") if p.is_file()]


READS_ENTRY = """\
import os, sys
from k4opt.execution import _entry
from k4opt.execution.profiles import Profile
given = {"backend": "local", "environment": ["true # my private setup"]}
profile = Profile("p", environment=("true",), given=given)
from pathlib import Path
here = Path(sys.argv[1])
entry = _entry.write_entry(profile, (), None, here)
print(os.listdir(here), flush=True)  # what would be left, should the setup fail from here on
code = (
    "import os; from k4opt.execution import _entry; named = os.environ[_entry.ENTRY]; "
    "print(_entry.taken().profile.environment[0]); print(os.path.exists(named))"
)
os.environ[_entry.ENTRY] = str(entry)
os.execv("/bin/bash", ["bash", "-c", 'exec "$@"', "bash", sys.executable, "-c", code])
"""


def test_without_a_container_what_was_resolved_is_in_no_file_anyone_could_leave(
    tmp_path: Path,
) -> None:
    """The host becomes the k4opt it starts: if a setup fails on the way, no one cleans up."""
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(REPO), *sys.path[1:]])}
    env["TMPDIR"] = str(tmp_path)
    command = [sys.executable, "-c", READS_ENTRY, str(tmp_path)]
    done = subprocess.run(command, env=env, capture_output=True, text=True, check=False)
    # read through a shell that came between, and closed then
    assert done.stdout.splitlines() == ["[]", "true # my private setup", "False"], done.stderr


def test_a_resume_in_a_container_checks_it_sees_what_the_study_kept(
    resumed: tuple[Path, dict[str, Any], list[list[str]]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    output, launch, _ = resumed
    asked: list[str] = []
    monkeypatch.setattr(
        _entry,
        "check_container",
        lambda _name, _container, paths, _optional=(), _ticket=None: (
            asked.extend(map(str, paths)) or []
        ),
    )
    kept = _placement.profile_of(launch).directory
    kept.mkdir(parents=True)
    with pytest.raises(SystemExit):
        _resume(output)
    assert {str(kept), launch["snapshot"]["root"]} <= set(asked)


@pytest.mark.parametrize(
    ("entry", "options", "said"),
    [
        ({"backend": "local"}, {"jobs": 4}, "--jobs is for a batch profile"),
        ({"backend": "local"}, {"runtime": 60}, "--runtime is for a batch profile"),
        ({"backend": "local"}, {"memory": 10**9}, "--memory is for a batch profile"),
        ({"backend": "slurm"}, {"workers": 4}, "--workers is for this machine"),
    ],
)
def test_options_that_do_not_fit_the_profile_are_refused_before_anything_is_started(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    entry: dict[str, Any],
    options: dict[str, Any],
    said: str,
) -> None:
    from k4opt.execution.cli import placed

    study = tmp_path / "study.yaml"
    study.write_text("a study\n")
    path = written(tmp_path, {"p": {**entry, "software": {"key4hep": "nightly"}}})
    monkeypatch.setenv(PROFILES, str(path))
    monkeypatch.setattr(_entry, "enter", lambda *_: pytest.fail("it was started"))
    with pytest.raises(ProfileError, match=said):
        placed(_args(study, output=str(tmp_path / "o"), **options), "inline")


def test_a_temporary_directory_that_cannot_be_written_is_said_as_k4opt_says_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refused(*_: object, **__: object) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(tempfile, "TemporaryFile", refused)
    monkeypatch.setattr(tempfile, "gettempdir", lambda: "/no/tmp")
    with pytest.raises(RunError, match="/no/tmp cannot be written: Permission denied; give TMPDIR"):
        _entry.write_entry(Profile("p"), (), None, tmp_path)


# --- the user's Kerberos ticket, given to the k4opt in a container


def test_the_k4opt_in_a_container_is_given_a_copy_of_the_ticket_it_keeps_and_removes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Where the machine keeps it (lxplus: /run/user/UID) a container may not see."""
    source = tmp_path / "run" / "krb5cc"
    source.parent.mkdir()
    source.write_bytes(b"ticket 1")
    monkeypatch.setenv("KRB5CCNAME", f"FILE:{source}")
    monkeypatch.setattr(_entry.Ticket, "PLACE", tmp_path / "tmp")
    monkeypatch.setattr(_entry.Ticket, "REFRESH", 0.05)
    (tmp_path / "tmp").mkdir()
    ticket = _entry.Ticket.of_user()
    assert ticket is not None and ticket.source == source
    ticket.prepared()
    ticket.prepared()  # there already: kept
    # on the machine's /tmp, never in the home (on AFS, file modes protect nothing)
    assert ticket.directory == tmp_path / "tmp" / f"k4opt-credentials-{os.getuid()}"
    assert ticket.directory.stat().st_mode & 0o777 == 0o700
    copy = ticket.copied()
    assert copy.parent == ticket.directory
    assert copy.read_bytes() == b"ticket 1"
    assert copy.stat().st_mode & 0o777 == 0o600
    source.write_bytes(b"ticket 2, renewed")  # renewed within a second of the copy: seen too
    assert eventually(lambda: copy.read_bytes() == b"ticket 2, renewed")
    ticket.removed()
    assert not copy.exists()
    ticket._made_again()  # a renewal seen as it is removed makes no copy again
    assert list(ticket.directory.iterdir()) == []
    command = _entry.entry_command(
        tmp_path / "e.json", ("/bin/sh",), ("true",), tmp_path, tmp_path, [], "x", ticket=copy
    )
    assert f"KRB5CCNAME=FILE:{copy}" in command
    # from the start: the launcher and the recipe (on EOS) are read with it, also by a runtime
    # that passes on no variable of the host's
    assert command[1:3] == [_restart.ENV, f"KRB5CCNAME=FILE:{copy}"]
    # a ticket in a keyring cannot be copied: nothing is given then, as before
    monkeypatch.setenv("KRB5CCNAME", "KEYRING:persistent:113791")
    assert _entry.Ticket.of_user() is None


def test_a_ticket_is_given_only_in_a_directory_of_the_user_s_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A name in /tmp that someone else made first, or opened to others, is not written."""
    source = tmp_path / "krb5cc"
    source.write_bytes(b"ticket")
    monkeypatch.setenv("KRB5CCNAME", f"FILE:{source}")
    monkeypatch.setattr(_entry.Ticket, "PLACE", tmp_path)
    ticket = _entry.Ticket.of_user()
    assert ticket is not None
    ticket.directory.mkdir(mode=0o755)
    ticket.directory.chmod(0o755)
    with pytest.raises(RunError, match="not a directory that only you can read: remove it"):
        ticket.prepared()
    ticket.directory.rmdir()
    ticket.directory.symlink_to(tmp_path)
    with pytest.raises(RunError, match="only you can read"):
        ticket.prepared()


def test_a_ticket_that_cannot_be_read_leaves_nothing_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "krb5cc"
    source.write_bytes(b"ticket")
    monkeypatch.setenv("KRB5CCNAME", f"FILE:{source}")
    monkeypatch.setattr(_entry.Ticket, "PLACE", tmp_path)
    ticket = _entry.Ticket.of_user()
    assert ticket is not None
    ticket.prepared()
    source.chmod(0)
    if os.access(source, os.R_OK):
        pytest.skip("this user reads any file")
    with pytest.raises(PermissionError):
        ticket.copied()
    assert list(ticket.directory.iterdir()) == []


def test_the_ticket_is_needed_where_eos_or_afs_is_reached_the_jobs_directory_included(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A container that does not see /tmp is refused only where it needs the ticket: the jobs'
    directory settled in the container (the home's, on AFS at CERN) counts as what it reaches."""
    local = Profile("p", "local", container=("apptainer", "exec", "x.sif"))
    assert not _placement.on_eos_or_afs(local, [tmp_path, "/cvmfs/sw.hsf.org/setup.sh"])
    assert _placement.on_eos_or_afs(local, [tmp_path, "/eos/user/j/jdoe/runs/s"])
    batch = Profile("b", "htcondor", jobs=1, container=("apptainer", "exec", "x.sif"))
    monkeypatch.setattr(_placement, "jobs_directory", lambda profile: None)
    assert not _placement.on_eos_or_afs(batch, [tmp_path])
    monkeypatch.setattr(
        _placement, "jobs_directory", lambda profile: Path("/afs/cern.ch/user/j/jdoe/.cache/k4opt")
    )
    assert _placement.on_eos_or_afs(batch, [tmp_path])
    assert not _placement.on_eos_or_afs(local, [tmp_path])  # no jobs: no directory of theirs


def test_what_the_container_must_see_is_looked_for_with_the_ticket(tmp_path: Path) -> None:
    """On EOS, a path is seen only with a ticket: the check is made with the one given."""
    ran = tmp_path / "ran"
    runtime = tmp_path / "runtime"
    runtime.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > {ran}\nexec "$@"\n')
    runtime.chmod(0o755)
    ticket = tmp_path / "krb5cc-copy"
    assert _entry.check_container("p", (str(runtime),), [tmp_path], (), ticket) == []
    words = ran.read_text().splitlines()
    assert words[:2] == [_restart.ENV, f"KRB5CCNAME=FILE:{ticket}"]
    assert words.index("/bin/sh") > 1


def test_eos_unseen_without_the_ticket_in_tmp_is_said_as_tmp_unseen(tmp_path: Path) -> None:
    """A container that mounts /eos and not /tmp: EOS refuses a stat without the ticket."""
    runtime = tmp_path / "runtime"
    hidden = tmp_path / "tmp" / "k4opt-credentials"
    runtime.write_text('#!/bin/sh\ncase " $* " in *" /eos/"*) ;; esac\nexec "$@" 2>/dev/null\n')
    runtime.chmod(0o755)
    with pytest.raises(RunError, match=r"does not see this machine's /tmp"):
        _entry.check_container(
            "p", (str(runtime),), ["/eos/user/j/jdoe/runs/s"], [hidden], hidden / "krb5cc"
        )


def test_a_home_of_the_container_s_own_is_not_judged_by_the_machine_s(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The recipe, or the container's command, may set a HOME the jobs see."""
    from k4opt.execution.batch import _mounts

    monkeypatch.setattr(
        _mounts, "local_paths", lambda paths, mountinfo=None: [f"{path}" for path in paths]
    )
    slurm = SimpleNamespace(title="Slurm", check=lambda *given: None)  # none here
    monkeypatch.setattr(Profile, "scheduler", slurm)

    class StartedError(Exception):
        pass

    def started(*args: Any, **kwargs: Any) -> None:
        raise StartedError

    monkeypatch.setattr(_entry, "check_container", started)
    (runtime,) = _runtime(tmp_path, 'exec "$@"')
    lines = ("export HOME=/shared/users/jdoe", "source /cvmfs/setup.sh")
    profile = Profile("hpc", "slurm", jobs=1, environment=lines, container=(str(runtime),))
    args = _args(tmp_path / "study.yaml", output=str(tmp_path / "o"))
    with pytest.raises(StartedError):
        _entry.enter(profile, args, ["run"], io.StringIO(), None, [])


def test_a_native_htcondor_profile_finds_its_python_before_its_software_is_set_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The shell's python3 may be the one with the bindings: passed on to the k4opt set up."""
    looked: list[str] = []
    monkeypatch.setattr(_placement, "bindings_python", lambda: looked.append("looked") or "/p")
    command: list[list[str]] = []

    def execv(path: str, argv: list[str]) -> None:
        command.append(argv)
        raise SystemExit(0)

    monkeypatch.setattr(_entry.os, "execv", execv)
    profile = Profile("c", "htcondor", jobs=1, software=Key4hep("nightly"))
    monkeypatch.setattr(_entry, "write_entry", lambda *a: tmp_path / "entry.json")
    monkeypatch.setattr(_entry, "recipe_of", lambda profile, recorded: ("true",))
    monkeypatch.setattr(_entry, "where_written", lambda args: tmp_path)
    monkeypatch.setattr(_entry, "study_identity", lambda args: None)
    with pytest.raises(SystemExit):
        _entry.enter(
            profile,
            _args(tmp_path / "study.yaml", output=str(tmp_path / "o")),
            ["run"],
            io.StringIO(),
            None,
            [],
        )
    assert looked == ["looked"]
