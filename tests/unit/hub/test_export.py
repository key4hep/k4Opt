"""``k4opt hub export`` on a small k4OptHub of its own: every study, problem and measurement becomes
an entry, what a contributor writes arrives intact, and what the files do not say is not made up.

Studio's tests read what this Hub exports, ``studio/tests/hub.json``; write it anew with
``K4OPT_WRITE_STUDIO=1 python -m pytest tests/unit/hub/test_export.py``.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from k4opt.cli import main
from tests.support import stack
from tests.support.geometry import MINI_COMPACT, MINI_GEO

ROOT = Path(__file__).resolve().parents[3]
STUDIO = ROOT / "studio" / "tests" / "hub.json"
RADIUS = "InnerTracker_Barrel_radius_1"
TRACKER = "InnerTrackerBarrelCollection"

HITS = '''"""Hits in a tracker."""

from counting import above

from k4opt import Collection, Events, Measurement, Metric, Setting, Value


class Hits(Measurement):
    """Hits of each event in a tracker."""

    hits = Collection("SimTrackerHit")
    events = Events("simulation", hits)
    threshold: float = Setting("GeV", "hits below it do not count", default="70 keV", min=0)
    count = Metric("1", "hits above the threshold, per event")

    def measure(self):
        return {"count": Value.mean([above(event.hits, self.threshold) for event in self.events])}
'''

COUNTING = '''"""Counting hits."""


def above(hits, threshold):
    return sum(hit.getEDep() > threshold for hit in hits)
'''

LARGEST = '''"""The largest of a curve."""

from k4opt import Measurement, Metric, Results


class Largest(Measurement):
    """The largest value over the energies."""

    values = Results(along="energy")
    largest = Metric(values, "the largest over the energies")

    def measure(self):
        return {"largest": max(self.values, key=lambda value: value.value)}
'''

CHANNELS = '''"""What a layer costs."""

from k4opt import Artifact, Measurement, Metric, Setting


class Channels(Measurement):
    """Readout channels of a barrel layer with square cells."""

    radius: float = Setting("mm", "of the layer", min=0)
    cell: float = Setting("mm", "side of a cell", default="5 mm", min=0)
    channels = Metric("1", "cells to read out")
    table = Artifact("the cells of each ring")

    def measure(self):
        return {"channels": 6.28 * self.radius * 1000 / self.cell**2}
'''


def page(title: str, intro: str, applies: str) -> str:
    return f"# {title}\n\n{intro}\n\n## Applicability\n\n{applies}\n\n## Method\n\nIt counts.\n"


COMMON = f"""# The detector of the problems.
k4opt: 1
geometry: {MINI_COMPACT}
simulation:
  with: {{physics.list: FTFP_BERT, physics.pdgfile: {{file: configurations/particles.tbl}}}}
"""

PROBLEM = f"""# Hits and channels of a tracker layer. The radius changes both: more hits on a larger
# layer, and more cells to read out.
#
#   k4opt explain studies/tracker/radius/scan.yaml

k4opt: 1
title: Hits and channels of a tracker layer
description: How do the hits of photons and the channels change with the radius of the layer?
include: configurations/detector.yaml

parameters:
  radius: {{sets: geometry.{RADIUS}, title: Layer radius}}
  threshold: {{sets: measurements.hits.threshold, title: Hit threshold}}

samples:
  photons: {{particle: gamma, energy: [1 GeV, 2 GeV, 5 GeV], theta: 90 deg}}

measurements:
  hits: {{use: measurements/tracker/hits.py:Hits, with: {{events: photons, hits: {TRACKER}}}}}
  largest: {{use: measurements/tracker/largest.py:Largest, with: {{values: hits.count}}}}
  readout:
    use: measurements/detector/channels.py:Channels
    with: {{radius: {{geometry: {RADIUS}}}}}
"""

PIONS = f"""# Neutral pions in the tracker.

