"""Where a command's tasks run: ``--on PROFILE``, ``--workers`` and ``--jobs`` of ``k4opt
evaluate`` and ``k4opt optimize``, and one candidate evaluated as jobs of a batch system."""

from __future__ import annotations

import io
import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.cli import main
from k4opt.execution import RunOutcome, _restart
from k4opt.execution.batch import Batch, Timing, htcondor
from k4opt.execution.batch.htcondor import HTCondorJobs
from k4opt.execution.profiles import PROFILES, SCHEMA_VERSION
from k4opt.optimization import evaluate
from k4opt.optimization._evaluate import evaluation_owner
from tests.support import stack
from tests.support.batch import FakeJobs, recipe_for_this_process
from tests.support.evaluators import TRADE_OFF, trade_off
from tests.support.studies import evaluation_study, write_study
from tests.unit.optimization.conftest import RADIUS

FAST = Timing(poll=0.05, patience=5.0, grace=0.5, overrun=120.0)
GIVEN = f"test.trade_off={TRADE_OFF}"


@pytest.fixture
def profiles(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A profiles file with a batch profile ``condor`` and a local one ``big``, the user's."""
    path = tmp_path / "config" / "profiles.yaml"
    path.parent.mkdir()
    condor = {
        "backend": "htcondor",
        "jobs": 3,
        "environment": ["export MARKER=made"],
        "htcondor": {"directory": str(tmp_path / "ops")},
    }
    document = {
        "schema_version": SCHEMA_VERSION,
        "profiles": {"condor": condor, "big": {"backend": "local", "workers": 2}},
    }
    path.write_text(yaml.safe_dump(document))
    monkeypatch.setenv(PROFILES, str(path))
    monkeypatch.delenv(_restart.UNDER, raising=False)
    monkeypatch.setattr(htcondor, "_user", lambda: "someone")
    # a test's directories are this machine's own: here they stand for shared ones
    monkeypatch.setattr(HTCondorJobs, "unreachable", lambda self, paths: [])
    return path


def one_candidate(problem: Path) -> Path:
    """A study that evaluates one candidate of the one-document study in ``problem``."""
    write_study(problem)  # its problem, written beside it
    return evaluation_study(problem.with_name(f"{problem.stem}.problem.yaml"))


def run(*argv: str) -> tuple[int, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(list(argv), stdout=out, stderr=err)
    return code, err.getvalue()


class RestartedError(Exception):
    """Raised in place of becoming another process."""


@pytest.fixture
def restarts(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, list[str], Path]]:
    asked: list[tuple[str, list[str], Path]] = []

    def restart(profile: Any, argv: list[str], path: Path) -> None:
        asked.append((profile.name, list(argv), path))
        raise RestartedError

    monkeypatch.setattr(_restart, "restart", restart)
    return asked


@pytest.mark.parametrize("command", ["optimize", "evaluate"])
def test_options_that_do_not_fit_the_profile_are_refused_before_anything_runs(
    tmp_path: Path, write_problem: Callable[..., Path], profiles: Path, command: str
) -> None:
    problem = write_problem()
    study = write_study(problem) if command == "optimize" else one_candidate(problem)
    argv = [command, str(study), "--evaluator", GIVEN, "--output", str(tmp_path / "s")]
    code, err = run(*argv, "--on", "nowhere")
    assert code == 1 and "no execution profile 'nowhere'" in err and "big, condor, local" in err
    code, err = run(*argv, "--on", "big", "--jobs", "4")
    assert code == 1 and "--jobs is for a batch profile" in err
    code, err = run(*argv, "--jobs", "4")  # no profile: this machine
    assert code == 1 and "--jobs is for a batch profile" in err
    code, err = run(*argv, "--on", "condor", "--workers", "4")
    assert code == 1 and "--workers is for this machine" in err
    with pytest.raises(SystemExit):  # no number of jobs
        run(*argv, "--on", "condor", "--jobs", "0")
    assert not (tmp_path / "s").exists() and not (tmp_path / "ops").exists()


def test_a_dry_run_runs_nowhere(
    tmp_path: Path, write_problem: Callable[..., Path], profiles: Path
) -> None:
    study = one_candidate(write_problem())
    for told in (["--on", "condor"], ["--jobs", "2"], ["--workers", "2"]):
        code, err = run("evaluate", str(study), "--evaluator", GIVEN, "--dry-run", *told)
        assert code == 2 and f"--{told[0][2:]} says how a candidate runs" in err


@pytest.mark.parametrize("command", ["optimize", "evaluate"])
def test_a_batch_profile_starts_the_command_again_before_any_of_its_code_is_loaded(
    tmp_path: Path,
    profiles: Path,
    restarts: list[tuple[str, list[str], Path]],
    command: str,
) -> None:
    # in the shell the command is given in, the stack may not be set up: neither the study nor
    # an evaluator's file is read there (it used to be imported as the arguments were parsed)
    argv = [
        command,
        str(tmp_path / "no-study.yaml"),
        "--evaluator",
        "test.trade_off=/nowhere/evaluator.py:Class",
        "--output",
        str(tmp_path / "s"),
        "--on",
        "condor",
        "--jobs",
        "7",
    ]
    with pytest.raises(RestartedError):
        run(*argv)
    assert restarts == [("condor", argv, profiles)]


def test_a_local_profile_and_no_profile_start_nothing_again(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    profiles: Path,
    restarts: list[tuple[str, list[str], Path]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stack.install(monkeypatch)
    study = one_candidate(write_problem())
    for name, told in (
        ("a", []),
        ("b", ["--on", "big"]),
        ("c", ["--on", "local", "--workers", "2"]),
    ):
        output = tmp_path / name
        code, err = run(
            "evaluate",
            str(study),
            "--evaluator",
            GIVEN,
            "--param",
            f"{RADIUS}=300",
            "--output",
            str(output),
            *told,
        )
        assert code == 0, err
        summary = json.loads((output / "summary.json").read_text())
        execution = summary["environment"]["observed"]["execution"]
        assert execution["backend"] == ("inline" if name == "a" else "process"), execution
    assert not restarts


@pytest.mark.parametrize("command", ["optimize", "evaluate"])
def test_a_profile_directory_the_jobs_would_not_see_is_refused_before_it_is_written(
    tmp_path: Path,
    profiles: Path,
    restarts: list[tuple[str, list[str], Path]],
    monkeypatch: pytest.MonkeyPatch,
    command: str,
) -> None:
    monkeypatch.setattr(
        HTCondorJobs, "unreachable", lambda self, paths: [f"{path} lies on /tmp" for path in paths]
    )
    code, err = run(command, "s.yaml", "--output", str(tmp_path / "s"), "--on", "condor")
    assert code == 1 and f"{tmp_path / 'ops' / 'sessions'} lies on /tmp" in err
    assert not restarts and not (tmp_path / "ops").exists()


# --- one candidate, evaluated as jobs


@pytest.fixture
def jobs(tmp_path: Path) -> Iterator[FakeJobs]:
    fake = FakeJobs(tmp_path / "schedd")
    yield fake
    fake.shutdown()


def test_a_candidate_is_evaluated_as_jobs_of_its_output_which_are_gone_when_it_ends(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    jobs: FakeJobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stack.install(monkeypatch)
    study = one_candidate(write_problem())
    batch = Batch(jobs, recipe_for_this_process(), 2, tmp_path / "batch", timing=FAST)
    here = evaluate(study, tmp_path / "here", values={RADIUS: 300.0}, implementations=[trade_off()])
    there = evaluate(
        study,
        tmp_path / "there",
        values={RADIUS: 300.0},
        implementations=[trade_off()],
        workers=batch,
    )
    assert isinstance(here, RunOutcome) and isinstance(there, RunOutcome)
    assert there.candidate.status == here.candidate.status == "valid"
    summary = json.loads((tmp_path / "there" / "summary.json").read_text())
    assert summary["environment"]["observed"]["execution"]["backend"] == "batch"
    owner = evaluation_owner(tmp_path / "there")
    assert owner.startswith("evaluate-") and len(owner) == len("evaluate-") + 16
    assert jobs.submitted and {request.tags.owner for request in jobs.submitted} == {owner}
    assert not jobs.live()


def test_an_interrupted_evaluation_leaves_no_job_behind(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    jobs: FakeJobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Ctrl-C while its jobs wait: they are removed before the command ends (an evaluation used
    # to own nothing, so nothing was its to remove)
    stack.install(monkeypatch)
    study = one_candidate(write_problem())
    jobs.faults = {"geometry": [{"delay": 30.0}]}
    batch = Batch(jobs, recipe_for_this_process(), 2, tmp_path / "batch", timing=FAST)
    real = jobs.submit

    def interrupting(request: Any) -> str:
        job = real(request)
        raise KeyboardInterrupt(job)

    monkeypatch.setattr(jobs, "submit", interrupting)
    with pytest.raises(KeyboardInterrupt):
        evaluate(
            study,
            tmp_path / "s",
            values={RADIUS: 300.0},
            implementations=[trade_off()],
            workers=batch,
        )
    assert jobs.submitted and not jobs.live()
