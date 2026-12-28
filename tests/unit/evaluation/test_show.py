"""``k4opt evaluator show``: what an evaluator offers, for reading and as JSON."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from k4opt.cli import main
from k4opt.evaluation import Description, Evaluator, define

EVALUATOR = """from pathlib import Path

from k4opt.evaluation import Collection, Evaluator, Events, Geometry, Setting


class Width(Evaluator):
    required = True
    compact = Geometry()
    events = Events("simulation", hits=Collection("SimCalorimeterHit", default="Hits"))
    window: float = Setting(2.0, unit="mm", above=0, max=1234567)
    table: Path | None = None
    layers: int
    metrics = {"width": "mm"}
    artifacts = ("histogram",)

    def extra_metrics(self):
        return {f"layer_{i}": "GeV" for i in range(self.layers)}

    def evaluate(self): ...
"""
WORDS = """---
title: Shower width
inputs: {events: Single photons}
collections: {hits: Hits of the calorimeter}
settings: {window: Largest distance from the axis}
metrics: {width: Mean width, layer_*: Energy in this layer}
diagnostics: {lost: Energy outside}
---
The width of a shower.

## Applicability

Any calorimeter:

- with cells
"""


@pytest.fixture
def show(tmp_path: Path, capsys: pytest.CaptureFixture[str]):  # type: ignore[no-untyped-def]
    """The output and the warnings of the command, for an evaluator with the ``words`` beside it."""

    def run(words: str | None, *options: str) -> tuple[str, str]:
        (tmp_path / "width.py").write_text(EVALUATOR)
        if words is not None:
            (tmp_path / "width.md").write_text(words)
        assert main(["evaluator", "show", f"{tmp_path}/width.py:Width", *options]) == 0
        shown = capsys.readouterr()
        return shown.out, shown.err

    return run


def test_what_it_reads_and_measures_is_shown_with_its_words(show) -> None:  # type: ignore[no-untyped-def]
    out, err = show(WORDS)
    assert err == ""
    assert (
        out
        == """Shower width
The width of a shower.
A problem should say required: true for it.

Reads
  compact    the candidate's geometry
  events     simulation of one sample
             Single photons
  hits       collection of SimCalorimeterHit in events, Hits unless named
             Hits of the calorimeter

Settings
  window     float in mm, at most 1234567, above 0, default 2.0
             Largest distance from the axis
  table      Path | None, default null
  layers     int, required

Measures
  width      [mm]
             Mean width
  layer_*    named by its settings
             Energy in this layer

Diagnostics
  lost       Energy outside

Artifacts
  histogram

Applicability
  Any calorimeter:

  - with cells
"""
    )


def test_an_evaluator_without_words_is_shown_by_its_names(show) -> None:  # type: ignore[no-untyped-def]
    out, _ = show(None)
    assert out.startswith("Width\n")
    assert "  ...        and more, named by its settings\n" in out


def test_as_json_it_is_what_the_hub_holds(show) -> None:  # type: ignore[no-untyped-def]
    found = json.loads(show(WORDS, "--json")[0])
    assert (found["class"], found["title"]) == ("Width", "Shower width")
    assert found["given"] == [
        {"name": "compact", "stage": None, "about": None},
        {"name": "events", "stage": "simulation", "about": "Single photons"},
    ]
    assert [(each["name"], each["input"]) for each in found["collections"]] == [("hits", "events")]
    (window, table, layers) = found["settings"]
    assert window == {
        "name": "window",
        "type": "float",
        "unit": "mm",
        "limits": {"max": 1234567, "above": 0},
        "required": False,
        "about": "Largest distance from the axis",
        "default": 2.0,
    }
    assert table["default"] is None and "default" not in layers
    assert found["metrics"] == [{"name": "width", "unit": "mm", "about": "Mean width"}]
    assert found["metricPatterns"] == [{"name": "layer_*", "about": "Energy in this layer"}]
    assert found["diagnostics"] == [{"name": "lost", "about": "Energy outside"}]


def test_a_line_for_several_declared_metrics_is_no_further_one() -> None:
    class Widths(Evaluator):
        metrics = {"width_barrel": "mm", "width_endcap": "mm"}

        def evaluate(self): ...  # type: ignore[no-untyped-def]

    lines = {"metrics": {"width_*": "Width of the shower"}}
    found = define(Widths, Description(Path("widths.md"), said=lines))
    assert [each["about"] for each in found["metrics"]] == ["Width of the shower"] * 2
    assert found["metricPatterns"] == []


def test_what_a_file_prints_as_it_is_loaded_is_not_in_the_output(tmp_path: Path) -> None:
    noise = "import ctypes, os\nprint('python')\nos.system('echo program')\n"
    noise += "ctypes.CDLL(None).printf(b'library\\n')\n"
    (tmp_path / "width.py").write_text(noise + EVALUATOR)
    command = [sys.executable, "-m", "k4opt", "evaluator", "show", f"{tmp_path}/width.py:Width"]
    shown = subprocess.run([*command, "--json"], capture_output=True, text=True, check=True)
    assert json.loads(shown.stdout)["class"] == "Width"
    assert sorted(shown.stderr.split()) == ["library", "program", "python"]


def test_a_name_the_evaluator_does_not_have_is_warned_of(show) -> None:  # type: ignore[no-untyped-def]
    _, err = show(WORDS.replace("window:", "widow:"))
    assert "width.md, line 5: Width has no setting 'widow'; did you mean 'window'?" in err


def test_an_evaluator_whose_words_cannot_be_read_is_shown_without_them(show) -> None:  # type: ignore[no-untyped-def]
    out, err = show("---\ntitle: a: b\n---\n")
    assert out.startswith("Width\n") and "width.md, line 2" in err
