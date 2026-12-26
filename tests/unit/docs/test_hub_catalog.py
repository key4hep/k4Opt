"""scripts/hub_catalog.py on small k4OptHubs of its own: every study, problem, evaluator and sample
file becomes a page or an entry, what a contributor writes arrives intact, and what the files do not
say is not made up. CLD's problems (examples/workspace) stand in for a second detector."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

from k4opt.cli import build_parser

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / "scripts"
STUDIO = ROOT / "studio" / "tests" / "hub.json"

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

EVALUATOR = '''"""``calo.thing``: a measurement. It has more to say.

**For which calorimeters.** Any.

An ordinary paragraph about ALLEGRO.
"""

import helper_that_only_exists_when_run
from k4opt.evaluation import Collection, Evaluator, Quantity

import near

raise RuntimeError("the catalog must not import an evaluator")


class Thing(Evaluator):
    name, version, stage = "calo.thing", "1", "simulation"
    collections = {"hits": Collection("SimCalorimeterHit", default="Hits")}
    settings = {"layers": int, "cut": Quantity("GeV", default=0.5), "window": 2.0}
    metrics = {"energy": "GeV"}
    artifacts = {"table": "all of it"}

    def evaluate(self, request):
        return {}
'''

COMBINED = '''"""Combines things.

Applicability
-------------
Where ``calo.thing`` does. Settings, for ALLEGRO::

    window: 2

At any energy.

Method
------
Adds them up.
"""

from k4opt.evaluation import Evaluator, Role

STAGE = "analysis"
UNITS = {("analysis", "sum"): "GeV", (STAGE, "mean"): "GeV", (STAGE, f"{STAGE}_x"): "1"}


class Base(Evaluator):
    version: str = "2"
    settings: dict = {"window": 2.0}

    def evaluate(self, request):
        return {}


class Sum(Base):
    name = "calo.sum"
    roles = {"points": Role(many=True, artifacts=("table",))}
    metrics = UNITS

    @classmethod
    def metrics_for(cls, settings):
        return {}


class Other(Base):
    name = "calo.other"
    metrics = {("geometry", "cells"): "1"}
'''

SAMPLES = """# Photons for tests.
#
#   k4opt some command
#
# Second paragraph.
low:
  generation:
    particle: gamma
    energy: {value: 1, unit: GeV}
    direction: &barrel {distribution: uniform, theta: [85, 95], phi: [0, 360], unit: deg}
  simulation: {}
high:
  generation: {particle: gamma, energy: {value: 50, unit: GeV}, direction: *barrel}
  simulation: {}
"""

PROBLEM = """# How good is it? A problem for tests.
schema_version: k4opt.problem/v1alpha1
name: p
geometry:
  file: FCCee/ALLEGRO/compact/ALLEGRO_o1_v03/ALLEGRO_o1_v03.xml
  set: {Planes: 2*Angle, Active: true}
parameters:
  angle: {title: Angle, type: continuous, unit: deg, default: 50, targets: {geometry: Angle}}
samples: !include samples/s.yaml
evaluators:
  thing:
    implementation: evaluators/thing.py:Thing
    stage: simulation
    samples: &both [low, high]
    settings: {layers: 3}
  sum:
    implementation: evaluators/combined.py:Sum
    roles: {points: {samples: *both, evaluator: thing}}
"""

SCAN = """# The scan.
#
#   k4opt optimize it --output runs/scan
schema_version: k4opt.study/v1alpha1
title: Scan
description: A scan.
topics: [tests]
authors: [Ada, Ben]
problem: problems/p.yaml
seed: 1
events: {low: 10, high: 20}
optimization:
  parameters: {angle: {values: [40, 50, 60]}}
  objectives: [{evaluator: sum, stage: analysis, metric: sum, direction: minimize}]
  strategy: {name: grid}
