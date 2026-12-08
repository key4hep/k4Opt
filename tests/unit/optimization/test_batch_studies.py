"""A study whose tasks run as jobs of a batch system (the fake one of :mod:`tests.support.batch`)
is the study its worker processes would have run: the same configuration, results, statuses and
strategy feedback, whatever order the jobs end in and whatever the batch system loses on the way;
only how and where its tasks ran differs, which its records say."""

from __future__ import annotations

import json
import random
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.execution.batch import Batch, Timing
from k4opt.optimization import load_results
from tests.support import stack
from tests.support.batch import FakeJobs, recipe_for_this_process
from tests.support.common import scientific
from tests.support.evaluators import candidate_check, cell_count, trade_off
from tests.support.studies import optimize_problem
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
    document["parameters"][RADIUS]["targets"] = {"geometry": "InnerTracker_Barrel_radius_1"}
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


@pytest.mark.parametrize("exceeded", ["runtime", "disk"])
def test_a_job_beyond_a_limit_of_the_batch_system_stops_the_study_after_one_job(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    jobs: FakeJobs,
    told: Told,
    exceeded: str,
) -> None:
    # every new attempt would meet the same limit (a run time, a scratch disk): one job, no
    # retry, no new evaluation of the trial,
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


@pytest.mark.parametrize(
    ("retries", "before"),
    [
        (2, []),
        (0, []),
        (1, [{"evict": 0.0}]),  # its one retry spent on an eviction, then beyond its memory
    ],
)
def test_a_job_beyond_its_memory_runs_again_with_more_as_does_every_later_one_of_its_kind(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    jobs: FakeJobs,
    told: Told,
    retries: int,
    before: list[dict[str, Any]],
) -> None:
    # the task runs again asking for more (twice, here: nothing says what it used), as a new
    # attempt, or (no retry left) as a new evaluation of its trial; every later job of that
    # evaluator, of any trial, asks for as much. No strategy hears of it, and the study is the
    # one its workers run
    problem = write_problem()
    grid = {RADIUS: GRID}
    optimize_problem(problem, [trade_off()], tmp_path / "here", grid=grid, workers=2)
    first = len(told.told)
    jobs.faults = {"test.trade_off": [*before, {"hold": 0.0, "exceeded": "memory"}]}
    given = batch(jobs, 1, memory=10**9, retries=retries)
    optimize_problem(problem, [trade_off()], tmp_path / "there", grid=grid, workers=given)
    asked = [r.memory for r in jobs.submitted if r.tags.task == "test.trade_off"]
    lost = len(before) + 1
    # as the profile says until the job beyond its memory, then twice, also for other trials
    assert asked[: lost + 1] == [10**9] * lost + [2 * 10**9]
    assert set(asked[lost + 1 :]) == {2 * 10**9}
    assert records(tmp_path / "here") == records(tmp_path / "there")
    assert outcomes(tmp_path / "here") == outcomes(tmp_path / "there")
    assert told_by_trial(told, first) == told_by_trial(told, 0, first)
    assert not jobs.live()


def test_a_loss_passed_on_to_a_candidate_that_relied_on_it_keeps_whether_it_runs_again() -> None:
    # candidate B reused a stage of candidate A, whose evaluation was lost to its memory and
    # runs again with twice: B's is lost with it, and runs again too. It used to be passed on
    # as a loss no attempt could meet, which stopped the study
    from types import SimpleNamespace

    from k4opt.execution import EvaluationSession
    from k4opt.execution.errors import InfrastructureLossError, ResourceLossError

    session = SimpleNamespace(_reuse=SimpleNamespace(is_published=lambda record: False))
    run = SimpleNamespace(relies={"a"}, workspace=SimpleNamespace(root=Path("/run/b")))
    for first in (ResourceLossError("beyond its memory", retry=True), ResourceLossError("again")):
        with pytest.raises(ResourceLossError) as raised:
            EvaluationSession._check_relied(session, run, {"a": first})  # type: ignore[arg-type]
        assert raised.value.retry is first.retry
    with pytest.raises(InfrastructureLossError) as other:
        EvaluationSession._check_relied(  # type: ignore[arg-type]
            session, run, {"a": InfrastructureLossError("evicted")}
        )
    assert type(other.value) is InfrastructureLossError


def test_a_study_on_a_batch_system_checks_where_its_jobs_run_and_keeps_where_it_submitted(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    jobs: FakeJobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # the session owns the study once the directory was found new (or the resume right): what
    # it writes there first, and the job that checks where the jobs run, come after that
    from k4opt.execution.batch import SCHEDULERS_NAME
    from k4opt.optimization.errors import OptimizationError

    stack.install(monkeypatch)
    problem, output = write_problem(), tmp_path / "s"
    grid = {RADIUS: GRID[:2]}
    said: list[str] = []
    study = optimize_problem(
        problem,
        [trade_off()],
        output,
        grid=grid,
        workers=batch(jobs, preflight=True),
        status=said.append,
    )
    assert len(study.trials) == 2
    assert jobs.submitted[0].tags.task == "preflight"
    assert {request.tags.owner for request in jobs.submitted} == {
        json.loads((output / "study.json").read_text())["id"]
    }
    assert any("checking where jobs run: job" in line for line in said)
    kept = json.loads((output / SCHEDULERS_NAME).read_text())
    assert kept["schedulers"] == [{"where": jobs.where, "state": "cleared"}]
    # a resume that is not this study's is refused before the batch system is asked anything
    submitted = len(jobs.submitted)
    with pytest.raises(OptimizationError):
        optimize_problem(
            problem,
            [trade_off()],
            output,
            grid={RADIUS: GRID},
            workers=batch(jobs, preflight=True),
            resume=True,
        )
    assert len(jobs.submitted) == submitted


def test_a_study_whose_jobs_could_not_run_leaves_a_directory_a_new_study_starts_in(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    jobs: FakeJobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from k4opt.execution import RunError

    stack.install(monkeypatch)
    problem, output = write_problem(), tmp_path / "s"
    jobs.faults = {"preflight": [{"node": {"HOME": "/nowhere"}}]}
    with pytest.raises(RunError, match="jobs cannot run on"):
        optimize_problem(
            problem,
            [trade_off()],
            output,
            grid={RADIUS: GRID[:1]},
            workers=batch(jobs, preflight=True),
        )
    assert [request.tags.task for request in jobs.submitted] == ["preflight"]
    assert not (output / "study.json").exists() and not jobs.live()
    # nothing of a study is there: the same command starts it, once the profile is right
    study = optimize_problem(
        problem, [trade_off()], output, grid={RADIUS: GRID[:1]}, workers=batch(jobs, preflight=True)
    )
    assert len(study.trials) == 1


def test_a_job_beyond_the_batch_system_s_default_memory_runs_again_and_the_study_goes_on(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    jobs: FakeJobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # nothing set up by hand: the profile says no memory, a simulation needs more than the
    # batch system gives by default. It used to stop the study, to be resumed with a profile
    stack.install(monkeypatch)
    problem = write_problem()
    jobs.faults = {"test.trade_off": [{"hold": 0.0, "exceeded": "memory"}]}
    study = optimize_problem(
        problem, [trade_off()], tmp_path / "s", grid={RADIUS: GRID[:2]}, workers=batch(jobs, 1)
    )
    assert len(study.trials) == 2 and all(t.status == "valid" for t in study.trials)
    asked = [r.memory for r in jobs.submitted if r.tags.task == "test.trade_off"]
    assert asked[0] is None and set(asked[1:]) == {10**9}  # a gigabyte, the least it asks for
