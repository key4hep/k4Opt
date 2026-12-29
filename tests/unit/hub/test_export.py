"""``k4opt hub export`` on small k4OptHubs of its own: every study, problem, evaluator and sample
file becomes an entry, what a contributor writes arrives intact, and what the files do not say is
not made up. CLD's problems (examples/workspace) stand in for a second detector."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import textwrap
from collections.abc import Callable, Mapping, Sequence
from itertools import count
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.cli import build_parser, main
from k4opt.hub.checkout import Hub, HubError, open_hub
from k4opt.hub.samples import samples_of
from k4opt.problem import parse_problem
from k4opt.problem.statistics import stage_seed
from k4opt.yamlio import UniqueKeyLoader
from tests.support.problems import document

ROOT = Path(__file__).resolve().parents[3]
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

EVALUATOR = """from pathlib import Path

from k4opt.evaluation import Collection, Evaluator, Events, Results, Setting

import near



class Thing(Evaluator):
    events = Events("simulation", hits=Collection("SimCalorimeterHit", default="Hits"))
    layers: int
    cut: float = Setting(0.5, unit="GeV")
    window: float = 2.0
    table: Path | None = None
    metrics = {"energy": "GeV"}
    artifacts = ("table",)

    def evaluate(self):
        return {}
"""

WORDS = """---
title: A thing
labels: {Events: [Photons], Detector: [ECAL]}
collections:
  hits: The hits
settings:
  layers: Number of layers
metrics:
  energy: Mean energy per event
artifacts:
  table: All of it
---
# A thing

Adds up the energy
of all cells.

More to say.

## Applicability

Any calorimeter,
at any energy.

## Method

Adds them up.
"""

COMBINED = """from k4opt.evaluation import Evaluator, Results

PREFIX = "analysis"
UNITS = {"sum": "GeV", "mean": "GeV", f"{PREFIX}_x": "1"}


class Base(Evaluator):
    window: float = 2.0

    def evaluate(self):
        return {}


class Sum(Base):
    points = Results(many=True, artifacts=("table",))
    metrics = UNITS

    def extra_metrics(self):
        return {f"within_{self.window:g}": "1"}


class Other(Base):
    metrics = {"cells": "1"}
"""

GUN = """particle: gamma
energy: {value: 3, unit: GeV}
direction: {distribution: uniform, theta: [85, 95], phi: [0, 360], unit: deg}
"""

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
  changes:
    - {title: Plates, description: As many as fit., set: {Planes: 2*Angle}}
    - {title: Energy in the absorber, set: {Active: true}}
parameters:
  angle: {title: Angle, type: continuous, unit: deg, default: 50, targets: {geometry: Angle}}
samples: !include samples/s.yaml
evaluators:
  thing:
    implementation: evaluators/thing.py:Thing
    samples: &both [low, high]
    settings: {layers: 3}
  sum:
    implementation: evaluators/combined.py:Sum
    inputs: {points: {samples: *both, evaluator: thing}}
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
  objectives: [{evaluator: sum, metric: sum, direction: minimize}]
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

STRATEGY = """class Mine:
    def propose(self): ...
    def proposed(self): ...
    def tell(self): ...
