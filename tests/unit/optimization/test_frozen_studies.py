"""A study goes on, and resumes, on what it was started with, whatever becomes of the virtual
environment, the packages and the code it was started from: the real command, on this machine and
with jobs run by the fake Slurm (:mod:`tests.support.fake_slurm`)."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import textwrap
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from k4opt.execution import _placement, _snapshot
from k4opt.execution.batch import _relay
from k4opt.execution.cli import Steps, _started_here
from tests.support.fake_slurm import FakeSlurm
from tests.support.shell import Shell, write
from tests.support.stack import FAKE_STACK
from tests.support.tracing import needs_tracing

GEOMETRY = Path(__file__).parents[2] / "fixtures" / "geometry" / "mini_geo"
MARKER = "a-value-no-one-else-may-read"
SAMPLE = """
samples:
  gamma:
    generation:
      executor: gun
      particle: gamma
      energy: {value: 10, unit: GeV}
      direction: {distribution: uniform, theta: [80, 100], phi: [0, 360], unit: deg}
    simulation: {executor: ddsim}
"""
PROFILES = """
    schema_version: k4opt.profiles/v1alpha1
    profiles:
      slurm: {backend: slurm, jobs: 1, runtime: 1h, resources: {memory: 1GB}, poll: 0.2}
    """
STUDY = {
    ".k4opt-root": "",
    "studies/scan.yaml": """
        schema_version: k4opt.study/v1alpha1
        title: Radius
        description: A radius.
        topics: [calorimetry]
        problem: problems/p.yaml
        optimization:
          parameters: {radius: {values: [100.0, 200.0, 300.0]}}
          objectives: [{stage: analysis, metric: a, direction: minimize}]
          strategy: {name: grid}
        """,
    "problems/p.yaml": """
        schema_version: k4opt.problem/v1alpha1
        name: radius
        geometry: compact/det_v1/det_v1.xml
        parameters:
          radius:
            type: continuous
            targets: {geometry: Study_radius, evaluators: {test.versions: x}}
        evaluators:
          test.versions: {implementation: "evaluators/versions.py:Versions"}
        """,
    "evaluators/versions.py": """
        import os, subprocess, time
        import helper, tool
        from k4opt.evaluation import Evaluator
        class Versions(Evaluator):
            name = "test.versions"
            version = "1"
            settings = {"x": float}
            metrics = {("analysis", "a"): "mm"}
            def evaluate(self, request):
                program = subprocess.run("mytool", capture_output=True, text=True).stdout.strip()
                print("RAN", helper.WHERE, tool.WHERE, program, os.environ["MY_SCALE"],
                      os.environ.get("SLURM_JOB_ID"), len(os.environ["MY_NOTE"]))
                time.sleep(0.5)
                return {("analysis", "a"): request.settings["x"]}
        """,
    "evaluators/helper.py": "WHERE = 'before'\n",
}


@pytest.fixture
def slurm(tmp_path: Path) -> Iterator[FakeSlurm]:
    fake = FakeSlurm(tmp_path / "slurm")
    yield fake
    fake.shutdown()


class Scan:
    def __init__(self, tmp_path: Path, slurm: FakeSlurm) -> None:
        self.shell = shell = Shell(tmp_path)
        self.workspace, self.output = tmp_path / "workspace", tmp_path / "runs" / "scan"
        self.output.parent.mkdir()
        for name, text in STUDY.items():
            write(self.workspace / name, text)
        write(shell.site / "tool.py", "WHERE = 'before'\n")
        script = f"#!{shell.venv}/bin/python3\nimport tool; print(tool.WHERE)\n"
        write(shell.venv / "bin" / "mytool", script).chmod(0o755)
        # every disk stands for a shared one, for every k4opt started
        shared = "from k4opt.execution.batch import _mounts; _mounts.LOCAL = frozenset()\n"
        write(shell.own / "sitecustomize.py", shared)
        write(shell.home / ".config" / "k4opt" / "profiles.yaml", PROFILES)
        shell.variables = {
            "MY_SCALE": "3",
            "MY_NOTE": MARKER,
            "SLURM_JOB_ID": "42",
            "K4GEO": str(GEOMETRY),
            "PATH": f"{slurm.bin}:{shell.environment()['PATH']}",
        }

    def start(self, on: str, *options: str) -> subprocess.Popen[str]:
        study = str(self.workspace / "studies" / "scan.yaml")
        return self.command("optimize", study, "--on", on, "--output", str(self.output), *options)

    def say(self, *command: str, code: int = 0) -> str:
        said, _ = (done := self.command(*command)).communicate(timeout=120)
        assert done.returncode == code, said
        return said

    def command(self, *command: str) -> subprocess.Popen[str]:
        return subprocess.Popen(
            ["python3", "-P", "-m", "k4opt", *command],
            env=self.shell.environment(),
            cwd=self.shell.at,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )

    def ran(self) -> list[str]:
        """What each evaluation said it ran on."""
        logs = [path.read_text() for path in self.output.rglob("evaluator.log")]
        return [line for text in logs for line in text.splitlines() if line.startswith("RAN")]


@pytest.mark.parametrize(
    ("on", "then"), [("slurm", "slurm"), ("local", "local"), ("slurm", "local"), ("local", "slurm")]
)
def test_a_study_runs_and_resumes_on_what_it_was_started_with(
    tmp_path: Path, slurm: FakeSlurm, on: str, then: str
) -> None:
    scan = Scan(tmp_path, slurm)
    study = scan.start(on)
    deadline = time.monotonic() + 120
    while not scan.ran():
        assert study.poll() is None and time.monotonic() < deadline, study.communicate()[0]
        time.sleep(0.05)
    # while it runs: the packages, a program and the code of the study change
    write(scan.shell.site / "tool.py", "WHERE = 'after'\n")
    write(scan.workspace / "evaluators" / "helper.py", "WHERE = 'after'\n")
    study.send_signal(2)
    said, _ = study.communicate(timeout=60)
    assert len(scan.ran()) < 3, said
    # and are gone before it resumes, from a shell with nothing of it but k4opt
    k4opt_ = Shell(tmp_path / "another")
    write(scan.shell.home / ".config" / "k4opt" / "profiles.yaml", PROFILES)
    write(k4opt_.own / "sitecustomize.py", (scan.shell.own / "sitecustomize.py").read_text())
    path = f"{slurm.bin}:{k4opt_.environment()['PATH']}"
    config = str(scan.shell.home / ".config")
    scan.shell.lose_everything(but=".config")
    scan.shell, k4opt_.variables = k4opt_, {"PATH": path, "HOME": str(scan.shell.home)}
    said, _ = (resumed := scan.start(then, "--resume")).communicate(timeout=120)
    assert resumed.returncode == 0, said
    expected = f"RAN before before before 3 None {len(MARKER)}"
    # the one Ctrl-C stopped may have run twice
    assert set(scan.ran()) == {expected} and len(scan.ran()) in (3, 4)
    # what the variable held is in private files alone, and nothing k4opt says or submits shows it
    holding = [
        path
        for path in [*tmp_path.rglob("*")]
        if path.is_file() and not path.is_symlink() and MARKER in path.read_text(errors="replace")
    ]
    (kept,) = [path for path in holding if str(path).startswith(config)]
    assert {path.suffix for path in holding if path != kept} == {".sh"}  # the recipe jobs read
    for path in holding:
        assert path.stat().st_mode & 0o077 == 0 and path.parent.stat().st_mode & 0o077 == 0
    assert not [path for path in holding if path.is_relative_to(scan.output.parent)]
    assert MARKER not in said
    launch = json.loads((scan.output / "launch.json").read_text())
    assert launch["environment"]["file"] == str(kept)
    assert "MY_NOTE" in launch["environment"]["variables"]
    assert launch["environment"]["sha256"] == hashlib.sha256(kept.read_bytes()).hexdigest()
    # without that file, there is nothing to resume on
    os.unlink(kept)
    said, _ = (refused := scan.start(then, "--resume")).communicate(timeout=60)
    assert refused.returncode == 1 and "start a new study with --reuse" in said


def git(at: Path, *command: str) -> str:
    who = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    done = subprocess.run(
        ["git", "-C", str(at), *who, *command], check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


def test_a_study_of_copies_is_one_of_its_workspace(tmp_path: Path, slurm: FakeSlurm) -> None:
    scan = Scan(tmp_path, slurm)
    # events of its own, so that a trial can be checked on others
    scan.shell.path.insert(0, str(FAKE_STACK / "python"))
    scan.shell.variables["PATH"] = f"{FAKE_STACK / 'bin'}:{scan.shell.variables['PATH']}"
    text = textwrap.dedent(STUDY["studies/scan.yaml"]) + "seed: 42\nevents: {gamma: 2}\n"
    text = text.replace("stage: analysis", "sample: gamma, stage: simulation")
    problem_text = textwrap.dedent(STUDY["problems/p.yaml"]) + SAMPLE
    versions = '"evaluators/versions.py:Versions"'
    problem_text = problem_text.replace(
        versions, f"{versions}, stage: simulation, samples: [gamma]"
    )
    write(scan.workspace / "studies" / "scan.yaml", text)
    write(scan.workspace / "problems" / "p.yaml", problem_text)
    measure = scan.workspace / "evaluators" / "versions.py"
    code = measure.read_text().replace(
        '{("analysis", "a"): "mm"}', '{"a": "mm"}; stage = "simulation"'
    )
    given = 'return {("analysis", "a"): request.settings["x"]}'
    write(measure, code.replace(given, 'return {"a": [request.settings["x"]] * 2}'))
    write(scan.workspace / ".gitignore", "data/\nchecks/\n")
    git(scan.workspace, "init", "-q")
    git(scan.workspace, "add", ".")
    git(scan.workspace, "commit", "-qm", "all")
    git(scan.workspace, "remote", "add", "origin", "https://github.com/someone/detector.git")
    commit = git(scan.workspace, "rev-parse", "HEAD")
    study, output = str(scan.workspace / "studies" / "scan.yaml"), str(scan.output)
    # what is wrong is said of the person's file, not of the copy
    problem = scan.workspace / "problems" / "p.yaml"
    write(scan.workspace / "data" / "p.yaml", problem_text)
    write(Path(study), text.replace("problems/", "data/"))
    said = scan.say("optimize", study, "--output", output, code=1)
    assert (
        f"{scan.workspace}/data/p.yaml: no such file" in said and "snapshots/workspace-" not in said
    )
    assert "data/p.yaml is left out of the study's copy" in said
    write(Path(study), text + "\n")
    # the study records the commit it comes from, though a copy is no checkout
    scan.say("optimize", study, "--output", output)
    document = json.loads((scan.output / "study.json").read_text())
    where = {"repository": "https://github.com/someone/detector", "commit": commit, "folder": "."}
    assert document["origin"]["study"] == {**where, "changed": ["studies/scan.yaml"]}
    assert document["origin"]["problem"] == {**where, "changed": []}
    source = document["implementations"]["test.versions"]["source"]
    assert source["revision"] == {"commit": commit, "dirty": True}
    # a trial is checked with the code the study ran, though git ignores the study that checks it
    write(scan.workspace / "evaluators" / "helper.py", "WHERE = 'after'\n")
    write(problem, "nothing\n")
    check = scan.workspace / "checks" / "check.yaml"
    check.parent.mkdir()
    said = scan.say("study", "check", output, "0", "--output", str(check))
    checked = str(tmp_path / "runs" / "checked")
    said += scan.say("evaluate", str(check), "--workers", "1", "--output", checked)
    assert "another software stack" not in said  # from the same shell
    logs = list((tmp_path / "runs" / "checked").rglob("evaluator.log"))
    assert [path.read_text().split()[1] for path in logs] == ["before"]
    # none of these outputs is taken for a file of a workspace
    assert list(_snapshot.workspace_files(tmp_path / "runs")) == []
    # and nothing resumes on a copy that is not what it was
    kept = json.loads((scan.output / "launch.json").read_text())["snapshot"]
    copy = Path(kept["root"], kept["workspace"], "evaluators", "helper.py")
    copy.write_text("WHERE = 'edited'\n")
    said = scan.say("optimize", study, "--output", output, "--resume", code=1)
    assert "was changed since it was made (evaluators/helper.py)" in said


def test_a_study_started_from_python_resumes_as_it_was_started(
    tmp_path: Path, slurm: FakeSlurm
) -> None:
    """Without copies, on this machine: from copies it would be other software."""
    scan = Scan(tmp_path, slurm)
    study = str(scan.workspace / "studies" / "scan.yaml")
    start = f"""