k4opt: 1
title: Hits of neutral pions
include: configurations/detector.yaml

samples:
  pions:
    particle: pi0
    momentum: 5 GeV
    theta: {{min: 80 deg, max: 100 deg}}
    distribution: uniform

measurements:
  hits: {{use: measurements/tracker/hits.py:Hits, with: {{events: pions, hits: {TRACKER}}}}}
"""

README = """---
topics: [tracking, readout]
---

# Radius of a tracker layer

**Status:** an example, for tests.

## Question

How many hits and channels does a layer have at each radius?

More to say.
"""

SCAN = """# Two radii; the hits are counted at three energies.
#
#   k4opt run studies/tracker/radius/scan.yaml

k4opt: 1
title: Hits at two radii
authors: [A. Author]
topics: [tracking]
problem: problems/tracker/radius.yaml
seed: 1
events_per_point: 10
scan: {radius: [390 mm, 410 mm]}
"""

TUNED = """k4opt: 1
title: The fewest channels, each radius at its best threshold
description: Which radius needs the fewest channels once the threshold is tuned for it?
authors: [A. Author, B. Author]
problem: problems/tracker/radius.yaml
seed: 2
events_per_point: 20

optimize:
  parameters: {radius: {min: 390 mm, max: 410 mm, step: 20 mm}}
  objectives: [{minimize: readout.channels}]
  strategy: grid
  confirm: {candidates: 0}
  inner:
    parameters: {threshold: [70 keV, 1 GeV]}
    objectives: [{maximize: largest.largest}]
    strategy: grid
"""

ONE = """k4opt: 1
title: Hits of pions in the detector as it is
problem: problems/tracker/pions.yaml
seed: 3
events_per_point: 5
"""

FILES_PROBLEM = f"""k4opt: 1
title: Hits of pions simulated before
include: ./configurations/detector.yaml

samples:
  pions: {{simulated: samples/pions.edm4hep.root}}

measurements:
  hits: {{use: measurements/tracker/hits.py:Hits, with: {{events: pions, hits: {TRACKER}}}}}
"""

READ = """k4opt: 1
title: Hits of pions in all events of a file
problem: ./problems/tracker/files.yaml
seed: 4
"""

PIONS_README = """# Neutral pions

**Status:** an example.

## Question

