"""The Markdown file beside an evaluator: what it says, and what it says wrongly."""

from __future__ import annotations

from pathlib import Path

import pytest

from k4opt.evaluation import DescriptionError, description_of, load_evaluator

CLASS = """from k4opt.evaluation import Evaluator, Events, Setting


class _Base(Evaluator):
    version = "1"
    bootstrap: int = 200


class Resolution(_Base):
    name = "demo.resolution"
    energies = Events("simulation", many=True, hits="SimCalorimeterHit")
    metrics = {"constant_term": "%"}

    def extra_metrics(self):
        return {"resolution_at_10gev": "%"}

    def evaluate(self):
        return {}
"""

WORDS = """---
title: Energy resolution
labels: {Detector: [ECAL, HCAL]}
inputs: {energies: "One particle, at several energies"}
collections:
  hits: Hits
settings:
  bootstrap: Number of
    resamplings
metrics:
  constant_term: c in σ/E = √(a²/E + c²)
  resolution_at_*: σ/E at this energy
  resolution_at_10*: At 10 or 100 GeV
diagnostics:
  response_*: Mean response
---
# Energy resolution

Half of the events calibrate,
the others are measured.

More.

## Applicability

Sampling calorimeters.

- of any kind

## Method

    ## not a heading
"""

FILES = iter(range(1000))


def write(tmp_path: Path, words: str, text: str = CLASS) -> str:
    """An evaluator file of its own with ``words`` beside it; the class as a problem names it."""
    file = tmp_path / f"made_{next(FILES)}.py"
    file.write_text(text)
    file.with_suffix(".md").write_text(words, encoding="utf-8")
    return f"{file}:Resolution"


def test_the_words_of_an_evaluator_are_read(tmp_path: Path) -> None:
    cls = load_evaluator(write(tmp_path, WORDS))
    words = description_of(cls)
    assert words is not None and words.mistakes(cls) == []
    assert (words.title, dict(words.labels)) == (
        "Energy resolution",
        {"Detector": ("ECAL", "HCAL")},
    )
    assert words.summary == "Half of the events calibrate, the others are measured."
    assert words.applicability == "Sampling calorimeters.\n\n- of any kind"
    assert words.of("inputs", "energies") == "One particle, at several energies"
    assert words.of("settings", "bootstrap") == "Number of resamplings"
    assert words.of("metrics", "resolution_at_50gev") == "σ/E at this energy"
    assert words.of("metrics", "resolution_at_100gev") == "At 10 or 100 GeV"  # the longest
    assert words.of("diagnostics", "response_10gev") == "Mean response"
    assert words.of("metrics", "other") is None


@pytest.mark.parametrize(
    "words", ["", "---\n---\n", "---\nmetrics: null\n---\n", "## Method\n\nAdds up.\n"]
)
def test_every_part_may_be_left_out(tmp_path: Path, words: str) -> None:
    found = description_of(load_evaluator(write(tmp_path, words)))
    assert found is not None
    assert (found.title, found.summary, found.applicability) == (None, None, None)


@pytest.mark.parametrize("before", ["\ufeff", "\n \n"])
def test_what_an_editor_leaves_before_the_front_matter_does_not_hide_it(
    tmp_path: Path, before: str
) -> None:
    cls = load_evaluator(write(tmp_path, before + WORDS.replace("  hits:", "  x:")))
    words = description_of(cls)
    assert words is not None and words.title == "Energy resolution"
    (mistake,) = words.mistakes(cls)
    assert f"line {6 + before.count(chr(10))}: Resolution has no collection 'x'" in mistake


def test_headings_are_no_part_of_the_texts(tmp_path: Path) -> None:
    applies = "Any.\n```\n# a: 1\n```\n````\n```\n## b\n```\n# c\n````\n"
    applies += "~~~\n~~~ x\n# y\n~~~\n- d\n  ```\n# e\n  ```"
    first = "Half of the events.\n```\n# b\n```"
    text = f"# Energy\n{first}\n\n## Applicability\n{applies}\n\n# Method\nLong.\n"
    words = description_of(load_evaluator(write(tmp_path, text)))
    assert words is not None
    assert (words.summary, words.applicability) == ("Half of the events. ``` # b ```", applies)


def test_a_pattern_also_covers_names_the_class_lists(tmp_path: Path) -> None:
    cls = load_evaluator(write(tmp_path, "---\ncollections: {hi*: Hits}\n---\n"))
    words = description_of(cls)
    assert words is not None and words.mistakes(cls) == []


def test_a_file_describes_the_only_evaluator_beside_it(tmp_path: Path) -> None:
    other = CLASS + "\n\nclass Other(Resolution):\n    pass\n"
    with pytest.raises(DescriptionError, match=r"not used: .* evaluators \(Resolution, Other\)"):
        description_of(load_evaluator(write(tmp_path, WORDS, other)))
    alias = CLASS + "\n\nOld = Resolution\n"
    assert description_of(load_evaluator(write(tmp_path, WORDS, alias))) is not None
    base = CLASS.replace("_Base", "Base")  # which has no evaluate() of its own
    assert description_of(load_evaluator(write(tmp_path, WORDS, base))) is not None
    alone = write(tmp_path, WORDS)
    Path(alone.partition(":")[0]).with_suffix(".md").unlink()
    assert description_of(load_evaluator(alone)) is None


@pytest.mark.parametrize(
    ("written", "instead", "said"),
    [
        (
            "  bootstrap:",
            "  n_bootstrap:",
            "line 8: Resolution has no setting 'n_bootstrap'; did",
        ),
        ("  constant_term:", "  x:", "line 11: Resolution has no metric 'x'; end a name that"),
        ("  hits:", "  x*:", "line 6: Resolution has no collection 'x*'"),
        ("energies:", "energy:", "line 4: Resolution has no input 'energy'; did you mean"),
    ],
)
def test_a_name_the_class_does_not_have_is_a_mistake(
    tmp_path: Path, written: str, instead: str, said: str
) -> None:
    cls = load_evaluator(write(tmp_path, WORDS.replace(written, instead, 1)))
    words = description_of(cls)
    assert words is not None
    (mistake,) = words.mistakes(cls)
    assert f"{words.path.name}, {said}" in mistake


@pytest.mark.parametrize(
    ("written", "instead", "said"),
    [
        ("title:", "titles:", "line 2: 'titles' is none of title, labels, inputs"),
        ("title: Energy resolution", "title: [a]", "line 2: title must be a text"),
        ("title: Energy resolution", "title: null", "line 2: title must be a text"),
        ("[ECAL, HCAL]", "ECAL", r"line 3: labels.Detector must be a list, such as \[ECAL\]"),
        ("  hits: Hits", "  hits:", "line 6: collections.hits must be a text"),
        ("  hits: Hits", "  - hits", "line 6: collections must be a mapping"),
        ("  resolution_at_*:", "  constant_term:", "line 12: 'constant_term' is there twice"),
        ("title: Energy", "title: Energy: ", "line 2: mapping values are not .* in quotes"),
        ("---\n#", "#", "line 1: a second line --- must end what this starts"),
    ],
)
def test_words_that_cannot_be_read_say_where(
    tmp_path: Path, written: str, instead: str, said: str
) -> None:
    cls = load_evaluator(write(tmp_path, WORDS.replace(written, instead, 1)))
    with pytest.raises(DescriptionError, match=said):
        description_of(cls)
