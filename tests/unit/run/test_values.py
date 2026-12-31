"""What a class is given in a study that runs, and what comes of a candidate that it refuses."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tests.unit.run.conftest import HEAD, HITS, ONE, RADIUS, SAMPLE, command, simulated

type Run = Callable[..., list[dict[str, Any]]]

CLASSES = """
from k4opt import Events, Measurement, Metric, Results, Setting

class Two(Measurement):
    a = Metric("1")
    b = Metric("1")

    def measure(self):
        return {"a": 1.0, "b": 2.0}

class Tens(Measurement):
    values = Results(along="sample")
    tens = Metric("1", along="sample")

    def measure(self):
        return {"tens": {value: value.value * 10 for value in self.values}}

class Narrow(Measurement):
    radius: float = Setting("mm", max="400 mm")
    r = Metric("mm")

    def measure(self):
        return {"r": self.radius}

class NoOverlap(Measurement):
    radius: float = Setting("mm")
    ok = Metric("1")

    def measure(self):
        if self.radius > 400:
            self.invalid("volumes overlap")
        return {"ok": 1.0}

class Slip(Measurement):
    radius: float = Setting("mm")
    r = Metric("mm")

    def check(self):
        1 / (self.radius - 390)

    def measure(self):
        return {"r": self.radius}
"""
CLASSES += """
class Settings(Measurement):
    n: int = Setting()
    m: int = Setting(default=0)
    share: float = Setting("%")
    a = Metric("1")

    def measure(self):
        return {"a": 1.0}
"""
DETECTOR = f"{{radius: {{geometry: {RADIUS}}}}}"


@pytest.fixture(autouse=True)
def classes(root: Path) -> None:
    (root / "v.py").write_text(CLASSES)


def scan(measurements: str, radii: str = "390 mm, 410 mm", head: str = ONE) -> str:
    parameters = f"parameters: {{r: {{sets: geometry.{RADIUS}}}}}"
    return f"{head}{measurements}{parameters}\nscan: {{r: [{radii}]}}\n"


def test_the_values_of_formulas(run: Run) -> None:
    lines = run(
        HEAD + "measurements: {both: {use: 'v.py:Settings', with: {n: 1, share: 10 %}}}\n"
        "parameters:\n  a: {sets: measurements.both.n}\n  b: {}\n"
        "  c: {formula: 'b / 3', sets: measurements.both.share}\n"
        "  d: {formula: 'a * 2', sets: measurements.both.m}\n"
        "scan: {a: [1, 2], b: [10 %]}\n"
    )
    assert [line["values"] for line in lines] == [
        {"a": 1, "b": "10 %", "c": "3.33333333333 %", "d": 2},
        {"a": 2, "b": "10 %", "c": "3.33333333333 %", "d": 4},
    ]
    assert [line["outcome"] for line in lines] == ["complete"] * 2


CURVES = """
class Curve(Measurement):
    first = Results(along="AXIS", follows=True)
    second = Results(along="AXIS")
    c = Metric("1", along="AXIS")

    def measure(self):
        return {"c": {each: each.value for each in self.KEYS}}
"""


FILES = """
import json
from k4opt import Artifact, Collection, Events, Measurement, Metric, Results, Value

class Written(Measurement):
    c = Collection("SimTrackerHit", default="InnerTrackerBarrelCollection")
    events = Events("simulation", c)
    count = Metric("1")
    hits = Artifact("the hits of each event")

    def measure(self):
        hits = [len(event.c) for event in self.events]
        (self.workdir / "hits.json").write_text(json.dumps(hits))
        return {"count": Value.mean(hits), "hits": "hits.json"}

class Reread(Measurement):
    written = Results()
    most = Metric("1")

    def measure(self):
        hits = json.loads(self.written.files["hits"].read_text())
        return {"most": max(hits) + self.written.at("energy", "GeV")}
