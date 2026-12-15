"""A study whose tasks run as Slurm jobs (the fake Slurm commands of
:mod:`tests.support.fake_slurm`, over the real :class:`~k4opt.execution.batch.slurm.SlurmJobs`)
is the study its worker processes run; one whose coordinator was killed resumes, on Slurm or on
this machine, with no job of it left behind."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from k4opt.execution.batch import SCHEDULERS_NAME, Batch, JobState, Timing, _mounts
from k4opt.execution.batch.slurm import SlurmJobs, SlurmSettings
from k4opt.software.recipe import Recipe
from tests.support.batch import recipe_for_this_process
from tests.support.evaluators import trade_off
from tests.support.fake_slurm import FakeSlurm
from tests.support.studies import optimize_problem
from tests.unit.optimization.conftest import RADIUS, Told
from tests.unit.optimization.test_batch_studies import (
    GRID,
    REPOSITORY,
    delays,
    outcomes,
    records,
    told_by_trial,
)

FAST = Timing(poll=0.2, patience=10.0, grace=2.0, overrun=120.0)


@pytest.fixture
def slurm(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeSlurm]:
    """The fake Slurm, its commands first on the ``PATH`` (as on a login node), whose jobs run
    on this machine: every path of it is theirs to see."""
    monkeypatch.setattr(_mounts, "local_paths", lambda paths, mountinfo=None: [])
    fake = FakeSlurm(tmp_path / "slurm")
    monkeypatch.setenv("PATH", f"{fake.bin}{os.pathsep}{os.environ['PATH']}")
    yield fake
    fake.shutdown()


def recipe() -> Recipe:
    home = f"export HOME={shlex.quote(os.environ['HOME'])}"  # a node's own otherwise
    return Recipe((home, *recipe_for_this_process().commands))


def on_slurm(slurm: FakeSlurm, capacity: int = 2, **more: Any) -> Batch:
    settings = SlurmSettings(slurm.root / "ops", commands=str(slurm.bin), timeout=30.0)
    return Batch(
        SlurmJobs(settings, 3600, "test"),
        recipe(),
        capacity,
        slurm.root / "batch",
        timing=FAST,
        **{"preflight": False} | more,
    )


def test_a_grid_study_run_as_slurm_jobs_is_the_study_its_workers_run(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    slurm: FakeSlurm,
    told: Told,
) -> None:
    # the same seeds and inputs: the same configuration, records, statuses and feedback,
    # whatever order the jobs end in; only how and where the tasks ran differs
    problem = write_problem()
    grid = {RADIUS: GRID}
    here = optimize_problem(problem, [trade_off()], tmp_path / "here", grid=grid, workers=2)
    first = len(told.told)
    slurm.configure(faults=delays(3, ["geometry", "test.trade_off"], len(GRID)))
    there = optimize_problem(
        problem,
        [trade_off()],
        tmp_path / "there",
        grid=grid,
        workers=on_slurm(slurm, preflight=True),
    )
    a, b = (
        json.loads((p / "study.json").read_text()) for p in (tmp_path / "here", tmp_path / "there")
    )
    assert a["identity"] == b["identity"] and a["scope"] == b["scope"]
    assert records(tmp_path / "here") == records(tmp_path / "there")
    assert outcomes(tmp_path / "here") == outcomes(tmp_path / "there")
    assert told_by_trial(told, first) == told_by_trial(told, 0, first)
    assert len(here.trials) == len(there.trials) == len(GRID)
    summary = json.loads((tmp_path / "there" / "trial-000000" / "summary.json").read_text())
    execution = summary["environment"]["observed"]["execution"]
    assert (execution["backend"], execution["jobs"]) == ("batch", "slurm")
    assert summary["geometry"]["ran"]["job"].isdigit()
    assert not slurm.jobs.live()


KILLED = """
import os, signal, sys, types
from pathlib import Path
sys.path.insert(0, sys.argv[5])
tests = types.ModuleType("tests")
tests.__path__ = [sys.argv[5] + "/tests"]
sys.modules["tests"] = tests
from k4opt.execution.batch import Batch, Timing, _mounts
from k4opt.execution.batch.slurm import SlurmJobs, SlurmSettings
from k4opt.software.recipe import Recipe
from tests.support.batch import recipe_for_this_process
from tests.support.evaluators import trade_off
from tests.support.studies import optimize_problem