"""

FILES: dict[str, str] = {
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

HELPERS = count()
"""One process loads one helper of a name: each k4OptHub made here has its own, ``near_1``."""

type Make = Callable[..., "Made"]


def git(directory: Path, *arguments: str, day: str = "2026-12-05") -> None:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false"]
    dated = {**os.environ, "GIT_COMMITTER_DATE": f"{day}T12:00:00+0000"}
    command = ["git", *identity, *arguments]
    subprocess.run(command, cwd=directory, check=True, capture_output=True, env=dated)


def commit(hub: Path) -> None:
    git(hub, "init", "-q")
    git(hub, "add", "-A", "-f")
    git(hub, "commit", "-q", "-m", "all", "--no-verify")


class Made:
    """What the command made of the k4OptHub ``hub``: its exit status and its file."""

    def __init__(self, hub: Path) -> None:
        self.hub, self.output = hub, hub.parent / "out" / "hub.json"
        self.status = main(["hub", "export", str(hub), "--output", str(self.output)])

    @property
    def text(self) -> str:
        return re.sub(r"\b(near|far)_\d+\b", r"\1", self.output.read_text())

    @property
    def json(self) -> dict[str, Any]:
        return json.loads(self.text)

    def entry(self, kind: str, key: str) -> dict[str, Any]:
        (found,) = (each for each in self.json[kind] if each["key"] == key)
        return found


@pytest.fixture
def make(tmp_path: Path) -> Make:
    """Makes the catalog of a k4OptHub of ``FILES``, with ``changes`` (``None``: without a file)."""

    def made(
        changes: Mapping[str, str | None] | None = None, untracked: Sequence[str] = ()
    ) -> Made:
        hub, n = tmp_path / "hub", next(HELPERS)
        named = lambda text: re.sub(r"\b(near|far)(?=\.py$|\n)", rf"\1_{n}", text)  # noqa: E731
        for path, text in {**FILES, **(changes or {})}.items():
            if text is not None:
                file = hub / named(path)
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text(named(text) if path.endswith(".py") else text)
        commit(hub)
        if untracked:
            git(hub, "rm", "-q", "--cached", *untracked)
            git(hub, "commit", "-q", "-m", "without", "--no-verify")
        return Made(hub)

    return made


def test_the_file_names_what_it_was_made_from(make: Make) -> None:
    made = make()
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=made.hub, capture_output=True, text=True, check=True
    )
    assert made.json["format"] == "k4opt.hub/1"
    assert made.json["hub"]["revision"] == head.stdout.strip()
    assert made.json["hub"]["modified"] is False
    assert made.json["k4opt"] == {"pin": "abcdef1"}
    # with its text, to show and copy
    assert made.json["files"]["problems/p.yaml"]["text"] == PROBLEM
    assert made.json["files"]["evaluators/thing.py"]["text"] == EVALUATOR
    assert made.json["files"]["studies/det/s/README.md"]["text"] == README
    assert "evaluators/unused.py" not in made.json["files"]


def test_the_same_checkout_gives_the_same_bytes(make: Make) -> None:
    made = make()
    assert Made(made.hub).text == made.text


def test_an_evaluator_is_listed_with_what_it_declares(make: Make) -> None:
    thing = make().entry("evaluators", "evaluators/thing.py:Thing")
    assert thing["name"] == "thing" and thing["stage"] == "simulation"
    assert thing["helpers"] == ["evaluators/far.py", "evaluators/near.py"]
    assert thing["collections"] == [
        {
            "name": "hits",
            "input": "events",
            "type": "SimCalorimeterHit",
            "default": "Hits",
            "about": None,
        }
    ]
    assert thing["settings"][0] == {
        "name": "layers",
        "type": "int",
        "unit": None,
        "limits": {},
        "required": True,
        "about": None,
    }
    said = [(s["name"], s["type"], s["unit"], s.get("default")) for s in thing["settings"][1:]]
    assert said == [
        ("cut", "float", "GeV", 0.5),
        ("window", "float", None, 2.0),
        ("table", "Path | None", None, None),
    ]
    assert thing["metrics"] == [{"name": "energy", "unit": "GeV", "about": None}]
    assert thing["namesMetrics"] is False


def test_two_evaluators_of_one_file_that_inherit_from_a_third(make: Make) -> None:
    made = make()
    found = made.entry("evaluators", "evaluators/combined.py:Sum")
    assert (found["name"], found["class"]) == ("Sum", "Sum")  # its file has two
    assert found["roles"][0]["many"] and found["roles"][0]["artifacts"] == ["table"]
    assert [m["name"] for m in found["metrics"]] == ["sum", "mean", "analysis_x"]
    assert found["namesMetrics"] is True  # those of a problem's settings are with its binding
    combined = made.entry("problems", "problems/p.yaml")["bindings"][1]
    assert [m["name"] for m in combined["metrics"]] == ["sum", "mean", "analysis_x", "within_2"]
    drawn = made.entry("problems", "problems/p.yaml")["map"]["study"]["implementations"]["sum"]
    assert drawn["class"] == "Sum" and drawn["metrics"][-1]["metric"] == "within_2"


def test_the_title_of_a_problem_comes_from_titles_yaml(make: Make) -> None:
    made = make({"titles.yaml": "problems/p.yaml: A problem\n"})
    assert made.entry("problems", "problems/p.yaml")["title"] == "A problem"


LABELS = "Detector: [ECAL, Tracker]\nEvents: [Photons]\n"


def test_the_words_of_an_evaluator_come_from_the_file_beside_it(make: Make) -> None:
    made = make({"labels.yaml": LABELS, "evaluators/thing.md": WORDS})
    thing = made.entry("evaluators", "evaluators/thing.py:Thing")
    assert (thing["title"], thing["page"]) == ("A thing", "evaluators/thing.md")
    assert thing["summary"] == "Adds up the energy of all cells."
    assert thing["applies"] == "Any calorimeter,\nat any energy."
    assert made.json["labels"] == ["Detector", "Events"]
    assert thing["labels"] == [  # in the order of labels.yaml
        {"group": "Detector", "labels": ["ECAL"]},
        {"group": "Events", "labels": ["Photons"]},
    ]
    assert thing["collections"][0]["about"] == "The hits"
    assert [each["about"] for each in thing["settings"][:2]] == ["Number of layers", None]
    assert thing["metrics"][0]["about"] == "Mean energy per event"
    assert thing["artifacts"] == [{"name": "table", "about": "All of it"}]
    problem = made.entry("problems", "problems/p.yaml")
    assert problem["bindings"][0]["metrics"][0]["about"] == "Mean energy per event"
    drawn = problem["map"]["study"]["implementations"]["thing"]["description"]
    assert drawn == {
        "title": "A thing",
        "summary": "Adds up the energy of all cells.",
        "metrics": {"energy": "Mean energy per event"},
    }


def test_an_evaluator_without_words_is_listed_by_its_class(make: Make) -> None:
    thing = make().entry("evaluators", "evaluators/thing.py:Thing")
    assert (thing["title"], thing["page"], thing["summary"]) == ("Thing", None, None)
    assert thing["labels"] == [] and thing["required"] is False


def test_words_that_name_what_is_not_there_are_refused(
    make: Make, capsys: pytest.CaptureFixture[str]
) -> None:
    wrong = WORDS.replace("  layers:", "  layer:")
    assert make({"labels.yaml": LABELS, "evaluators/thing.md": wrong}).status == 1
    said = "evaluators/thing.md, line 7: Thing has no setting 'layer'; did you mean 'layers'?"
    assert said in capsys.readouterr().err


@pytest.mark.parametrize("table", ["/not/here/table.txt", "$NOT_SET_HERE/table.txt"])
def test_a_file_that_is_elsewhere_need_not_be_here(make: Make, table: str) -> None:
    given = PROBLEM.replace("{layers: 3}", f"{{layers: 3, table: {table}}}")
    assert make({"problems/p.yaml": given}).status == 0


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
    assert make({"evaluators/thing.md": WORDS, **changes}).status == 1
    assert said in capsys.readouterr().err


def test_a_problem_says_what_it_is_made_of(make: Make) -> None:
    problem = make().entry("problems", "problems/p.yaml")
    assert problem["name"] == "p" and problem["title"] == "How good is it?"
    assert problem["geometry"].endswith("/ALLEGRO_o1_v03.xml")
    geometry = problem["map"]["study"]["problem"]["definition"]["geometry"]
    assert geometry["changes"] == [
        {"title": "Plates", "description": "As many as fit.", "set": {"Planes": "2*Angle"}},
        {"title": "Energy in the absorber", "set": {"Active": "true"}},
    ]
    assert problem["parameters"][0]["default"] == 50
    assert [use["name"] for use in problem["samples"]] == ["low", "high"]
    assert problem["includes"] == ["samples/s.yaml"]
    thing, combined = problem["bindings"]
    assert thing["evaluator"] == "evaluators/thing.py:Thing" and combined["upstream"] == ["thing"]
    assert combined["samples"] == ["low", "high"]


def samples_in(made: Made, problem: str) -> list[dict[str, Any]]:
    """The entries of the samples of ``problem``, in the order it writes them."""
    return [made.entry("samples", use["key"]) for use in made.entry("problems", problem)["samples"]]


SCANS = """
photons:
  title: Photons
  generation:
    particle: gamma
    energy: {values: [1, 45.6, 150], unit: GeV}
    direction: {distribution: uniform, theta: [85, 95], phi: [0, 360], unit: deg}
  simulation: {physics.list: FTFP_BERT}
muons:
  generation:
    particle: mu-
    momentum: {value: 100, unit: GeV}
    vertex: {value: [0, 0, 100], unit: mm}
    direction:
      {distribution: uniform, theta: {values: [[10, 25], [90, 90]]}, phi: [0, 90], unit: deg}
  simulation: {}
many:
  generation:
    particle: {values: [pi-, proton]}
    momentum: {values: [1, 10], unit: GeV}
    direction: {distribution: uniform, theta: [85, 95], phi: [0, 360], unit: deg}
  simulation: {}
