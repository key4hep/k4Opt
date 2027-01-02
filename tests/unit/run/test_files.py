"""The files of a study: its own detector, the directory of a job, and what git thinks of them."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from k4opt.errors import ConfigError
from k4opt.run.cli import _classes
from k4opt.run.files import MOST, contents, ignored, named
from k4opt.study import load
from tests.support.geometry import MINI_COMPACT, MINI_GEO
from tests.unit.run.conftest import HEAD, HITS, ONE, RADIUS, SAMPLE, TRACKER, command, simulated

type Run = Callable[..., list[dict[str, Any]]]

REPO = Path(__file__).parents[3]
FILES = f"k4opt: 1\nseed: 1\nsamples: {{g: {{simulated: a.root}}}}\n{HITS}"
CUTS = "k4opt: 1\nmeasurements: {a: {use: 'm.py:Cuts', with: {table: {file: cuts.txt}}}}\n"
EVENTS = json.dumps({"events": [[1, 2], [3]], "others": [TRACKER]})


def git(directory: Path, ignored: str = "") -> None:
    directory.mkdir(exist_ok=True)
    subprocess.run(["git", "init", "-q", str(directory)], check=True)
    (directory / ".gitignore").write_text(ignored)


def from_copies(root: Path, text: str) -> subprocess.CompletedProcess[str]:
    """``k4opt run`` as a person gives it: it runs from copies of the workspace."""
    (root / "a.yaml").write_text(text)
    return subprocess.run(
        [sys.executable, "-m", "k4opt", "run", str(root / "a.yaml"), "--workers", "1"],
        cwd=REPO,
        capture_output=True,
        text=True,
    )


def test_a_detector_of_ones_own_is_the_one_that_is_simulated(
    root: Path, run: Run, tmp_path: Path
) -> None:
    shutil.copytree(MINI_GEO, tmp_path / "geo")
    git(tmp_path / "geo")
    compact = tmp_path / "geo" / MINI_COMPACT
    text = compact.read_text()
    compact.write_text(text.replace('"6100*mm"', '"7100*mm"'))
    study = ONE.replace(f"geometry: {MINI_COMPACT}", f"geometry: {compact}")
    [line] = run(study)
    [made] = (root / "runs/a" / line["directory"]).rglob(compact.name)
    assert '"7100*mm"' in made.read_text()
    compact.write_text(text)
    (root / "a.yaml").write_text(study)
    code, _, err = command("run", root / "a.yaml", "--workers", "inline")
    assert code == 1 and f"{MINI_COMPACT}, a file of the detector, was edited" in err


def test_no_detector_is_needed_in_a_git_checkout(root: Path, run: Run) -> None:
    git(root)
    (root / "a.root").write_text(EVENTS)
    [line] = run(FILES)
    assert line["outcome"] == "complete", line["why"]


@pytest.mark.usefixtures("classes")
@pytest.mark.parametrize("checkout", [True, False])
def test_a_link_to_a_directory_with_a_named_file(
    root: Path, tmp_path: Path, checkout: bool
) -> None:
    if checkout:
        git(root)
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "cuts.txt").write_text("1")
    (root / "data").symlink_to(tmp_path / "data")
    done = from_copies(root, CUTS.replace("cuts.txt", "data/cuts.txt"))
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.mark.usefixtures("classes")
def test_what_a_job_leaves_in_its_directory_is_no_change(root: Path) -> None:
    git(root, "*.root\n")
    job = root / "reco"
    (job / "__pycache__").mkdir(parents=True)
    (job / "__pycache__" / "reco.pyc").write_text("x")
    (job / "reco.py").touch()
    with (job / "old.root").open("w") as large:
        os.truncate(large.fileno(), 11 << 30)
    (root / "cuts.txt").write_text("1")
    text = f"{CUTS}reconstruction: {{directory: reco, use: reco.py, geometry_option: g}}\n"
    first = from_copies(root, text)
    assert first.returncode == 0, first.stdout + first.stderr
    (job / "new.root").write_text("x")
    (job / "notes.txt").write_text("x")
    again = from_copies(root, text)
    assert again.returncode == 0, again.stderr
    (job / "reco.py").write_text("x = 1\n")
    assert "reco/reco.py was edited" in from_copies(root, text).stderr


def test_the_files_of_a_job(root: Path) -> None:
    (root / "reco").mkdir()
    for name in ("reco.py", "weights.onnx"):
        (root / "reco" / name).touch()
    text = f"{ONE}reconstruction: {{directory: reco, use: reco.py, geometry_option: g}}\n"
    (root / "a.yaml").write_text(text)
    document = load(root / "a.yaml")
    both = ["reco/reco.py", "reco/weights.onnx"]
    assert sorted(set(contents(document)) - {"m.py"}) == both
    assert not list(ignored(document))
    git(root, "*.onnx\n__pycache__/\n")
    (root / "reco" / "cuts" / "__pycache__").mkdir(parents=True)
    (root / "reco" / "cuts" / "__pycache__" / "cuts.pyc").touch()
    assert "reco/weights.onnx" not in named(document)
    [note] = ignored(document)
    assert note.startswith("git ignores weights.onnx in reco, so the job runs without")
    assert "git add -f reco/weights.onnx, or" in note
    assert note.endswith("with: {OPTION: {file: reco/weights.onnx}}")
    (root / "a.yaml").write_text(
        text.replace("geometry_option: g", "geometry_option: g, with: {x: {file: reco/w.onnx}}")
    )
    (root / "reco" / "w.onnx").touch()
    (root / "reco" / "w.onnx.old.onnx").touch()
    [note] = ignored(load(root / "a.yaml"))
    assert "w.onnx.old.onnx" in note and "w.onnx," not in note
    (root / "a.yaml").write_text(text)
    subprocess.run(["git", "-C", str(root), "add", "-f", "reco"], check=True)
    assert not list(ignored(document))
    subprocess.run(["git", "-C", str(root), "rm", "-rqf", "--cached", "reco"], check=True)
    (root / ".gitignore").write_text("reco/\n")  # all of it: the study names it all the same
    assert set(both) <= set(named(document))
    for i in range(MOST):
        (root / "reco" / f"{i}").touch()
    with pytest.raises(ConfigError, match="reco holds more than 10,000 files"):
        named(document)


CLASSES = """
class Cuts(Measurement):
    table: str
    count = Metric("1")
    def measure(self): return {"count": len(open(self.table).read())}