problem, output, root, home = sys.argv[1:5]
_mounts.local_paths = lambda paths, mountinfo=None: []
real = SlurmJobs.submit
made = []

def submit(self, request):
    job = real(self, request)
    made.append(job)
    if len(made) == 3:  # some jobs under way: nothing of this process runs any more
        os.kill(os.getpid(), signal.SIGKILL)
    return job

SlurmJobs.submit = submit
settings = SlurmSettings(Path(root) / "ops", commands=str(Path(root) / "bin"), timeout=30.0)
recipe = Recipe(("export HOME=" + home, *recipe_for_this_process().commands))
batch = Batch(
    SlurmJobs(settings, 3600, "test"), recipe, 2, Path(root) / "batch",
    timing=Timing(poll=0.2, patience=10.0, grace=2.0, overrun=120.0), preflight=False,
)
optimize_problem(Path(problem), [trade_off()], Path(output), grid={"radius": %s}, workers=batch)
"""


@pytest.mark.parametrize("resumed_on", ["slurm", "local"])
def test_a_study_whose_coordinator_was_killed_resumes_with_no_slurm_job_left_behind(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    slurm: FakeSlurm,
    resumed_on: str,
) -> None:
    # killed with jobs under way: a resume on Slurm removes them before it submits any; one on
    # this machine finds where they are by the study's schedulers.json, and removes them there
    # first (Slurm found by the PATH of the shell it is given in)
    problem, output = write_problem(), tmp_path / "s"
    slurm.configure(faults={"test.trade_off": [{"delay": 60.0}] * 8})
    done = subprocess.run(
        [
            sys.executable,
            "-c",
            KILLED % GRID,
            str(problem),
            str(output),
            str(slurm.root),
            shlex.quote(os.environ["HOME"]),
            str(REPOSITORY),
        ],
        cwd=REPOSITORY,
        env=dict(os.environ),
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert done.returncode == -9, done.stderr
    left = {job.id for job in slurm.jobs.live()}
    assert left  # jobs no coordinator watches any more
    (kept,) = json.loads((output / SCHEDULERS_NAME).read_text())["schedulers"]
    assert kept["where"] == {
        "kind": "slurm", "user": slurm.user, "cluster": "fakecluster", "commands": str(slurm.bin),
    }  # fmt: skip
    assert kept["state"] == "active"
    (output / ".lock").unlink()  # a person's word that nothing works on the study any more
    slurm.configure(faults={})
    workers: Any = on_slurm(slurm) if resumed_on == "slurm" else 2
    report = optimize_problem(
        problem, [trade_off()], output, grid={RADIUS: GRID}, workers=workers, resume=True
    )
    assert [(t.number, t.status) for t in report.trials] == [(n, "valid") for n in range(len(GRID))]
    assert not slurm.jobs.live()
    # those still waiting in the queue were removed by the resume; another left behind may have
    # ended by itself meanwhile (on a slow machine), none runs on
    states = {job.id: job for job in slurm.jobs.all() if job.id in left}
    waiting = {job for job, info in states.items() if info.tags.task == "test.trade_off"}
    assert waiting
    assert {states[job].state for job in waiting} == {JobState.REMOVED}
    assert {info.state for info in states.values()} <= {JobState.REMOVED, JobState.ENDED}
    cancelled = [call["args"] for call in slurm.calls("scancel")]
    assert all(args[:2] == ["--quiet", f"--user={slurm.user}"] for args in cancelled)
    assert waiting <= {job for args in cancelled for job in args[2:]}
    (kept,) = json.loads((output / SCHEDULERS_NAME).read_text())["schedulers"]
    assert kept["state"] == "cleared"