"""


def scans(text: str = SCANS) -> str:
    """The problem of the tests with the samples ``text``."""
    inline = "samples:" + text.replace("\n", "\n  ").rstrip() + "\n"
    names = ", ".join(line[:-1] for line in text.splitlines() if line[:1].isalpha())
    problem = PROBLEM.replace("samples: !include samples/s.yaml\n", inline)
    return problem.replace("[low, high]", f"[{names}]")


def test_samples_say_what_is_fired_and_what_varies(make: Make) -> None:
    made = make({"problems/q.yaml": scans()})
    photons, muons, many = samples_in(made, "problems/q.yaml")
    assert (photons["title"], photons["about"]) == ("Photons, 1–150 GeV", "3 energies, θ 85–95°")
    assert muons["title"] == "Muons, 100 GeV"
    assert muons["about"] == "θ 10–25°, 90°, φ 0–90°, vertex (0, 0, 100) mm"
    assert many["title"] == "Negative pions and protons, 1–10 GeV"
    assert many["about"] == "2 particles, 2 momenta, θ 85–95°"
    assert (photons["particles"], many["particles"]) == (["gamma"], ["pi-", "proton"])
    assert photons["settings"][1] == {"name": "energy", "unit": "GeV", "values": [1, 45.6, 150]}
    use = made.entry("problems", "problems/q.yaml")["samples"][0]
    assert use == {
        "key": photons["key"],
        "name": "photons",
        "samples": ["photons_1gev", "photons_45p6gev", "photons_150gev"],
        "physics": "FTFP_BERT",
    }


def test_the_yaml_of_samples_makes_the_same_ones(make: Make) -> None:
    made = make({"problems/q.yaml": scans()})
    entries = samples_in(made, "problems/q.yaml")
    text = "".join(each["yaml"].removeprefix("samples:\n") for each in entries)
    again = scans("\n" + textwrap.dedent(text))
    assert samples_in(make({"problems/q.yaml": again}), "problems/q.yaml") == [
        each | {"added": again_each["added"]}
        for each, again_each in zip(entries, samples_in(made, "problems/q.yaml"), strict=True)
    ]


def test_samples_drawn_otherwise_or_set_by_a_parameter_say_so(make: Make) -> None:
    gun = """
  generation:
    particle: gamma
    energy: {value: 91.18761, unit: GeV}
    direction: {distribution: uniform, theta: [85, 95], phi: [0, 360], unit: deg}
  simulation: {}"""
    flat = gun.replace("uniform", "cos(theta)")
    left = gun.replace("    energy: {value: 91.18761, unit: GeV}\n", "")
    problem = scans(f'\n"no":{gun}\nflat:{flat}\nopen:{left}\n')
    problem = problem.replace("[flat, open]", '["no", flat, open]')
    problem = problem.replace(
        "parameters:",
        "parameters:\n  beam: {type: continuous, unit: GeV, targets: "
        "{generation: {option: energy, samples: [open]}}}",
    )
    made = make({"problems/q.yaml": problem})
    uniform, flat, varied = samples_in(made, "problems/q.yaml")
    assert uniform["title"] == flat["title"] == "Photons, 91.18761 GeV"
    assert (uniform["about"], flat["about"]) == ("θ 85–95°", "θ 85–95°, drawn by cos(theta)")
    assert "  'no':\n" in uniform["yaml"]
    assert (varied["title"], varied["about"]) == (
        "Photons",
        "energy set by a parameter, θ 85–95°",
    )
    assert varied["settings"][-1] == {"name": "energy", "unit": None, "values": []}
    assert "      # energy: set by a parameter of the problem\n" in varied["yaml"]


@pytest.mark.parametrize(("title", "shown"), [("title: Showers", "Showers"), ("", "beam")])
def test_a_scan_of_a_particle_a_parameter_sets_has_its_own_title(
    make: Make, title: str, shown: str
) -> None:
    text = f"""
beam:
  {title}
  generation:
    energy: {{values: [10, 20], unit: GeV}}
    direction: {{distribution: uniform, theta: [85, 95], phi: [0, 360], unit: deg}}
  simulation: {{}}
"""
    problem = scans(text).replace(
        "parameters:",
        "parameters:\n  what: {type: categorical, choices: [gamma, pi0], targets: "
        "{generation: {option: particle, samples: [beam]}}}",
    )
    (beam,) = samples_in(make({"problems/q.yaml": problem}), "problems/q.yaml")
    assert beam["title"] == shown


def test_a_scan_in_another_order_is_the_same_entry(make: Make) -> None:
    turned = SCANS.replace("[1, 45.6, 150]", "[150, 1, 45.6]")
    assert turned != SCANS
    made = make({"problems/q.yaml": scans(), "problems/r.yaml": scans(turned)})
    first, second = (samples_in(made, f"problems/{name}.yaml")[0]["key"] for name in "qr")
    assert first == second


def test_samples_of_several_problems_are_one_entry(make: Make) -> None:
    """Included or written in the problem, under another name and simulated otherwise."""
    inline = SCANS.replace("photons:", "g:").replace("FTFP_BERT", "QGSP_BERT")
    changes = {
        "samples/scans.yaml": SCANS,
        "problems/q.yaml": PROBLEM.replace("s.yaml", "scans.yaml").replace(
            "[low, high]", "[photons, muons, many]"
        ),
        "problems/r.yaml": scans(inline.replace("value: 100,", "value: 100.0,")),
    }
    made = make(changes)
    uses = [made.entry("problems", f"problems/{name}.yaml")["samples"] for name in "qr"]
    assert [use["key"] for use in uses[0]] == [use["key"] for use in uses[1]]
    assert [use[0]["physics"] for use in uses] == ["FTFP_BERT", "QGSP_BERT"]
    keys = [each["key"] for each in made.json["samples"]]
    assert len(keys) == len(set(keys)) == 5  # with low and high of the other problem


def test_the_same_photons_simulated_and_reconstructed_otherwise_are_one_entry() -> None:
    doc: dict[str, Any] = document()
    gun: dict[str, Any] = {"particle": "gamma", "energy": {"value": 10, "unit": "GeV"}}
    angles = {"theta": [85, 95], "phi": [0, 9], "unit": "deg"}
    gun["direction"] = {"distribution": "cos(theta)", **angles}
    light: dict[str, Any] = {"title": "10 GeV γ", "generation": gun, "simulation": {}}
    doc["samples"] = {"light": light}
    (one,), _ = samples_of(parse_problem(doc))
    light["reconstruction"] = {"options": "run.py"}
    next(iter(doc["evaluators"].values()))["stage"] = "reconstruction"
    (other,), _ = samples_of(parse_problem(doc))
    assert one == other  # what follows the simulation is the detector's
    light["generation"] = {"momentum" if key == "energy" else key: gun[key] for key in gun}
    (written,), _ = samples_of(parse_problem(doc))
    assert written["title"] == one["title"]
    assert written["key"] != one["key"]  # its seeds are others, so its events are too
    assert one["title"] == "Photons, 10 GeV"
    assert (
        one["yaml"]
        == """samples:
  light:
    title: 10 GeV γ
    generation:
      particle: gamma
      energy: {value: 10, unit: GeV}
      direction: {distribution: cos(theta), theta: [85, 95], phi: [0, 9], unit: deg}
    simulation: {}
