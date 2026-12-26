"""scripts/hub_catalog.py on a small k4OptHub of its own: every study, evaluator and sample file
becomes a page or an entry, and what a contributor writes (a topic with a colon or quotes, a link
relative to the README) arrives intact."""

from __future__ import annotations

import importlib.util
import json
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

How does the resolution change with [the angle](../../../problems/p.yaml)?

See [the problem](../../../problems/p.yaml) and [elsewhere](../../../../outside.md).

See [this](/samples/s.yaml "samples") [from the root](/samples/s.yaml) and [that][named].

[named]: check.yaml

![Resolution](resolution.png)
"""

EVALUATOR = '''"""``calo.thing``: a measurement.

**For which calorimeters.** Any.
"""

from k4opt.evaluation import Collection, Evaluator, Setting


class Thing(Evaluator):
    name, version, stage = "calo.thing", "1", "simulation"
    title = "A thing"
    collections = {"hits": Collection("SimCalorimeterHit", default="Hits", about="The hits")}
    settings = {"layers": int, "names": Setting(["a|b"], about="Two\\nlines"), "on": True}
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


def revision(explore: Path) -> str:
    held = json.loads((explore.parent / "hub.json").read_text())
    return str(held["hub"]["revision"])


def test_a_study_page_keeps_its_topics_as_tags(catalog: tuple[ModuleType, Path]) -> None:
    _, explore = catalog
    page = (explore / "studies" / "det-s.md").read_text()
    head, _, body = page.removeprefix("---\n").partition("\n---\n")
    tags = yaml.safe_load(head)["tags"]
    assert tags == ["ALLEGRO o1_v03", "calorimetry: noble liquid", 'say "hi"', "geometry"]
    at = revision(explore)
    blob = f"https://github.com/key4hep/k4OptHub/blob/{at}"
    assert f"[the problem]({blob}/problems/p.yaml)" in body
    assert f"[from the root]({blob}/samples/s.yaml)" in body
    assert f"[named]: {blob}/studies/det/s/check.yaml" in body
    assert "[elsewhere](../../../../outside.md)" in body  # outside the repository: left as written
    # a figure of the study: the file itself, which an image needs, not its page on GitHub
    assert (
        "![Resolution](https://raw.githubusercontent.com/key4hep/k4OptHub/"
        f"{at}/studies/det/s/resolution.png)" in body
    )


def test_only_links_are_rewritten(catalog: tuple[ModuleType, Path]) -> None:
    module, _ = catalog
    code = "```python\nops[i](x)\n[name]: x\n```\n\n~~~\nops[i](x)\n~~~\n\n"
    code += "and `ops[i](x)`, ``a`b[i](x)``\n"
    text = f"{code}[`scan`](scan.yaml) ![A][fig] ![Plot] [text][file]\n\n"
    text += "[fig]: a.png\n[plot]: b.png\n[file]: c\n"
    page = "https://github.com/key4hep/k4OptHub/blob/abc/studies/a"
    raw = "https://raw.githubusercontent.com/key4hep/k4OptHub/abc/studies/a"
    assert module._absolute_links(text, "studies/a", module.Source("abc")) == (
        f"{code}[`scan`]({page}/scan.yaml) ![A][fig] ![Plot] [text][file]\n\n"
        f"[fig]: {raw}/a.png\n[plot]: {raw}/b.png\n[file]: {page}/c\n"
    )


@pytest.mark.parametrize(
    ("target", "path"),
    [
        ("./scan.yaml#L3", "studies/a/scan.yaml#L3"),
        ("../b/", "studies/b"),
        ("/samples/s.yaml", "samples/s.yaml"),
        ("../../../outside.md", None),
        ("./../../../outside.md", None),
        ("figures/../../../../outside.md", None),
    ],
)
def test_a_link_that_leaves_the_repository_stays(
    catalog: tuple[ModuleType, Path], target: str, path: str | None
) -> None:
    module, _ = catalog
    page = "https://github.com/key4hep/k4OptHub/blob/abc/"
    expected = target if path is None else page + path
    found = module._absolute_links(f"[a]({target})", "studies/a", module.Source("abc"))
    assert found == f"[a]({expected})"


def test_the_index_shows_the_question_and_the_pin(catalog: tuple[ModuleType, Path]) -> None:
    _, explore = catalog
    index = (explore / "index.md").read_text()
    blob = f"https://github.com/key4hep/k4OptHub/blob/{revision(explore)}"
    assert f"How does the resolution change with [the angle]({blob}/problems/p.yaml)?" in index
    assert "abcdef1" in index


def test_evaluators_and_samples_are_listed(catalog: tuple[ModuleType, Path]) -> None:
    _, explore = catalog
    evaluators = (explore / "evaluators.md").read_text()
    assert "## `calo.thing`" in evaluators
    assert "**For which calorimeters.** Any." in evaluators
    assert "| `energy` | GeV |" in evaluators
    assert "**A thing**" in evaluators
    assert "| `hits` | The hits, `SimCalorimeterHit`, default `Hits` |" in evaluators
    assert '| `names` | `["a\\|b"]` | Two lines |' in evaluators
    assert "| `on` | `true` |  |" in evaluators
    assert "| `g` | gamma | 1 GeV |" in (explore / "samples.md").read_text()


def test_a_file_of_another_k4opt_says_what_it_lacks(
    catalog: tuple[ModuleType, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    script, explore = catalog
    held = json.loads((tmp_path / "hub.json").read_text())
    del held["evaluators"][0]["labels"]
    (tmp_path / "older.json").write_text(json.dumps(held))
    assert script.main([str(tmp_path / "older.json")]) == 1
    assert "holds no 'labels': it was written by another k4opt" in capsys.readouterr().err
    assert (explore / "index.md").exists()


def test_another_file_is_refused_and_the_pages_stay(
    catalog: tuple[ModuleType, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    script, explore = catalog
    (tmp_path / "other.json").write_text("{}")
    for given in ("other.json", "gone.json"):
        assert script.main([str(tmp_path / given)]) == 1
        assert given in capsys.readouterr().err
    assert (explore / "index.md").exists()
