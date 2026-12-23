"""What identifies a program of the stack (``k4opt.program.identify``): its executable, and the
interpreter that runs it, as ``PATH`` finds it."""

from __future__ import annotations

import errno
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from k4opt import program
from k4opt.program import identify, run
from tests.support.common import set_beneath_python


def _executable(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)
    return path


def test_a_script_run_by_env_names_the_interpreter_path_finds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = _executable(tmp_path / "bin" / "ddsim", "#!/usr/bin/env python3\nprint()\n")
    first = _executable(tmp_path / "one" / "python3", "#!/bin/sh\necho one\n")
    other = _executable(tmp_path / "two" / "python3", "#!/bin/sh\necho two\n")
    monkeypatch.setenv("PATH", f"{first.parent}{os.pathsep}{other.parent}")
    found = identify(script)
    assert found is not None and found["path"] == str(script)
    interpreter = found["interpreter"]
    assert isinstance(interpreter, dict) and interpreter["path"] == str(first)
    # what else PATH holds plays no part; which python3 it finds first does
    monkeypatch.setenv("PATH", f"{first.parent}{os.pathsep}{other.parent}{os.pathsep}/nowhere")
    assert identify(script) == found
    monkeypatch.setenv("PATH", f"{other.parent}{os.pathsep}{first.parent}")
    moved = identify(script)
    assert moved is not None and moved["interpreter"] != interpreter


def test_a_link_to_the_interpreter_keeps_the_path_path_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # a virtual environment's python3 is a link, and finds its packages from where it is
    real = _executable(tmp_path / "python" / "bin" / "python3.13", "#!/bin/sh\n")
    venv = tmp_path / "venv" / "bin"
    venv.mkdir(parents=True)
    (venv / "python3").symlink_to(real)
    script = _executable(tmp_path / "bin" / "k4run", "#!/usr/bin/env python3\n")
    monkeypatch.setenv("PATH", str(venv))
    found = identify(script)
    assert found is not None and found["interpreter"]["path"] == str(venv / "python3")  # type: ignore[index]


def test_an_absolute_interpreter_and_a_program_that_is_no_script(tmp_path: Path) -> None:
    shell = _executable(tmp_path / "sh", "binary")
    script = _executable(tmp_path / "run", f"#!{shell} -e\n")
    found = identify(script)
    assert found is not None and found["interpreter"]["path"] == str(shell)  # type: ignore[index]
    binary = tmp_path / "binary"
    binary.write_bytes(b"\x7fELF\x02\x01")
    assert identify(binary) == {**_bytes(binary), "interpreter": None}
    assert identify(tmp_path / "missing") is None