"""
    )


@pytest.mark.parametrize("particles", [["gamma", "pi+"], ["pi+", "gamma"], ["gamma"]])
def test_the_yaml_of_a_scan_with_photons_keeps_its_momentum_and_seeds(particles: list[str]) -> None:
    doc: dict[str, Any] = document()
    angles = {"theta": [85, 95], "phi": [0, 360], "unit": "deg"}
    gun = {
        "particle": {"values": particles},
        "momentum": {"value": 10, "unit": "GeV"},
        "direction": {"distribution": "uniform", **angles},
    }
    doc["samples"] = {"mixed": {"generation": gun, "simulation": {}}}
    spec = parse_problem(doc)
    (entry,), _ = samples_of(spec)
    assert entry["particles"] == particles
    assert {"name": "momentum", "unit": "GeV", "values": [10]} in entry["settings"]
    again = parse_problem(doc | yaml.load(entry["yaml"], Loader=UniqueKeyLoader))
    seeds = [
        [stage_seed(1, sample, "simulation") for sample in each.samples.values()]
        for each in (spec, again)
    ]
    assert seeds[0] == seeds[1]


@pytest.mark.parametrize(
    "stage",
    [
        {"reconstruction": {"files": "events/zbb.root"}},
        {"reconstruction": {"files": ["/data/a.root", "/data/b.root"]}},
        {"simulation": {"files": "/data/zbb_*.root"}},
    ],
)
def test_the_yaml_of_events_that_exist_names_their_files(stage: dict[str, Any]) -> None:
    doc: dict[str, Any] = document()
    ((name, evaluator),) = doc["evaluators"].items()
    evaluator["stage"] = next(iter(stage))
    cut = {"type": "continuous", "default": 1, "targets": {"evaluators": {name: "cut"}}}
    doc |= {"samples": {"zbb": stage}, "parameters": {"cut": cut}}
    spec = parse_problem(doc)
    (entry,), _ = samples_of(spec)
    assert (
        parse_problem(doc | yaml.load(entry["yaml"], Loader=UniqueKeyLoader)).samples
        == spec.samples
    )


def test_one_file_read_as_two_stages_is_two_samples() -> None:
    keys = set()
    for stage in ("simulation", "reconstruction"):
        doc: dict[str, Any] = document()
        ((name, evaluator),) = doc["evaluators"].items()
        evaluator["stage"] = stage
        cut = {"type": "continuous", "default": 1, "targets": {"evaluators": {name: "cut"}}}
        doc |= {
            "samples": {"zbb": {stage: {"files": "/data/zbb.root"}}},
            "parameters": {"cut": cut},
        }
        (entry,), _ = samples_of(parse_problem(doc))
        keys.add(entry["key"])
    assert len(keys) == 2  # each with the YAML of its stage


@pytest.mark.parametrize(
    ("particles", "momenta", "theta", "names"),
    [
        ("gamma", [10], [85, 95], ["10gev"]),
        (["gamma"], [10], [85, 95], ["gamma_10gev"]),
        (["gamma"], [10, 20], [85, 95], ["gamma_10gev", "gamma_20gev"]),
        ("gamma", [10, 20], {"values": [[85, 95]]}, ["10gev_85to95deg", "20gev_85to95deg"]),
    ],
)
def test_the_yaml_of_a_scan_of_one_value_keeps_the_names_of_its_samples(
    particles: Any, momenta: list[float], theta: Any, names: list[str]
) -> None:
    doc: dict[str, Any] = document()
    gun = {
        "particle": particles if isinstance(particles, str) else {"values": particles},
        "momentum": {"values": momenta, "unit": "GeV"},
        "direction": {"distribution": "uniform", "theta": theta, "phi": [0, 360], "unit": "deg"},
    }
    doc["samples"] = {"photons": {"generation": gun, "simulation": {}}}
    spec = parse_problem(doc)
    assert list(spec.samples) == [f"photons_{name}" for name in names]
    (entry,), _ = samples_of(spec)
    again = parse_problem(doc | yaml.load(entry["yaml"], Loader=UniqueKeyLoader))
    assert again.samples == spec.samples and again.scans == spec.scans


def test_the_yaml_of_a_sample_keeps_texts_that_look_like_numbers() -> None:
    doc: dict[str, Any] = document()
    sample = doc["samples"]["gamma"]
    texts = [
        "00089",
        "1e-3",
        "0o17",
        "1_000",
        "yes",
        "null",
        "2026-12-29",
        " a: b #c",
        "...",
        "",
        "a\nb",
    ]
    sample["title"] = "008"
    sample["properties"] = {f"p{i}": text for i, text in enumerate(texts)} | {"n": 1e-3, "on": True}
    spec = parse_problem(doc)
    (entry,), _ = samples_of(spec)
    again = parse_problem(doc | yaml.load(entry["yaml"], Loader=UniqueKeyLoader))
    assert again.samples["gamma"].title == "008"
    assert again.samples["gamma"].properties == spec.samples["gamma"].properties


def test_events_of_a_file_need_not_be_there(make: Make) -> None:
    text = """
zh:
  title: ZH events
  generation: {file: /data/of/another/site/zh.hepmc}
  simulation: {}
