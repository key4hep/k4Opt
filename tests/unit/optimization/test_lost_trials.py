"""A trial ends only with a result: an evaluation lost to what is no evidence against the
candidate (a process killed from outside, a batch system that lost its job, a node with other
software) is evaluated again under the same number, with the same values and events, and no
strategy hears of it; nor does a session that stops (Ctrl-C, a crash) end a trial."""

from __future__ import annotations

import errno
import json
import os
import socket
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from k4opt.errors import K4OptError
from k4opt.optimization import OptimizationError
from tests.support.studies import optimize_problem
from tests.unit.optimization.conftest import (
    RADIUS,
    Log,
    Told,
    endings,
    evaluator_from,
    ledger,
    left_running,
    summary,
)

LOSING = """
import json, os
from pathlib import Path
from k4opt.evaluation import Evaluator
from k4opt.execution.errors import UnexplainedLossError, UnfencedLossError

class Probe(Evaluator):
    name = "test.trade_off"
    version = "1"
    settings = {"x": float, "invalid_below": 0.0, "failed_below": 0.0}
    metrics = {("analysis", "a"): "mm", ("analysis", "b"): "1/mm"}

    def evaluate(self, request):
        x = request.settings["x"]
        told = json.loads(os.environ["PYTEST_K4OPT_LOSSES"])
        count = Path(told["dir"]) / f"{x}.count"
        done = int(count.read_text()) if count.exists() else 0
        if done < told["losses"].get(str(x), 0):
            count.write_text(str(done + 1))
            if told.get("unwritable"):
                raise UnfencedLossError(f"x = {x}: Input/output error")
            raise UnexplainedLossError(f"x = {x}: killed from outside ({done + 1})")
        return {("analysis", "a"): x, ("analysis", "b"): 1 / x}
"""

GRID = [200.0, 300.0, 400.0]


@pytest.fixture
def losing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Any]:
    """The evaluator, made to lose the evaluations of each radius that many times, the first."""
    counts = tmp_path / "counts"
    counts.mkdir()
    probe = evaluator_from(tmp_path / "evaluators", "losing", LOSING)

    def lose(losses: dict[float, int], unwritable: bool = False) -> Any:
        told = {"dir": str(counts), "losses": {str(x): n for x, n in losses.items()}}
        monkeypatch.setenv("PYTEST_K4OPT_LOSSES", json.dumps(told | {"unwritable": unwritable}))
        return probe

    return lose


def grid(problem: Path, output: Path, probe: Any, **more: Any) -> Any:
    return optimize_problem(problem, [probe], output, grid={RADIUS: GRID}, **more)


def test_a_lost_evaluation_is_evaluated_again_under_its_number_and_told_once(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    losing: Callable[..., Any],
    told: Told,
) -> None:
    # the last point of the grid is lost twice after the grid said it was exhausted: evaluated
    # again, it completes the grid, which proposes nothing more and hears nothing of the losses
    problem, output = write_problem(), tmp_path / "s"
    log = Log()
    report = grid(problem, output, losing({400.0: 2}), **log.kwargs())
    assert [(t.number, t.status) for t in report.trials] == [(n, "valid") for n in range(3)]
    assert [t.candidate[RADIUS] for t in report.trials] == GRID
    entries = ledger(output).entries
    assert [len(e.lost) for e in entries] == [0, 0, 2]
    assert all(e["cause"] == "unexplained" for e in entries[2].lost)
    assert ledger(output).exhausted
    assert [number for _, _, number, _ in told.told] == [0, 1, 2]  # each once, as it ended
    assert [number for _, _, number, _ in told.proposed if number is not None] == [0, 1, 2]
    assert sum("its evaluation was lost" in warning for warning in log.warnings) == 2
    assert summary(output, 2)["candidate"][RADIUS] == 400.0


