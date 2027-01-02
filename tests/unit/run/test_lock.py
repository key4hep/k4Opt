"""One process at a time works on a study."""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import textwrap
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from k4opt import jsonio
from k4opt.execution import RunError
from k4opt.run.lock import Lock, terminate_as_interrupt
from tests.support.common import tree_digest
from tests.support.geometry import MINI_COMPACT
from tests.support.in_place import K4OPT
from tests.unit.run.conftest import SCAN, workspace
from tests.unit.run.test_run import REPO, Run, refused


def test_a_study_in_use_is_left_alone(root: Path, run: Run) -> None:
    run(SCAN)
    output = root / "runs" / "a"
    with Lock(output):
        before = tree_digest(output)
        assert f".lock names process {os.getpid()} on " in refused(root, SCAN)
        assert tree_digest(output) == before
    assert not (output / ".lock").exists()


def _ended_process() -> int:
    ask = [sys.executable, "-c", "import os; print(os.getpid())"]
    return int(subprocess.run(ask, capture_output=True, check=True).stdout)


@pytest.mark.parametrize(
    ("owner", "message"),
    [
        (os.getppid, ", which is still running"),
        (_ended_process, ", which no longer runs. Once nothing works on"),
        (None, "names an unknown process (the file cannot be read)"),
    ],
)
def test_a_lock_that_was_left_is_for_a_person_to_remove(
    root: Path, run: Run, owner: Callable[[], int] | None, message: str
) -> None:
    run(SCAN)
    lock = root / "runs" / "a" / ".lock"
    held = {"host": socket.gethostname(), "started": "2026-10-31T09:00:00"}
    lock.write_text("{not json" if owner is None else json.dumps({**held, "pid": owner()}))
    before = lock.read_text()
    assert message in refused(root, SCAN)
    assert lock.read_text() == before


@pytest.mark.parametrize("failure", [OSError("disk full"), KeyboardInterrupt()])
def test_a_lock_that_cannot_be_written_is_not_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: BaseException
) -> None:
    def failing(*args: Any) -> None:
        raise failure

    monkeypatch.setattr(jsonio.os, "fsync", failing)
    with pytest.raises(RunError if isinstance(failure, OSError) else KeyboardInterrupt):
        Lock(tmp_path).acquire()
    assert list(tmp_path.iterdir()) == []


def test_of_processes_that_start_one_study_at_once_one_runs_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = workspace(tmp_path, monkeypatch)
    study = f"""
        k4opt: 1
        geometry: {MINI_COMPACT}
        measurements: {{c: {{use: 'm.py:Channels', with: {{radius: 1 mm}}}}}}
        parameters: {{r: {{sets: measurements.c.radius}}}}
        scan: {{r: [1 mm, 2 mm]}}
        """
    (root / "a.yaml").write_text(textwrap.dedent(study))
    command = [*K4OPT, "run", str(root / "a.yaml"), "--workers", "inline"]
    processes = [
        subprocess.Popen(command, cwd=REPO, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        for _ in range(4)
    ]
    said = [(process.communicate(timeout=120)[1], process.returncode) for process in processes]
    # one that comes late finds the study finished, and measures nothing
    assert 0 in [code for _, code in said], said
    assert all(b"the study is in use: " in err for err, code in said if code), said
    assert len((root / "runs" / "a" / "results.jsonl").read_text().splitlines()) == 2


def signaled(signum: int) -> None:
    os.kill(os.getpid(), signum)
    signal.pause()  # what the kernel delivers at once: not reached once it stops


@pytest.mark.parametrize("ignored", [False, True])
def test_a_hangup_stops_as_ctrl_c_does_unless_it_is_ignored(ignored: bool) -> None:
    before = signal.signal(signal.SIGHUP, signal.SIG_IGN if ignored else signal.SIG_DFL)
    try:
        with terminate_as_interrupt():
            if ignored:  # nohup: it goes on
                os.kill(os.getpid(), signal.SIGHUP)
            else:
                with pytest.raises(KeyboardInterrupt, match=f"signal {signal.SIGHUP}"):
                    signaled(signal.SIGHUP)
                # a second one, as the shell and the kernel may each send, is not a second stop
                os.kill(os.getpid(), signal.SIGHUP)
            assert signal.getsignal(signal.SIGHUP) is signal.SIG_IGN
            with pytest.raises(KeyboardInterrupt, match=f"signal {signal.SIGTERM}"):
                signaled(signal.SIGTERM)
        assert signal.getsignal(signal.SIGHUP) is (signal.SIG_IGN if ignored else signal.SIG_DFL)
    finally:
        signal.signal(signal.SIGHUP, before)
