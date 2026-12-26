"""One process per study: the lock, interruptions within a trial, and processes that are killed."""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from k4opt.optimization import OptimizationError
from k4opt.optimization._lock import Lock
from tests.support.common import tree_digest
from tests.support.evaluators import trade_off
from tests.support.in_place import K4OPT
from tests.support.studies import optimize_problem, write_study
from tests.unit.optimization.conftest import GRID, endings, evaluator_from, ledger

REPOSITORY = Path(__file__).resolve().parents[3]

BLOCKING = """
    import os
    import time
    from k4opt.evaluation import Evaluator

    class Probe(Evaluator):
        name, version = "test.trade_off", "1"
        settings = {"x": float}  # the candidate's value, which it sets
        metrics = {("analysis", "a"): "mm", ("analysis", "b"): "1/mm"}

        def evaluate(self, request):
            if os.environ.get("PYTEST_K4OPT_BLOCK"):  # the process that is to be stopped
                (request.workdir / "started").write_text("")
                deadline = time.monotonic() + 60
                while time.monotonic() < deadline:
                    time.sleep(0.05)
                self.fail("nobody stopped it")
            x = request.settings["x"]
            return {("analysis", "a"): x, ("analysis", "b"): 1 / x}
"""

INTERRUPTING = """
    import os
    import signal
    from k4opt.evaluation import Evaluator

    class Probe(Evaluator):
        name, version = "test.trade_off", "1"
        metrics = {("analysis", "a"): "mm", ("analysis", "b"): "1/mm"}
        settings = {"x": float, "how": "sigterm"}

        def evaluate(self, request):
            if request.settings["how"] == "sigterm":
                os.kill(os.getpid(), signal.SIGTERM)  # as a batch system ends a job
            if request.settings["how"] == "sighup":
                os.kill(os.getpid(), signal.SIGHUP)  # as a terminal that closes does
            raise KeyboardInterrupt  # as Ctrl-C does
"""


def test_a_second_process_is_refused_while_one_works_on_the_study(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    optimize_problem(problem, [trade_off()], output, trials=1, strategy="grid", grid=GRID)
    with Lock(output):
        before = tree_digest(output)
        message = rf"in use: .*\.lock names process {os.getpid()} on .*, which is also the id"
        with pytest.raises(OptimizationError, match=message):
            optimize_problem(problem, [trade_off()], output, more=1, resume=True)
        assert tree_digest(output) == before
    assert not (output / ".lock").exists()


def _dead_pid() -> int:
    finished = subprocess.run(
        [sys.executable, "-c", "import os; print(os.getpid())"],
        capture_output=True,
        text=True,
        check=True,
    )
    return int(finished.stdout)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (os.getppid, r"names process \d+ on .*, which is still running"),
        (
            _dead_pid,
            r"names process \d+ on .*, which no longer runs. Once nothing works on",
        ),
        ("{not json", r"names an unknown process \(the file cannot be read\)"),
    ],
)
def test_a_lock_left_behind_is_never_taken_over(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    content: str | Callable[[], int],
    message: str,
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    optimize_problem(problem, [trade_off()], output, trials=1, strategy="grid", grid=GRID)
    if not isinstance(content, str):  # what a killed process leaves
        owner = {"host": socket.gethostname(), "pid": content(), "started": "2026-10-31T09:00:00"}
        content = json.dumps(owner)
    (output / ".lock").write_text(content)
    with pytest.raises(OptimizationError, match=message):
        optimize_problem(problem, [trade_off()], output, more=1, resume=True)
    assert (output / ".lock").read_text() == content  # left for a person to remove


@pytest.mark.parametrize("failure", [OSError("disk full"), KeyboardInterrupt()])
def test_a_lock_whose_owner_cannot_be_written_is_not_left_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: BaseException
) -> None:
    from k4opt import jsonio

    def failing(*args: Any, **kwargs: Any) -> None:
        raise failure

    # as it is written, before it is published: the lock is published whole or not at all
    monkeypatch.setattr(jsonio.os, "fsync", failing)
    expected = OptimizationError if isinstance(failure, OSError) else KeyboardInterrupt
    with pytest.raises(
        expected, match="cannot create .*disk full" if isinstance(failure, OSError) else None
    ):
        Lock(tmp_path).acquire()
    assert list(tmp_path.iterdir()) == []  # neither the lock nor the file it was staged in


