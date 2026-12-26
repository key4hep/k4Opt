"""scripts/hub_catalog.py on a small k4OptHub of its own: every study, evaluator and sample file
becomes a page or an entry, and what a contributor writes (a topic with a colon or quotes, a link
relative to the README) arrives intact."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest
import yaml

from k4opt.cli import main as k4opt

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "hub_catalog.py"

README = """---
topics: ["calorimetry: noble liquid", 'say "hi"', geometry]
---

# A study

**Status:** validated.

## Question

How does the resolution change?

See [the problem](../../../problems/p.yaml) and [elsewhere](../../../../outside.md).

![Resolution](resolution.png)
"""

EVALUATOR = '''"""``calo.thing``: a measurement.

**For which calorimeters.** Any.
"""

from k4opt.evaluation import Evaluator


class Thing(Evaluator):
    name, version, stage = "calo.thing", "1", "simulation"
    settings = {"layers": int}
    metrics = {"energy": "GeV"}

    def evaluate(self, request):
        return {}
'''


PROBLEM = """schema_version: k4opt.problem/v1alpha1
name: p
geometry: FCCee/ALLEGRO/compact/ALLEGRO_o1_v03/x.xml
parameters:
  angle: {type: continuous, unit: deg, default: 50, targets: {geometry: Angle}}
samples: !include samples/s.yaml
evaluators:
  thing:
    implementation: evaluators/thing.py:Thing
    stage: simulation
    samples: [g]
    settings: {layers: 3}
"""

STUDY = """schema_version: k4opt.study/v1alpha1
title: Check
description: A check.
topics: [tests]
authors: [Ada]
problem: problems/p.yaml
seed: 1
events: {g: 1}
"""

SAMPLES = """g:
  generation:
    particle: gamma
    energy: {value: 1, unit: GeV}
    direction: {distribution: uniform, theta: [85, 95], phi: [0, 360], unit: deg}
  simulation: {}
"""

FILES = {
    "studies/det/s/README.md": README,
    "studies/det/s/check.yaml": STUDY,
    "problems/p.yaml": PROBLEM,
    "samples/s.yaml": SAMPLES,
    "evaluators/thing.py": EVALUATOR,
    "requirements.txt": "k4opt @ git+https://github.com/key4hep/k4Opt@abcdef1\n",
    ".k4opt-root": "",
}


@pytest.fixture
def catalog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[ModuleType, Path]:
    hub = tmp_path / "hub"
    for path, text in FILES.items():
        (hub / path).parent.mkdir(parents=True, exist_ok=True)
        (hub / path).write_text(text)
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false"]
    for command in (["init", "-q"], ["add", "-A", "-f"], ["commit", "-q", "-m", "all"]):
        subprocess.run(["git", *identity, *command], cwd=hub, check=True)
    exported = tmp_path / "hub.json"
    assert k4opt(["hub", "export", str(hub), "--output", str(exported)]) == 0

    spec = importlib.util.spec_from_file_location("hub_catalog", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "hub_catalog", module)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "EXPLORE", tmp_path / "explore")
    assert module.main([str(exported)]) == 0
    return module, tmp_path / "explore"


def test_a_study_page_keeps_its_topics_as_tags(catalog: tuple[ModuleType, Path]) -> None:
    _, explore = catalog
    page = (explore / "studies" / "det-s.md").read_text()
    head, _, body = page.removeprefix("---\n").partition("\n---\n")
    tags = yaml.safe_load(head)["tags"]
    assert tags == ["ALLEGRO o1_v03", "calorimetry: noble liquid", 'say "hi"', "geometry"]
    assert "https://github.com/key4hep/k4OptHub/blob/main/problems/p.yaml" in body
    assert "[elsewhere](../../../../outside.md)" in body  # outside the repository: left as written
    # a figure of the study: the file itself, which an image needs, not its page on GitHub
    assert (
        "![Resolution](https://raw.githubusercontent.com/key4hep/k4OptHub/main/studies/det/s/resolution.png)"
        in body
    )


def test_the_index_shows_the_question_and_the_pin(catalog: tuple[ModuleType, Path]) -> None:
    _, explore = catalog
    index = (explore / "index.md").read_text()
    assert "How does the resolution change?" in index
    assert "abcdef1" in index


def test_evaluators_and_samples_are_listed(catalog: tuple[ModuleType, Path]) -> None:
    _, explore = catalog
    evaluators = (explore / "evaluators.md").read_text()
    assert "## `calo.thing`" in evaluators
    assert "**For which calorimeters.** Any." in evaluators
    assert "| `energy` | GeV |" in evaluators
    assert "| `g` | gamma | 1 GeV |" in (explore / "samples.md").read_text()


def test_another_file_is_refused_and_the_pages_stay(
    catalog: tuple[ModuleType, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    script, explore = catalog
    (tmp_path / "other.json").write_text("{}")
    for given in ("other.json", "gone.json"):
        assert script.main([str(tmp_path / given)]) == 1
        assert given in capsys.readouterr().err
    assert (explore / "index.md").exists()