"""

CHECK = """schema_version: k4opt.study/v1alpha1
title: Check
description: A check.
topics: [tests]
authors: [Ben, Cleo]
problem: problems/p.yaml
seed: 1
events: {low: 1, high: 1}
"""

FILES = {
    ".k4opt-root": "",
    "requirements.txt": "k4opt @ git+https://github.com/key4hep/k4Opt@abcdef1\n",
    "studies/det/s/README.md": README,
    "studies/det/s/scan.yaml": SCAN,
    "studies/det/s/check.yaml": CHECK,
    "problems/p.yaml": PROBLEM,
    "samples/s.yaml": SAMPLES,
    "evaluators/thing.py": EVALUATOR,
    "evaluators/combined.py": COMBINED,
    "evaluators/near.py": "import far\n",
    "evaluators/far.py": "import near\nimport math\n",
    "evaluators/unused.py": "",
}

type Make = Callable[..., "Made"]


def git(directory: Path, *arguments: str) -> None:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", *identity, *arguments], cwd=directory, check=True, capture_output=True)


def commit(hub: Path) -> None:
    git(hub, "init", "-q")
    git(hub, "add", "-A", "-f")
    git(hub, "commit", "-q", "-m", "all", "--no-verify")


class Made:
    """What the script made of the k4OptHub ``hub``: its exit status, its pages, its file."""

    def __init__(self, module: ModuleType, hub: Path) -> None:
        self.hub, self.explore = hub, module.EXPLORE
        self.status = module.main(["--hub", str(hub)])

    @property
    def text(self) -> str:
        return (self.explore.parent / "hub.json").read_text()

    @property
    def json(self) -> dict[str, Any]:
        return json.loads(self.text)

    def entry(self, kind: str, key: str) -> dict[str, Any]:
        (found,) = (each for each in self.json[kind] if each["key"] == key)
        return found


@pytest.fixture
def script(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(SCRIPTS))
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    spec = importlib.util.spec_from_file_location("hub_catalog", SCRIPTS / "hub_catalog.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "hub_catalog", module)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "EXPLORE", tmp_path / "docs" / "explore")
    return module


@pytest.fixture
def make(script: ModuleType, tmp_path: Path) -> Make:
    """Makes the catalog of a k4OptHub of ``FILES``, with ``changes`` (``None``: without a file)."""

    def made(changes: Mapping[str, str | None] | None = None) -> Made:
        hub = tmp_path / "hub"
        for path, text in {**FILES, **(changes or {})}.items():
            if text is not None:
                (hub / path).parent.mkdir(parents=True, exist_ok=True)
                (hub / path).write_text(text)
        commit(hub)
        return Made(script, hub)

    return made


# ------------------------------------------------------------------------------------------ pages


def test_a_study_page_keeps_its_topics_as_tags(make: Make) -> None:
    page = (make().explore / "studies" / "det-s.md").read_text()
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


def test_the_index_shows_the_question_and_the_pin(make: Make) -> None:
    index = (make().explore / "index.md").read_text()
    assert "How does the resolution change?" in index
    assert "abcdef1" in index


def test_evaluators_and_samples_are_listed(make: Make) -> None:
    made = make()
    evaluators = (made.explore / "evaluators.md").read_text()
    assert "## `calo.thing`" in evaluators
    assert "**For which calorimeters.** Any." in evaluators
    assert "| `energy` | GeV |" in evaluators
    assert "| `low` | gamma | 1 GeV |" in (made.explore / "samples.md").read_text()


# --------------------------------------------------------------------------------------- hub.json


def test_the_file_names_what_it_was_made_from(make: Make) -> None:
    made = make()
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=made.hub, capture_output=True, text=True, check=True
    )
    assert made.json["format"] == "k4opt.hub/1"
    assert made.json["hub"]["revision"] == head.stdout.strip()
    assert made.json["hub"]["modified"] is False
    assert made.json["k4opt"] == {"pin": "abcdef1"}
    # YAML with its text, to show and copy; Python only by its digest
    assert made.json["files"]["problems/p.yaml"]["text"] == PROBLEM
    assert made.json["files"]["evaluators/thing.py"]["text"] == EVALUATOR
    assert "evaluators/unused.py" not in made.json["files"]


def test_the_same_checkout_gives_the_same_bytes(make: Make, script: ModuleType) -> None:
    made = make()
    assert Made(script, made.hub).text == made.text


def test_an_evaluator_is_read_without_importing_it(make: Make) -> None:
    thing = make().entry("evaluators", "calo.thing")
    assert thing["version"] == "1" and thing["stage"] == "simulation"
    assert thing["helpers"] == ["evaluators/far.py", "evaluators/near.py"]
    assert thing["title"] == "A measurement"  # it declares none: its first sentence
    assert thing["applies"] == "**For which calorimeters.** Any."
    assert thing["collections"] == [
        {"name": "hits", "type": "SimCalorimeterHit", "default": "Hits", "about": None}
    ]
    said = [{k: v for k, v in each.items() if k != "about"} for each in thing["settings"]]
    assert said == [
        {"name": "layers", "type": "int", "unit": None, "required": True},
        {"name": "cut", "type": "number", "unit": "GeV", "required": False, "default": 0.5},
        {"name": "window", "type": "float", "unit": None, "required": False, "default": 2.0},
    ]
    assert thing["metrics"] == [{"stage": "simulation", "name": "energy", "unit": "GeV"}]
    assert thing["incomplete"] == []
    assert thing["usedBy"] == [{"problem": "problems/p.yaml", "binding": "thing"}]


def test_two_evaluators_of_one_file_that_inherit_from_a_third(make: Make) -> None:
    made = make()
    found = made.entry("evaluators", "calo.sum")
    assert (found["version"], found["class"]) == ("2", "Sum")
    assert found["roles"][0]["many"] and found["roles"][0]["artifacts"] == ["table"]
    assert [m["name"] for m in found["metrics"]] == ["sum", "mean"]
    assert found["incomplete"] == ["metrics"]  # one is computed, others are named by its settings
    assert found["applies"] == "Where `calo.thing` does.\n\nAt any energy."
    assert made.entry("evaluators", "calo.other")["usedBy"] == []


def test_without_a_marker_nothing_is_taken_for_applicability(make: Make) -> None:
    unmarked = EVALUATOR.replace("**For which calorimeters.** Any.", "Any calorimeter.")
    assert (
        make({"evaluators/thing.py": unmarked}).entry("evaluators", "calo.thing")["applies"] is None
    )


def test_the_title_of_a_problem_comes_from_titles_yaml(make: Make) -> None:
    made = make({"titles.yaml": "problems/p.yaml: A problem\n"})
    assert made.entry("problems", "problems/p.yaml")["title"] == "A problem"


SAID = EVALUATOR.replace(
    '    collections = {"hits": Collection("SimCalorimeterHit", default="Hits")}\n',
    """    title = "A thing"
    labels = {"Events": ["Photons"], "Detector": ["ECAL"]}
    collections = {"hits": Collection("SimCalorimeterHit", default="Hits", about="The hits")}
