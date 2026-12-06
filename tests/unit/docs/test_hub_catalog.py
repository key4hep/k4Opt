"""scripts/hub_catalog.py on a small k4OptHub of its own: every study, evaluator and sample file
becomes a page or an entry, and what a contributor writes (a topic with a colon or quotes, a link
relative to the README) arrives intact."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest
import yaml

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


@pytest.fixture
def catalog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[ModuleType, Path]:
    hub = tmp_path / "hub"
    (hub / "studies" / "det" / "s").mkdir(parents=True)
    (hub / "studies" / "det" / "s" / "README.md").write_text(README)
    (hub / "studies" / "det" / "s" / "scan.yaml").write_text("problem: problems/p.yaml\n")
    (hub / "problems").mkdir()
    (hub / "problems" / "p.yaml").write_text(
        "geometry: FCCee/ALLEGRO/compact/ALLEGRO_o1_v03/x.xml\n"
    )
    (hub / "evaluators").mkdir()
    (hub / "evaluators" / "thing.py").write_text(EVALUATOR)
    (hub / "samples").mkdir()
    (hub / "samples" / "s.yaml").write_text(
        "# Photons.\ng: {generation: {particle: gamma, energy: {value: 1, unit: GeV}}}\n"
    )
    (hub / "requirements.txt").write_text("k4opt @ git+https://github.com/key4hep/k4Opt@abcdef1\n")
    spec = importlib.util.spec_from_file_location("hub_catalog", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "hub_catalog", module)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "EXPLORE", tmp_path / "explore")
    assert module.main(["--hub", str(hub)]) == 0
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
