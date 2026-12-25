"""A study whose tasks run as jobs of a batch system (the fake one of :mod:`tests.support.batch`)
is the study its worker processes would have run: the same configuration, results, statuses and
strategy feedback, whatever order the jobs end in and whatever the batch system loses on the way;
only how and where its tasks ran differs, which its records say."""

from __future__ import annotations

import io
import json
import random
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.cli import main
from k4opt.execution.batch import Batch, Timing
from k4opt.optimization import load_results
from k4opt.optimization._render import Progress
from tests.support import stack
from tests.support.batch import FakeJobs, recipe_for_this_process
from tests.support.common import scientific
from tests.support.evaluators import TRADE_OFF, candidate_check, cell_count, trade_off
from tests.support.studies import optimize_problem, write_study
from tests.unit.optimization.conftest import GUN, RADIUS, Told, ledger, problem_document

FAST = Timing(poll=0.05, patience=5.0, grace=0.5, overrun=120.0)
GRID = [150.0, 250.0, 350.0, 450.0]


@pytest.fixture
def jobs(tmp_path: Path) -> Iterator[FakeJobs]:
    fake = FakeJobs(tmp_path / "schedd")
    yield fake
    fake.shutdown()


def batch(jobs: FakeJobs, capacity: int = 2, **more: Any) -> Batch:
    return Batch(
        jobs,
        recipe_for_this_process(),
        capacity,
        jobs.schedd.parent / "batch",
        timing=FAST,
        **{"preflight": False} | more,  # no job but those of the tasks, unless a test asks
    )


def delays(seed: int, labels: list[str], count: int) -> dict[str, list[dict[str, Any]]]:
    """Each of ``labels`` waits a random while in the queue, ``count`` times: jobs end in an
    order of their own, the same for a seed."""
    draw = random.Random(seed)
    return {label: [{"delay": draw.uniform(0, 0.4)} for _ in range(count)] for label in labels}


def records(output: Path) -> dict[int, dict[str, Any]]:
    """What each trial's record says of its candidate, by number, without how it ran."""
    results = load_results(output)
    found = {}
    for trial in results.trials:
        path = output / f"trial-{trial.number:06d}" / "summary.json"
        found[trial.number] = scientific(json.loads(path.read_text()), frozenset({"run"}))
    return found


def outcomes(output: Path) -> list[tuple[int, str, Any]]:
    return [(t.number, t.status, dict(t.candidate)) for t in load_results(output).trials]


def told_by_trial(told: Told, start: int, end: int | None = None) -> dict[int, Any]:
    """What the strategy was told of each trial, of the calls from ``start`` to ``end``."""
    return {n: (f.status, f.values, f.feasible) for _, _, n, f in told.told[start:end]}