def _optimize_command(problem: Path, output: Path, evaluator: str, *extra: str) -> list[str]:
    """``k4opt optimize`` in a new process of a grid study (radius 200 and 300) of the
    one-document study ``problem``, with ``evaluator`` for ``test.trade_off``."""
    study = write_study(problem, grid={"radius": [200.0, 300.0]})
    return [
        *K4OPT,
        "optimize",
        str(study),
        "--evaluator",
        f"test.trade_off={evaluator}",
        "--output",
        str(output),
        *extra,
    ]


def test_of_processes_starting_one_study_at_once_exactly_one_runs_it(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    from tests.support.evaluators import TRADE_OFF

    problem, output = write_problem(), tmp_path / "s"
    command = _optimize_command(problem, output, TRADE_OFF, "--trials", "2")
    processes = [
        subprocess.Popen(command, cwd=REPOSITORY, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        for _ in range(4)
    ]
    results = [(process.wait(timeout=120), process.communicate()) for process in processes]
    codes = sorted(code for code, _ in results)
    assert codes == [0, 1, 1, 1], results
    for code, (_, err) in results:
        if code:
            assert b"in use" in err or b"holds a study" in err  # while it runs, or once it has
    assert endings(output) == ["recorded", "recorded"]


@pytest.mark.parametrize("how", ["sigterm", "sighup", "ctrl-c"])
def test_an_interrupted_trial_stays_running_and_the_lock_is_removed(
    tmp_path: Path, write_problem: Callable[..., Path], how: str
) -> None:
    problem = write_problem(
        evaluators=[{"name": "test.trade_off", "version": "1", "settings": {"how": how}}]
    )
    interrupting = evaluator_from(tmp_path / "evaluators", f"interrupting_{how}", INTERRUPTING)
    handlers = [signal.getsignal(signum) for signum in (signal.SIGTERM, signal.SIGHUP)]
    with pytest.raises(KeyboardInterrupt):
        optimize_problem(
            problem, [interrupting], tmp_path / "s", trials=3, strategy="grid", grid=GRID
        )
    after = [signal.getsignal(signum) for signum in (signal.SIGTERM, signal.SIGHUP)]
    assert after == handlers  # put back
    assert not (tmp_path / "s" / ".lock").exists()
    assert endings(tmp_path / "s") == [None]  # without a result: a resume evaluates it again
    assert (tmp_path / "s" / "trial-000000").is_dir()  # what it had made, kept as it is
    assert not (tmp_path / "s" / "trial-000000" / "owner.json").exists()  # given back


def test_an_interruption_while_the_strategy_is_told_keeps_the_record(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.optimization import _trials

    constraints = [{"stage": "analysis", "metric": "a", "max": 450, "unit": "mm"}]
    problem, output = write_problem(constraints=constraints), tmp_path / "s"

    def interrupted(*args: Any) -> None:
        raise KeyboardInterrupt  # the ledger holds the record, and then Ctrl-C comes

    real = _trials._tell
    monkeypatch.setattr(_trials, "_tell", interrupted)
    with pytest.raises(KeyboardInterrupt):
        optimize_problem(problem, [trade_off()], output, trials=2, strategy="grid", grid=GRID)
    ((trial,),) = [ledger(output).entries]
    assert trial.ending.kind == "recorded" and trial.ending.status == "valid"
    monkeypatch.setattr(_trials, "_tell", real)
    resumed = optimize_problem(problem, [trade_off()], output, more=1, resume=True)
    assert [(t.number, t.status, t.recovered) for t in resumed.trials] == [
        (0, "valid", False),  # told once, never again
        (1, "valid", False),
    ]


def _wait_for(directory: Path, pattern: str, timeout: float = 60) -> None:
    """Wait until a file matching ``pattern`` appears below ``directory``."""
    deadline = time.monotonic() + timeout
    while not any(directory.glob(pattern)):
        assert time.monotonic() < deadline, f"{directory}/{pattern} did not appear"
        time.sleep(0.05)


@dataclass
class Blocked:
    """A study whose first trial blocks in another process, and its evaluator here."""

    process: subprocess.Popen[bytes]
    evaluator: Any


@pytest.fixture
def blocked(tmp_path: Path, write_problem: Callable[..., Path]) -> Callable[[], Blocked]:
    """Start a study in another process, and return once its first trial blocks."""
    problem, output = write_problem(), tmp_path / "s"
    evaluator = evaluator_from(tmp_path / "evaluators", "blocking", BLOCKING)
    reference = f"{tmp_path / 'evaluators' / 'blocking.py'}:Probe"

    def start() -> Blocked:
        command = _optimize_command(problem, output, reference, "--trials", "2")
        process = subprocess.Popen(
            command,
            cwd=REPOSITORY,
            env=os.environ | {"PYTEST_K4OPT_BLOCK": "1"},
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        # in the own directory of the attempt the evaluation runs as
        _wait_for(output / "trial-000000" / "evaluators" / "test.trade_off", "attempts/*/started")
        return Blocked(process, evaluator)

    return start


def test_a_killed_study_is_refused_until_its_lock_is_removed_and_then_recovered(
    tmp_path: Path, write_problem: Callable[..., Path], blocked: Callable[[], Blocked]
) -> None:
    study = blocked()
    study.process.kill()  # SIGKILL: nothing of the process runs any more
    study.process.communicate(timeout=60)
    problem, output = tmp_path / "problem.yaml", tmp_path / "s"
    with pytest.raises(OptimizationError, match="which no longer runs"):
        optimize_problem(problem, [study.evaluator], output, more=1, resume=True)
    left = tree_digest(output / "trial-000000")
    assert "owner.json" in left  # the killed process still owns its trial's directory
    (output / ".lock").unlink()  # the person confirmed that nothing runs
    report = optimize_problem(problem, [study.evaluator], output, more=1, resume=True)
    # under the study's lock, the directory a process of this host that no longer runs owned is
    # taken over, and the trial evaluated again under its number, in new attempts
    assert [(t.status, t.recovered) for t in report.trials] == [
        ("valid", True),
        ("valid", False),
    ]
    after = tree_digest(output / "trial-000000")
    # what it left stays, never reused; only what names the candidate's own state is new: who
    # owns its directory, and which attempt of each task is the accepted one
    own = ("owner.json", "accepted.json")
    kept = {name: digest for name, digest in left.items() if not name.endswith(own)}
    assert kept and {name: after.get(name) for name in kept} == kept
    assert "owner.json" not in after


def test_a_study_told_to_ignore_a_closing_terminal_runs_on(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    problem = write_problem(
        evaluators=[{"name": "test.trade_off", "version": "1", "settings": {"how": "sighup"}}]
    )
    source = INTERRUPTING.replace("raise KeyboardInterrupt", 'self.fail("it ran on")')
    ignoring = evaluator_from(tmp_path / "evaluators", "ignoring", source)
    before = signal.signal(signal.SIGHUP, signal.SIG_IGN)  # as nohup does
    try:
        report = optimize_problem(
            problem, [ignoring], tmp_path / "s", trials=1, strategy="grid", grid=GRID
        )
    finally:
        signal.signal(signal.SIGHUP, before)
    assert [t.message for t in report.trials] == ["test.trade_off failed: it ran on"]


@pytest.mark.parametrize("closing", [[signal.SIGTERM], [signal.SIGHUP, signal.SIGHUP]])
def test_a_terminated_study_removes_its_lock_and_resumes_at_once(
    tmp_path: Path, blocked: Callable[[], Blocked], closing: list[signal.Signals]
) -> None:
    study = blocked()
    for signum in closing:
        study.process.send_signal(signum)
    _, err = study.process.communicate(timeout=60)
    assert study.process.returncode == 1, err
    assert b"interrupted; continue the study with --resume" in err
    output = tmp_path / "s"
    assert not (output / ".lock").exists()
    problem = tmp_path / "problem.yaml"
    report = optimize_problem(problem, [study.evaluator], output, more=1, resume=True)
    assert [(t.status, t.recovered) for t in report.trials] == [
        ("valid", True),  # left without a result by the process: evaluated again
        ("valid", False),
    ]
