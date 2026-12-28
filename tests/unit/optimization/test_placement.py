"""Where a command's tasks run: ``--on PROFILE``, ``--workers`` and ``--jobs`` of ``k4opt
evaluate`` and ``k4opt optimize``, and one candidate evaluated as jobs of a batch system."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

import k4opt
from k4opt.cli import main
from k4opt.execution import RunError, RunOutcome, _environment, _placement, _restart, _snapshot
from k4opt.execution.batch import Batch, Timing, _mounts, htcondor
from k4opt.execution.profiles import PROFILES, SCHEMA_VERSION
from k4opt.optimization import evaluate
from k4opt.optimization._evaluate import evaluation_owner
from tests.support import stack
from tests.support.batch import FakeJobs, launch_of, recipe_for_this_process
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
        "resources": {"memory": "4GB"},
        "htcondor": {"directory": str(tmp_path / "ops"), "flavour": "workday"},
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
    monkeypatch.setattr(_mounts, "local_paths", lambda paths, mountinfo=None: [])
    monkeypatch.setattr(_placement, "check_submitter", lambda python: None)  # no HTCondor here
    monkeypatch.setattr(_placement, "ensure_credentials", lambda afs: None)  # nor Kerberos
    monkeypatch.setattr(_placement, "kerberos", lambda: None)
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
def restarts(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, list[str], Path, Path]]:
    asked: list[tuple[Any, list[str], Path, Path]] = []

    def restart(profile: Any, argv: list[str], launch: Path, cwd: Path) -> None:
        asked.append((profile, list(argv), launch, cwd))
        raise RestartedError

    monkeypatch.setattr(_restart, "restart", restart)
    monkeypatch.setattr(_restart, "check", lambda profile, cwd: None)  # no recipe runs here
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
    restarts: list[tuple[Any, list[str], Path, Path]],
    command: str,
) -> None:
    # in the shell the command is given in, the stack may not be set up: neither the study nor
    # an evaluator's file is read there (it used to be imported as the arguments were parsed);
    # the study is only found to be there (empty, it would not be read as one)
    (tmp_path / "no-study.yaml").write_text("")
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
    ((profile, again, launch, cwd),) = restarts
    assert profile.name == "condor" and profile.complete and cwd == Path.cwd()
    # the same command, its paths absolute: read again, it is the one that was given
    from k4opt.cli import build_parser

    given, read = build_parser().parse_args(argv), build_parser().parse_args(again)
    kept = json.loads(launch.read_text())
    # but the study, read from the copy of the workspace: its code may change while it runs
    copy = Path(kept["snapshot"]["root"]) / kept["snapshot"]["workspace"]
    assert read.study == str(copy / "no-study.yaml")
    assert {**vars(read), "func": None, "study": None} == {
        **vars(given),
        "func": None,
        "study": None,
    }
    assert kept["profile"] == "condor" and kept["jobs"] == 7 and kept["staging"] == "shared"
    # HOME first, as the jobs have it: nothing is derived from where it runs
    assert profile.environment == (f"export HOME={Path.home()}", "export MARKER=made")
    assert kept["environment"]["variables"] == ["HOME", "MARKER"]
    assert kept["snapshot"]["software"] == []  # the profile's environment sets up its own
    assert launch.parent == tmp_path / "ops" / "sessions"


def test_a_local_profile_and_no_profile_start_nothing_again(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    profiles: Path,
    restarts: list[tuple[Any, list[str], Path, Path]],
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
    restarts: list[tuple[Any, list[str], Path, Path]],
    monkeypatch: pytest.MonkeyPatch,
    command: str,
) -> None:
    monkeypatch.setattr(
        _mounts,
        "local_paths",
        lambda paths, mountinfo=None: [
            f"{path} lies on /tmp" for path in paths if "ops" in str(path)
        ],
    )
    study = tmp_path / "s.yaml"
    study.write_text("")
    code, err = run(command, str(study), "--output", str(tmp_path / "s"), "--on", "condor")
    assert code == 1 and f"{tmp_path / 'ops' / 'sessions'} lies on /tmp" in err
    assert not restarts and not (tmp_path / "ops").exists()


# --- a kind of batch system k4opt does not ship


@pytest.mark.parametrize("command", ["optimize", "evaluate"])
def test_a_third_kind_of_batch_system_needs_its_module_and_one_line_nothing_else(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    restarts: list[tuple[Any, list[str], Path, Path]],
    monkeypatch: pytest.MonkeyPatch,
    command: str,
) -> None:
    # what a third scheduler (PBS, LSF) adds is its module and the line that names it: its
    # profiles, the command line, what a study keeps of it and the cleanup of its jobs follow;
    # how a trial is evaluated and retried does not change
    from k4opt.execution import batch as batch_module
    from k4opt.execution import profiles as profiles_module
    from k4opt.execution.batch import _schedulers
    from tests.support import fake_scheduler

    monkeypatch.setitem(batch_module._KNOWN, "fake", "tests.support.fake_scheduler")
    monkeypatch.setattr(_mounts, "local_paths", lambda paths, mountinfo=None: [])
    monkeypatch.delenv(_restart.UNDER, raising=False)
    stack.install(monkeypatch)
    schedd = tmp_path / "schedd"
    mine = {
        "backend": "fake",
        "jobs": 2,
        "runtime": "1h",
        "poll": 0.05,
        "patience": 5,
        "environment": list(recipe_for_this_process().commands),
        "fake": {"directory": str(tmp_path / "ops"), "schedd": str(schedd)},
    }
    path = tmp_path / "profiles.yaml"
    document = {"schema_version": SCHEMA_VERSION, "profiles": {"mine": mine}}
    path.write_text(yaml.safe_dump(document))
    monkeypatch.setenv(PROFILES, str(path))
    built_in = profiles_module.profile_named("fake", tmp_path / "none.yaml")
    assert built_in.backend == "fake" and built_in.jobs == profiles_module.DEFAULT_JOBS
    profile = profiles_module.profile_named("mine")
    assert profile.settings == {"directory": tmp_path / "ops", "schedd": schedd}
    assert profile.runtime == 3600 and profile.complete
    # its section is its own: on a profile of another kind, refused where it is written
    other = {"backend": "htcondor", "fake": {"schedd": "/x"}}
    path.write_text(yaml.safe_dump({"schema_version": SCHEMA_VERSION, "profiles": {"o": other}}))
    with pytest.raises(profiles_module.ProfileError, match=r"o\.fake: is for a fake profile"):
        profiles_module.load_profiles()
    path.write_text(yaml.safe_dump(document))
    # what a person reads, and what a study keeps and resumes with
    copy = _placement.Copied(tmp_path / "copies", "workspace-0", (), tmp_path, {})
    said = _placement.described(profile, 2, copy)
    assert "Running on Fake (profile mine" in said and f"schedd     {schedd}  (a fake one)" in said
    launch = launch_of(profile, 2)
    assert launch["backend"] == "fake" and _placement.profile_of(json.loads(json.dumps(launch)))
    assert "rm -r /s" in _schedulers.by_hand({"kind": "fake", "schedd": "/s"}, "owner")
    # the command line: checked before anything is asked, and once a job's resources are known
    fake_scheduler.checked.clear()
    study = one_candidate(write_problem())
    output = tmp_path / "out"
    with pytest.raises(RestartedError):
        run(command, str(study), "--output", str(output), "--on", "mine", "--memory", "4GB")
    assert fake_scheduler.checked == [(None, None), (3600, 4 * 10**9)]
    ((started, _, _, _),) = restarts
    assert started.backend == "fake" and started.settings["schedd"] == schedd
    # and a candidate evaluated as its jobs, by the batch backend every kind shares
    batch = profiles_module.batch_of(started, 2)
    assert isinstance(batch.jobs, FakeJobs) and batch.jobs.runtime == 3600.0
    try:
        here = evaluate(
            study, tmp_path / "e", values={RADIUS: 300.0},
            implementations={"test.trade_off": trade_off()},
            workers=batch,
        )  # fmt: skip
    finally:
        batch.jobs.shutdown()
    assert isinstance(here, RunOutcome) and here.candidate.status == "valid"
    assert batch.jobs.submitted and not batch.jobs.live()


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
    here = evaluate(
        study,
        tmp_path / "here",
        values={RADIUS: 300.0},
        implementations={"test.trade_off": trade_off()},
    )
    there = evaluate(
        study,
        tmp_path / "there",
        values={RADIUS: 300.0},
        implementations={"test.trade_off": trade_off()},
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
            implementations={"test.trade_off": trade_off()},
            workers=batch,
        )
    assert jobs.submitted and not jobs.live()
    assert not (tmp_path / ".s.evaluating").exists()  # given back as the jobs are removed


def test_an_evaluation_into_an_output_another_evaluates_into_touches_none_of_its_jobs(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    jobs: FakeJobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # both would own the jobs of the output (evaluation_owner): the second would remove the
    # first's before it submits its own, while the output is not there yet
    from k4opt.optimization.errors import OptimizationError

    stack.install(monkeypatch)
    study = one_candidate(write_problem())
    batch = Batch(jobs, recipe_for_this_process(), 2, tmp_path / "batch", timing=FAST)
    claim = tmp_path / ".there.evaluating"
    claim.write_text(json.dumps({"host": "elsewhere", "pid": 4242, "started": "now"}))
    looked: list[str] = []
    monkeypatch.setattr(jobs, "find", lambda owner, attempt=None: looked.append(owner) or [])
    with pytest.raises(OptimizationError, match=r"the evaluation into .*there is in use"):
        evaluate(
            study,
            tmp_path / "there",
            values={RADIUS: 300.0},
            implementations={"test.trade_off": trade_off()},
            workers=batch,
        )
    assert not looked and not jobs.submitted and claim.exists()  # the other's, as it was
    assert not (tmp_path / "there").exists()


# --- nothing set up by hand: the built-in profile, from a workspace the jobs do not see


@pytest.fixture
def unset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """No profiles file; a shell with a stack set up, whose home and workspace (below
    ``tmp_path/local``) are disks of this machine, and a home the jobs have; its path."""
    local, shared = tmp_path / "local", tmp_path / "shared"
    home = shared / "afs" / "s" / "someone"
    (local / "home").mkdir(parents=True)
    home.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(local / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(local / "home" / ".config"))
    monkeypatch.setenv("KEY4HEP_STACK", "/cvmfs/key4hep/setup.sh")
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.delenv(PROFILES, raising=False)
    monkeypatch.delenv(_restart.UNDER, raising=False)
    monkeypatch.delenv(_placement.LAUNCH, raising=False)
    monkeypatch.setattr(htcondor, "_user", lambda: "someone")
    monkeypatch.setattr(
        _placement.pwd,
        "getpwuid",
        lambda uid: SimpleNamespace(pw_name="someone", pw_dir="/home/someone"),
    )
    monkeypatch.setattr(_placement, "HOMES", (str(shared / "afs" / "{initial}" / "{user}"),))
    monkeypatch.setattr(_placement, "check_submitter", lambda python: None)  # no HTCondor here
    monkeypatch.setattr(_placement, "ensure_credentials", lambda afs: None)  # nor Kerberos
    monkeypatch.setattr(_placement, "kerberos", lambda: None)
    # what it holds, and how it is made again, is tested on its own (test_environment.py)
    part = _snapshot.Part("k4opt-0123456789abcdef", 1, 1024, {})

    def frozen(into: Path, unreachable: Any, bar: Any = None) -> _environment.Frozen:
        (into / part.name).mkdir()
        manifest = {"schema": _snapshot.SCHEMA, "sha256": hashlib.sha256().hexdigest(), "files": {}}
        (into / part.name / _snapshot.MANIFEST).write_text(json.dumps(manifest))
        lines = [f"export KEY4HEP_STACK={os.environ['KEY4HEP_STACK']}", "export MY_NOTE=private"]
        return _environment.Frozen(tuple(lines), (part,), (), (), (), {}, {})

    monkeypatch.setattr(_environment, "frozen", frozen)
    monkeypatch.setattr(
        _mounts,
        "local_paths",
        lambda paths, mountinfo=None: [
            f"{path} lies on a disk of this machine"
            for path in paths
            if local in Path(path).parents
        ],
    )
    return tmp_path


def local_study(root: Path) -> Path:
    for name, text in {
        ".k4opt-root": "",
        "studies/scan.yaml": """