""",
).replace('"layers": int', '"layers": Setting(int, about="Number of layers")')
LABELS = "Detector: [ECAL, Tracker]\nEvents: [Photons]\n"


def test_an_evaluator_says_its_title_and_labels_and_what_to_fill_in(make: Make) -> None:
    made = make({"labels.yaml": LABELS, "evaluators/thing.py": SAID})
    thing = made.entry("evaluators", "calo.thing")
    assert thing["title"] == "A thing"
    assert made.json["labels"] == ["Detector", "Events"]
    assert thing["labels"] == [  # in the order of labels.yaml
        {"group": "Detector", "labels": ["ECAL"]},
        {"group": "Events", "labels": ["Photons"]},
    ]
    assert thing["collections"][0]["about"] == "The hits"
    layers, cut, _ = thing["settings"]
    assert (layers["about"], layers["type"], layers["required"]) == (
        "Number of layers",
        "int",
        True,
    )
    assert cut["about"] is None
    assert "| `layers` | `int` | Number of layers |" in (made.explore / "evaluators.md").read_text()


def test_an_evaluator_that_says_nothing_of_itself_is_listed_too(make: Make) -> None:
    thing = make().entry("evaluators", "calo.thing")
    assert thing["title"] == "A measurement" and thing["labels"] == []


@pytest.mark.parametrize(
    ("changes", "said"),
    [
        ({"labels.yaml": LABELS.replace("ECAL", "EKAL")}, "Detector in labels.yaml has no 'ECAL'"),
        ({"labels.yaml": "Events: [Photons]"}, "labels.yaml has no group 'Detector'"),
        ({"labels.yaml": "Detector: ECAL"}, "must hold a list of labels for each group"),
    ],
)
def test_a_label_that_labels_yaml_does_not_have_is_refused(
    make: Make, capsys: pytest.CaptureFixture[str], changes: dict[str, str], said: str
) -> None:
    assert make({"evaluators/thing.py": SAID, **changes}).status == 1
    assert said in capsys.readouterr().err


def test_a_problem_says_what_it_is_made_of(make: Make) -> None:
    problem = make().entry("problems", "problems/p.yaml")
    assert problem["name"] == "p" and problem["title"] == "How good is it?"
    assert problem["geometry"].endswith("/ALLEGRO_o1_v03.xml")
    assert problem["rules"] == [
        {"target": "Planes", "value": "2*Angle"},
        {"target": "Active", "value": "true"},
    ]
    assert problem["parameters"][0]["default"] == 50
    assert [m["file"] for m in problem["samples"]] == ["samples/s.yaml"] * 2
    assert problem["includes"] == []
    assert problem["usedBy"] == ["studies/det/s"]
    thing, combined = problem["bindings"]
    assert thing["evaluator"] == "calo.thing" and combined["upstream"] == ["thing"]
    assert combined["samples"] == ["low", "high"]


def test_samples_are_named_by_what_is_fired(make: Make) -> None:
    samples = make().entry("samples", "samples/s.yaml")
    assert samples["title"] == "Photons, 1–50 GeV"
    assert samples["note"] == "Photons for tests.\n\nSecond paragraph."  # without the command
    assert samples["members"][0]["stages"] == ["generation", "simulation"]
    assert samples["usedBy"] == ["problems/p.yaml"]


def test_a_study_says_what_it_runs(make: Make) -> None:
    study = make().entry("studies", "studies/det/s")
    assert study["authors"] == ["Ben", "Cleo", "Ada"]
    assert study["docs"].endswith("/hub/explore/studies/det-s/")
    check, scan = study["configurations"]
    assert scan["note"] == "The scan."
    assert scan["events"] == {"low": 10, "high": 20}
    assert scan["levels"] == [
        {
            "searches": [{"parameter": "angle", "values": [40, 50, 60]}],
            "strategy": "grid",
            "trials": 3,
        }
    ]
    assert check["optimizes"] is False and check["levels"] == []


def test_the_commands_parse_and_write_to_directories_of_their_own(make: Make) -> None:
    again = {f"studies/other/s/{name}": FILES[f"studies/det/s/{name}"] for name in
             ("README.md", "scan.yaml", "check.yaml")}  # fmt: skip
    commands = [
        command
        for study in make(again).json["studies"]
        for configuration in study["configurations"]
        for command in configuration["commands"]
    ]
    outputs = []
    for command in commands:
        given = build_parser().parse_args(command.split()[1:])
        assert "--workers" not in command  # how many is up to the machine
        if "--output" in command:
            outputs.append(str(given.output))
    assert len(outputs) == 4 == len(set(outputs))
    assert "runs/det-s-scan" in outputs


# --------------------------------------------------------------------------- what cannot be read


@pytest.mark.parametrize(
    ("changes", "said"),
    [
        ({"evaluators/again.py": EVALUATOR}, ["evaluators/again.py", "evaluators/thing.py"]),
        (
            {"problems/p.yaml": PROBLEM.replace("thing.py:Thing", "gone.py:Thing")},
            ["problems/p.yaml, line", "evaluators/gone.py"],
        ),
        (
            {"problems/p.yaml": PROBLEM.replace("thing.py:Thing", "thing.py:Gone")},
            ["problems/p.yaml, line", "no evaluator Gone"],
        ),
        (
            {"studies/det/s/scan.yaml": SCAN.replace("problems/p.yaml", "problems/q.yaml")},
            ["studies/det/s/scan.yaml", "problems/q.yaml"],
        ),
        (
            {"evaluators/thing.py": EVALUATOR.replace('"calo.thing", "1"', '"calo/thing", "1"')},
            ["evaluators/thing.py", "without '/'"],
        ),
        ({"studies/det-s/README.md": README}, ["det-s"]),
    ],
)
def test_what_no_catalog_can_be_made_from_fails_and_names_the_file(
    make: Make, capsys: pytest.CaptureFixture[str], changes: dict[str, str], said: list[str]
) -> None:
    made = make(changes)
    error = capsys.readouterr().err
    assert made.status == 1
    assert not (made.explore.parent / "hub.json").exists()
    for each in said:
        assert each in error


def test_a_file_this_k4opt_refuses_is_listed_with_the_reason(
    make: Make, capsys: pytest.CaptureFixture[str]
) -> None:
    made = make({"problems/p.yaml": PROBLEM + "unheard_of: 1\n"})
    problem = made.entry("problems", "problems/p.yaml")
    assert made.status == 0
    assert "unheard_of" in problem["error"] and str(made.hub) not in problem["error"]
    assert problem["geometry"].endswith("/ALLEGRO_o1_v03.xml")  # what can be read still is
    scan = made.entry("studies", "studies/det/s")["configurations"][1]
    assert "unheard_of" in scan["error"] and scan["problem"] == "problems/p.yaml"
    assert "warning: problems/p.yaml cannot be read" in capsys.readouterr().err


def test_only_what_git_tracks_is_read(
    make: Make, script: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    hub = make().hub
    (hub / "problems" / "draft.yaml").write_text("not: ready\n")
    made = Made(script, hub)
    assert [p["key"] for p in made.json["problems"]] == ["problems/p.yaml"]
    assert made.json["hub"]["modified"] is False
    assert "problems/draft.yaml" in capsys.readouterr().err


def test_changes_that_are_not_committed_are_said(
    make: Make, script: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    hub = make().hub
    (hub / "samples" / "s.yaml").write_text(SAMPLES + "# more\n")
    assert Made(script, hub).json["hub"]["modified"] is True
    assert "has changes that are not in" in capsys.readouterr().err


def test_a_directory_without_git_is_refused(
    make: Make, script: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    hub = make().hub
    shutil.rmtree(hub / ".git")
    assert Made(script, hub).status == 1
    assert "is no git checkout" in capsys.readouterr().err


# -------------------------------------------------------------------------------------------- CLD


@pytest.fixture
def cld(script: ModuleType, tmp_path: Path) -> Made:
    """examples/workspace as if it were a k4OptHub."""
    hub = tmp_path / "cld"
    shutil.copytree(ROOT / "examples" / "workspace", hub, ignore=shutil.ignore_patterns("runs"))
    (hub / "studies" / "README.md").write_text("# CLD\n")
    commit(hub)
    made = Made(script, hub)
    assert made.status == 0
    return made


def test_every_problem_and_study_of_the_examples_is_read(cld: Made) -> None:
    assert not [p["key"] for p in cld.json["problems"] if "error" in p]
    (study,) = cld.json["studies"]
    assert not [c["name"] for c in study["configurations"] if "error" in c]
    nested = next(c for c in study["configurations"] if c["name"] == "cld-pi0-nested")
    assert [level["trials"] for level in nested["levels"]] == [8, 5]
    own = next(c for c in study["configurations"] if c["name"] == "cld-ecal-random-search")
    assert own["levels"][0]["strategy"] == "strategies/random_search.py:RandomSearch"


def test_a_problem_joined_from_fragments_that_names_its_bindings_itself(cld: Made) -> None:
    problem = cld.entry("problems", "problems/cld-pi0.yaml")
    assert problem["includes"] == ["parameters/cld/geometry.yaml", "parameters/cld/pandora.yaml"]
    assert all("text" in cld.json["files"][path] for path in problem["includes"])
    assert [(b["binding"], b["evaluator"]) for b in problem["bindings"]] == [
        ("pi0", "pfo.pi0"),
        ("readout", "ecal.channels"),
    ]
    cell_size, threshold = problem["parameters"]
    assert cell_size["default"] == {"from": "geometry"}  # never a number that was guessed
    assert threshold["default"] == 0.5
    assert cld.entry("evaluators", "pfo.pi0")["applies"] is None


def test_each_problem_run_and_evaluator_has_its_map(make: Make) -> None:
    made = make()
    problem = made.entry("problems", "problems/p.yaml")["map"]
    assert problem["study"]["optimization"]["fixed"] == {"angle": 50}  # its default
    (study,) = made.json["studies"]
    scan, check = (
        next(c for c in study["configurations"] if c["name"] == name)["map"]
        for name in ("scan", "check")
    )
    kinds = {node["kind"] for node in scan["map"]["nodes"]}
    assert {"parameter", "geometry", "stage", "evaluator", "objective"} <= kinds
    assert scan["study"]["optimization"]["fixed"] == {}
    assert check["study"]["optimization"]["fixed"] == {"angle": 50}
    # an evaluator stands alone: with samples of the reader's, and only what it reads from
    thing = made.entry("evaluators", "calo.thing")["map"]["study"]
    assert list(thing["problem"]["definition"]["evaluators"]) == ["calo.thing"]
    total = made.entry("evaluators", "calo.sum")["map"]["study"]["problem"]["definition"]
    assert sorted(total["evaluators"]) == ["calo.sum", "calo.thing"]
    assert [s["title"] for s in total["samples"].values()] == ["Your samples"]


def test_studio_is_tested_with_what_the_script_writes(cld: Made) -> None:
    """studio/tests/hub.json; after a change that is meant: K4OPT_WRITE_STUDIO=1 python -m pytest
    tests/unit/docs/test_hub_catalog.py"""
    revision = cld.json["hub"]["revision"]
    text = json.dumps(cld.json, indent=1, ensure_ascii=False).replace(revision, "0" * 40) + "\n"
    if os.environ.get("K4OPT_WRITE_STUDIO"):
        STUDIO.write_text(text)
    assert STUDIO.read_text() == text
