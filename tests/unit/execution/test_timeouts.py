"""Time limits of tasks, as the problem sets them, kept by real worker processes on a fake stack.

What a task does in a worker is told through the environment (``test.worker_probe``, the fake
``ddsim`` and ``podio`` of :mod:`tests.support.stack`); the limits are short, and every wait for
what a test cannot see directly is bounded (:func:`~tests.support.stack.eventually`).
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.evaluation import Status
from k4opt.execution import EvaluationSession, RunError, RunOutcome, _describe, _process
from k4opt.execution.errors import InfrastructureLossError
from k4opt.record import SUMMARY_NAME
from tests.support import stack
from tests.support.common import accepted
from tests.support.problems import statistics
from tests.support.stack import alive, eventually
from tests.unit.execution.test_parallel import (  # noqa: F401 - mini_k4geo is a fixture
    GAMMA_CELLS,
    RADIUS,
    classes_of,
    mini_k4geo,
    probe,
    verified,
    write_problem,
)

pytestmark = pytest.mark.skipif(
    not Path("/proc/self/stat").exists(), reason="watches processes through /proc"
)


@pytest.fixture
def session(tmp_path: Path, doc: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """Open a session of a problem whose ``gamma`` sample a ``test.worker_probe`` bound as ``p``
    measures, with one worker: ``p`` may take ``evaluator`` seconds, the simulation of ``gamma``
    ``simulation`` seconds, and every stage and evaluation ``default`` seconds unless it says
    otherwise; ddsim marks its start and end in ``marks``; closed after the test."""
    stack.install(monkeypatch)
    monkeypatch.setattr(_process, "_GRACE", 1.0)  # SIGKILL soon after SIGTERM
    opened: list[EvaluationSession] = []

    def open_(
        *,
        evaluator: float | None = None,
        simulation: float | None = None,
        default: float | None = None,
        workers: int | str = 1,
        marks: Path | None = None,
    ) -> EvaluationSession:
        if marks is not None:
            stack.install(monkeypatch, marks)
        problem = limited(
            write_problem(tmp_path / "probe.yaml", doc, ("p",)), evaluator, simulation, default
        )
        opened.append(
            EvaluationSession.open(
                problem, classes_of(problem), judgings=[GAMMA_CELLS], workers=workers
            )
        )
        return opened[-1]

    yield open_
    for each in opened:
        each.close()
    assert stack.workers() == []  # no worker, nor any process of one, outlives its session


def limited(
    problem: Path, evaluator: float | None, simulation: float | None, default: float | None
) -> Path:
    """``problem`` with these time limits (none where ``None``)."""
    doc = yaml.safe_load(problem.read_text())
    if evaluator is not None:
        doc["evaluators"]["p"]["timeout"] = evaluator
    if simulation is not None:
        doc["samples"]["gamma"]["simulation"]["timeout"] = simulation
    if default is not None:
        doc["timeout"] = default
    problem.write_text(yaml.safe_dump(doc))
    return problem


def evaluated(session: EvaluationSession, output: Path) -> RunOutcome:
    outcome = session.evaluate({RADIUS: 450.0}, output, statistics(session.spec))
    assert isinstance(outcome, RunOutcome)
    return outcome


def test_an_evaluation_that_runs_too_long_fails_and_its_worker_is_replaced(
    tmp_path: Path, session: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    marks = tmp_path / "marks"
    marks.mkdir()
    # each worker keeps the environment it started with: both runs are told at once
    told = {"a.p": {"mark": str(marks / "a"), "sleep": 600}, "b.p": {"mark": str(marks / "b")}}
    probe(monkeypatch, **told)
    opened = session(evaluator=1.0)
    outcome = evaluated(opened, tmp_path / "a")
    # an execution failure of the candidate, recorded: never a framework error
    assert outcome.candidate.status == Status.FAILED
    message = outcome.candidate.message or ""
    assert "gamma/p failed: gamma/p ran longer than the evaluator timeout (1 s)" in message
    summary = verified(outcome)  # the record holds up, read back without the session
    log = tmp_path / "a" / summary["samples"]["gamma"]["evaluations"]["p"]["log"]
    assert log.is_file()  # its log is kept
    stopped = int((marks / "a").read_text())
    assert eventually(lambda: not alive(stopped))  # its worker was stopped, and is gone
    # the next candidate's evaluation runs in a new worker, which takes the slot again
    again = evaluated(opened, tmp_path / "b")
    assert again.candidate.status == Status.VALID, again.candidate.message
    assert int((marks / "b").read_text()) != stopped


def test_an_evaluator_whose_creation_hangs_is_stopped_with_what_it_printed(
    tmp_path: Path, session: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    probe(monkeypatch, init={"print": "loading the model", "sleep": 600})
    outcome = evaluated(session(evaluator=1.0), tmp_path / "a")
    assert outcome.candidate.status == Status.FAILED
    assert "ran longer than the evaluator timeout (1 s)" in (outcome.candidate.message or "")
    log = tmp_path / "a" / verified(outcome)["samples"]["gamma"]["evaluations"]["p"]["log"]
    assert "loading the model" in log.read_text()  # created where its evaluate() prints


def test_a_worker_that_ignores_sigterm_is_killed(
    tmp_path: Path, session: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    marks = tmp_path / "marks"
    marks.mkdir()
    probe(monkeypatch, p={"mark": str(marks / "pid"), "ignore_term": True, "sleep": 600})
    outcome = evaluated(session(evaluator=1.0), tmp_path / "a")
    assert outcome.candidate.status == Status.FAILED
    assert eventually(lambda: not alive(int((marks / "pid").read_text())))


def test_a_worker_that_does_not_end_though_it_was_killed_holds_up_no_other(
    tmp_path: Path, session: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # it waits for a filesystem that does not respond, which no signal ends: its evaluation is
    # lost, never the candidate's failure, and the session goes on and closes without it
    stuck: list[subprocess.Popen[bytes]] = []

    class Stuck(subprocess.Popen[bytes]):
        """A process that, if it is a worker, no signal ends."""

        def send_signal(self, sig: int) -> None:
            if _process._MAIN not in self.args:
                super().send_signal(sig)
            elif self not in stuck:
                stuck.append(self)

        def wait(self, timeout: float | None = None) -> int:
            assert timeout is not None or self not in stuck, "it is waited for without end"
            return super().wait(timeout)

    monkeypatch.setattr(_process, "_KILLED", 0.2, raising=False)
    monkeypatch.setattr(_process, "_GRACE", 0.2)
    monkeypatch.setattr(_process.os, "killpg", lambda group, signum: None)
    probe(monkeypatch, **{"a.p": {"sleep": 600}, "b.p": {}})
    with monkeypatch.context() as patched:
        patched.setattr(_process.subprocess, "Popen", Stuck)
        opened = session(evaluator=0.5)
        try:
            says = "gamma/p: its worker process could not be stopped"
            with pytest.raises(InfrastructureLossError, match=says):
                evaluated(opened, tmp_path / "a")
            assert not (tmp_path / "a" / SUMMARY_NAME).exists()  # no verdict
        finally:
            for process in stuck:
                os.kill(process.pid, signal.SIGKILL)
                subprocess.Popen.wait(process, 10.0)
    assert evaluated(opened, tmp_path / "b").candidate.status == Status.VALID


def test_what_a_task_started_is_stopped_with_it(
    tmp_path: Path, session: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    child = tmp_path / "child"
    probe(monkeypatch, p={"child": str(child), "sleep": 600})
    outcome = evaluated(session(evaluator=1.0), tmp_path / "a")
    assert outcome.candidate.status == Status.FAILED
    assert eventually(lambda: not alive(int(child.read_text())))  # no orphan outlives it


def test_tasks_that_run_out_of_time_one_after_another_never_stop_the_session(
    tmp_path: Path, session: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # unlike a worker killed from outside, a time limit reached is the candidate's: each fails
    # its task, recorded, and is never run again
    probe(monkeypatch, p={"sleep": 600})
    opened = session(evaluator=0.5)
    for name in "abcd":
        outcome = evaluated(opened, tmp_path / name)
        assert outcome.candidate.status == Status.FAILED
        assert "the evaluator timeout (0.5 s)" in (outcome.candidate.message or "")


def test_only_the_task_that_ran_out_of_time_fails(
    tmp_path: Path, session: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # two workers: the simulation of the other sample, and its evaluation, are not touched
    probe(monkeypatch, p={"sleep": 600})
    outcome = evaluated(session(evaluator=1.0, workers=2), tmp_path / "a")
    results = {r.id.label: r.status for r in outcome.candidate.results.values()}
    assert results["gamma/p"] == Status.FAILED
    assert results["pion/test.cell_count"] == results["gamma/test.cell_count"] == Status.VALID


def test_a_geometry_that_takes_too_long_is_lost_never_failed(
    tmp_path: Path, session: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # no option sets it: k4opt's own work on files, limited so that a stall holds no worker
    monkeypatch.setattr(_describe, "GEOMETRY_TIMEOUT", 1.0)
    probe(monkeypatch, materialize={"sleep": 600})
    opened = session()
    says = "geometry: k4opt's own work on its files had not ended after 1 s"
    with pytest.raises(InfrastructureLossError, match=says) as raised:
        opened.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(opened.spec))
    assert "attempt 3" in str(raised.value)  # tried again before
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()  # no record, no verdict


def test_a_simulation_that_runs_too_long_is_stopped_by_its_stage_with_its_logs(
    tmp_path: Path, session: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    control = {"gamma": {"sleep": 600}}
    monkeypatch.setenv("PYTEST_FAKE_DDSIM", json.dumps(control))
    outcome = evaluated(session(simulation=1.0), tmp_path / "a")
    simulated = verified(outcome)["samples"]["gamma"]["stages"]["simulation"]
    assert "ddsim ran longer than 1 s and was killed" in simulated["message"]
    assert (simulated["timeout"], simulated["returncode"]) == (1.0, None)
    assert (accepted(tmp_path / "a", "samples/gamma/simulation") / "ddsim.stderr.log").is_file()
    assert outcome.candidate.stage("simulation", "pion").status == "done"  # (not limited)


def test_a_stage_whose_own_work_hangs_after_its_program_is_stopped_by_its_worker(
    tmp_path: Path, session: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # ddsim ended in time, but reading its output never does: the worker's own deadline stops it.
    # Its limit leaves ddsim the time to start on a busy machine, and one attempt is waited for
    monkeypatch.setattr(_process, "_BACKSTOP", 0.5)
    monkeypatch.setattr(_process.ProcessBackend, "retries", 0)
    marks = tmp_path / "marks"
    marks.mkdir()
    monkeypatch.setenv("PYTEST_FAKE_PODIO_SLEEP", "600")  # the output of every sample's simulation
    opened = session(default=8.0, workers=2, marks=marks)
    says = r"simulation: k4opt's own work .* after its timeout of 8 s and 0.5 s more"
    with pytest.raises(InfrastructureLossError, match=says):
        opened.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(opened.spec))
    assert list(marks.glob("*.ended"))  # it was the reading that was stopped, not ddsim
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()  # so no verdict


def test_the_problem_s_timeout_limits_every_stage_and_evaluation_without_one_of_its_own(
    tmp_path: Path, session: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    probe(monkeypatch, p={"sleep": 600})
    outcome = evaluated(session(default=2.0, simulation=60), tmp_path / "a")
    assert "gamma/p ran longer than the evaluator timeout (2 s)" in (
        outcome.candidate.message or ""
    )
    summary = verified(outcome)
    assert summary["problem"]["definition"]["timeout"] == 2.0  # the problem, as the record has it
    stages = summary["samples"]["gamma"]["stages"]
    assert stages["simulation"]["timeout"] == 60.0  # its own, not the problem's


@pytest.mark.parametrize("limit", ["evaluator", "default"])
def test_a_problem_that_limits_its_evaluations_is_checked_but_not_evaluated_inline(
    tmp_path: Path, session: Any, limit: str
) -> None:
    # nothing stops an evaluation in the session's own process: no limit is claimed that is not
    # kept; a candidate is still checked (a dry run), and a stage's limit alone stops its program
    opened = session(workers="inline", **{limit: 5.0})
    opened.check({RADIUS: 450.0}, statistics(opened.spec))
    with pytest.raises(RunError, match=r"timeout: an evaluation .* cannot be stopped.*--workers"):
        opened.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(opened.spec))
    assert not (tmp_path / "a").exists()
    session(workers="inline", simulation=5.0).check_limits()