def _bytes(path: Path) -> dict[str, object]:
    import hashlib

    data = path.read_bytes()
    return {"path": str(path), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def test_a_script_whose_interpreter_is_not_found_is_not_identified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = _executable(tmp_path / "bin" / "ddsim", "#!/usr/bin/env python3\n")
    monkeypatch.setenv("PATH", str(tmp_path / "nowhere"))
    assert identify(script) is None  # what would run is not known
    assert identify(_executable(tmp_path / "empty", "#!\n")) is None


def test_a_program_runs_with_what_k4opt_identified_not_what_a_library_set_beneath_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "show"
    script.write_text('#!/bin/sh\necho "${K4OPT_BENEATH-unset} ${K4OPT_ABOVE-unset}"\n')
    script.chmod(0o755)
    monkeypatch.setenv("K4OPT_ABOVE", "seen")
    logs = {"stdout": "out", "stderr": "err", "command": "command.json"}
    with set_beneath_python("K4OPT_BENEATH", "unseen"):
        ran = run("show", [], workdir=tmp_path, logs=logs, executable=script)
    assert ran.error is None
    assert (tmp_path / "out").read_text() == "unset seen\n"


def test_a_program_is_not_given_the_variables_of_the_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """They are not compared (``k4opt.software.IGNORED``), so nothing may depend on them."""
    script = _executable(tmp_path / "show", "#!/bin/sh\nenv\n")
    for name in ("TMUX", "TMUX_PANE", "KITTY_WINDOW_ID", "EDITOR", "TMUX_LIKE"):
        monkeypatch.setenv(name, "1")
    logs = {"stdout": "out", "stderr": "err", "command": "command.json"}
    assert run("show", [], workdir=tmp_path, logs=logs, executable=script).error is None
    given = {line.partition("=")[0] for line in (tmp_path / "out").read_text().splitlines()}
    assert "TMUX_LIKE" in given and "PATH" in given
    assert not given & {"TMUX", "TMUX_PANE", "KITTY_WINDOW_ID", "EDITOR"}


LOGS = {"stdout": "out.log", "stderr": "err.log", "command": "command.json"}
traceable = pytest.mark.skipif(
    program.unobservable("files") is not None, reason="strace cannot trace here"
)


@traceable
@pytest.mark.parametrize("observe", ["none", "libraries", "files"])
@pytest.mark.parametrize(("script", "status"), [("exit 3", 3), ("kill -SEGV $$", -11)])
def test_a_program_ends_as_it_ends_however_it_is_observed(
    tmp_path: Path, observe: program.Observation, script: str, status: int
) -> None:
    done = run("sh", ["-c", script], workdir=tmp_path, logs=LOGS, observe=observe)
    assert done.returncode == status and done.error is not None
    assert done.observed == observe
    assert json.loads(done.command.read_text())["observed"] == observe


@pytest.mark.parametrize(
    ("script", "machine"),
    [
        ("echo 'IOError: [Errno 28] No space left on device' >&2; exit 1", True),
        ("echo 'TFile::Flush: Input/output error (EIO)'; exit 134", True),  # also in its output
        ("echo 'cannot open /cvmfs/x: Transport endpoint is not connected' >&2; exit 1", True),
        # it goes on, with a file cut short: ROOT does
        ("echo 'SysError in <TFile::WriteBuffer>: (Disk quota exceeded)' >&2; exit 0", True),
        ("echo 'probing /dev/x: Input/output error' >&2; exit 0", False),  # it coped with it
        ("echo 'G4Exception: no such volume' >&2; exit 1", False),
        ("echo 'cannot open x.root: No such file or directory' >&2; exit 1", False),
    ],
)
def test_a_program_whose_log_says_the_machine_failed_it_is_no_failure_of_its_own(
    tmp_path: Path, script: str, machine: bool
) -> None:
    done = run("sh", ["-c", script], workdir=tmp_path, logs=LOGS)
    assert done.infrastructure is machine
    if machine:  # the line that says so, first
        said = script.split("'")[1]
        assert done.error is not None and said in done.error.splitlines()[0]
        assert "the machine failed sh" in done.error


@pytest.mark.parametrize(
    ("script", "own", "says"),
    [
        ("kill -SEGV $$", True, "SIGSEGV"),
        ("exit 139", True, "status 139 (SIGSEGV)"),  # as a shell and Gaudi say it
        ("exit 3", True, "status 3 "),
        ("exit 255", True, "status 255 "),
        ("kill -BUS $$", False, "SIGBUS"),  # a mapped file that cannot be read
        ("exit 143", False, "status 143 (SIGTERM)"),
        ("exit 137", False, "status 137 (SIGKILL)"),
        ("exit 163", True, "status 163 "),  # 128 and a real-time signal, which has no name
        ("exit 192", True, "status 192 "),
    ],
)
def test_a_program_ended_by_a_signal_from_outside_did_not_end_by_itself(
    tmp_path: Path, script: str, own: bool, says: str
) -> None:
    done = run("sh", ["-c", script], workdir=tmp_path, logs=LOGS)
    assert done.returncode is not None and program.crashed(done.returncode) is own
    assert says in (done.error or "")


def test_the_errors_of_a_machine_need_no_name_that_linux_alone_has() -> None:
    code = "import errno; del errno.EREMOTEIO; from k4opt.errors import MACHINE; print(*MACHINE)"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert str(errno.EIO) in done.stdout.split()
    assert str(errno.EREMOTEIO) not in done.stdout.split()


@traceable
def test_a_crash_under_strace_says_how_to_get_its_backtrace(tmp_path: Path) -> None:
    done = run("sh", ["-c", "kill -SEGV $$"], workdir=tmp_path, logs=LOGS, observe="files")
    assert done.error is not None and "observe it at the libraries level" in done.error


@traceable
def test_an_observed_program_out_of_time_leaves_nothing_running(tmp_path: Path) -> None:
    pids = tmp_path / "pids"
    script = f"sleep 300 & echo $! > {pids}; wait"
    done = run("sh", ["-c", script], workdir=tmp_path, logs=LOGS, timeout=1.0, observe="files")
    assert done.returncode is None and done.error is not None
    child = int(pids.read_text())
    for _ in range(200):
        if not Path(f"/proc/{child}").exists():
            break
        time.sleep(0.01)
    assert not Path(f"/proc/{child}").exists()


def test_the_loader_says_what_it_loaded_into_the_trace_directory(tmp_path: Path) -> None:
    done = run("true", [], workdir=tmp_path, logs=LOGS, observe="libraries")
    assert done.trace == tmp_path / program.TRACE
    assert any(path.name.startswith("ld.") for path in done.trace.iterdir())


def test_a_run_unobserved_leaves_no_trace_directory(tmp_path: Path) -> None:
    done = run("true", [], workdir=tmp_path, logs=LOGS)
    assert done.trace is None and done.observed == "none"
    assert not (tmp_path / program.TRACE).exists()


def test_a_trace_directory_that_cannot_be_made_runs_the_program_unobserved(tmp_path: Path) -> None:
    (tmp_path / program.TRACE).write_text("in the way")
    done = run("true", [], workdir=tmp_path, logs=LOGS, observe="libraries")
    assert done.error is None and done.observed == "none" and done.trace is None


def test_strace_gone_from_path_runs_the_program_unobserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    true = _executable(tmp_path / "bin" / "true", "#!/bin/sh\nexit 0\n")
    monkeypatch.setenv("PATH", str(true.parent))
    work = tmp_path / "work"
    work.mkdir()
    done = run("true", [], workdir=work, logs=LOGS, observe="files")
    assert done.error is None and done.observed == "none"
    assert not (work / program.TRACE).exists()


def test_no_strace_is_why_files_cannot_be_observed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    assert "strace is not installed" in str(program.unobservable("files"))
    assert program.unobservable("libraries") is None
    assert program.unobservable("none") is None


def test_a_strace_that_may_not_trace_says_why(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _executable(
        tmp_path / "strace",
        "#!/bin/sh\necho 'PTRACE_TRACEME: Operation not permitted' >&2\nexit 1\n",
    )
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    assert "Operation not permitted" in str(program.unobservable("files"))


def test_a_strace_that_traced_nothing_is_no_observation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _executable(tmp_path / "strace", "#!/bin/sh\nexit 0\n")
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    assert "wrote no trace" in str(program.unobservable("files"))