def test_a_grid_study_run_as_batch_jobs_is_the_study_its_workers_run(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    jobs: FakeJobs,
    told: Told,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    constraints = [{"stage": "analysis", "metric": "a", "max": 400, "unit": "mm"}]
    problem = write_problem(constraints=constraints)
    grid = {RADIUS: GRID}
    here = optimize_problem(problem, [trade_off()], tmp_path / "here", grid=grid, workers=2)
    first = len(told.told)
    jobs.faults = delays(7, ["geometry", "test.trade_off"], len(GRID))
    there = optimize_problem(
        problem, [trade_off()], tmp_path / "there", grid=grid, workers=batch(jobs)
    )
    # A: what each study is, and the software it ran on
    a, b = (
        json.loads((p / "study.json").read_text()) for p in (tmp_path / "here", tmp_path / "there")
    )
    assert a["identity"] == b["identity"] and a["scope"] == b["scope"]
    # B and C: the same records, statuses and feedback for each trial, whatever ended first
    assert records(tmp_path / "here") == records(tmp_path / "there")
    assert outcomes(tmp_path / "here") == outcomes(tmp_path / "there")
    assert told_by_trial(told, first) == told_by_trial(told, 0, first)
    assert len(here.trials) == len(there.trials) == len(GRID)
    # D: how each task ran, true for each
    summary = json.loads((tmp_path / "there" / "trial-000000" / "summary.json").read_text())
    assert summary["environment"]["observed"]["execution"]["backend"] == "batch"
    assert summary["geometry"]["ran"]["job"] and summary["geometry"]["ran"]["host"]
    assert not jobs.live()


FAULTS = [
    {"evict": 0.0, "restart": True},
    {"hold": 0.0},
    {"lose": True},
    {"truncate": True},
    {"kill": True},
    {"duplicate": True},
    {"node": {"HOME": "/nowhere"}},
    {},
]


@pytest.mark.parametrize("seed", range(4))
def test_what_a_batch_system_loses_changes_only_how_a_study_ran(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    jobs: FakeJobs,
    told: Told,
    seed: int,
) -> None:
    # evictions, holds, lost and cut outcomes, killed jobs, duplicates and nodes with other
    # software, drawn by the seed: the study is the one its workers run, every trial counted once,
    # every strategy told what it is told without them; the records name what was lost
    problem = write_problem()
    grid = {RADIUS: GRID}
    optimize_problem(problem, [trade_off()], tmp_path / "here", grid=grid, workers=2)
    first = len(told.told)
    draw = random.Random(seed)
    jobs.faults = {
        label: [draw.choice(FAULTS) for _ in range(len(GRID))]
        for label in ("geometry", "test.trade_off")
    }
    optimize_problem(problem, [trade_off()], tmp_path / "there", grid=grid, workers=batch(jobs))
    assert records(tmp_path / "here") == records(tmp_path / "there")
    assert outcomes(tmp_path / "here") == outcomes(tmp_path / "there")
    assert told_by_trial(told, first) == told_by_trial(told, 0, first)
    # a task lost more than its retries loses its trial's evaluation, which runs again: kept,
    # never as a result
    lost = [each for entry in ledger(tmp_path / "there").entries for each in entry.lost]
    assert all(each["cause"] in ("infrastructure", "unexplained", "environment") for each in lost)
    # at most one attempt of each task accepted, and the record names it
    for path in (tmp_path / "there").rglob("accepted.json"):
        named = json.loads(path.read_text())
        outcome = path.parent / "attempts" / f"{named['attempt']}.outcome.json"
        assert "outcome" in json.loads(outcome.read_text())
    assert not jobs.live()


def nested_problem(path: Path) -> Path:
    """A nested study's problem: the radius at the top, judged by the cells of a simulation of
    the fake stack (which the jobs run); below it, the setting ``x`` of ``test.candidate_check``,
    whose candidates all share the top's simulation."""
    cells = {"stage": "simulation", "metric": "ecal_barrel.mean_hit_cells", "direction": "minimize"}
    document = problem_document(
        evaluators=[
            {
                "name": "test.cell_count",
                "version": "1",
                "stage": "simulation",
                "collections": {"hits": "ECalBarrelCollection"},
            },
            {"name": "test.candidate_check", "version": "1"},
        ],
        objectives=[("test.cell_count", *cells.values())],
    )
    document["parameters"][RADIUS]["targets"] = {"geometry": "Study_radius"}
    document["parameters"]["x"] = {
        "type": "continuous",
        "range": [1.0, 2.0],
        "targets": {"evaluators": {"test.candidate_check": "x"}},
    }
    document["samples"] = {
        "gamma": {"generation": GUN | {"particle": "gamma"}, "simulation": {"executor": "ddsim"}}
    }
    seen = {"evaluator": "test.candidate_check", "stage": "analysis", "metric": "seen"}
    document["optimization"] = {
        "parameters": [RADIUS],
        "inner": {"parameters": ["x"], "trials": 3, "objective": seen | {"direction": "minimize"}},
    }
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    return path


def test_a_nested_study_run_as_batch_jobs_reuses_its_stages_as_its_workers_do(
    tmp_path: Path, jobs: FakeJobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the simulation of each radius is made once and reused by every inner trial and by the
    # selected candidate's evaluation, from the accepted attempt alone, even when its first
    # attempt was lost
    stack.install(monkeypatch)
    problem = nested_problem(tmp_path / "nested.yaml")
    grid = {RADIUS: [300.0, 450.0], "x": [1.5, 1.0, 2.0]}
    given = {"trials": 2, "strategy": "grid", "grid": grid, "events": 2}
    implementations = [cell_count(), candidate_check()]
    optimize_problem(problem, implementations, tmp_path / "here", workers=2, **given)
    jobs.faults = {"gamma/simulation": [{"evict": 0.0, "restart": True}]}
    optimize_problem(problem, implementations, tmp_path / "there", workers=batch(jobs), **given)
    assert outcomes(tmp_path / "here") == outcomes(tmp_path / "there")
    assert records(tmp_path / "here") == records(tmp_path / "there")
    for study in ("here", "there"):  # the inner studies too
        inner = sorted((tmp_path / study / "inner").iterdir())
        assert len(inner) == 2
    made = [r for r in jobs.submitted if r.tags.task == "gamma/simulation"]
    assert len(made) == 3  # once per radius, the first lost once: every other one reused
    assert not jobs.live()


def test_a_study_interrupted_on_a_batch_system_submits_no_simulation_it_finished(
    tmp_path: Path, jobs: FakeJobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    # resumed on the same batch system, or on this machine: where a stage ran plays no part. One
    # job at a time: of two candidates whose geometries end out of order, each simulates
    from k4opt.execution import _session

    stack.install(monkeypatch)
    problem, output = nested_problem(tmp_path / "nested.yaml"), tmp_path / "s"
    document = yaml.safe_load(problem.read_text())
    del document["optimization"]["inner"]["objective"]  # both levels judged by the simulation
    problem.write_text(yaml.safe_dump(document))
    grid = {RADIUS: [300.0], "x": [1.5, 1.0, 2.0]}
    given = {"trials": 1, "strategy": "grid", "grid": grid, "events": 2}
    implementations = [cell_count(), candidate_check()]

    def stopped(*args: Any) -> None:
        raise KeyboardInterrupt

    def simulated() -> int:
        return len([r for r in jobs.submitted if r.tags.task == "gamma/simulation"])

    with monkeypatch.context() as patched:
        patched.setattr(_session, "publish", stopped)
        with pytest.raises(KeyboardInterrupt):
            optimize_problem(problem, implementations, output, workers=batch(jobs, 1), **given)
    assert simulated() == 1 and not jobs.live()
    shutil.copytree(output, tmp_path / "here")
    for where, workers, more in ((output, batch(jobs, 1), 1), (tmp_path / "here", 2, 0)):
        submitted = simulated()
        study = optimize_problem(
            problem, implementations, where, workers=workers, resume=True, **given
        )
        assert [t.status for t in study.trials] == ["valid"]
        assert simulated() == submitted + more  # the new events of the selected trial alone
        first = json.loads(next(where.glob("inner/*/trial-000000/summary.json")).read_text())
        reused = first["samples"]["gamma"]["stages"]["simulation"]["reused"]
        assert reused["ran"]["job"] and reused["attempt"]


REPOSITORY = Path(__file__).resolve().parents[3]

CRASHING = """
import os, signal, sys
from pathlib import Path
# this repository's k4opt and test support, whatever the interpreter was started with (-P,
# PYTHONSAFEPATH) and whatever else is on its path: ``tests`` has no __init__.py, so another
# package of that name anywhere on the path would take its place. Named here, it cannot
import types
sys.path.insert(0, sys.argv[6])
tests = types.ModuleType("tests")
tests.__path__ = [os.path.join(sys.argv[6], "tests")]
sys.modules["tests"] = tests
from k4opt.execution.batch import Batch, Timing
from k4opt.optimization._ledger import LedgerWriter
from tests.support.batch import FakeJobs, recipe_for_this_process
from tests.support.evaluators import trade_off
from tests.support.studies import optimize_problem

problem, output, schedd, where, at = sys.argv[1:6]
at = int(at)
jobs = FakeJobs(Path(schedd))
seen = []

def crash(*args, **kwargs):
    seen.append(1)
    if len(seen) == at:
        os.kill(os.getpid(), signal.SIGKILL)  # nothing of this process runs any more

if where == "proposed":  # right after the ledger kept a proposal, before its directory
    real = LedgerWriter.proposed
    def proposed(self, *args, **kwargs):
        real(self, *args, **kwargs)
        crash()
    LedgerWriter.proposed = proposed
else:  # before a submission reaches the batch system, or once it did
    setattr(jobs, where, crash)
timing = Timing(poll=0.05, patience=5.0, grace=0.5, overrun=120.0)
batch = Batch(
    jobs, recipe_for_this_process(), 2, Path(schedd).parent / "batch", timing=timing,
    preflight=False,
)
optimize_problem(Path(problem), [trade_off()], Path(output), grid={"radius": %s}, workers=batch)
"""


@pytest.mark.parametrize(
    ("where", "at"),
    [
        ("proposed", 2),  # a trial proposed, nothing of it made
        ("before", 3),  # its directory owned, the intent of a job kept, nothing submitted
        ("after", 3),  # a job submitted, its answer never kept
        ("after", 6),  # some attempts accepted, others under way
    ],
)
def test_a_coordinator_killed_anywhere_resumes_with_one_result_per_trial_and_no_stray_job(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    jobs: FakeJobs,
    where: str,
    at: int,
) -> None:
    import os
    import subprocess
    import sys

    problem, output = write_problem(), tmp_path / "s"
    script = CRASHING % GRID
    done = subprocess.run(
        [
            *(sys.executable, "-c", script, str(problem), str(output), str(jobs.schedd)),
            *(where, str(at), str(REPOSITORY)),
        ],
        cwd=REPOSITORY,
        env=dict(os.environ),
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert done.returncode == -9, done.stderr  # killed where it was told
    killed = {job.id for job in jobs.live()}
    (output / ".lock").unlink()  # a person's word that nothing works on the study any more
    report = optimize_problem(
        problem, [trade_off()], output, grid={RADIUS: GRID}, workers=batch(jobs), resume=True
    )
    assert [(t.number, t.status) for t in report.trials] == [(n, "valid") for n in range(len(GRID))]
    assert [t.candidate[RADIUS] for t in report.trials] == GRID
    assert not jobs.live()
    stray = [job for job in jobs.all() if job.id in killed]
    assert all(job.state.value in ("removed", "ended") for job in stray)
    # what a stray job left is never what a record names
    for path in output.rglob("accepted.json"):
        named = json.loads(path.read_text())
        assert all(named["attempt"] != job.tags.attempt for job in stray)


def test_a_job_the_batch_system_never_takes_stops_the_study_until_the_profile_is_changed(
    tmp_path: Path, write_problem: Callable[..., Path], jobs: FakeJobs, told: Told
) -> None:
    # an account the site does not know: every job would be refused, so none is asked for again;
    # the trial is still to be evaluated, and a resume with another account evaluates it
    from k4opt.optimization import OptimizationError

    problem, grid, output = write_problem(), {RADIUS: GRID}, tmp_path / "study"
    jobs.calls = {"submit": ["refused"]}
    with pytest.raises(OptimizationError, match=r"does not run its jobs: .*no account"):
        optimize_problem(problem, [trade_off()], output, grid=grid, workers=batch(jobs, 1))
    assert len(jobs.submitted) == 1 and not told.told
    report = optimize_problem(
        problem, [trade_off()], output, grid=grid, workers=batch(jobs), resume=True
    )
    assert [(t.number, t.status) for t in report.trials] == [(n, "valid") for n in range(len(GRID))]


@pytest.mark.parametrize("exceeded", ["runtime", "disk", "memory"])
def test_a_job_beyond_a_limit_of_the_batch_system_stops_the_study_after_one_job(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    jobs: FakeJobs,
    told: Told,
    exceeded: str,
) -> None:
    # every new attempt would meet the same limit (a run time, a scratch disk, a memory): one
    # job, no retry, no new evaluation of the trial,
    # nothing told; the study stops with the trial still to be evaluated, and a resume with a
    # profile that allows more makes it the study its workers run
    from k4opt.optimization import OptimizationError

    problem = write_problem()
    grid = {RADIUS: GRID}
    optimize_problem(problem, [trade_off()], tmp_path / "here", grid=grid, workers=2)
    first = len(told.told)
    jobs.faults = {"test.trade_off": [{"hold": 0.0, "exceeded": exceeded}]}
    with pytest.raises(OptimizationError, match="beyond a limit of the batch system"):
        optimize_problem(
            problem, [trade_off()], tmp_path / "there", grid=grid, workers=batch(jobs, 1)
        )
    assert [r.tags.task for r in jobs.submitted].count("test.trade_off") == 1
    assert told_by_trial(told, first) == {}  # no strategy was told anything of any trial
    jobs.faults = {}
    optimize_problem(
        problem, [trade_off()], tmp_path / "there", grid=grid, workers=batch(jobs), resume=True
    )
    assert records(tmp_path / "here") == records(tmp_path / "there")
    assert outcomes(tmp_path / "here") == outcomes(tmp_path / "there")
    assert not jobs.live()


@pytest.mark.parametrize("answers", [True, False, "interrupted again"])
@pytest.mark.parametrize("command", ["optimize", "evaluate"])
def test_an_interrupted_command_says_the_jobs_it_could_not_remove(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    jobs: FakeJobs,
    monkeypatch: pytest.MonkeyPatch,
    command: str,
    answers: bool | str,
) -> None:
    study = write_study(write_problem(), grid={RADIUS: [150.0, 250.0]})
    argv = [command, str(study), "--output", str(tmp_path / "out")]
    argv += ["--evaluator", f"test.trade_off={TRADE_OFF}"]
    if command == "evaluate":
        document = yaml.safe_load(study.read_text())
        del document["optimization"]
        study.write_text(yaml.safe_dump(document))
        argv += ["--param", f"{RADIUS}=150"]
    jobs.faults = {"*": [{"delay": 60.0}] * 9}
    monkeypatch.setattr("k4opt.optimization.cli.placed", lambda *_, **__: batch(jobs))

    def interrupted(self: Progress, now: Any) -> None:
        if jobs.live():
            if not answers:
                jobs.calls = {call: ["down"] * 10_000 for call in ("find", "remove", "query")}
            if answers == "interrupted again":
                monkeypatch.setattr(jobs, "remove", again)
            raise KeyboardInterrupt

    def again(ids: Any) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(Progress, "activity", interrupted)
    err = io.StringIO()
    assert main(argv, stdout=io.StringIO(), stderr=err) == 1
    assert "k4opt: interrupted; " in err.getvalue()
    assert ("could not all be removed" in err.getvalue()) is (answers is False)
    assert ("interrupted while the jobs of " in err.getvalue()) is (answers == "interrupted again")
    assert bool(jobs.live()) is (answers is not True)
