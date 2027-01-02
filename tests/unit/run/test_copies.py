"""A study goes on with what it was started with, whatever becomes of the packages and the code it
was started from: the whole command, on this machine and with jobs of the fake Slurm
(:mod:`tests.support.fake_slurm`)."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from k4opt.errors import K4OptError
from tests.support.fake_slurm import FakeSlurm
from tests.support.geometry import MINI_COMPACT, MINI_GEO
from tests.support.shell import Shell, write

SECRET = "a-value-no-one-else-may-read"
PROFILES = """
    schema_version: k4opt.profiles/v1alpha1
    profiles:
      slurm: {backend: slurm, jobs: 1, runtime: 1h, resources: {memory: 1GB}, poll: 0.2}
    """
FILES = {
    ".k4opt-root": "",
    "studies/scan.yaml": f"""
        k4opt: 1
        geometry: {{use: {MINI_COMPACT}}}
        measurements: {{it: {{use: "measurements/versions.py:Versions", with: {{x: 1 mm}}}}}}
        parameters: {{x: {{sets: measurements.it.x}}}}
        scan: {{x: [1 mm, 2 mm, 3 mm]}}
        """,
    "measurements/versions.py": """
        import os, subprocess, time
        import helper, tool
        from k4opt import Measurement, Metric, Setting

        class Versions(Measurement):
            x: float = Setting("mm")
            a = Metric("mm")

            def measure(self):
                program = subprocess.run("mytool", capture_output=True, text=True).stdout.strip()
                print("RAN", helper.WHERE, tool.WHERE, program, os.environ["MY_SCALE"],
                      os.environ.get("SLURM_JOB_ID"), len(os.environ["MY_NOTE"]))
                time.sleep(0.5)
                return {"a": self.x}
        """,
    "measurements/helper.py": "WHERE = 'before'\n",
}


@pytest.fixture
def slurm(tmp_path: Path) -> Iterator[FakeSlurm]:
    fake = FakeSlurm(tmp_path / "slurm")
    yield fake
    fake.shutdown()


class Scan:
    """A study in a shell with a package, a program and variables of its own."""

    def __init__(self, tmp_path: Path, slurm: FakeSlurm) -> None:
        self.shell = shell = Shell(tmp_path)
        self.workspace, self.output = tmp_path / "workspace", tmp_path / "runs" / "scan"
        self.output.parent.mkdir()
        for name, text in FILES.items():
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
            "MY_NOTE": SECRET,
            "SLURM_JOB_ID": "42",
            "K4GEO": str(MINI_GEO),
            "PATH": f"{slurm.bin}:{shell.environment()['PATH']}",
        }

    def start(self, on: str, *more: str) -> subprocess.Popen[str]:
        study = str(self.workspace / "studies" / "scan.yaml")
        command = ["run", study, "--on", on, "--output", str(self.output), *more]
        return subprocess.Popen(
            ["python3", "-P", "-m", "k4opt", *command],
            env=self.shell.environment(),
            cwd=self.shell.at,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )

    def ran(self) -> list[str]:
        """What each measurement said it ran on."""
        logs = [path.read_text() for path in self.output.rglob("measurement.log")]
        return [line for text in logs for line in text.splitlines() if line.startswith("RAN")]


@pytest.mark.parametrize(("on", "then"), [("slurm", "local"), ("local", "slurm")])
def test_a_study_goes_on_with_what_it_was_started_with(
    tmp_path: Path, slurm: FakeSlurm, on: str, then: str
) -> None:
    scan = Scan(tmp_path, slurm)
    study = scan.start(on)
    deadline = time.monotonic() + 120
    while not scan.ran():
        assert study.poll() is None and time.monotonic() < deadline, study.communicate()[0]
        time.sleep(0.05)
    # while it runs, a package changes
    write(scan.shell.site / "tool.py", "WHERE = 'after'\n")
    study.send_signal(2)
    said, _ = study.communicate(timeout=60)
    assert len(scan.ran()) < 3, said
    # and is gone before the study goes on, from a shell with nothing of it but k4opt
    another = Shell(tmp_path / "another")
    write(scan.shell.home / ".config" / "k4opt" / "profiles.yaml", PROFILES)
    write(another.own / "sitecustomize.py", (scan.shell.own / "sitecustomize.py").read_text())
    path = f"{slurm.bin}:{another.environment()['PATH']}"
    config = scan.shell.home / ".config"
    scan.shell.lose_everything(but=".config")
    scan.shell, another.variables = another, {"PATH": path, "HOME": str(scan.shell.home)}
    said, _ = (goes_on := scan.start(then)).communicate(timeout=120)
    assert goes_on.returncode == 0, said
    expected = f"RAN before before before 3 None {len(SECRET)}"
    assert set(scan.ran()) == {expected} and len(scan.ran()) in (3, 4)  # one may have been stopped
    # the values of the variables are in private files alone: the kept one, and what jobs read
    holding = [
        path
        for path in tmp_path.rglob("*")
        if path.is_file() and not path.is_symlink() and SECRET in path.read_text(errors="replace")
    ]
    (kept,) = [path for path in holding if path.is_relative_to(config)]
    assert {path.suffix for path in holding if path != kept} <= {".sh"}
    for path in holding:
        assert path.stat().st_mode & 0o077 == 0 and path.parent.stat().st_mode & 0o077 == 0
        assert not path.is_relative_to(scan.output.parent)
    assert SECRET not in said
    launch = json.loads((scan.output / "launch.json").read_text())
    assert launch["environment"]["file"] == str(kept)
    assert launch["environment"]["sha256"] == hashlib.sha256(kept.read_bytes()).hexdigest()
    # without that file the study cannot go on
    os.unlink(kept)
    said, _ = (refused := scan.start(then)).communicate(timeout=60)
    assert refused.returncode == 1 and "start the study again with another --output" in said


def test_files_that_git_ignores_are_found(tmp_path: Path, slurm: FakeSlurm) -> None:
    scan = Scan(tmp_path, slurm)
    write(scan.workspace / ".gitignore", "data/\n")
    write(scan.workspace / "data" / "cuts.txt", "1\n")
    write(scan.workspace / "data" / "zh.hepmc", "HepMC::Version 3\nE 1 0 0\nE 2 0 0\n")
    subprocess.run(["git", "init", "-q", str(scan.workspace)], check=True)
    study, code = (
        scan.workspace / "studies" / "scan.yaml",
        scan.workspace / "measurements" / "versions.py",
    )
    study.write_text(
        study.read_text().replace(
            "with: {x: 1 mm}", "with: {x: 1 mm, table: {file: data/cuts.txt}}"
        )
    )
    code.write_text(
        code.read_text()
        .replace("a = Metric", "table: str = Setting()\n    a = Metric")
        .replace('print("RAN"', "assert open(self.table).read() == '1\\n'; print(\"RAN\"")
    )
    said, _ = (first := scan.start("local")).communicate(timeout=120)
    assert first.returncode == 0, said


def test_a_search_with_more_trials_goes_on_from_its_copy(tmp_path: Path, slurm: FakeSlurm) -> None:
    scan = Scan(tmp_path, slurm)
    study = scan.workspace / "studies" / "scan.yaml"
    text = study.read_text().split("scan:")[0] + (
        "optimize:\n  parameters: {x: {min: 1 mm, max: 3 mm, step: 1 mm}}\n"
        "  objectives: [{minimize: it.a}]\n  strategy: grid\n"
        "  trials: 2\n  confirm: {candidates: 0}\n"
    )
    study.write_text(text)
    said, _ = (first := scan.start("local")).communicate(timeout=120)
    assert first.returncode == 0, said
    study.write_text(text.replace("trials: 2", "trials: 3"))
    said, _ = (again := scan.start("local")).communicate(timeout=120)
    assert again.returncode == 0 and len(scan.ran()) == 3, said
    assert "the search goes on to 3 trials (it had 2 trials)" in said
    assert "changed since" not in said


def test_a_study_that_changed_is_refused_and_not_run_from_its_copy(
    tmp_path: Path, slurm: FakeSlurm
) -> None:
    scan = Scan(tmp_path, slurm)
    said, _ = (first := scan.start("local")).communicate(timeout=120)
    assert first.returncode == 0, said
    write(scan.workspace / "measurements" / "helper.py", "WHERE = 'after'\n")
    said, _ = (again := scan.start("local")).communicate(timeout=120)
    assert again.returncode == 1, said
    assert "helper.py" in said and "--output" in said
    study = scan.workspace / "studies" / "scan.yaml"
    study.write_text(study.read_text().replace("3 mm", "4 mm"))
    said, _ = (again := scan.start("local")).communicate(timeout=120)
    assert again.returncode == 1 and "scan" in said and "--output" in said


def test_a_fixed_class_runs_from_a_new_copy(tmp_path: Path, slurm: FakeSlurm) -> None:
    scan = Scan(tmp_path, slurm)
    classes = scan.workspace / "measurements" / "versions.py"
    classes.write_text(classes.read_text().replace('"MY_NOTE"]))', '"MY_NOTE"]), os.getcwd())'))
    write(scan.workspace / ".gitignore", "measurements/versions.py\n")  # named: copied all the same
    for command in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "a study"]):
        git = ["git", "-c", "user.name=a", "-c", "user.email=a@b", "-C", str(scan.workspace)]
        subprocess.run([*git, *command], check=True, capture_output=True)
    scan.shell.at = scan.workspace / "measurements"
    said, _ = (first := scan.start("local")).communicate(timeout=120)
    assert first.returncode == 0, said
    write(
        scan.workspace / "measurements" / "added.py", "WHERE = 'fixed'\n"
    )  # no file of the commit
    fixed = classes.read_text().replace('"RAN", helper.WHERE', '"RAN", helper.WHERE + "!"')
    classes.write_text(fixed.replace("import helper,", "import added as helper,"))
    said, _ = (refused := scan.start("local")).communicate(timeout=120)
    assert refused.returncode == 1 and "--repeat-failed" in said, said
    said, _ = (again := scan.start("local", "--repeat-failed")).communicate(timeout=120)
    assert again.returncode == 0 and "k4opt: copying what the study runs to" in said, said
    copy = json.loads((scan.output / "launch.json").read_text())["snapshot"]
    fixed = [line for line in scan.ran() if line.startswith("RAN fixed!")]  # git ignores the class
    assert len(fixed) == 3 and all(
        line.endswith(f"{copy['workspace']}/measurements") for line in fixed
    )
    said_of = copy["checkouts"][copy["workspace"]]  # the copy is not the commit
    assert said_of["dirty"] and "measurements/added.py" in said_of["origin"]["changed"]
    assert said_of["new"] == ["measurements/added.py", "measurements/versions.py"]  # git ignores
    said, _ = (then := scan.start("local")).communicate(timeout=120)  # from the new copy
    assert then.returncode == 0 and "changed" not in said, said


def test_a_fixed_class_measures_with_the_other_files_as_they_were(
    tmp_path: Path, slurm: FakeSlurm
) -> None:
    scan = Scan(tmp_path, slurm)
    write(scan.workspace / "calibration.txt", "1\n")  # which a class may open by its path
    said, _ = (first := scan.start("local")).communicate(timeout=120)
    assert first.returncode == 0, said
    classes = scan.workspace / "measurements" / "versions.py"
    classes.write_text(classes.read_text().replace("import helper,", "import fixed as helper,"))
    write(scan.workspace / "measurements" / "fixed.py", "WHERE = 'fixed'\n")  # imported now
    write(scan.workspace / "calibration.txt", "2\n")
    write(scan.workspace / "studies" / "debug.yaml", "k4opt: 1\n")
    said, _ = (again := scan.start("local", "--repeat-failed")).communicate(timeout=120)
    assert again.returncode == 0, said
    assert "the fixed classes and the files the study was started with; 2 of" in said
    assert len([line for line in scan.ran() if line.startswith("RAN fixed")]) == 3
    copy = json.loads((scan.output / "launch.json").read_text())["snapshot"]
    workspace = Path(copy["root"]) / copy["workspace"]
    assert (workspace / "calibration.txt").read_text() == "1\n"
    assert not (workspace / "studies" / "debug.yaml").exists()


@pytest.mark.parametrize(
    ("on", "options", "said"),
    [
        ("big", {}, "Slurm would not take a job of this profile: sbatch: error: Memory spec"),
        ("slurm", {"workers": 2}, "--workers is for this machine; 'slurm' runs batch jobs"),
        ("slurm", {"jobs": None}, "profile 'slurm' does not say how many jobs to submit at once"),
        ("local", {"runtime": 60}, "--runtime is for a batch profile; 'local' runs on this"),
    ],
)
def test_what_jobs_cannot_do_is_refused_before_anything_is_copied(
    tmp_path: Path,
    slurm: FakeSlurm,
    monkeypatch: pytest.MonkeyPatch,
    on: str,
    options: dict[str, Any],
    said: str,
) -> None:
    from k4opt.execution import cli
    from k4opt.execution.batch import _mounts

    monkeypatch.setattr(_mounts, "local_paths", lambda paths, mountinfo=None: [])
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PATH", f"{slurm.bin}:{os.environ['PATH']}")
    profiles = tmp_path / "profiles.yaml"
    jobs = "" if options.get("jobs", 1) is None else "jobs: 1, "
    profiles.write_text(
        "schema_version: k4opt.profiles/v1alpha1\nprofiles:\n"
        f"  slurm: {{backend: slurm, {jobs}runtime: 1h, resources: {{memory: 1GB}}}}\n"
        "  big: {backend: slurm, jobs: 1, runtime: 1h, resources: {memory: 900GB}}\n"
    )
    monkeypatch.setenv("K4OPT_PROFILES", str(profiles))
    slurm.configure(max_memory=4096)
    study = tmp_path / "study.yaml"
    study.write_text("a study\n")
    given = {"workers": None, "jobs": None, "runtime": None, "memory": None} | options
    args = argparse.Namespace(study=str(study), on=on, output=str(tmp_path / "runs/s"), **given)
    with pytest.raises(K4OptError, match=re.escape(said)):
        cli.placed(args, "inline", io.StringIO(), check=lambda workers: None)
    assert not (tmp_path / "runs").exists()


@pytest.mark.parametrize(
    ("python", "probed", "variables", "said"),
    [
        (None, None, {}, "HTCondor jobs cannot be submitted from here: no Python here has"),
        (None, None, {"APPTAINER_CONTAINER": "x"}, "this shell runs inside a container (Apptaine"),
        ("py", (None, ["not found"]), {}, "py, which runs HTCondor's helper, does not run here"),
        (
            "py",
            (1, ["ERROR: Unauthorized 401"]),
            {},
            "You have no valid Kerberos ticket, which HTCondor, EOS and AFS need",
        ),
    ],
)
def test_where_htcondor_jobs_cannot_be_submitted_from_it_is_said(
    monkeypatch: pytest.MonkeyPatch,
    python: str | None,
    probed: tuple[int | None, list[str]] | None,
    variables: dict[str, str],
    said: str,
) -> None:
    from k4opt.execution import _placement

    for name in ("APPTAINER_CONTAINER", "SINGULARITY_CONTAINER"):
        monkeypatch.delenv(name, raising=False)
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(_placement, "_probed", lambda _: probed)
    monkeypatch.setattr(_placement, "_no_ticket", lambda: True)
    with pytest.raises(K4OptError, match=re.escape(said)):
        _placement.check_submitter(python)


def test_a_coordinator_that_is_killed_leaves_no_job_and_the_study_goes_on(
    tmp_path: Path, slurm: FakeSlurm
) -> None:
    scan = Scan(tmp_path, slurm)
    study = scan.start("slurm")
    deadline = time.monotonic() + 120
    while not slurm.jobs.live():
        assert study.poll() is None and time.monotonic() < deadline, study.communicate()[0]
        time.sleep(0.05)
    study.terminate()
    said, _ = study.communicate(timeout=60)
    assert study.returncode != 0 and not slurm.jobs.live(), said
    said, _ = (goes_on := scan.start("slurm")).communicate(timeout=120)
    assert goes_on.returncode == 0, said
    lines = [json.loads(line) for line in (scan.output / "results.jsonl").read_text().splitlines()]
    found = {
        line["values"]["x"]: line["measured"]["it"]["metrics"]["a"]["values"][0]["value"]
        for line in lines
        if line["outcome"] == "complete"
    }
    assert found == {"1 mm": 1, "2 mm": 2, "3 mm": 3}
