"""A candidate evaluated as Slurm jobs: the batch backend every batch system shares, over
:class:`~k4opt.execution.batch.slurm.SlurmJobs` and the fake Slurm commands of
:mod:`tests.support.fake_slurm`, whose jobs run the very job, recipe and worker a node would."""

from __future__ import annotations

import json
import os
import shlex
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from k4opt.execution import Activity, EvaluationSession, RunOutcome, RunRequest
from k4opt.execution.batch import Batch, JobState, Timing, _mounts
from k4opt.execution.batch.slurm import SlurmJobs, SlurmSettings
from k4opt.execution.errors import ResourceLossError
from k4opt.record import SUMMARY_NAME
from k4opt.software.recipe import Recipe
from tests.support import stack
from tests.support.alone import written
from tests.support.batch import recipe_for_this_process
from tests.support.common import scientific
from tests.support.fake_slurm import FakeSlurm
from tests.support.problems import evaluated, statistics
from tests.support.specs import open_spec
from tests.unit.execution.test_batch import OWNER, local, mini_k4geo, problem, sessions
from tests.unit.execution.test_parallel import GAMMA_CELLS, RADIUS, probe

__all__ = ["mini_k4geo", "problem", "sessions"]  # the fixtures of the batch backend's tests

FAST = Timing(poll=0.2, patience=10.0, grace=2.0, overrun=60.0)


@pytest.fixture
def slurm(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeSlurm]:
    """The fake Slurm, whose jobs run on this machine: every path of it is theirs to see, which
    no filesystem check could say of a disk of this machine (it is the only one of the test)."""
    monkeypatch.setattr(_mounts, "local_paths", lambda paths, mountinfo=None: [])
    fake = FakeSlurm(tmp_path / "slurm")
    yield fake
    fake.shutdown()


def recipe() -> Recipe:
    """This process's environment, made from a node's: and its home, which a Slurm job takes
    from the machine it runs on (``--export=NIL``), not from where it was submitted."""
    home = f"export HOME={shlex.quote(os.environ['HOME'])}"
    return Recipe((home, *recipe_for_this_process().commands))


def on_slurm(
    problem: Path, slurm: FakeSlurm, sessions: list[EvaluationSession], **batch: Any
) -> EvaluationSession:
    """A session of ``problem`` whose tasks run as jobs of the fake Slurm."""
    settings = SlurmSettings(slurm.root / "ops", commands=str(slurm.bin), timeout=30.0)
    given = Batch(
        SlurmJobs(settings, 3600, "test"),
        recipe(),
        batch.pop("capacity", 2),
        slurm.root / "batch",
        timing=FAST,
        **batch,
    )
    session = open_spec(problem, judgings=[GAMMA_CELLS], workers=given, observe="none")
    sessions.append(session)
    return session


def test_a_candidate_whose_tasks_ran_as_slurm_jobs_has_the_record_of_one_a_worker_ran(
    tmp_path: Path,
    problem: Path,
    slurm: FakeSlurm,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stack.install(monkeypatch, **{"gamma": {"hits": [[1, 2], [3], [4, 5, 6]]}})
    probe(monkeypatch)
    here = evaluated(local(problem, sessions), {RADIUS: 450.0}, tmp_path / "here")
    session = on_slurm(problem, slurm, sessions)  # with the job that checks where jobs run
    with session.owned(None, OWNER, read=[problem.parent], write=tmp_path):
        there = evaluated(session, {RADIUS: 450.0}, tmp_path / "there")
    assert isinstance(here, RunOutcome) and isinstance(there, RunOutcome)
    assert there.candidate.status == "valid", there.candidate.message
    assert scientific(written(here)) == scientific(written(there))
    summary = json.loads(there.summary_path.read_text())
    execution = summary["environment"]["observed"]["execution"]
    assert (execution["backend"], execution["jobs"]) == ("batch", "slurm")
    assert execution["where"] == {
        "kind": "slurm", "user": slurm.user, "cluster": "fakecluster", "commands": str(slurm.bin),
    }  # fmt: skip
    # every task that writes ran as a Slurm job, and the preflight before them
    submitted = [call for call in slurm.calls("sbatch") if "--parsable" in call["args"]]
    ran = [task for task in there.candidate.plan.tasks if task.directory is not None]
    assert len(submitted) == len(ran) + 1
    assert all("--export=NIL" in call["args"] for call in submitted)
    assert {job.state for job in slurm.jobs.all()} == {JobState.ENDED}
    assert not slurm.jobs.poisoned.exists()  # nothing of the node's start-up ran


def test_a_candidate_with_more_tasks_than_jobs_slurm_takes_is_evaluated_as_they_end(
    tmp_path: Path,
    problem: Path,
    slurm: FakeSlurm,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # a limit of one job in the queue and four slots: what Slurm refuses is submitted as jobs end,
    # said to who watches, and lost no attempt
    stack.install(monkeypatch)
    probe(monkeypatch)
    slurm.configure(submit_limit=1)
    session = on_slurm(problem, slurm, sessions, preflight=False, capacity=4)
    told: list[Activity] = []
    requests = [
        RunRequest({RADIUS: radius}, tmp_path / f"{radius:g}", statistics(session.spec))
        for radius in (450.0, 470.0)
    ]
    with session.owned(None, OWNER), session.evaluate_each(requests, activity=told.append) as each:
        outcomes = [outcome for _, outcome in each]
    for outcome in outcomes:
        assert isinstance(outcome, RunOutcome), outcome
        assert outcome.candidate.status == "valid", outcome.candidate.message
        assert '"lost"' not in outcome.summary_path.read_text()
    assert ("Slurm takes no more jobs of yours for now (QOSMaxSubmitJobPerUserLimit)",) in {
        now.waits for now in told
    }
    assert told[-1].waits == ()


@pytest.mark.parametrize(
    ("ddsim", "ended_with"),
    [
        ({"kill": "self"}, None),  # the cgroup killed ddsim: the outcome says it was killed
        ({"exit": 3}, "failed"),  # it failed for it: no verdict on the candidate
    ],
)
def test_a_program_slurm_killed_at_the_memory_limit_stops_the_candidate_saying_what_to_give(
    tmp_path: Path,
    problem: Path,
    slurm: FakeSlurm,
    sessions: list[EvaluationSession],
    monkeypatch: pytest.MonkeyPatch,
    ddsim: dict[str, Any],
    ended_with: str | None,
) -> None:
    # Slurm's cgroup kills one program of the job, the job writes its outcome and ends; the
    # queue says how the job ended at once, the accounting only a moment later that a step ran
    # out of memory. The outcome waits for it: the loss is the memory's, never tried again in
    # the same memory, and never a verdict on the candidate
    stack.install(monkeypatch, **{"gamma": ddsim})
    probe(monkeypatch)
    slurm.configure(step_oom=["gamma/simulation"], accounting_delay=1.5)
    session = on_slurm(problem, slurm, sessions, preflight=False)
    with session.owned(None, OWNER), pytest.raises(ResourceLossError) as raised:
        evaluated(session, {RADIUS: 450.0}, tmp_path / "a")
    said = str(raised.value)
    assert "went beyond its memory" in said and "--memory" in said, said
    if ended_with is not None:
        assert "the task ended with" in said
    submitted = [call for call in slurm.calls("sbatch") if "--parsable" in call["args"]]
    simulations = [call for call in submitted if call["args"][2].endswith(" gamma/simulation")]
    assert len(simulations) == 1  # one job: the same memory would be too little again
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()
    assert not slurm.jobs.live()