"""


def test_a_class_reads_the_files_that_another_wrote(root: Path, run: Run) -> None:
    (root / "f.py").write_text(FILES)
    [line] = run(
        f"{HEAD}{SAMPLE}measurements:\n  written: {{use: 'f.py:Written', with: {{events: g}}}}\n"
        "  reread: {use: 'f.py:Reread', with: {written: written.count}}\n"
    )
    assert line["outcome"] == "complete", line["why"]
    measured = line["measured"]
    files = [measured[f"written.{n}"]["files"]["hits"] for n in (1, 2)]
    most = [max(json.loads((root / "runs/a" / each).read_text())) for each in files]
    values = [measured[f"reread.{n}"]["metrics"]["most"]["values"][0] for n in (1, 2)]
    assert [each["value"] for each in values] == [most[0] + 1, most[1] + 2]  # each its own


@pytest.mark.parametrize("keys", ["first", "second"])
def test_a_curve_over_energies_written_in_two_units(root: Path, run: Run, keys: str) -> None:
    with (root / "v.py").open("a") as file:
        file.write(CURVES.replace("AXIS", "energy").replace("KEYS", keys))
    gun = "particle: gamma, theta: 90 deg, energy:"
    [line] = run(
        f"{HEAD}samples:\n  a: {{{gun} [2000 MeV, 1000 MeV]}}\n"
        f"  b: {{{gun} [1 GeV, 2 GeV], stream: b}}\n"
        "measurements:\n  a: {use: 'm.py:Hits', with: {events: a}}\n"
        "  b: {use: 'm.py:Hits', with: {events: b}}\n"
        "  c: {use: 'v.py:Curve', with: {first: a.count, second: b.count}}\n"
    )
    assert line["outcome"] == "complete", line["why"]
    values = line["measured"]["c"]["metrics"]["c"]["values"]
    assert [each["at"]["energy"] for each in values] == ["1 GeV", "2 GeV"]


@pytest.mark.parametrize("keys", ["first", "second"])
@pytest.mark.parametrize("first", ["[twin.a, twin.b]", "[two.b]", "[two.a]"])
def test_a_curve_over_samples_that_go_with_others(
    root: Path, run: Run, first: str, keys: str
) -> None:
    with (root / "v.py").open("a") as file:
        file.write(CURVES.replace("AXIS", "sample").replace("KEYS", keys))
    [line] = run(
        HEAD + "measurements:\n  two: {use: 'v.py:Two'}\n  twin: {use: 'v.py:Two'}\n"
        f"  c: {{use: 'v.py:Curve', with: {{first: {first}, second: [two.a, two.b]}}}}\n"
    )
    if keys == "second":
        assert line["outcome"] == "complete", line["why"]
    else:
        assert line["outcome"] == "failed"
        assert "a curve along sample has the entries of second as its keys" in line["why"]


SORTS = """
class Sorts(Measurement):
    counts = Results(along="energy")
    cuts: list[float] = Setting("GeV")
    n = Metric("GeV", along="energy")
    k = Metric("GeV", along="cuts")

    def measure(self):
        self.counts.sort(key=lambda each: each.at("energy", "GeV"))
        self.cuts.sort()
        n = {each: each.at("energy", "GeV") for each in self.counts}
        return {"n": n, "k": {cut: cut for cut in self.cuts}}
"""


def test_a_class_may_sort_what_it_is_given(root: Path, run: Run) -> None:
    with (root / "v.py").open("a") as file:
        file.write(SORTS)
    [line] = run(
        f"{HEAD}samples:\n  g: {{particle: gamma, energy: [9 GeV, 1 GeV, 5 GeV], theta: 90 deg}}\n"
        "measurements:\n  h: {use: 'm.py:Hits', with: {events: g}}\n"
        "  s: {use: 'v.py:Sorts', with: {counts: h.count, cuts: [3 GeV, 1 GeV]}}\n"
    )
    assert line["outcome"] == "complete", line["why"]
    metrics = line["measured"]["s"]["metrics"]
    for name, axis, wanted in (("n", "energy", [9, 1, 5]), ("k", "cuts", [3, 1])):
        values = metrics[name]["values"]
        assert [each["value"] for each in values] == wanted
        assert [str(each["at"][axis]).removesuffix(" GeV") for each in values] == list(
            map(str, wanted)
        )


ARRANGED = """
class Arranged(Measurement):
    counts = Results(along="energy")
    others = Results(along="energy", follows=True)
    cuts: list[float] = Setting("GeV")
    n = Metric("GeV", along="energy")
    k = Metric("GeV", along="cuts")

    def __init__(self, **given):
        given["counts"] = sorted(given["counts"], key=lambda each: each.at("energy", "GeV"))
        given["cuts"] = sorted(given["cuts"])
        super().__init__(**given)

    def check(self):
        self.counts, self.others = tuple(self.counts), tuple(self.others)

    def measure(self):
        n = {each: each.at("energy", "GeV") for each in self.KEYS}
        return {"n": n, "k": {cut: cut for cut in self.cuts}}