How many hits does a neutral pion leave?
"""


FILES = {
    ".k4opt-root": "",
    "requirements.txt": "k4opt @ git+https://github.com/key4hep/k4Opt@" + "ab" * 20 + "\n",
    "configurations/detector.yaml": COMMON,
    "configurations/particles.tbl": "111 pi0\r\n",
    "measurements/tracker/hits.py": HITS,
    "measurements/tracker/counting.py": COUNTING,
    "measurements/tracker/hits.md": page(
        "Hits in a tracker", "Counts the hits of each event above a threshold.", "Any tracker."
    ),
    "measurements/tracker/largest.py": LARGEST,
    "measurements/tracker/largest.md": page(
        "Largest of a curve", "Takes the largest value of a curve.", "Any curve."
    ),
    "measurements/detector/channels.py": CHANNELS,
    "measurements/detector/channels.md": page(
        "Readout channels", "Square cells around a barrel layer.", "Barrels of square cells."
    ),
    "problems/tracker/radius.yaml": PROBLEM,
    "problems/tracker/pions.yaml": PIONS,
    "studies/tracker/radius/README.md": README,
    "studies/tracker/radius/scan.yaml": SCAN,
    "studies/tracker/radius/tuned.yaml": TUNED,
    "studies/tracker/pions/README.md": PIONS_README,
    "studies/tracker/pions/one.yaml": ONE.replace("\n", "\r\n"),  # written on Windows
    "problems/tracker/files.yaml": FILES_PROBLEM,
    "samples/pions.edm4hep.root": json.dumps(
        {"events": [[1], [2]], "others": [TRACKER], "compact": MINI_COMPACT}
    ),
    "studies/tracker/pions/read.yaml": READ,
}


def git(root: Path, *arguments: str, day: str = "2026-12-01") -> str:
    when = f"{day}T12:00:00+00:00"
    environment = os.environ | {"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
    command = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", *arguments]
    done = subprocess.run(command, cwd=root, env=environment, check=True, capture_output=True)
    return done.stdout.decode()


def write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)


def made(root: Path) -> Path:
    """The Hub above in ``root``, as git history: the pions came a week later."""
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    later = {name: text for name, text in FILES.items() if "pions" in name or "files" in name}
    write(root, {name: text for name, text in FILES.items() if name not in later})
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "first")
    write(root, later)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "pions", day="2026-12-08")
    return root


def export(hub: Path, *more: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(["hub", "export", str(hub), *more], stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


@pytest.fixture(scope="module")
def exported(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, Any]]:
    """What ``k4opt hub export`` writes of the Hub above, read once: its classes are loaded once
    in a process."""
    directory = tmp_path_factory.mktemp("hub")
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("K4GEO", str(MINI_GEO))
        stack.install(monkeypatch)
        hub = made(directory / "k4OptHub")
        code, out, err = export(hub, "--output", str(directory / "hub.json"))
        assert code == 0, err
        assert out.startswith(f"{directory / 'hub.json'}: 2 studies, 3 problems, 3 samples, 3 ")
        assert err == ""
        text = (directory / "hub.json").read_text()
        revision = git(hub, "rev-parse", "HEAD").strip()
        yield json.loads(text.replace(revision, "0" * 40))


def by_key(found: dict[str, Any], kind: str) -> dict[str, dict[str, Any]]:
    return {each["key"]: each for each in found[kind]}


def test_what_the_hub_is(exported: dict[str, Any]) -> None:
    assert exported["format"] == "k4opt.hub/1"
    assert exported["hub"] == {
        "repository": "https://github.com/key4hep/k4OptHub",
        "revision": "0" * 40,
        "modified": False,
    }
    assert exported["k4opt"] == {"pin": "ab" * 20}
    files = exported["files"]
    assert files["problems/tracker/radius.yaml"]["text"] == PROBLEM
    assert "configurations/detector.yaml" in files  # what a problem includes
    assert "measurements/tracker/counting.py" in files  # what a class imports
    assert ".k4opt-root" not in files and "requirements.txt" not in files


def test_a_measurement_says_what_its_class_and_its_page_say(exported: dict[str, Any]) -> None:
    measurements = by_key(exported, "measurements")
    assert set(measurements) == {
        "measurements/tracker/hits.py:Hits",
        "measurements/tracker/largest.py:Largest",
        "measurements/detector/channels.py:Channels",
    }
    hits = measurements["measurements/tracker/hits.py:Hits"]
    assert hits | {"settings": None} == {
        "key": "measurements/tracker/hits.py:Hits",
        "name": "hits",
        "title": "Hits in a tracker",
        "added": "2026-12-01",
        "file": "measurements/tracker/hits.py",
        "class": "Hits",
        "helpers": ["measurements/tracker/counting.py"],
        "summary": "Counts the hits of each event above a threshold.",
        "page": "measurements/tracker/hits.md",
        "applies": "Any tracker.",
        "stage": "simulation",
        "geometry": False,
        "inputs": [
            {"name": "events", "reads": "simulation", "along": None, "collections": ["hits"]}
        ],
        "collections": [{"name": "hits", "type": "SimTrackerHit", "default": None}],
        "settings": None,
        "metrics": [{"name": "count", "unit": "1", "about": "hits above the threshold, per event"}],
        "artifacts": [],
    }
    assert hits["settings"] == [
        {
            "name": "threshold",
            "type": "float",
            "unit": "GeV",
            "required": False,
            "about": "hits below it do not count",
            "limits": {"min": 0},
            "default": "70 keV",
        }
    ]
    largest = measurements["measurements/tracker/largest.py:Largest"]
    assert largest["stage"] is None
    assert largest["inputs"][0] | {"collections": []} == {
        "name": "values",
        "reads": "results",
        "along": "energy",
        "collections": [],
    }
    channels = measurements["measurements/detector/channels.py:Channels"]
    assert [each["required"] for each in channels["settings"]] == [True, False]
    assert channels["artifacts"] == [{"name": "table", "about": "the cells of each ring"}]


def test_a_problem_says_what_it_varies_and_measures(exported: dict[str, Any]) -> None:
    problem = by_key(exported, "problems")["problems/tracker/radius.yaml"]
    assert problem["title"] == "Hits and channels of a tracker layer"
    assert problem["note"].startswith("How do the hits of photons and the channels change")
    assert "Hits and channels of a tracker layer. The radius changes both" in problem["note"]
    assert problem["geometry"] == MINI_COMPACT
    assert problem["includes"] == ["configurations/detector.yaml"]
    assert problem["parameters"] == [
        {"name": "radius", "title": "Layer radius", "unit": None, "default": {"from": "geometry"}},
        {"name": "threshold", "title": "Hit threshold", "unit": None, "default": None},
    ]
    [photons] = problem["samples"]
    assert photons | {"key": None} == {
        "key": None,
        "name": "photons",
        "samples": ["photons"],
        "physics": "FTFP_BERT",
    }
    assert [
        (m["name"], m["measurement"], m["samples"], m["reads"]) for m in problem["measurements"]
    ] == [
        ("hits", "measurements/tracker/hits.py:Hits", ["photons"], []),
        ("largest", "measurements/tracker/largest.py:Largest", [], ["hits"]),
        ("readout", "measurements/detector/channels.py:Channels", [], []),
    ]
    assert "measurements/tracker/counting.py" in problem["files"]
    assert problem["map"] is not None  # that of its first study


def test_samples_are_listed_once_with_what_they_fire(exported: dict[str, Any]) -> None:
    samples = {each["title"]: each for each in exported["samples"]}
    assert set(samples) == {"Photons, 1–5 GeV", "Neutral pions, 5 GeV", "pions"}
    photons = samples["Photons, 1–5 GeV"]
    assert photons["about"] == "3 energies, θ 90°"
    assert photons["particles"] == ["gamma"]
    assert photons["added"] == "2026-12-01"
    assert {"name": "energy", "unit": "GeV", "values": [1, 2, 5]} in photons["settings"]
    assert photons["yaml"] == (
        "samples:\n  photons:\n    particle: gamma\n    energy: [1 GeV, 2 GeV, 5 GeV]\n"
        "    theta: 90 deg\n"
    )
    pions = samples["Neutral pions, 5 GeV"]
    assert pions["about"] == "θ 80–100°"
    assert pions["added"] == "2026-12-08"


def test_a_study_is_its_readme_and_its_study_files(exported: dict[str, Any]) -> None:
    study = by_key(exported, "studies")["studies/tracker/radius"]
    assert study | {"configurations": None} == {
        "key": "studies/tracker/radius",
        "title": "Radius of a tracker layer",
        "added": "2026-12-01",
        "question": "How many hits and channels does a layer have at each radius?",
        "status": "an example, for tests.",
        "authors": ["A. Author", "B. Author"],
        "topics": ["tracking", "readout"],
        "configurations": None,
    }
    scan, tuned = study["configurations"]
    assert scan | {"map": None} == {
        "name": "scan",
        "title": "Hits at two radii",
        "description": None,
        "topics": ["tracking"],
        "authors": ["A. Author"],
        "file": "studies/tracker/radius/scan.yaml",
        "problem": "problems/tracker/radius.yaml",
        "note": "Two radii; the hits are counted at three energies.",
        "optimizes": False,
        "events": {"photons": 10},
        "fixed": {},
        "levels": [
            {
                "searches": [{"parameter": "radius", "values": [390, 410]}],
                "strategy": None,
                "trials": 2,
            }
        ],
        "objectives": [],
        "commands": [
            "k4opt explain studies/tracker/radius/scan.yaml",
            "k4opt run studies/tracker/radius/scan.yaml",
        ],
        "map": None,
        "files": ["configurations/particles.tbl", "studies/tracker/radius/scan.yaml"],
    }
    assert {"map", "parameters"} == set(scan["map"])
    assert scan["map"]["map"]["levels"] == [{"level": 0, "searches": ["radius"], "trials": 2}]
    assert tuned["optimizes"] is True
    assert [level["searches"] for level in tuned["levels"]] == [
        [{"parameter": "radius", "range": [390, 410]}],
        [{"parameter": "threshold", "values": [70, 1_000_000]}],  # in keV
    ]
    assert [(o["binding"], o["metric"], o["direction"]) for o in tuned["objectives"]] == [
        ("readout", "channels", "minimize"),
        ("largest", "largest", "maximize"),
    ]
    one, read = by_key(exported, "studies")["studies/tracker/pions"]["configurations"]
    assert one["levels"] == [] and one["map"] is not None
    # ./problems/...: the problem as a file of the checkout; all events of its file, no count
    assert read["problem"] == "problems/tracker/files.yaml" and read["map"] is not None
    assert read["events"] == {"pions": None}
    files = by_key(exported, "problems")["problems/tracker/files.yaml"]
    assert files["includes"] == ["configurations/detector.yaml"]
    assert read["files"] == ["configurations/particles.tbl", "studies/tracker/pions/read.yaml"]
    # a file the study names that is no study file is a part of it, as its run records it
    assert one["files"] == ["configurations/particles.tbl", "studies/tracker/pions/one.yaml"]
    table = exported["files"]["configurations/particles.tbl"]
    assert table == {"sha256": hashlib.sha256(b"111 pi0\r\n").hexdigest()}
    # a study file by its text, as a run records it, whatever its lines end in
    written = exported["files"]["studies/tracker/pions/one.yaml"]
    assert written["sha256"] == hashlib.sha256(ONE.encode()).hexdigest()


def test_what_is_wrong_is_said_with_its_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("K4GEO", str(MINI_GEO))
    files = {
        ".k4opt-root": "",
        "problems/p.yaml": "k4opt: 1\ntitle: P\nparameters:\n  r: {sets: geometry.nowhere}\n",
        "studies/s/README.md": "# S\n",
        "studies/s/a.yaml": "k4opt: 1\nproblem: problems/p.yaml\nseed: 1\n",
    }
    hub = tmp_path / "hub"
    hub.mkdir()
    git(hub, "init", "-q")
    write(hub, files)
    git(hub, "add", "-A")
    git(hub, "commit", "-q", "-m", "first")
    code, _, err = export(hub, "--output", str(tmp_path / "hub.json"))
    assert code == 1
    assert "studies/s/a.yaml" in err
    (hub / "studies" / "b.yaml").write_text("k4opt: 1\n")
    code, _, err = export(hub, "--output", str(tmp_path / "hub.json"))
    assert code == 1 and "left out until you 'git add' them: studies/b.yaml" in err


def test_a_copy_without_git_is_refused(tmp_path: Path) -> None:
    (tmp_path / "studies").mkdir()
    code, _, err = export(tmp_path)
    assert code == 1 and "is no git checkout" in err


def test_studio_is_tested_with_what_the_command_writes(exported: dict[str, Any]) -> None:
    """Studio's tests read this Hub (see the top of this file for how to write it anew)."""
    text = json.dumps(exported, ensure_ascii=False, indent=1) + "\n"
    if os.environ.get("K4OPT_WRITE_STUDIO"):
        STUDIO.write_text(text)
    assert STUDIO.read_text() == text