class Low(Measurement):
    radius: float = Setting("mm", max="400 mm")
    r = Metric("mm")
    def measure(self): return {"r": self.radius}

class High(Measurement):
    radius: float = Setting("mm", min="400 mm")
    r = Metric("mm")
    def measure(self): return {"r": self.radius}

class Two(Measurement):
    a = Metric("1")
    b = Metric("1")
    def measure(self): return {"a": 1.0, "b": 1.0}

class Tens(Measurement):
    values = Results(along="sample")
    tens = Metric("1", along="sample")
    def measure(self):
        return {"tens": {v: 10 * v.value + (v.at("sample") == "two.a") for v in self.values}}

class First(Measurement):
    values = Results(along="sample")
    first = Metric("1", "whether the first is of b1")
    def measure(self): return {"first": sum(v.at("sample") == "b1" for v in self.values)}

class Picky(Measurement):
    c = Collection("SimTrackerHit", default="InnerTrackerBarrelCollection")
    events = Events("simulation", c)
    radius: float = Setting("mm")
    r = Metric("mm")
    def check(self):
        if self.radius > 400:
            raise ValueError("too large for me")
    def measure(self): return {"r": self.radius}
"""
VARIED = f"parameters: {{r: {{sets: geometry.{RADIUS}}}}}\nscan: {{r: [390 mm, 410 mm]}}\n"


@pytest.fixture
def classes(root: Path) -> None:
    with (root / "m.py").open("a") as file:
        file.write(CLASSES)


@pytest.mark.usefixtures("classes")
def test_a_scan_that_refuses_every_candidate(root: Path) -> None:
    given = f"with: {{radius: {{geometry: {RADIUS}}}}}"
    measured = "".join(f"  {c.lower()}: {{use: 'm.py:{c}', {given}}}\n" for c in ("Low", "High"))
    (root / "a.yaml").write_text(f"{HEAD}measurements:\n{measured}{VARIED}")
    code, _, err = command("run", root / "a.yaml", "--workers", "inline")
    assert code == 1 and "no candidate can be measured; the first: high" in err
    assert not (root / "runs").exists()


@pytest.mark.usefixtures("classes")
def test_equal_results_are_told_apart_by_their_sample(run: Run) -> None:
    given = "  tens: {use: 'm.py:Tens', with: {values: [two.b, two.a]}}\n"
    [line] = run(f"{HEAD}measurements:\n  two: {{use: 'm.py:Two'}}\n{given}")
    assert line["outcome"] == "complete", line["why"]
    values = line["measured"]["tens"]["metrics"]["tens"]["values"]
    assert [each["value"] for each in values] == [10, 11]


@pytest.mark.usefixtures("classes")
def test_the_samples_of_one_measurement_keep_their_names(run: Run) -> None:
    gun = "particle: gamma, energy: 1 GeV, theta: 90 deg"
    [line] = run(
        f"{HEAD}samples:\n  b1: {{{gun}}}\n  b3: {{{gun}, stream: other}}\n"
        "measurements:\n  hits: {use: 'm.py:Hits', with: {events: [b1, b3]}}\n"
        "  first: {use: 'm.py:First', with: {values: hits.count}}\n"
    )
    assert line["measured"]["first"]["metrics"]["first"]["values"][0]["value"] == 1


@pytest.mark.parametrize("distribution", ["uniform", "cos(theta)", "eta"])
def test_every_distribution_of_theta(root: Path, run: Run, distribution: str) -> None:
    angles = f"theta: {{min: 10 deg, max: 80 deg}}, distribution: {distribution}"
    lines = run(ONE.replace("theta: 90 deg", angles))
    assert lines[0]["outcome"] == "complete" and simulated(root) == 2


@pytest.mark.usefixtures("classes")
def test_a_job_that_is_a_checkout_of_its_own(root: Path, tmp_path: Path) -> None:
    clone = tmp_path / "clone"
    git(clone)
    (clone / "reco.py").touch()
    (clone / ".env").write_text("x")
    (root / "cuts.txt").write_text("1")
    (root / "reco").symlink_to(clone)
    for directory in ("reco", clone):
        job = f"{{directory: {directory}, use: reco.py, geometry_option: g}}"
        done = from_copies(root, f"{CUTS}reconstruction: {job}\n")
        assert done.returncode == 0, done.stderr
        shutil.rmtree(root / "runs" / "a")
    assert not list(root.rglob("copy*/.env"))


@pytest.mark.usefixtures("classes")
def test_who_refuses_a_candidate_is_told_as_in_the_study(root: Path, run: Run) -> None:
    given = f"with: {{events: g, radius: {{geometry: {RADIUS}}}}}"
    lines = run(f"{HEAD}{SAMPLE}measurements: {{picky: {{use: 'm.py:Picky', {given}}}}}\n{VARIED}")
    assert [line["outcome"] for line in lines] == ["complete", "invalid"]
    assert lines[1]["why"] == "picky at energy 1 GeV: too large for me"
    assert simulated(root) == 2


def test_only_the_files_of_measurement_classes_are_looked_into_for_imports(root: Path) -> None:
    (root / "reco").mkdir()
    (root / "reco" / "reco.py").touch()
    (root / "cuts.txt").write_text("1")
    text = f"{CUTS}reconstruction: {{directory: reco, use: reco.py, geometry_option: g}}\n"
    (root / "a.yaml").write_text(text)
    assert _classes(load(root / "a.yaml")) == [root / "m.py"]