"""


@pytest.mark.parametrize("keys", ["counts", "others"])
def test_a_class_may_arrange_what_it_is_given(root: Path, run: Run, keys: str) -> None:
    with (root / "v.py").open("a") as file:
        file.write(ARRANGED.replace("KEYS", keys))
    gun = "particle: gamma, theta: 90 deg, energy"
    [line] = run(
        f"{HEAD}samples:\n  g: {{{gun}: [9 GeV, 1 GeV, 5 GeV]}}\n"
        f"  o: {{{gun}: [5 GeV, 9 GeV, 1 GeV], stream: o}}\n"
        "measurements:\n  h: {use: 'm.py:Hits', with: {events: g}}\n"
        "  i: {use: 'm.py:Hits', with: {events: o}}\n  s: {use: 'v.py:Arranged', "
        "with: {counts: h.count, others: i.count, cuts: [3 GeV, 1 GeV]}}\n"
    )
    assert line["outcome"] == "complete", line["why"]
    metrics = line["measured"]["s"]["metrics"]
    assert [each["value"] for each in metrics["n"]["values"]] == [9, 1, 5]
    assert [each["value"] for each in metrics["k"]["values"]] == [3, 1]


def test_a_curve_over_two_metrics_of_one_class(run: Run) -> None:
    [line] = run(
        HEAD + "measurements:\n  two: {use: 'v.py:Two'}\n"
        "  tens: {use: 'v.py:Tens', with: {values: [two.b, two.a]}}\n"
    )
    values = line["measured"]["tens"]["metrics"]["tens"]["values"]
    assert [(each["at"]["sample"], each["value"]) for each in values] == [
        ("two.b", 20),
        ("two.a", 10),
    ]


@pytest.mark.parametrize(
    "gun",
    [
        "particle: pi-, momentum: {min: 1 GeV, max: 2 GeV}",
        "particle: gamma, energy: {min: 1 GeV, max: 2 GeV}",
    ],
)
def test_a_range_of_momentum(run: Run, root: Path, gun: str) -> None:
    [line] = run(f"{HEAD}samples:\n  g: {{{gun}, theta: 90 deg}}\n{HITS}")
    assert line["outcome"] == "complete"
    [summary] = (root / "runs").rglob("summary.json")
    assert "--gun.momentumMin=1.0*GeV" in summary.read_text()
    assert "--gun.momentumMax=2.0*GeV" in summary.read_text()


def test_a_candidate_that_a_class_does_not_take_is_invalid(run: Run, root: Path) -> None:
    lines = run(scan(f"  n: {{use: 'v.py:Narrow', with: {DETECTOR}}}\n"))
    assert [line["outcome"] for line in lines] == ["complete", "invalid"]
    assert lines[1]["why"] == "n: radius must be at most 400 mm, got 410 mm"
    assert simulated(root) == 2


def test_an_invalid_detector_is_never_simulated(run: Run, root: Path) -> None:
    lines = run(scan(f"  n: {{use: 'v.py:NoOverlap', with: {DETECTOR}}}\n"), "--workers", 3)
    assert [line["outcome"] for line in lines] == ["complete", "invalid"]
    assert lines[1]["why"] == "n: volumes overlap"
    assert simulated(root) == 2


def test_a_mistake_in_a_check_fails_one_candidate(run: Run) -> None:
    lines = run(scan(f"  s: {{use: 'v.py:Slip', with: {DETECTOR}}}\n"))
    assert [line["outcome"] for line in lines] == ["failed", "complete"]
    assert "ZeroDivisionError" in lines[0]["why"]


def test_samples_with_streams_of_their_own_are_independent(root: Path) -> None:
    text = f"""{HEAD}samples:
  g: {{particle: gamma, energy: 1 GeV, theta: 90 deg}}
  h: {{particle: gamma, energy: 1 GeV, theta: 90 deg, stream: other}}
measurements:
  a: {{use: 'm.py:Hits', with: {{events: g}}}}
  b: {{use: 'm.py:Hits', with: {{events: h}}}}
"""
    (root / "a.yaml").write_text(text)
    _, _, err = command("run", root / "a.yaml", "--workers", "inline")
    assert "identical" not in err and simulated(root) == 2
