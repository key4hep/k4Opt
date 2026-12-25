"""A study started on a batch system goes on, and resumes, on what it was started with, whatever
becomes of the virtual environment, the packages and the code it was started from: the real
command, its jobs run by the fake Slurm (:mod:`tests.support.fake_slurm`)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.support.fake_slurm import FakeSlurm
from tests.support.shell import Shell, write

GEOMETRY = Path(__file__).parents[2] / "fixtures" / "geometry" / "mini_geo"
MARKER = "a-value-no-one-else-may-read"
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

    def start(self, *options: str) -> subprocess.Popen[str]:
        study = str(self.workspace / "studies" / "scan.yaml")
        command = ["optimize", study, "--on", "slurm", *options]
        return subprocess.Popen(
            ["python3", "-P", "-m", "k4opt", *command, "--output", str(self.output)],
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


def test_a_batch_study_runs_and_resumes_on_what_it_was_started_with(
    tmp_path: Path, slurm: FakeSlurm
) -> None:
    scan = Scan(tmp_path, slurm)
    study = scan.start()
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
    write(k4opt_.own / "sitecustomize.py", (scan.shell.own / "sitecustomize.py").read_text())
    path = f"{slurm.bin}:{k4opt_.environment()['PATH']}"
    config = str(scan.shell.home / ".config")
    scan.shell.lose_everything(but=".config")
    scan.shell, k4opt_.variables = k4opt_, {"PATH": path, "HOME": str(scan.shell.home)}
    said, _ = (resumed := scan.start("--resume")).communicate(timeout=120)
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
    said, _ = (refused := scan.start("--resume")).communicate(timeout=60)
    assert refused.returncode == 1 and "start a new study with --reuse" in said