def test_a_trial_lost_three_times_stops_the_study_and_a_resume_evaluates_it_again(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    losing: Callable[..., Any],
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    probe = losing({300.0: 4})
    with pytest.raises(OptimizationError, match=r"lost 3 times \(unexplained\).*--resume"):
        grid(problem, output, probe)
    assert endings(output)[1] is None  # still running, without a result
    assert len(ledger(output).entries[1].lost) == 3
    report = grid(problem, output, probe, resume=True)  # the fourth loss, then a result
    assert [(t.number, t.status) for t in report.trials] == [(n, "valid") for n in range(3)]
    assert len(ledger(output).entries[1].lost) == 4  # in two sessions, under one number


def test_a_trial_whose_run_directory_cannot_be_written_stops_the_study_and_is_not_spent(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    losing: Callable[..., Any],
) -> None:
    # lost, and nothing can be kept where it runs: evaluated again at once it could only fail
    # as an error of its own, which would end it for good. The study stops instead, the trial
    # still to be evaluated, and a resume evaluates it once the directory can be written
    problem, output = write_problem(), tmp_path / "s"
    probe = losing({300.0: 1}, unwritable=True)
    with pytest.raises(OptimizationError, match=r"run directory cannot be written.*--resume"):
        grid(problem, output, probe)
    assert endings(output) == ["recorded", None]  # the third point was never proposed
    (lost,) = ledger(output).entries[1].lost
    assert lost["cause"] == "infrastructure" and "Input/output error" in lost["message"]
    assert (tmp_path / "counts" / "300.0.count").read_text() == "1"  # not evaluated again
    report = grid(problem, output, losing({300.0: 1}), resume=True)
    assert [(t.number, t.status) for t in report.trials] == [(n, "valid") for n in range(3)]
    assert [t.candidate[RADIUS] for t in report.trials] == GRID


def test_a_trial_a_stopped_session_left_is_evaluated_again_and_counts_once(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    losing: Callable[..., Any],
) -> None:
    # left running by a killed session, with and without what it began: no trial is spent on it
    problem, output = write_problem(), tmp_path / "s"
    probe = losing({})
    optimize_problem(problem, [probe], output, trials=2, seed=1)
    number = left_running(output, problem, directory=True)
    left = output / f"trial-{number:06d}"
    before = {path.relative_to(left) for path in left.rglob("*")}
    report = optimize_problem(problem, [probe], output, trials=4, seed=1, resume=True)
    assert [t.status for t in report.trials] == ["valid"] * 4  # 3 trials before, and one new
    recovered = report.trials[number]
    assert recovered.recovered and recovered.status == "valid"
    after = {path.relative_to(left) for path in left.rglob("*")}
    assert before <= after  # what it left stays beside the new attempts, which alone count


@pytest.mark.parametrize("failing", ["forget_accepted", "unlink"])
def test_a_filesystem_that_fails_as_a_trial_is_taken_up_again_does_not_end_the_trial(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    losing: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
    failing: str,
) -> None:
    # what an interrupted evaluation left in the trial's directory is cleared before the trial
    # is evaluated again (what it accepted, the owner file of a session that died): where the
    # filesystem fails that, nothing of the candidate ran. It used to end the trial with an
    # error, for good; the trial stays running, and is evaluated once the filesystem is back
    from k4opt.execution import _attempts, _session

    problem, output = write_problem(), tmp_path / "s"
    probe = losing({})
    optimize_problem(problem, [probe], output, trials=1, seed=1)
    number = left_running(output, problem, directory=True)
    owned = output / f"trial-{number:06d}" / "owner.json"
    dead = {"workspace": "w", "host": socket.gethostname(), "pid": _dead_pid(), "at": 0}
    owned.write_text(json.dumps(dead))
    eio = OSError(errno.EIO, "Input/output error")
    with monkeypatch.context() as patched:
        if failing == "forget_accepted":

            def forget(root: Path, plan: Any) -> None:
                raise eio

            patched.setattr(_session, "forget_accepted", forget)
        else:
            unlink = Path.unlink

            def failed(self: Path, missing_ok: bool = False) -> None:
                if self == owned:  # the dead session's owner file cannot be removed
                    raise eio
                unlink(self, missing_ok=missing_ok)

            patched.setattr(_attempts.Path, "unlink", failed)
        with pytest.raises(OptimizationError, match=r"cannot be written.*Input/output error"):
            optimize_problem(problem, [probe], output, trials=2, seed=1, resume=True)
    assert endings(output)[number] is None  # no ending: still to be evaluated
    (lost,) = ledger(output).entries[number].lost
    assert lost["cause"] == "infrastructure" and "Input/output error" in lost["message"]
    # the filesystem is back: the same trial, under its number, with its values
    report = optimize_problem(problem, [probe], output, trials=2, seed=1, resume=True)
    assert [t.status for t in report.trials] == ["valid", "valid"]
    assert report.trials[number].recovered
    assert endings(output)[number] == "recorded"
    assert len(ledger(output).entries[number].lost) == 1  # the loss stays in its ledger


@pytest.mark.parametrize(
    ("raised", "ends"),
    [
        (OSError(errno.ESTALE, "Stale file handle"), None),  # cannot say: still to be evaluated
        (FileNotFoundError(errno.ENOENT, "No such file or directory"), "error"),  # went: changed
    ],
)
def test_inputs_that_cannot_be_listed_end_a_trial_only_where_they_went(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    losing: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
    raised: OSError,
    ends: str | None,
) -> None:
    # the files the stages read are listed again before each candidate. A filesystem that
    # cannot list them says nothing of them: the trial stays to be evaluated, and is once the
    # filesystem is back. A directory that went is a change of what the session evaluates with
    from k4opt.execution._baseline import Baseline

    problem, output = write_problem(), tmp_path / "s"
    probe = losing({})
    verify_inputs = Baseline.verify_inputs

    def unlisted() -> dict[str, Any]:
        raise raised

    def failing(self: Baseline) -> None:
        self._listed = unlisted
        verify_inputs(self)

    with monkeypatch.context() as patched:
        patched.setattr(Baseline, "verify_inputs", failing)
        with pytest.raises(OptimizationError, match=raised.strerror):
            optimize_problem(problem, [probe], output, trials=1, seed=1)
    assert endings(output) == [ends]
    if ends is None:
        report = optimize_problem(problem, [probe], output, trials=1, seed=1, resume=True)
        assert [t.status for t in report.trials] == ["valid"]
        assert endings(output) == ["recorded"]


def test_a_record_that_cannot_be_read_back_leaves_its_trial_running_and_is_kept_on_resume(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    losing: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # the trial was evaluated and its record published; reading it back before the ledger keeps
    # it meets an I/O error. That ended the trial with an error, for good, its valid record
    # beside it: it stays running, and a resume keeps it with its record, not evaluated again
    problem, output = write_problem(), tmp_path / "s"
    probe = losing({})
    record = output / "trial-000000" / "summary.json"
    read_bytes, failed = Path.read_bytes, []

    def failing(self: Path) -> bytes:
        if self == record and not failed:
            failed.append(1)
            raise OSError(errno.EIO, "Input/output error")
        return read_bytes(self)

    with monkeypatch.context() as patched:
        patched.setattr(Path, "read_bytes", failing)
        with pytest.raises(OptimizationError, match=r"left running.*Input/output error"):
            optimize_problem(problem, [probe], output, trials=1, seed=1)
    assert failed and endings(output) == [None] and record.is_file()
    report = optimize_problem(problem, [probe], output, trials=1, seed=1, resume=True)
    assert [t.status for t in report.trials] == ["valid"] and report.trials[0].recovered
    assert endings(output) == ["recorded"] and ledger(output).entries[0].lost == ()


@pytest.mark.parametrize("site", ["_validate", "reuse", "recover"])
def test_a_record_a_resume_cannot_look_at_leaves_its_trial_running_never_evaluated_again(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    losing: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
    site: str,
) -> None:
    # a trial left running with its record: a resume that took a record it could not look at
    # for none evaluated it again, found the record, and ended the trial with an error for good
    # (or stopped, saying the trial holds no record). Each look a resume takes, failed in turn
    problem, output = write_problem(), tmp_path / "s"
    probe = losing({})
    record = output / "trial-000000" / "summary.json"
    read_bytes = Path.read_bytes

    def unread(self: Path) -> bytes:
        if self == record:
            raise OSError(errno.EIO, "Input/output error")
        return read_bytes(self)

    with monkeypatch.context() as patched:
        patched.setattr(Path, "read_bytes", unread)
        with pytest.raises(OptimizationError, match="left running"):
            optimize_problem(problem, [probe], output, trials=1, seed=1)
    assert endings(output) == [None] and record.is_file()
    attempts = sorted(record.parent.rglob("*.outcome.json"))
    stat, failed = os.stat, []

    def failing(path: Any, *args: Any, **more: Any) -> Any:
        if os.fspath(path) == str(record) and not failed:
            frame = sys._getframe(1)
            while frame is not None and frame.f_code.co_name != site:
                frame = frame.f_back
            if frame is not None:
                failed.append(site)
                raise OSError(errno.ESTALE, "Stale file handle", os.fspath(path))
        return stat(path, *args, **more)

    with monkeypatch.context() as patched:
        patched.setattr(os, "stat", failing)
        with pytest.raises(K4OptError, match="Stale file handle"):  # the study stops, as it was
            optimize_problem(problem, [probe], output, trials=1, seed=1, resume=True)
    assert failed == [site] and endings(output) == [None]
    report = optimize_problem(problem, [probe], output, trials=1, seed=1, resume=True)
    assert [t.status for t in report.trials] == ["valid"] and report.trials[0].recovered
    assert endings(output) == ["recorded"] and ledger(output).entries[0].lost == ()
    assert sorted(record.parent.rglob("*.outcome.json")) == attempts  # never evaluated again


def test_a_worker_of_this_machine_that_refuses_the_session_loses_its_task_never_its_trial(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    losing: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # the first worker runs as the session; those started after it find another environment
    # and refuse it, before they run anything: as a job's refusal, an environment's loss. It
    # ended the trial whose task it was given with an error, for good
    from k4opt.execution import _process

    problem, output = write_problem(), tmp_path / "s"
    probe = losing({})
    popen, spawned = _process.subprocess.Popen, []

    def other(argv: Any, **more: Any) -> Any:
        if _process._MAIN in argv:  # a worker, not another program the coordinator starts
            spawned.append(1)
            if len(spawned) > 1:
                more["env"] = {**more["env"], "K4OPT_TEST_ANOTHER_ENVIRONMENT": "1"}
        return popen(argv, **more)

    stopped: list[str] = []
    with monkeypatch.context() as patched:
        patched.setattr(_process.subprocess, "Popen", other)
        try:
            grid(problem, output, probe, workers=2)
        except OptimizationError as exc:  # lost as often as it may be: still to be evaluated
            stopped.append(str(exc))
    assert len(spawned) > 1
    assert all("(environment)" in said for said in stopped)
    assert "error" not in endings(output)
    # lost as often as the trial may be (its ledger says so); never as an attempt of its task
    # that ran again as another: this machine would refuse the next attempt as it did the last
    lost = [loss for entry in ledger(output).entries for loss in entry.lost]
    assert lost and all(loss["cause"] == "environment" for loss in lost)
    assert not [
        loss
        for record in output.glob("trial-*/summary.json")
        for loss in _losses(json.loads(record.read_text()))
    ]
    report = grid(problem, output, probe, resume=True)
    assert [t.status for t in report.trials] == ["valid"] * len(GRID)


@pytest.mark.parametrize("look", ["stat", "lstat"])
def test_a_trial_directory_the_filesystem_cannot_look_at_is_lost_and_evaluated_again(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    losing: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
    look: str,
) -> None:
    # before anything of the candidate is made, its directory is looked at: as the trial is
    # requested (stat: is it evaluated again, beside what an evaluation left?), and as the
    # session checks it (lstat); an I/O error at either ended the trial with an error, for good
    # (the request took it for a new directory, which the check then found there). Lost, it is
    # evaluated again: at once, if the filesystem is back, and by a resume if it never was in
    # that session
    problem, output = write_problem(), tmp_path / "s"
    probe = losing({})
    trial = output / "trial-000000"
    looked, failed = getattr(os, look), []

    def failing(path: Any, *args: Any, **more: Any) -> Any:
        if os.fspath(path) == str(trial) and len(failed) < limit:
            failed.append(1)
            raise OSError(errno.EIO, "Input/output error", os.fspath(path))
        return looked(path, *args, **more)

    limit = 1  # once: evaluated again in the same session
    with monkeypatch.context() as patched:
        patched.setattr(os, look, failing)
        report = optimize_problem(problem, [probe], output, trials=1, seed=1)
    assert failed and [t.status for t in report.trials] == ["valid"]
    (lost,) = ledger(output).entries[0].lost
    assert lost["cause"] == "infrastructure" and "Input/output error" in lost["message"]

    output, trial, limit = tmp_path / "t", tmp_path / "t" / "trial-000000", 99
    with monkeypatch.context() as patched:  # for good, in this session: it stops, the trial left
        patched.setattr(os, look, failing)
        with pytest.raises(OptimizationError, match="Input/output error"):
            optimize_problem(problem, [probe], output, trials=1, seed=1)
    assert endings(output) == [None]
    report = optimize_problem(problem, [probe], output, trials=1, seed=1, resume=True)
    assert [t.status for t in report.trials] == ["valid"] and endings(output) == ["recorded"]


@pytest.mark.parametrize("host", ["this", "another"])
def test_a_resume_takes_over_a_trial_directory_a_killed_session_owned(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    losing: Callable[..., Any],
    host: str,
) -> None:
    """Under the study's lock, which a person removed if a killed session left one: no other
    session works on the study, wherever the one that owned the directory ran."""
    problem, output = write_problem(), tmp_path / "s"
    probe = losing({})
    optimize_problem(problem, [probe], output, trials=1, seed=1)
    number = left_running(output, problem, directory=True)
    owned = output / f"trial-{number:06d}" / "owner.json"
    dead = {"workspace": "w", "host": socket.gethostname(), "pid": _dead_pid(), "at": 0}
    if host == "another":  # where a process of the same number runs here, and says nothing
        dead |= {"host": "elsewhere", "pid": os.getpid()}
    owned.write_text(json.dumps(dead))
    report = optimize_problem(problem, [probe], output, trials=2, seed=1, resume=True)
    assert report.trials[number].status == "valid"
    assert not owned.exists()  # released by the evaluation that took it over


def test_a_resume_never_takes_over_a_trial_directory_a_running_process_owns(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    losing: Callable[..., Any],
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    probe = losing({})
    optimize_problem(problem, [probe], output, trials=1, seed=1)
    number = left_running(output, problem, directory=True)
    owned = output / f"trial-{number:06d}" / "owner.json"
    alive = {"workspace": "w", "host": socket.gethostname(), "pid": os.getppid(), "at": 0}
    owned.write_text(json.dumps(alive))
    with pytest.raises(OptimizationError, match="is in use"):
        optimize_problem(problem, [probe], output, trials=2, seed=1, resume=True)
    assert endings(output)[number] is None  # still to be evaluated


def _losses(data: Any) -> list[dict[str, Any]]:
    """Every attempt a record says was lost, wherever it says it."""
    if isinstance(data, list):
        return [loss for item in data for loss in _losses(item)]
    if not isinstance(data, dict):
        return []
    found = [loss for loss in data.get("lost") or () if isinstance(loss, dict)]
    return found + [loss for key, value in data.items() if key != "lost" for loss in _losses(value)]


def _dead_pid() -> int:
    """The pid of a process of this host that no longer runs."""
    pid = os.fork()
    if pid == 0:
        os._exit(0)
    os.waitpid(pid, 0)
    return pid