"""
    (zh,) = samples_in(make({"problems/q.yaml": scans(text)}), "problems/q.yaml")
    assert (zh["title"], zh["about"]) == ("ZH events", "/data/of/another/site/zh.hepmc")
    assert zh["particles"] == []


def reading(files: str) -> str:
    """The problem of the tests with the events of ``files``, which no parameter may change."""
    problem = scans(f"\nzbb:\n  simulation: {{files: {files}}}\n")
    problem = problem.replace("    settings: {layers: 3}\n", "")
    return problem.replace(
        "type: continuous, unit: deg, default: 50, targets: {geometry: Angle}",
        "type: integer, default: 3, targets: {evaluators: {thing: layers}}",
    )


EVENTS = {f"events/zbb_{i}.root": "events" for i in (1, 2)}


@pytest.mark.parametrize(
    ("files", "kept"),
    [
        ("events/zbb_1.root", ["events/zbb_1.root"]),
        ("events/zbb_*.root", [*EVENTS]),
        ("/not/here/zbb_1.root", []),
        ("/not/here/zbb_*.root", []),
        ("root://nowhere.cern.ch//eos/zbb_1.root", []),  # no server is asked
        ("root://nowhere.cern.ch//eos/zbb_*.root", []),
    ],
)
def test_a_problem_may_read_events_of_its_workspace_or_of_elsewhere(
    make: Make, files: str, kept: list[str]
) -> None:
    made = make({**EVENTS, "problems/q.yaml": reading(files)})
    assert made.status == 0
    named = made.entry("problems", "problems/q.yaml")["files"]
    assert [name for name in named if name.startswith("events/")] == kept


@pytest.mark.parametrize(
    ("files", "message"),
    [
        ("events/zcc_*.root", "events/zcc_*.root is no file of k4OptHub"),
        ("events/zbb_*.root", "git does not track events/zbb_2.root"),
    ],
)
def test_events_of_the_workspace_that_git_does_not_hold_are_refused(
    make: Make, capsys: pytest.CaptureFixture[str], files: str, message: str
) -> None:
    changes = {**EVENTS, "problems/q.yaml": reading(files)}
    assert make(changes, untracked=["events/zbb_2.root"]).status == 1
    assert message in capsys.readouterr().err


def test_the_files_that_included_samples_include_are_among_the_files(
    make: Make, capsys: pytest.CaptureFixture[str]
) -> None:
    changes = {
        "samples/s.yaml": "low: {generation: !include parts/gun.yaml, simulation: {}}\n"
        "high: {generation: !include parts/gun.yaml, simulation: {}}\n",
        "parts/gun.yaml": GUN,
    }
    made = make(changes)
    assert "parts/gun.yaml" in made.json["files"]
    git(made.hub, "rm", "-q", "--cached", "parts/gun.yaml")
    assert Made(made.hub).status == 1
    assert "git does not track parts/gun.yaml" in capsys.readouterr().err


def test_a_problem_and_a_configuration_list_the_files_they_are_made_of(make: Make) -> None:
    study = SCAN.replace("{name: grid}", "{implementation: strategies/mine.py:Mine}")
    study = study.replace("{low: 10, high: 20}", "!include parts/events.yaml")
    changes = {
        "studies/det/s/scan.yaml": study,
        "strategies/mine.py": STRATEGY,
        "parts/events.yaml": "{low: 10, high: 20}\n",
    }
    made = make(changes)
    check, scan = made.entry("studies", "studies/det/s")["configurations"]
    assert check["files"] == ["studies/det/s/check.yaml"]
    assert scan["files"] == ["parts/events.yaml", "strategies/mine.py", "studies/det/s/scan.yaml"]
    problem = made.entry("problems", "problems/p.yaml")
    assert problem["files"] == [
        "evaluators/combined.py", "evaluators/far.py", "evaluators/near.py", "evaluators/thing.py",
        "problems/p.yaml", "samples/s.yaml",
    ]  # fmt: skip
    assert {*scan["files"], *problem["files"]} <= made.json["files"].keys()


def test_an_entry_says_since_when_it_is_there(make: Make, tmp_path: Path) -> None:
    hub = make().hub
    # a copy is new, a file under another name is not
    shutil.copy(hub / "problems" / "p.yaml", hub / "problems" / "copy.yaml")
    git(hub, "add", "problems/copy.yaml")
    git(hub, "commit", "-q", "-m", "a copy", "--no-verify", day="2026-12-10")
    git(hub, "mv", "problems/p.yaml", "problems/named.yaml")
    for path in (hub / "studies" / "det" / "s").glob("*.yaml"):
        path.write_text(path.read_text().replace("problems/p.yaml", "problems/named.yaml"))
    shutil.copy(hub / "studies/det/s/check.yaml", hub / "studies/det/s/again.yaml")
    git(hub, "add", "-A")
    git(hub, "commit", "-q", "-m", "a name", "--no-verify", day="2026-12-20")
    (hub / "problems" / "new.yaml").write_text(scans())
    git(hub, "add", "problems/new.yaml")
    made = Made(hub)
    assert made.entry("problems", "problems/copy.yaml")["added"] == "2026-12-10"
    assert made.entry("problems", "problems/named.yaml")["added"] == "2026-12-05"
    assert made.entry("evaluators", "evaluators/combined.py:Sum")["added"] == "2026-12-05"
    assert made.entry("studies", "studies/det/s")["added"] == "2026-12-05"  # its first study file
    # since the first problem that has them
    assert {each["added"] for each in samples_in(made, "problems/copy.yaml")} == {"2026-12-05"}
    assert {each["added"] for each in samples_in(made, "problems/new.yaml")} == {None}
    shallow = tmp_path / "shallow"
    git(tmp_path, "clone", "-q", "--depth", "1", hub.as_uri(), str(shallow))
    assert open_hub(shallow).added == {}  # nothing, rather than the day of its only commit


def test_a_file_that_takes_the_name_of_another_has_a_date_of_its_own(make: Make) -> None:
    hub = make().hub
    samples, day = hub / "samples", "2026-12-0{}".format

    def record(on: int) -> None:
        git(hub, "add", "-A")
        git(hub, "commit", "-q", "-m", "samples", "--no-verify", day=day(on))

    def added(name: str) -> str | None:
        return open_hub(hub).added.get(f"samples/{name}.yaml")

    (samples / "a.yaml").write_text("a: 1\n" * 9)
    record(6)
    assert added("a") == day(6)
    (samples / "a.yaml").unlink()
    record(7)
    (samples / "a.yaml").write_text("b: 2\n" * 9)
    git(hub, "add", "-A")
    assert added("a") is None  # not committed yet
    record(8)
    assert added("a") == day(8)
    (samples / "a.yaml").rename(samples / "b.yaml")
    record(9)
    assert (added("a"), added("b")) == (None, day(8))


def test_a_study_says_what_it_runs(make: Make) -> None:
    study = make().entry("studies", "studies/det/s")
    assert study["authors"] == ["Ben", "Cleo", "Ada"]
    check, scan = study["configurations"]
    assert scan["note"] == "The scan."
    assert scan["events"] == {"low": 10, "high": 20}
    assert scan["levels"] == [
        {
            "searches": [{"parameter": "angle", "values": [40, 50, 60]}],
            "strategy": "grid",
            "strategyFiles": {},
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
    assert "runs/det/s/scan" in outputs


# --------------------------------------------------------------------------- what cannot be read


@pytest.mark.parametrize(
    ("changes", "said"),
    [
        (
            {"problems/p.yaml": PROBLEM.replace("thing.py:Thing", "gone.py:Thing")},
            ["problems/p.yaml", "evaluators/gone.py does not exist"],
        ),
        (
            {"problems/p.yaml": PROBLEM.replace("thing.py:Thing", "thing.py:Gone")},
            ["problems/p.yaml", "thing.py does not define the class Gone"],
        ),
        (
            {"studies/det/s/scan.yaml": SCAN.replace("problems/p.yaml", "problems/q.yaml")},
            ["studies/det/s/scan.yaml", "problems/q.yaml"],
        ),
        ({"studies/top.yaml": SCAN}, ["studies/top.yaml", "a directory of its own"]),
        (
            {
                "elsewhere/p.yaml": PROBLEM,
                "studies/det/s/scan.yaml": SCAN.replace("problems/p.yaml", "elsewhere/p.yaml"),
            },
            ["studies/det/s/scan.yaml", "elsewhere/p.yaml", "in problems/"],
        ),
        ({"titles.yaml": "a: [b"}, ["titles.yaml"]),
        ({"titles.yaml": "problems/p.yaml: 3"}, ["titles.yaml", "its title"]),
        ({"labels.yaml": "a: [b"}, ["labels.yaml"]),
        ({"studies/det/s/README.md": "---\n- a\n---\n# S\n"}, ["det/s/README.md", "topics"]),
        ({"studies/det/s/README.md": "---\na: [b\n---\n# S\n"}, ["det/s/README.md"]),
        ({"samples/s.yaml": "[1, 2]"}, ["problems/p.yaml", "samples"]),
        (
            {"samples/s.yaml": SAMPLES.replace("{value: 1, unit: GeV}", "{value: ten}")},
            ["problems/p.yaml", "samples.low.generation.energy"],
        ),
        (
            {"problems/q.yaml": scans(SCANS.replace("FTFP_BERT", "false"))},
            ["problems/q.yaml", "samples.photons", "physics.list: must be the name of a physics"],
        ),
        *(
            (
                {
                    "evaluators/thing.py": EVALUATOR.replace(
                        "window: float = 2.0", f"window: float = {default}"
                    )
                },
                ["evaluators/thing.py", said],
            )
            for default, said in (
                ("float('nan')", "Thing.window must be a number, got nan"),
                ("[1, 2]", "write a tuple"),
                ("(1, 2)", "Thing.window must be a number, got (1, 2)"),
            )
        ),
        # what the problem and the study give an evaluator, as a session checks it
        (
            {"problems/p.yaml": PROBLEM.replace("{layers: 3}", "{}")},
            ["problems/p.yaml", "'thing'", "layers must be given"],
        ),
        (
            {"problems/p.yaml": PROBLEM.replace("layers: 3", "layers: 3, wide: 1")},
            ["has no setting 'wide'"],
        ),
        (
            {
                "problems/p.yaml": PROBLEM.replace(
                    "settings: {layers", "collections: {hit: A}\n    settings: {layers"
                )
            },
            ["problems/p.yaml", "'thing'", "unknown ['hit']"],
        ),
        (
            {
                "evaluators/thing.py": EVALUATOR.replace(
                    "window: float = 2.0", "window: float = Setting(2.0, max=55)"
                ),
                "problems/p.yaml": PROBLEM.replace(
                    "targets: {geometry: Angle}",
                    "targets: {geometry: Angle, evaluators: {thing: window}}",
                ).replace("unit: deg, default", "default"),
            },
            ["det/s/scan.yaml", "parameters.angle: the study tries 60", "'thing'"],
        ),
        (
            {"studies/det/s/scan.yaml": SCAN.replace("metric: sum", "metric: smu")},
            ["det/s/scan.yaml", "does not measure smu"],
        ),
        (
            {
                "problems/p.yaml": PROBLEM.replace(
                    "    implementation: evaluators/thing.py:Thing\n", ""
                )
            },
            ["problems/p.yaml", "thing: say which class measures it"],
        ),
        (
            {"problems/p.yaml": PROBLEM.replace("{layers: 3}", "{layers: 3, table: none.txt}")},
            ["problems/p.yaml", "evaluators.thing.settings.table is no file of k4OptHub"],
        ),
        (
            {"problems/p.yaml": PROBLEM.replace("{layers: 3}", "{layers: 3, table: 5}")},
            ["problems/p.yaml", "table must be a path, got 5"],
        ),
        ({"problems/p.yaml": PROBLEM + "unheard_of: 1\n"}, ["problems/p.yaml", "unheard_of"]),
        ({"studies/det/s/scan.yaml": SCAN + "unheard_of: 1\n"}, ["det/s/scan.yaml", "unheard_of"]),
        ({"samples/s.yaml": SAMPLES + "low: {}\n"}, ["samples/s.yaml", "low"]),
        (
            {"evaluators/thing.py": "import gone_for_good\n" + EVALUATOR},
            ["evaluators/thing.py", "gone_for_good"],
        ),
    ],
)
def test_what_no_catalog_can_be_made_from_fails_and_names_the_file(
    make: Make, capsys: pytest.CaptureFixture[str], changes: dict[str, str], said: list[str]
) -> None:
    made = make(changes)
    error = capsys.readouterr().err
    assert made.status == 1
    assert not made.output.exists()
    for each in said:
        assert each in error


def test_only_what_git_tracks_is_read(make: Make, capsys: pytest.CaptureFixture[str]) -> None:
    hub = make().hub
    (hub / "problems" / "draft.yaml").write_text("not: ready\n")
    made = Made(hub)
    assert [p["key"] for p in made.json["problems"]] == ["problems/p.yaml"]
    assert made.json["hub"]["modified"] is False
    assert "problems/draft.yaml" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("path", "text", "use"),
    [
        ("evaluators/later.py", "", ("evaluators/thing.py", "import near", "import later")),
        ("samples/late.yaml", SAMPLES, ("problems/p.yaml", "samples/s.yaml", "samples/late.yaml")),
        ("data/late.txt", "1",
         ("problems/p.yaml", "{layers: 3}", "{layers: 3, table: data/late.txt}")),
        ("evaluators/late.py", EVALUATOR,
         ("problems/p.yaml", "evaluators/thing.py", "evaluators/late.py")),
        ("strategies/late.py", STRATEGY,
         ("studies/det/s/scan.yaml", "{name: grid}", "{implementation: strategies/late.py:Mine}")),
    ],
    ids=["helper", "included samples", "data", "evaluator", "strategy"],
)  # fmt: skip
def test_a_file_that_is_used_but_not_tracked_is_refused(
    make: Make, capsys: pytest.CaptureFixture[str], path: str, text: str, use: tuple[str, str, str]
) -> None:
    """The catalog names a commit, which must hold everything it is made from."""
    user, old, new = use
    hub = make({user: FILES[user].replace(old, new, 1), path: text}, untracked=[path]).hub
    error = capsys.readouterr().err
    assert Made(hub).status == 1
    assert path in error and "git does not track" in error and "git add" in error


def test_a_strategy_of_ones_own_is_among_the_files(make: Make) -> None:
    study = SCAN.replace("{name: grid}", "{implementation: strategies/mine.py:Mine}")
    made = make({"studies/det/s/scan.yaml": study, "strategies/mine.py": STRATEGY})
    assert made.json["files"]["strategies/mine.py"]["text"] == STRATEGY


def test_a_level_says_which_files_the_settings_of_its_strategy_name(
    make: Make, tmp_path: Path
) -> None:
    (outside := tmp_path / "outside.csv").write_text("1\n")
    settings = f"{{table: strategies/../parts/table.csv, other: {outside}, scale: 2}}"
    study = SCAN.replace(
        "{name: grid}", f"{{implementation: strategies/mine.py:Mine, settings: {settings}}}"
    )
    code = STRATEGY.replace(
        "class Mine:\n",
        'class Mine:\n    files = ("table", "other")\n'
        "    def __init__(self, space, *, seed, trials, table, other, scale): ...\n",
    )
    made = make({
        "studies/det/s/scan.yaml": study, "strategies/mine.py": code, "parts/table.csv": "1\n",
    })  # fmt: skip
    (_, scan) = made.entry("studies", "studies/det/s")["configurations"]
    assert scan["levels"][0]["strategyFiles"] == {"table": "parts/table.csv", "other": None}
    assert "parts/table.csv" in scan["files"]


def test_a_link_to_a_directory_in_a_directory_a_problem_names_is_refused(tmp_path: Path) -> None:
    (tmp_path / "steering" / "sub").mkdir(parents=True)
    (tmp_path / "steering" / "a.py").write_text("a = 1\n")
    (tmp_path / "steering" / "sub" / "b.py").write_text("b = 1\n")
    (tmp_path / "elsewhere").mkdir()
    tracked = frozenset({"steering/a.py", "steering/sub/b.py", "steering/link"})
    hub = Hub(tmp_path, "0" * 40, False, tracked)
    assert hub.part(tmp_path / "steering", "p") == ["steering/a.py", "steering/sub/b.py"]
    (tmp_path / "steering" / "link").symlink_to(tmp_path / "elsewhere")
    for named in ("steering", "steering/link"):
        with pytest.raises(HubError, match="steering/link is a link to a directory"):
            hub.part(tmp_path / named, "p")


def test_what_is_left_out_is_said_also_when_the_export_fails(
    make: Make, capsys: pytest.CaptureFixture[str]
) -> None:
    changes = {
        "studies/README.md": "# Studies\n",
        "studies/det/s/other.yml": "",
        "titles.yaml": "problems/gone.yaml: Gone\n",
    }
    made = make(changes)
    said = capsys.readouterr().err
    assert [study["key"] for study in made.json["studies"]] == ["studies/det/s"]
    assert "studies/README.md is left out" in said and "studies/det/s/other.yml" in said
    assert "problems/gone.yaml is no problem" in said
    (made.hub / "problems" / "p.yaml").write_text("not: a problem\n")
    assert Made(made.hub).status == 1
    assert "studies/det/s/other.yml" in capsys.readouterr().err


def test_changes_that_are_not_committed_are_said(
    make: Make, capsys: pytest.CaptureFixture[str]
) -> None:
    hub = make().hub
    (hub / "samples" / "s.yaml").write_text(SAMPLES + "# more\n")
    assert Made(hub).json["hub"]["modified"] is True
    assert "has changes that are not in" in capsys.readouterr().err


def test_a_directory_without_git_is_refused(make: Make, capsys: pytest.CaptureFixture[str]) -> None:
    hub = make().hub
    shutil.rmtree(hub / ".git")
    assert Made(hub).status == 1
    assert "is no git checkout" in capsys.readouterr().err


def test_another_directory_is_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["hub", "export", str(tmp_path)]) == 1
    assert "is no k4OptHub checkout" in capsys.readouterr().err


# -------------------------------------------------------------------------------------------- CLD


def export_cld(directory: Path, only: Mapping[str, Sequence[str]] | None = None) -> Made:
    """examples/workspace as if it were a k4OptHub, with ``only`` these files of a directory."""
    hub = directory / "cld"
    shutil.copytree(ROOT / "examples" / "workspace", hub, ignore=shutil.ignore_patterns("runs"))
    for kind, names in (only or {}).items():
        assert not set(names) - {file.stem for file in (hub / kind).iterdir()}
        for file in (hub / kind).iterdir():
            if file.stem not in names:
                file.unlink()
    (hub / "studies").rename(hub / "cld")
    (hub / "studies").mkdir()
    (hub / "cld").rename(hub / "studies" / "cld")
    (hub / "studies" / "cld" / "README.md").write_text("# CLD\n")
    commit(hub)
    made = Made(hub)
    assert made.status == 0
    return made


@pytest.fixture(scope="module")
def cld(tmp_path_factory: pytest.TempPathFactory) -> Made:
    return export_cld(tmp_path_factory.mktemp("of"))


def test_every_problem_and_study_of_the_examples_is_read(cld: Made) -> None:
    (study,) = cld.json["studies"]
    nested = next(c for c in study["configurations"] if c["name"] == "cld-pi0-nested")
    assert [level["trials"] for level in nested["levels"]] == [8, 5]
    own = next(c for c in study["configurations"] if c["name"] == "cld-ecal-random-search")
    assert own["levels"][0]["strategy"] == "strategies/random_search.py:RandomSearch"


def test_a_problem_joined_from_fragments_that_names_its_bindings_itself(cld: Made) -> None:
    problem = cld.entry("problems", "problems/cld-pi0.yaml")
    assert problem["includes"] == [
        "parameters/cld/geometry.yaml",
        "parameters/cld/pandora.yaml",
        "samples/pi0.yaml",
    ]
    assert all("text" in cld.json["files"][path] for path in problem["includes"])
    assert [(b["binding"], b["evaluator"]) for b in problem["bindings"]] == [
        ("pi0", "evaluators/pfo_pi0.py:PfoPi0"),
        ("readout", "evaluators/ecal_channels.py:EcalChannels"),
    ]
    cell_size, threshold = problem["parameters"]
    assert cell_size["default"] == {"from": "geometry"}  # never a number that was guessed
    assert threshold["default"] == 0.5
    assert (
        cld.entry("evaluators", "evaluators/pfo_pi0.py:PfoPi0")["applies"] is None
    )  # its page does not say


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
    thing = made.entry("evaluators", "evaluators/thing.py:Thing")["map"]["study"]
    assert list(thing["problem"]["definition"]["evaluators"]) == ["thing"]
    total = made.entry("evaluators", "evaluators/combined.py:Sum")["map"]["study"]["problem"][
        "definition"
    ]
    assert sorted(total["evaluators"]) == ["Sum", "thing"]
    assert [s["title"] for s in total["samples"].values()] == ["Your samples"]


@pytest.mark.parametrize(
    ("role", "writer"),
    [
        ('metrics={"energy": "GeV"}', "evaluators/thing.py:Thing"),
        ('metrics={"energy": "MeV"}', None),
        ('metrics={"depth": "mm"}', "evaluators/zz.py:Thing"),
        ('metrics={"depth": "mm"}, artifacts=("table",)', "evaluators/zz.py:Thing"),
        ('metrics={"nothing": "1"}, artifacts=("table",)', None),
    ],
)
def test_an_evaluator_is_shown_with_one_that_has_what_it_reads(
    make: Make, role: str, writer: str | None
) -> None:
    energy = '"energy": "GeV"'
    other = EVALUATOR.replace(energy, '"depth": "mm"')
    combined = COMBINED.replace('artifacts=("table",)', role)
    problem = PROBLEM.split("  sum:\n")[0]
    study = SCAN.replace(
        "evaluator: sum, metric: sum",
        "evaluator: thing, sample: low, metric: energy",
    )
    made = make(
        {
            "evaluators/combined.py": combined,
            "evaluators/zz.py": other,
            "problems/p.yaml": problem,
            "studies/det/s/scan.yaml": study,
        }
    )
    found = made.entry("evaluators", "evaluators/combined.py:Sum")
    assert [each["evaluator"] for each in found["roles"]] == [writer]
    drawn = found["map"]
    if writer is None:
        assert drawn is None
    else:
        shown = drawn["study"]["problem"]["definition"]["evaluators"]
        assert sorted(shown) == sorted(["Sum", made.entry("evaluators", writer)["name"]])


MERIT = '''"""A merit."""

from k4opt.evaluation import Evaluator, Events, Results


class Merit(Evaluator):
    points = Events("simulation")
    of = Results(metrics={"sum": "GeV"})
    metrics = {"sum": "1"}

    def evaluate(self):
        return {}
'''


def test_an_evaluator_is_shown_with_all_that_one_of_the_candidate_reads(make: Make) -> None:
    made = make({"evaluators/merit.py": MERIT})
    found = made.entry("evaluators", "evaluators/merit.py:Merit")
    # it measures a sum too, and is not what it reads
    assert [each["evaluator"] for each in found["roles"]] == [None, "evaluators/combined.py:Sum"]
    drawn = found["map"]["study"]["problem"]["definition"]
    assert sorted(drawn["evaluators"]) == ["Sum", "merit", "thing"]
    assert drawn["evaluators"]["merit"]["inputs"]["of"] == [{"evaluator": "Sum"}]
    # each role called points has samples of its own
    assert len(drawn["samples"]) == 2


@pytest.mark.parametrize("name", ["merit", "spare", "Spare"])
def test_a_map_of_what_reads_no_sample_shows_none(make: Make, name: str) -> None:
    merit = MERIT.replace('    points = Events("simulation")\n', "").replace("sum", "cells")
    merit = merit.replace("GeV", "1")
    made = make({f"evaluators/{name}.py": merit})  # Other counts cells, and reads nothing
    drawn = made.entry("evaluators", f"evaluators/{name}.py:Merit")["map"]
    definition = drawn["study"]["problem"]["definition"]
    assert sorted(definition["evaluators"]) == ["Other", name]
    assert definition["samples"] == {}
    assert not [node for node in drawn["map"]["nodes"] if node.get("sample")]


def test_a_role_may_be_called_as_the_sample_that_is_taken_out(make: Make) -> None:
    made = make({"evaluators/merit.py": MERIT.replace("points =", "spare =")})
    drawn = made.entry("evaluators", "evaluators/merit.py:Merit")["map"]["study"]["problem"][
        "definition"
    ]
    assert sorted(s["title"] for s in drawn["samples"].values()) == [
        "Your samples",
        "Your spare sample",
    ]


def test_evaluators_that_would_read_each_other_have_no_map(make: Make) -> None:
    other = MERIT.replace('metrics={"sum": "GeV"}', 'metrics={"x": "1"}')
    merit = MERIT.replace('metrics = {"sum": "1"}', 'metrics = {"x": "1"}').replace(
        'metrics={"sum": "GeV"}', 'metrics={"y": "1"}'
    )
    other = other.replace('metrics = {"sum": "1"}', 'metrics = {"y": "1"}')
    made = make({"evaluators/merit.py": merit, "evaluators/back.py": other})
    assert (
        made.entry("evaluators", "evaluators/merit.py:Merit")["roles"][1]["evaluator"]
        == "evaluators/back.py:Merit"
    )
    assert made.entry("evaluators", "evaluators/merit.py:Merit")["map"] is None


def test_which_of_two_evaluators_is_meant_is_not_guessed(make: Make) -> None:
    made = make({"evaluators/zz.py": EVALUATOR})
    (role,) = made.entry("evaluators", "evaluators/combined.py:Sum")["roles"]
    assert role["evaluator"] is None


def test_each_evaluator_has_a_name_that_a_problem_can_use(make: Make) -> None:
    one = (
        "\n\nclass {}(Evaluator):\n    metrics = {{'a': '1'}}\n\n"
        "    def evaluate(self):\n        return {{'a': 1}}\n"
    )
    files = {
        "photon.py": ("Photon",),
        "a/ecal.py": ("Resolution", "Width"),
        "a/hcal.py": ("Resolution", "Width", "Depth"),
        "a/pion.py": ("Pion",),
        "a/shower.py": ("Core",),
        "b/more.py": ("Shower", "Further"),  # a problem holds no names that differ in case alone
        "b/pion.py": ("Pion",),
        "simulation.py": ("Cells",),  # what a problem calls one of its steps
        "_shared.py": ("Shared",),
    }
    head = "from k4opt.evaluation import Evaluator\n"
    made = make(
        {
            f"evaluators/{path}": head + "".join(one.format(name) for name in names)
            for path, names in files.items()
        }
    )
    names = {
        each["key"].removeprefix("evaluators/"): each["name"] for each in made.json["evaluators"]
    }
    assert {key: name for key, name in names.items() if key.partition(":")[0] in files} == {
        "photon.py:Photon": "photon",
        "a/ecal.py:Resolution": "ecal.Resolution",
        "a/ecal.py:Width": "ecal.Width",
        "a/hcal.py:Resolution": "hcal.Resolution",
        "a/hcal.py:Width": "hcal.Width",
        "a/hcal.py:Depth": "Depth",
        "a/pion.py:Pion": "evaluators.a.pion.Pion",
        "b/pion.py:Pion": "evaluators.b.pion.Pion",
        "a/shower.py:Core": "Core",
        "b/more.py:Shower": "more.Shower",
        "b/more.py:Further": "Further",
        "simulation.py:Cells": "Cells",
        "_shared.py:Shared": "Shared",
    }
    assert all(each["map"] for each in made.json["evaluators"])


def test_a_class_that_cannot_be_an_evaluator_yet_is_no_entry(make: Make) -> None:
    base = (
        "from abc import ABC, abstractmethod\n\nfrom k4opt.evaluation import Evaluator\n\n\n"
        "class Selected(Evaluator, ABC):\n    metrics = {'a': '1'}\n\n    @abstractmethod\n"
        "    def select(self): ...\n\n"
        "    def evaluate(self):\n        return {'a': self.select()}\n"
        "\n\nclass All(Selected):\n    def select(self):\n        return 1\n"
    )
    made = make({"evaluators/selected.py": base})
    keys = [each["key"] for each in made.json["evaluators"] if "selected.py" in each["key"]]
    assert keys == ["evaluators/selected.py:All"]


def test_an_evaluator_of_a_stage_no_problem_has_is_refused(
    make: Make, capsys: pytest.CaptureFixture[str]
) -> None:
    changed = EVALUATOR.replace('"simulation"', '"geometry"')
    assert make({"evaluators/zz.py": changed}).status == 1
    assert "reads the stage 'geometry', which no problem has" in capsys.readouterr().err


def test_a_role_of_a_stage_no_problem_has_is_refused(
    make: Make, capsys: pytest.CaptureFixture[str]
) -> None:
    combined = (
        "from k4opt.evaluation import Evaluator, Events, Results\n\n\n"
        "class Both(Evaluator):\n"
        '    signal = Events("geometry")\n    of = Results()\n\n'
        "    def evaluate(self):\n"
        "        return {}\n"
    )
    assert make({"evaluators/zz.py": combined}).status == 1
    assert "Both reads the stage 'geometry', which no problem has" in capsys.readouterr().err


def as_text(value: Any, indent: str = "") -> str:
    """``value`` as JSON, with what is short on one line."""
    line = json.dumps(value, ensure_ascii=False)
    if len(indent + line) <= 100 or not isinstance(value, dict | list):
        return line
    inner = indent + " "
    if isinstance(value, dict):
        parts = [f"{json.dumps(key)}: {as_text(each, inner)}" for key, each in value.items()]
    else:
        parts = [as_text(each, inner) for each in value]
    opened, closed = "{}" if isinstance(value, dict) else "[]"
    return f"{opened}\n{inner}" + f",\n{inner}".join(parts) + f"\n{indent}{closed}"


def test_studio_is_tested_with_what_the_command_writes(tmp_path: Path) -> None:
    """studio/tests/hub.json, of a few studies and problems that differ in kind; after a change that
    is meant: K4OPT_WRITE_STUDIO=1 python -m pytest tests/unit/hub/test_export.py"""
    few = export_cld(
        tmp_path,
        {
            "studies": ["quickstart", "cld-pi0-nested", "hottest-cell-check"],
            "problems": [
                "cld-ecal-granularity",
                "cld-ecal-hottest-cell",
                "cld-ecal-pi0-rejection",
                "cld-pi0",
            ],
        },
    )
    revision = few.json["hub"]["revision"]
    text = as_text(few.json).replace(revision, "0" * 40) + "\n"
    if os.environ.get("K4OPT_WRITE_STUDIO"):
        STUDIO.write_text(text)
    assert STUDIO.read_text() == text