import sys
from k4opt.optimization import load_study, optimize
optimize(load_study({study!r}), {str(scan.output)!r}, trials=1, workers=1)
"""
    scan.shell.run("python3", "-P", "-c", start)
    said, _ = (refused := scan.start("slurm", "--resume")).communicate(timeout=60)
    assert refused.returncode == 1 and "started without copies" in said, said
    said, _ = (resumed := scan.start("local", "--resume")).communicate(timeout=120)
    assert resumed.returncode == 0, said
    assert len(scan.ran()) == 3 and not (scan.output.parent / ".k4opt").exists()


@pytest.mark.parametrize(
    ("changed", "options", "expected"),
    [
        (("minimize", "smaller"), (), "smaller"),
        ((), ("--trials", "0"), "trials must be a positive integer"),
    ],
)
def test_a_mistake_in_the_study_is_said_before_anything_is_copied(
    tmp_path: Path,
    slurm: FakeSlurm,
    changed: tuple[str, ...],
    options: tuple[str, ...],
    expected: str,
) -> None:
    scan = Scan(tmp_path, slurm)
    study = scan.workspace / "studies" / "scan.yaml"
    if changed:
        study.write_text(study.read_text().replace(*changed))
    for on in ("local", "slurm"):
        said, _ = (refused := scan.start(on, *options)).communicate(timeout=60)
        assert refused.returncode == 1 and expected in said, said
    assert not (scan.output.parent / ".k4opt").exists()


@pytest.mark.parametrize(
    ("missing", "expected"),
    [
        ("stack", "$K4GEO is not set; source the Key4hep stack"),
        ("geometry", "det_v1.xml"),
        ("ddsim", "ddsim is not found on PATH, and sample 'gamma' needs it"),
        ("evaluator", "evaluators/versions.py does not exist"),
    ],
)
def test_what_is_not_there_to_run_a_study_is_said_before_anything_is_copied(
    tmp_path: Path, slurm: FakeSlurm, missing: str, expected: str
) -> None:
    scan = Scan(tmp_path, slurm)
    if missing == "stack":
        del scan.shell.variables["K4GEO"]
    elif missing == "geometry":
        (tmp_path / "k4geo").mkdir()
        scan.shell.variables["K4GEO"] = str(tmp_path / "k4geo")
    elif missing == "evaluator":
        (scan.workspace / "evaluators" / "versions.py").unlink()
    else:
        study, problem = (
            scan.workspace / name for name in ("studies/scan.yaml", "problems/p.yaml")
        )
        study.write_text(study.read_text() + "seed: 42\nevents: {gamma: 2}\n")
        text = problem.read_text().replace(
            '"evaluators/versions.py:Versions"',
            '"evaluators/versions.py:Versions", stage: simulation, samples: [gamma]',
        )
        problem.write_text(text + SAMPLE)
    for on in ("local", "slurm"):
        said, _ = (refused := scan.start(on)).communicate(timeout=60)
        assert refused.returncode == 1 and expected in said, said
    assert not (scan.output.parent / ".k4opt").exists()


def test_a_study_that_resumes_in_this_process_keeps_its_ticket_and_its_relay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    done: list[str] = []
    monkeypatch.setattr(_placement, "needs_ticket", lambda profile, paths: True)
    monkeypatch.setattr(_placement, "keep_credentials", lambda warn: done.append("ticket"))
    monkeypatch.setattr(_relay, "claim", lambda: done.append("relay"))
    write(tmp_path / "scan" / "study.json", "{}")
    args = argparse.Namespace(study="scan.yaml", output=str(tmp_path / "scan"), resume=True)
    assert _started_here(args, 2, io.StringIO(), Steps(io.StringIO())) == 2
    assert sorted(done) == ["relay", "ticket"]


def test_a_study_runs_the_code_of_a_clone_in_its_workspace_and_may_write_beside_it(
    tmp_path: Path, slurm: FakeSlurm
) -> None:
    scan = Scan(tmp_path, slurm)
    write(scan.workspace / "tools" / "helper2.py", "WHERE = 'mine'\n")
    for at in (scan.workspace / "tools", scan.workspace):
        subprocess.run(["git", "init", "-q", str(at)], check=True)
    write(tmp_path / "other" / "helper2.py", "WHERE = 'another'\n")
    scan.shell.path.append(str(tmp_path / "other"))
    evaluator = scan.workspace / "evaluators" / "versions.py"
    first = """
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1] / "tools"))
import helper2
assert helper2.WHERE == "mine"
Path(__file__).with_name("cache.txt").write_text("")
"""
    write(evaluator, first + evaluator.read_text())
    study = str(scan.workspace / "studies" / "scan.yaml")
    start = ("optimize", study, "--output")
    scan.say(*start, str(scan.output), "--trials", "1")
    launch = json.loads((scan.output / "launch.json").read_text())
    assert Path(launch["cwd"]) == scan.shell.at
    launch["cwd"] = str(tmp_path / "gone")  # where it was started, removed since
    (scan.output / "launch.json").write_text(json.dumps(launch))
    scan.say(*start, str(scan.output), "--resume", "--trials", "2")
    scan.say(*start, str(scan.output.with_name("next")), "--trials", "1")
    assert len(scan.ran()) == 2


def test_a_geometry_named_by_its_absolute_path_is_the_one_the_study_was_started_with(
    tmp_path: Path, slurm: FakeSlurm
) -> None:
    scan = Scan(tmp_path, slurm)
    k4geo = tmp_path / "k4geo"  # no checkout: only K4GEO says what its root is
    shutil.copytree(GEOMETRY, k4geo)
    (libraries := tmp_path / "mylibs").mkdir()
    given = os.environ.get("LD_LIBRARY_PATH", "")
    scan.shell.variables |= {"K4GEO": str(k4geo), "LD_LIBRARY_PATH": f"{libraries}:{given}"}
    problem = scan.workspace / "problems" / "p.yaml"
    problem.write_text(problem.read_text().replace("compact/", f"{k4geo}/compact/"))
    start = ("optimize", str(scan.workspace / "studies" / "scan.yaml"), "--output")
    said = scan.say(*start, str(scan.output), "--trials", "1")
    assert f"{libraries} (LD_LIBRARY_PATH) is not copied: changing it stops the study" in (
        " ".join(said.split())
    )
    shutil.rmtree(k4geo)
    scan.say(*start, str(scan.output), "--resume", "--trials", "2")
    assert len(scan.ran()) == 2


def test_a_study_runs_on_the_python_of_its_virtual_environment_where_path_has_another(
    tmp_path: Path, slurm: FakeSlurm
) -> None:
    scan = Scan(tmp_path, slurm)
    bin_ = tmp_path / "older"
    write(bin_ / "python3", "#!/bin/sh\necho 3.9\n").chmod(0o755)
    scan.shell.variables["PATH"] = f"{scan.shell.venv}/bin:{bin_}:/usr/bin:/bin"
    said, _ = (done := scan.start("local", "--trials", "1")).communicate(timeout=120)
    assert done.returncode == 0 and len(scan.ran()) == 1, said


def test_a_resume_where_no_study_is_copies_nothing(tmp_path: Path, slurm: FakeSlurm) -> None:
    scan = Scan(tmp_path, slurm)
    for on in ("local", "slurm"):
        said, _ = (refused := scan.start(on, "--resume")).communicate(timeout=60)
        assert refused.returncode == 1 and "holds no study to resume" in said, said
    assert not (scan.output.parent / ".k4opt").exists()


@needs_tracing
def test_a_study_elsewhere_reuses_a_stage_unless_a_file_it_read_changed(
    tmp_path: Path, slurm: FakeSlurm
) -> None:
    """Each study has copies of its own, and those of the first never change: what a job read there
    is compared with this study's copy of the same file, a module Python has compiled included."""
    scan = Scan(tmp_path, slurm)
    tools = tmp_path / "tools"
    write(tools / "mytool.py", "A = 1\n")
    write(tools / "notes.txt", "one\n")
    scan.shell.path[:0] = [str(FAKE_STACK / "python"), str(tools)]
    fake = FAKE_STACK / "bin" / "k4run"
    runs_the_job = f"""\
        #!/usr/bin/env python3
        import runpy, sys
        if "--dry-run" not in sys.argv:
            runpy.run_path(sys.argv[1])
        runpy.run_path({str(fake)!r}, run_name="__main__")
        """
    write(tmp_path / "stack" / "k4run", runs_the_job).chmod(0o755)
    path = scan.shell.variables["PATH"]
    scan.shell.variables["PATH"] = f"{tmp_path / 'stack'}:{FAKE_STACK / 'bin'}:{path}"
    study, problem = scan.workspace / "studies" / "scan.yaml", scan.workspace / "problems/p.yaml"
    text = study.read_text().replace("stage: analysis", "sample: gamma, stage: reconstruction")
    write(study, text + "seed: 42\nevents: {gamma: 2}\n")
    versions = '"evaluators/versions.py:Versions"'
    text = problem.read_text().replace(
        versions, f"{versions}, stage: reconstruction, samples: [gamma]"
    )
    write(problem, text + SAMPLE + "    reconstruction: {executor: k4run, options: reco/job.py}\n")
    evaluator = scan.workspace / "evaluators" / "versions.py"
    code = evaluator.read_text().replace(
        '{("analysis", "a"): "mm"}', '{"a": "mm"}; stage = "reconstruction"'
    )
    given = 'return {("analysis", "a"): request.settings["x"]}'
    write(evaluator, code.replace(given, 'return {"a": [request.settings["x"]] * 2}'))
    job = """
        import sys
        from pathlib import Path
        here = Path(__file__).parent
        sys.path.insert(0, str(here))
        import thresholds
        print((here / "calibration.txt").read_text())
        """
    write(scan.workspace / "reco" / "job.py", job)
    write(scan.workspace / "reco" / "thresholds.py", "LOW = 1\n")
    write(scan.workspace / "reco" / "calibration.txt", "1\n")
    # the outputs are reached through a link, as a home's directory on EOS is
    link = tmp_path / "link"
    link.symlink_to(scan.output.parent.parent)
    first = link / scan.output.parent.name / scan.output.name
    # the second trial's job reads what the first's made Python keep of the module
    scan.say("optimize", str(study), "--output", str(first), "--trials", "2")

    def reused(name: str) -> dict[str, bool]:
        output = link / name / "scan"
        output.parent.mkdir()
        options = ("--reuse", str(first), "--trials", "2")
        scan.say("optimize", str(study), "--output", str(output), *options)
        summary = json.loads((output / "trial-000001" / "summary.json").read_text())
        stages = summary["samples"]["gamma"]["stages"]
        return {name: "reused" in stages[name] for name in ("simulation", "reconstruction")}

    write(scan.workspace / "evaluators" / "helper.py", "WHERE = 'after'\n")  # which neither read
    write(tools / "notes.txt", "two\n")  # nor this, beside a module
    assert reused("same") == {"simulation": True, "reconstruction": True}
    write(scan.workspace / "reco" / "calibration.txt", "2\n")
    assert reused("calibration") == {"simulation": True, "reconstruction": False}
    write(scan.workspace / "reco" / "calibration.txt", "1\n")
    write(scan.workspace / "reco" / "thresholds.py", "LOW = 2\n")
    assert reused("module") == {"simulation": True, "reconstruction": False}