schema_version: k4opt.study/v1alpha1
title: Radius
description: A radius.
topics: [calorimetry]
problem: problems/p.yaml
optimization:
  parameters: {radius: {values: [100.0, 200.0]}}
  objectives: [{metric: a, direction: minimize}]
  strategy: {name: grid}
""",
        "problems/p.yaml": """
schema_version: k4opt.problem/v1alpha1
name: p
geometry: compact/det_v1/det_v1.xml
parameters: {radius: {type: continuous, targets: {geometry: Study_radius}}}
evaluators: {calo.x: {}}
""",
        "evaluators/measure.py": "class Measure: ...\n",
    }.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root / "studies" / "scan.yaml"


def test_a_study_of_a_local_workspace_is_started_from_a_copy_the_jobs_see(
    unset: Path,
    restarts: list[tuple[Any, list[str], Path, Path]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = unset / "local" / "hub"
    local_study(workspace)
    monkeypatch.chdir(workspace)
    output = unset / "shared" / "eos" / "runs" / "scan"
    output.parent.mkdir(parents=True)
    out, err = io.StringIO(), io.StringIO()
    argv = [
        "optimize",
        "studies/scan.yaml",
        "--evaluator",
        "calo.x=evaluators/measure.py:Measure",
        "--reuse",
        "../earlier",
        "--output",
        str(output),
        "--on",
        "condor",
        "--runtime",
        "8h",
        "--memory",
        "8GB",
    ]
    with pytest.raises(RestartedError):
        main(argv, stdout=out, stderr=err)
    ((profile, again, launch, cwd),) = restarts
    snapshots = output.parent / ".k4opt" / "snapshots"
    (copy,) = snapshots.glob("workspace-*")
    home = unset / "shared" / "afs" / "s" / "someone"
    # the environment of the shell, with a home the jobs have
    assert profile.environment == (
        f"export HOME={home}",
        "export KEY4HEP_STACK=/cvmfs/key4hep/setup.sh",
        "export MY_NOTE=private",
    )
    assert profile.runtime == 8 * 3600 and profile.source == "built in"
    assert profile.htcondor["directory"] == home / ".cache" / "k4opt" / "htcondor"
    # the same command, given in the copy: the study and the evaluator's file from there
    assert cwd == copy
    assert again[:2] == ["optimize", str(copy / "studies" / "scan.yaml")]
    assert f"--evaluator=calo.x={copy / 'evaluators' / 'measure.py'}:Measure" in again
    assert f"--reuse={unset / 'local' / 'earlier'}" in again and f"--output={output}" in again
    assert (copy / "evaluators" / "measure.py").read_text() == "class Measure: ...\n"
    kept = json.loads(launch.read_text())
    # k4opt is one if it is installed in place; the workspace is none
    assert not any(name.startswith(copy.name) for name in kept["snapshot"].pop("checkouts"))
    assert kept["snapshot"] == {
        "root": str(snapshots),
        "workspace": copy.name,
        "software": ["k4opt-0123456789abcdef"],
        "origin": str(workspace),
        "kept": [],
        "originals": {
            f"k4opt-0123456789abcdef/{_environment.PACKAGES}/k4opt": str(
                Path(k4opt.__file__).resolve().parent
            )
        },
    }
    # its values are in the user's own file alone, in the home the jobs have
    assert Path(kept["environment"]["file"]).parent == home / ".config" / "k4opt" / "environments"
    assert kept["environment"]["variables"] == ["HOME", "KEY4HEP_STACK", "MY_NOTE"]
    assert "private" not in launch.read_text() and "private" not in err.getvalue()
    # said before anything is submitted, in a few short lines
    said = err.getvalue()
    assert "Running on HTCondor (profile condor, built in)" in said
    assert "up to 100 at once, at most 8 h and 8 GB each" in said
    assert profile.memory == 8 * 10**9
    assert "software   /cvmfs/key4hep/setup.sh" in said  # no view: the stack as it is named
    assert "k4opt and your Python packages (1 files, 1 kB), copied" in said
    assert f"code       {workspace} (4 files, 1 kB), copied" in said
    assert f"copies     {copy.parent}" in said
    assert f"job logs   {home / '.cache' / 'k4opt' / 'htcondor'}" in said
    assert f"output     {output}  (results, and each task's log)" in said
    assert "export HOME" not in said
    assert not output.exists()


def test_an_output_and_a_directory_behind_a_link_of_this_machine_are_where_it_leads(
    unset: Path,
    restarts: list[tuple[Any, list[str], Path, Path]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shared = unset / "shared" / "eos"
    shared.mkdir(parents=True)
    (unset / "local" / "link").symlink_to(shared)
    link = unset / "local" / "link"
    profiles = unset / "profiles.yaml"
    mine = {"backend": "htcondor", "jobs": 2, "htcondor": {"directory": str(link / "ops")}}
    profiles.write_text(
        yaml.safe_dump({"schema_version": SCHEMA_VERSION, "profiles": {"mine": mine}})
    )
    monkeypatch.setenv(PROFILES, str(profiles))
    study = local_study(unset / "local" / "hub")
    argv = ["optimize", str(study), "--output", str(link / "scan"), "--on", "mine"]
    with pytest.raises(RestartedError):
        run(*argv, "--runtime", "1h", "--memory", "4GB")
    ((profile, command, _, _),) = restarts
    assert f"--output={shared / 'scan'}" in command
    assert profile.settings["directory"] == shared / "ops"
    assert (shared / ".k4opt" / "snapshots").is_dir()


def test_a_home_the_jobs_would_not_see_is_refused_before_anything_is_asked_or_copied(
    unset: Path,
    restarts: list[tuple[Any, list[str], Path, Path]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # also where the profile says all else that is settled: its environment and its directory
    monkeypatch.setattr(_placement, "HOMES", ())
    shared = unset / "shared" / "eos"
    shared.mkdir(parents=True)
    profiles = unset / "profiles.yaml"
    mine = {
        "backend": "htcondor",
        "jobs": 2,
        "environment": ["source /stack/setup.sh"],
        "htcondor": {"directory": str(shared / "ops")},
    }
    profiles.write_text(
        yaml.safe_dump({"schema_version": SCHEMA_VERSION, "profiles": {"mine": mine}})
    )
    monkeypatch.setenv(PROFILES, str(profiles))
    study = local_study(unset / "local" / "hub")
    argv = ["optimize", str(study), "--output", str(shared / "scan"), "--on", "mine"]
    code, err = run(*argv)  # no --runtime: it would be asked for
    assert code == 1 and "HOME=/shared/path k4opt" in err and "--runtime" not in err
    assert not restarts and not (shared / ".k4opt").exists()


def test_without_a_terminal_the_run_time_is_required_and_nothing_is_copied(
    unset: Path, restarts: list[tuple[Any, list[str], Path, Path]]
) -> None:
    study = local_study(unset / "local" / "hub")
    output = unset / "shared" / "eos" / "runs" / "scan"
    output.parent.mkdir(parents=True)
    code, err = run("optimize", str(study), "--output", str(output), "--on", "condor")
    assert code == 1 and "say it with --runtime: how long may one job run" in err
    assert "20m, 1h, 2h, 8h, 1d, 3d, 7d" in err
    code, err = run(
        "optimize", str(study), "--output", str(output), "--on", "condor", "--runtime", "8h"
    )
    assert code == 1 and "say it with --memory: how much memory may one job use" in err
    assert not restarts and not (output.parent / ".k4opt").exists()
    code, err = run("optimize", str(study), "--output", str(output), "--runtime", "8h")
    assert code == 1 and "--runtime is for a batch profile" in err
    code, err = run("optimize", str(study), "--output", str(output), "--memory", "8GB")
    assert code == 1 and "--memory is for a batch profile" in err
    with pytest.raises(SystemExit):
        run("optimize", str(study), "--output", str(output), "--on", "condor", "--runtime", "soon")
    # an output the jobs would not see, or one that is taken: refused before anything is asked
    # (no --runtime, no --memory: the refusal comes first)
    local = str(unset / "local" / "runs" / "s")
    code, err = run("optimize", str(study), "--output", local, "--on", "condor")
    assert (
        code == 1
        and "is on a disk of this machine" in err
        and "--output on a filesystem they share" in err
    )
    output.mkdir()
    (output / "study.json").write_text("{}")
    code, err = run("optimize", str(study), "--output", str(output), "--on", "condor")
    assert code == 1 and "exists already: give another --output or --resume the study" in err
    code, err = run("evaluate", str(study), "--output", str(output), "--on", "condor")
    assert code == 1 and "exists already: give another --output" in err and "--resume" not in err
    (output / "study.json").unlink()
    (output / "schedulers.json").write_text("{}")  # what a killed start left: a new study's
    code, err = run("optimize", str(study), "--output", str(output), "--on", "condor")
    assert code == 1 and "say it with --runtime" in err


def test_a_study_that_is_not_there_is_refused_before_anything_is_copied_or_started(
    unset: Path, restarts: list[tuple[Any, list[str], Path, Path]]
) -> None:
    # given from another directory than the one it is in, it was found missing only after the
    # code was copied and the environment set up, under the path of the copy
    output = unset / "shared" / "eos" / "runs" / "scan"
    output.parent.mkdir(parents=True)
    code, err = run(
        "optimize", "elsewhere/studies/htcondor-check.yaml", "--output", str(output),
        "--on", "condor", "--runtime", "20m", "--memory", "4GB",
    )  # fmt: skip
    assert code == 1 and "elsewhere/studies/htcondor-check.yaml: no such study" in err
    assert not restarts and not (output.parent / ".k4opt").exists()


@pytest.mark.copies
def test_a_resume_runs_on_what_the_study_was_started_with_and_says_what_changed_since(
    unset: Path,
    restarts: list[tuple[Any, list[str], Path, Path]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = unset / "local" / "hub"
    study = local_study(workspace)
    output = unset / "shared" / "eos" / "runs" / "scan"
    output.parent.mkdir(parents=True)
    argv = ["optimize", str(study), "--output", str(output), "--on", "condor"]
    with pytest.raises(RestartedError):
        run(*argv, "--runtime", "8h", "--memory", "4GB")
    (started, _, launch, _) = restarts.pop()
    output.mkdir()  # as the study keeps it, beside its study.json
    (output / "launch.json").write_text(launch.read_text())
    (workspace / "evaluators" / "measure.py").write_text("class Measure:\n    scale = 2\n")
    monkeypatch.setenv("KEY4HEP_STACK", "/cvmfs/key4hep/another/setup.sh")  # another shell
    out, err = io.StringIO(), io.StringIO()
    with pytest.raises(RestartedError):
        main([*argv, "--resume"], stdout=out, stderr=err)  # nothing asked again
    ((resumed, again, _, cwd),) = restarts
    assert resumed.environment == started.environment and resumed.runtime == 8 * 3600
    assert resumed.memory == 4 * 10**9
    (copy,) = (output.parent / ".k4opt" / "snapshots").glob("workspace-*")  # no second copy
    # given from outside the workspace, where the jobs see: the command stays where it was
    assert cwd == Path.cwd()
    assert json.loads(launch.read_text())["cwd"] == str(Path.cwd())  # where its recipe ran
    assert again[1] == str(copy / "studies" / "scan.yaml") and "--resume" in again
    said = err.getvalue()
    assert "resuming with the code the study was started with; 1 file(s) of" in said
    assert "as the study was started: it resumes on what it ran" in said
    # the study file given may be gone since: the study runs from its copy
    moved_away = study.with_suffix(".moved")
    study.rename(moved_away)
    restarts.clear()
    with pytest.raises(RestartedError):
        run(*argv, "--resume")
    study_given = restarts[0][1][1]
    assert study_given == str(copy / "studies" / "scan.yaml")
    moved_away.rename(study)
    # given from elsewhere: its recipe runs where it ran, which a relative path is read from
    started_in = Path.cwd()
    monkeypatch.chdir(unset)
    restarts.clear()
    with pytest.raises(RestartedError):
        run(*argv, "--resume")
    assert restarts[0][3] == started_in
    monkeypatch.chdir(started_in)
    # the run time is no part of what is evaluated: another may be given
    restarts.clear()
    with pytest.raises(RestartedError):
        run(*argv, "--resume", "--runtime", "1d", "--memory", "9GB")
    # nor is the memory: a job that ran out of it is evaluated again with more
    assert (restarts[0][0].runtime, restarts[0][0].memory) == (86400, 9 * 10**9)
    # from a login shell with no stack: the study's environment is its own, nothing of the shell
    monkeypatch.delenv("KEY4HEP_STACK")
    restarts.clear()
    with pytest.raises(RestartedError):
        run(*argv, "--resume")
    assert restarts[0][0].environment == started.environment
    monkeypatch.setenv("KEY4HEP_STACK", "/cvmfs/key4hep/another/setup.sh")
    # on another batch profile: submitted where it says, running what the study was started with
    elsewhere = {
        "backend": "htcondor",
        "jobs": 7,
        "environment": ["export MARKER=other"],
        "resources": {"memory": "1GB"},
        "htcondor": {
            "directory": str(unset / "shared" / "afs" / "ops"),
            "schedd": "bigbird99.cern.ch",
            "flavour": "espresso",
        },
    }
    path = unset / "shared" / "profiles.yaml"
    document = {"schema_version": SCHEMA_VERSION, "profiles": {"elsewhere": elsewhere}}
    path.write_text(yaml.safe_dump(document))
    monkeypatch.setenv(PROFILES, str(path))
    restarts.clear()
    with pytest.raises(RestartedError):
        run(*argv[:-1], "elsewhere", "--resume")
    ((moved, _, written, _),) = restarts
    assert moved.name == "elsewhere" and moved.htcondor["schedd"] == "bigbird99.cern.ch"
    assert moved.directory == unset / "shared" / "afs" / "ops" / "sessions"
    assert written.is_relative_to(moved.directory)
    assert moved.environment == started.environment  # not the profile's MARKER=other
    assert (moved.runtime, moved.memory) == (8 * 3600, 4 * 10**9)  # not espresso, nor 1GB
    assert "flavour" not in moved.htcondor
    monkeypatch.delenv(PROFILES)
    # on this machine: the rest of the study runs here, still under what it was started with
    restarts.clear()
    with pytest.raises(RestartedError):
        run(*argv[:-2], "--on", "local", "--workers", "2", "--resume")
    ((here, again, told, _),) = restarts
    assert here.environment == started.environment and (here.name, here.workers) == ("local", 2)
    assert again[1] == str(copy / "studies" / "scan.yaml")
    assert json.loads(told.read_text())["backend"] == "local"
    # the copy is gone: nothing else is run in its place
    shutil.rmtree(copy)
    code, err_text = run(*argv, "--resume")
    assert code == 1 and "is not the copy of the code a study was started with" in err_text


def test_a_study_keeps_what_it_was_started_with(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    jobs: FakeJobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from k4opt.execution.batch import LAUNCH_NAME
    from k4opt.optimization import _run
    from tests.support.studies import optimize_problem

    stack.install(monkeypatch)
    # what a resume runs on is written first: a start killed between the two leaves a launch
    # alone, which a new start takes over, never a study a resume cannot set up
    real = _run.write_study
    found: list[bool] = []

    def writing(directory: Path, document: Any) -> None:
        found.append((directory / LAUNCH_NAME).is_file())
        real(directory, document)

    monkeypatch.setattr(_run, "write_study", writing)
    launch = {"schema": "k4opt.launch/1", "environment": ["source setup.sh"], "runtime": 3600}
    batch = Batch(
        jobs,
        recipe_for_this_process(),
        2,
        tmp_path / "batch",
        timing=FAST,
        preflight=False,
    )
    monkeypatch.setattr(_run, "launched_with", lambda: launch)
    # a start killed after it wrote its launch left one: taken over, never a crash
    (tmp_path / "s").mkdir()
    (tmp_path / "s" / LAUNCH_NAME).write_text('{"schema": "k4opt.launch/1", "left": true}')
    study = optimize_problem(
        write_problem(), [trade_off()], tmp_path / "s", grid={RADIUS: [150.0]}, workers=batch
    )
    assert len(study.trials) == 1
    assert json.loads((tmp_path / "s" / LAUNCH_NAME).read_text()) == launch
    assert found == [True]
    summary = json.loads((tmp_path / "s" / "trial-000000" / "summary.json").read_text())
    assert summary["environment"]["observed"]["execution"]["staging"] == "shared"
    monkeypatch.setattr(_run, "launched_with", lambda: None)
    # started by a program over such a launch: none stays, which a resume would follow
    (tmp_path / "t").mkdir()
    (tmp_path / "t" / LAUNCH_NAME).write_text('{"schema": "k4opt.launch/1", "left": true}')
    optimize_problem(write_problem(), [trade_off()], tmp_path / "t", grid={RADIUS: [150.0]})
    assert not (tmp_path / "t" / LAUNCH_NAME).exists()


def test_an_input_file_is_read_from_the_copy_where_it_holds_it(tmp_path: Path) -> None:
    # it used to be named where it was given, also inside a workspace the jobs do not see
    import argparse

    from k4opt.execution._placement import Copied
    from k4opt.execution.cli import relocated

    workspace, root = tmp_path / "hub", tmp_path / "eos" / ".k4opt" / "snapshots"
    held = root / "workspace-0123456789abcdef"
    (held / "data").mkdir(parents=True)
    (held / "data" / "events.root").write_text("")  # in the copy
    copy = Copied(root, held.name, (), workspace, {})
    args = argparse.Namespace(
        study=str(workspace / "s.yaml"),
        output="o",
        reuse=[],
        evaluator=[],
        input=["a/simulation=data/events.root", "b/simulation=data/ignored.root", "/eos/x.root"],
    )
    there = relocated(args, copy, workspace)
    assert there.input == [
        f"a/simulation={held / 'data' / 'events.root'}",
        f"b/simulation={workspace / 'data' / 'ignored.root'}",  # not in the copy: as given
        "/eos/x.root",
    ]


@pytest.mark.parametrize("command", ["optimize", "evaluate"])
def test_every_option_of_a_command_is_given_again_as_it_was_read(command: str) -> None:
    # a command that starts itself again is rebuilt from what was read: an option that was
    # left out here would be dropped without a word
    import argparse

    from k4opt.cli import build_parser
    from k4opt.execution.cli import argv_of

    parser = build_parser()
    commands = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    values = {
        "--evaluator": "calo.x=evaluators/x.py:X",
        "--param": "radius=-3.5",
        "--input": "gamma/simulation=/data/events.root",
        "--reuse": "/runs/earlier",
        "--trials": "7",
        "--replicate": "2",
        "--workers": "auto",
        "--jobs": "12",
        "--runtime": "8h",
        "--memory": "8GB",
        "--observe": "libraries",
        "--output": "/runs/out",
        "--on": "condor",
    }
    argv = [command, "studies/a study.yaml"]
    for action in commands.choices[command]._actions:
        if not action.option_strings or isinstance(action, argparse._HelpAction):
            continue
        flag = action.option_strings[-1]
        if isinstance(action, argparse._StoreTrueAction):
            argv.append(flag)
        else:
            assert flag in values, f"{flag}: give this test a value for the new option"
            argv += [flag, values[flag]]
            if isinstance(action, argparse._AppendAction):
                argv += [flag, values[flag] + "2"]
    given = parser.parse_args(argv)
    again = parser.parse_args(argv_of(given))
    assert vars(again) == vars(given)
    bare = [command, "s.yaml", "--output", "o"]
    assert argv_of(parser.parse_args(bare)) == [command, "s.yaml", "--output=o"]


def test_a_shell_that_cannot_submit_is_told_so_before_anything_is_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # inside a container there are no HTCondor bindings, and EOS is often not mounted: the run
    # time was asked for and the output then refused as "on a disk of this machine"
    monkeypatch.delenv("APPTAINER_CONTAINER", raising=False)
    monkeypatch.delenv("SINGULARITY_CONTAINER", raising=False)
    _placement.check_submitter("/bin/true")
    bare = tmp_path / "bare-python"
    bare.write_text("#!/bin/sh\nexit 3\n")
    bare.chmod(0o755)
    with pytest.raises(RunError, match=r"has no HTCondor bindings .*at CERN: lxplus"):
        _placement.check_submitter(str(bare))
    # one that does not run at all (a profile named it wrong) is said as that
    with pytest.raises(RunError, match=r"no-python, which runs HTCondor's helper, does not run"):
        _placement.check_submitter(str(tmp_path / "no-python"))
    # bindings that are there and cannot be loaded are not "no bindings": at CERN HTCondor's
    # configuration is read with a Kerberos ticket, and without one that was said as if the
    # machine could not submit at all
    broken = tmp_path / "python"
    broken.write_text(
        "#!/bin/sh\necho '2026/12/08 ERROR: Unauthorized 401 - do you have authentication "
        "tokens?' >&2\necho 'Configuration Error Line 0' >&2\nexit 1\n"
    )
    broken.chmod(0o755)
    monkeypatch.setattr(_placement, "_no_ticket", lambda: True)
    with pytest.raises(RunError) as raised:
        _placement.check_submitter(str(broken))
    assert "no valid Kerberos ticket, which HTCondor, EOS and AFS need" in str(raised.value)
    assert "Unauthorized" not in str(raised.value)  # what it meant is said in its place
    monkeypatch.setattr(_placement, "offered", lambda: True)
    with pytest.raises(RunError, match=r"run once:\nk4opt auth setup$") as raised:
        _placement.check_submitter(str(broken))
    assert "kinit" not in str(raised.value)
    # what is no matter of the ticket is said, whether there is one or not
    unlinked = tmp_path / "unlinked-python"
    unlinked.write_text("#!/bin/sh\necho 'ImportError: libcondor_utils.so' >&2\nexit 1\n")
    unlinked.chmod(0o755)
    with pytest.raises(RunError, match=r"from here: ImportError: libcondor_utils\.so\n") as raised:
        _placement.check_submitter(str(unlinked))
    assert "no valid Kerberos ticket, which HTCondor may need" in str(raised.value)
    monkeypatch.setattr(_placement, "_no_ticket", lambda: False)
    with pytest.raises(RunError, match="Unauthorized 401") as raised:
        _placement.check_submitter(str(broken))
    assert "kinit" not in str(raised.value)
    monkeypatch.setenv("APPTAINER_CONTAINER", "/cvmfs/unpacked.cern.ch/some/image")
    with pytest.raises(RunError, match=r"inside a container \(Apptainer\).*leave the container"):
        _placement.check_submitter(str(bare))
    _placement.check_submitter("/bin/true")  # a container that can submit is none of its concern
    # no Python here has any (the default, nothing named): said as a container's too
    with pytest.raises(RunError, match=r"inside a container \(Apptainer\).*no Python there has"):
        _placement.check_submitter(None)
    monkeypatch.delenv("APPTAINER_CONTAINER")
    with pytest.raises(RunError, match=r"no Python here has HTCondor bindings .*at CERN: lxplus"):
        _placement.check_submitter(None)
    # asked as the helper runs, as bindings_python found it: not with the stack's libraries
    stacked = tmp_path / "stacked-python"
    stacked.write_text('#!/bin/sh\n[ -z "$LD_LIBRARY_PATH" ] || exit 3\n')
    stacked.chmod(0o755)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/cvmfs/some/stack/lib")
    _placement.check_submitter(str(stacked))
    # the command says it first: no question, nothing copied
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv(PROFILES, raising=False)
    monkeypatch.delenv(_restart.UNDER, raising=False)
    monkeypatch.setattr(_placement, "check_submitter", lambda python: _placement_refused())
    monkeypatch.setattr(_placement, "ensure_credentials", lambda afs: None)
    (tmp_path / "s.yaml").write_text("")
    code, err = run(
        "optimize", str(tmp_path / "s.yaml"), "--output", str(tmp_path / "s"), "--on", "condor"
    )
    assert code == 1 and "inside a container" in err and "How long" not in err


def _placement_refused() -> None:
    raise RunError("this shell runs inside a container (Apptainer)")


# --- Slurm, with nothing set up by hand


def test_on_slurm_a_command_checks_slurm_settles_what_is_unsaid_and_says_it(
    unset: Path,
    restarts: list[tuple[Any, list[str], Path, Path]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os

    from tests.support.fake_slurm import FakeSlurm

    fake = FakeSlurm(unset / "slurm", user="someone")
    workspace = unset / "local" / "hub"
    study = local_study(workspace)
    output = unset / "shared" / "eos" / "runs" / "scan"
    output.parent.mkdir(parents=True)
    argv = ["optimize", str(study), "--output", str(output), "--on", "slurm"]
    # no Slurm here, whatever this machine has: said first, before anything is asked or copied
    path = os.environ["PATH"].split(os.pathsep)
    monkeypatch.setenv(
        "PATH", os.pathsep.join(d for d in path if not shutil.which("sbatch", path=d))
    )
    monkeypatch.delenv("K4OPT_SLURM_CLIENT", raising=False)
    code, err = run(*argv)
    assert code == 1 and "Slurm's sbatch is not found here" in err and "How long" not in err
    assert not (output.parent / ".k4opt").exists()
    monkeypatch.setenv("PATH", f"{fake.bin}{os.pathsep}{os.environ['PATH']}")
    # no terminal: what a job may use is said with the options, never assumed
    code, err = run(*argv)
    assert code == 1 and "say it with --runtime" in err
    assert not (output.parent / ".k4opt").exists() and not fake.calls("sbatch")
    out, said = io.StringIO(), io.StringIO()
    with pytest.raises(RestartedError):
        main([*argv, "--runtime", "1h", "--memory", "4GB", "--jobs", "4"], stdout=out, stderr=said)
    ((profile, _, launch, _),) = restarts
    home = unset / "shared" / "afs" / "s" / "someone"  # the home the jobs have
    assert (profile.name, profile.backend, profile.source) == ("slurm", "slurm", "built in")
    assert profile.settings == {"directory": home / ".cache" / "k4opt" / "slurm"}
    assert (profile.runtime, profile.memory) == (3600, 4 * 10**9)
    kept = json.loads(launch.read_text())
    assert kept["backend"] == "slurm" and kept["jobs"] == 4
    assert kept["slurm"] == {"directory": str(home / ".cache" / "k4opt" / "slurm")}
    # Slurm was asked before anything was copied, and asked whether it takes such a job; no job
    # was submitted from this shell
    asked = [(call["command"], call["args"]) for call in fake.calls()]
    assert [command for command, _ in asked][:2] == ["scontrol", "squeue"]
    (test,) = [args for command, args in asked if command == "sbatch" and "--test-only" in args]
    assert "--mem=3815M" in test and "--time=0-01:00:00" in test and "--export=NIL" in test
    assert not [args for command, args in asked if "--parsable" in args]
    text = said.getvalue()
    assert "Running on Slurm (profile slurm, built in)" in text
    assert "what Slurm writes of each job" in text and "slurm:" not in text
    # the k4opt started again finds Slurm's commands as this shell did
    assert json.loads(profile.scheduler.client()["K4OPT_SLURM_CLIENT"])["commands"] == str(fake.bin)
    fake.shutdown()


def test_a_slurm_profile_says_the_site_s_settings_and_slurm_refuses_what_it_would_not_take(
    unset: Path,
    restarts: list[tuple[Any, list[str], Path, Path]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os

    from tests.support.fake_slurm import FakeSlurm

    fake = FakeSlurm(unset / "slurm", user="someone")
    monkeypatch.setenv("PATH", f"{fake.bin}{os.pathsep}{os.environ['PATH']}")
    nersc = {
        "backend": "slurm",
        "jobs": 50,
        "runtime": "4h",
        "resources": {"memory": "4GB"},
        "slurm": {"account": "m1234", "qos": "shared", "constraint": "cpu"},
    }
    path = unset / "profiles.yaml"
    path.write_text(
        yaml.safe_dump({"schema_version": SCHEMA_VERSION, "profiles": {"perlmutter": nersc}})
    )
    monkeypatch.setenv(PROFILES, str(path))
    study = local_study(unset / "local" / "hub")
    output = unset / "shared" / "eos" / "runs" / "scan"
    output.parent.mkdir(parents=True)
    argv = ["evaluate", str(study), "--output", str(output), "--on", "perlmutter"]
    fake.configure(calls={"sbatch": [None, "reject"]})  # its version, then the test job
    code, err = run(*argv)
    assert code == 1 and "Slurm would not take a job of this profile" in err
    assert "Invalid account" in err and not (output.parent / ".k4opt").exists()
    fake.configure(calls={})
    out, said = io.StringIO(), io.StringIO()
    with pytest.raises(RestartedError):
        main(argv, stdout=out, stderr=said)
    ((profile, _, _, _),) = restarts
    assert profile.runtime == 4 * 3600 and profile.settings["qos"] == "shared"
    (test,) = [c["args"] for c in fake.calls("sbatch") if "--test-only" in c["args"]][-1:]
    assert {"--account=m1234", "--qos=shared", "--constraint=cpu", "--time=0-04:00:00"} <= set(test)
    assert "account m1234, qos shared, constraint cpu" in said.getvalue()
    fake.shutdown()
