"""What a study comes down to: its measurements, the events they need, and the cost."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from k4opt.errors import ConfigError
from k4opt.plan import Cost, Plan, cost_of, explain, explained, plan_of
from k4opt.study import StudyError, load
from tests.unit.study.conftest import WORKSPACE

CLASSES = '''"""Classes for the tests."""
from k4opt import Bins, Collection, Events, Geometry, Interval
from k4opt import Measurement, Metric, Results, Setting


class Hits(Measurement):
    c = Collection("SimCalorimeterHit", default="Hits")
    events = Events("simulation", c)
    threshold: float = Setting("GeV", default="70 keV", min=0)
    layers: int = 3
    model: str = "none"
    count = Metric("1")

    def measure(self): ...


class Tracks(Measurement):
    c = Collection("Track", default="Tracks")
    events = Events("reconstruction", c, min_events=10)
    size = Metric("mm")

    def measure(self): ...


class Radii(Measurement):
    radii: list[float] = Setting("mm", "of the layers", min=0)
    smallest = Metric("mm")

    def measure(self): ...


class Volume(Measurement):
    detector = Geometry()
    name: str

    def measure(self): ...


class Curve(Measurement):
    c = Collection("Track", default="Tracks")
    events = Events("reconstruction", c)
    bins: Bins = Setting("GeV")
    efficiency = Metric("1", along="bins")

    def measure(self): ...


class Sum(Measurement):
    a = Results()
    b = Results(follows=True)
    total = Metric(a)

    def measure(self): ...


class Hadrons(Measurement):
    c = Collection("SimCalorimeterHit")
    events = Events("simulation", c)
    low: float = Setting("GeV", default="1 GeV")
    high: float = Setting("GeV", default="2 GeV")
    size = Metric("%")

    def check(self):
        if self.low >= self.high:
            raise TypeError("low must be below high")
        if self.events.at("particle") != "pi-":
            raise TypeError(f"{self.events.name} is {self.events.at('particle')}, not a pi-")

    def measure(self): ...


class Range(Measurement):
    where: Interval = Setting("deg")

    def measure(self): ...


class Fit(Measurement):
    c = Collection("Track", default="Tracks")
    events = Events("reconstruction", c, along="energy", min_points=2)
    slope = Metric("1")

    def measure(self): ...


class Unfinished(Measurement):
    pass


class Plain:
    def measure(self): ...
'''

GEOMETRY = "geometry: detector.xml\n"
GUN = "{particle: gamma, energy: 10 GeV, theta: 90 deg}"
RECO = "reconstruction: {use: reco.py, geometry_option: g}\n"
BASE = f"{GEOMETRY}seed: 1\nevents_per_point: 100\nsamples: {{g: {GUN}}}\n"

type Write = Callable[..., Path]
type Make = Callable[..., Plan]


@pytest.fixture
def make(workspace: Write, tmp_path: Path) -> Iterator[Make]:
    """The plan of a study made of a few lines, with the classes above in ``m.py``."""
    (tmp_path / "m.py").write_text(CLASSES)

    def made(study: str, **files: str) -> Plan:
        return plan_of(load(workspace(study=study, **files)))

    return made


def measures(**entries: str) -> str:
    """``measurements:`` with entries like ``a="Hits events: g"``."""
    lines = []
    for name, text in entries.items():
        cls, _, given = text.partition(" ")
        lines.append(f"  {name}: {{use: 'm.py:{cls}', with: {{{given}}}}}\n")
    return "measurements:\n" + "".join(lines)


def refused(make: Make, study: str) -> StudyError:
    with pytest.raises(StudyError) as caught:
        make(study)
    return caught.value


# --- the example studies --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("study", "points", "simulations", "events", "reconstructions"),
    [
        ("01_nominal", 1, 1, 200, 0),
        ("02_scan", 1, 4, 8_000, 0),
        ("03_calorimeter", 16, 96, 192_000, 0),
        ("06_tracking", 28, 84, 420_000, 84),
        ("07_jets", 3, 0, 0, 0),
        ("10_cld", 16, 16, 16_000, 0),
        ("10_allegro", 16, 16, 16_000, 0),
        ("10_idea", 16, 16, 16_000, 0),
        ("17_benchmark", 3, 9, 18_000, 0),
        ("18_vertex_tracking", 14, 56, 56_000, 168),
    ],
)
def test_the_example_studies_cost(
    study: str, points: int, simulations: int, events: int, reconstructions: int
) -> None:
    cost = cost_of(plan_of(load(WORKSPACE / f"studies/{study}.yaml")))
    assert (cost.points, cost.simulations, cost.events) == (points, simulations, events)
    assert cost.reconstructions == reconstructions


@pytest.mark.parametrize(
    "study", sorted(p.stem for p in (WORKSPACE / "studies").glob("*.yaml")), ids=str
)
def test_every_example_study_has_a_plan(study: str) -> None:
    plan = plan_of(load(WORKSPACE / f"studies/{study}.yaml"))
    assert plan.jobs
    assert not plan.unknown


def test_the_cost_of_a_search_is_refused() -> None:
    plan = plan_of(load(WORKSPACE / "studies/05_nested.yaml"))
    with pytest.raises(ConfigError, match="search is not known yet"):
        cost_of(plan)


# --- the graph ------------------------------------------------------------------------------------


def test_a_measurement_comes_after_those_it_reads(make: Make) -> None:
    more = measures(
        all="Sum a: first.total, b: hits.count",
        first="Sum a: hits.count, b: hits.count",
        hits="Hits events: g",
    )
    plan = make(BASE + more)
    assert list(plan.measurements) == ["hits", "first", "all"]
    [run] = plan.measurements["all"].runs
    assert [point.sample for point in run.inputs["a"]] == ["first.total"]
    assert plan.outputs["all.total"].unit == "1"


def test_measurements_that_read_each_other_are_refused(make: Make) -> None:
    error = refused(
        make, BASE + measures(a="Sum a: b.total, b: b.total", b="Sum a: a.total, b: a.total")
    )
    assert "measurements read each other: a > b > a" in str(error)


def test_only_what_is_read_is_simulated_and_reconstructed(make: Make) -> None:
    study = f"""{GEOMETRY}{RECO}seed: 1
events_per_point: 100
samples:
  g: {{particle: gamma, energy: [1 GeV, 2 GeV], theta: 90 deg}}
  m: {{particle: mu-, momentum: 1 GeV, theta: 90 deg}}
  spare: {{particle: e-, energy: 1 GeV, theta: 90 deg}}
"""
    one = "Hits events: {sample: g, at: {energy: 1 GeV}}"
    plan = make(study + measures(hits=one, tracks="Tracks events: m"))
    jobs = {str(point): stages for point, stages in plan.jobs.items()}
    assert jobs == {"g[energy: 1 GeV]": ("simulation",), "m": ("simulation", "reconstruction")}
    assert "no measurement reads spare, so its events are not made" in plan.notes


# --- the cost -------------------------------------------------------------------------------------


def cost(make: Make, study: str) -> Cost:
    return cost_of(make(study))


def test_candidates_that_differ_in_the_reconstruction_share_a_simulation(make: Make) -> None:
    study = f"""{BASE}{RECO}{measures(tracks="Tracks events: g")}
parameters:
  size: {{sets: geometry.size}}
  cut: {{sets: reconstruction.A.cut}}
scan: {{size: [1 mm, 2 mm], cut: [1, 2, 3]}}
"""
    found = cost(make, study)
    assert (found.candidates, found.simulations, found.reconstructions) == (6, 2, 6)
    assert found.events == 200


def test_a_parameter_of_one_sample_repeats_only_that_sample(make: Make) -> None:
    study = f"""{GEOMETRY}seed: 1
events_per_point: 100
samples:
  g: {GUN}
  other: {{particle: gamma, energy: 20 GeV, theta: 90 deg}}
{measures(a="Hits events: g", b="Hits events: other")}
parameters:
  cut: {{sets: samples.g.simulation.physics.rangecut}}
scan: {{cut: [0.1, 0.7, 1]}}
"""
    assert cost(make, study).simulations == 3 + 1


def test_a_candidate_beyond_the_limit_of_a_formula_costs_nothing(make: Make) -> None:
    study = f"""{BASE}{measures(a="Hits events: g")}
parameters:
  r: {{sets: geometry.r}}
  gap: {{formula: r - 10 mm, min: 1 mm, sets: geometry.gap}}
scan: {{r: [10 mm, 12 mm, 14 mm]}}
"""
    plan = make(study)
    found = cost_of(plan)
    assert (found.candidates, found.impossible, found.simulations) == (3, 1, 2)
    assert "1 of 3 candidates cannot be built" in explain(plan, found)


def test_a_setting_costs_no_simulation(make: Make) -> None:
    study = f"""{BASE}{measures(a="Hits events: g")}
parameters: {{cut: {{sets: measurements.a.threshold}}}}
scan: {{cut: [1 MeV, 2 MeV]}}
"""
    plan = make(study)
    assert cost_of(plan).simulations == 1
    assert "cut changes what a measures, not the detector" in plan.notes


def test_events_of_existing_files_are_copied(make: Make) -> None:
    text = "samples: {g: {simulated: a.root}}\n" + HITS
    plan = make(text)
    assert "a copy of all events of g" in explain(plan, cost_of(plan))
    plan = make(text + "events_per_point: 2000\n")
    assert "a copy of 2,000 events of g" in explain(plan, cost_of(plan))


def test_generated_events_are_counted_by_their_files(make: Make) -> None:
    study = f"{GEOMETRY}seed: 1\nsamples: {{z: {{generated: z.hepmc}}}}\n"
    plan = make(study + measures(a="Hits events: z"))
    found = cost_of(plan)
    assert (found.events, found.uncounted) == (0, ("z",))
    assert "1 simulation (all events of z)" in explain(plan, found)


def test_a_large_scan_has_to_be_meant(make: Make) -> None:
    study = f"""{BASE}{measures(a="Hits events: g")}
parameters: {{x: {{sets: geometry.x}}, y: {{sets: geometry.y}}}}
scan: {{x: {{min: 1 mm, max: 50 mm, step: 1 mm}}, y: [1 mm, 2 mm, 3 mm]}}
"""
    with pytest.raises(StudyError, match="the scan has 150 candidates, at most 100"):
        cost_of(make(study), most=100)


def test_the_same_events_are_simulated_once_for_two_reconstructions(make: Make) -> None:
    one = GUN.replace("}", ", stream: s, reconstruction: {with: {A.b: 1}}}")
    study = f"""{GEOMETRY}{RECO}seed: 1
events_per_point: 100
samples: {{one: {one}, two: {one.replace("A.b: 1", "A.b: 2")}}}
{measures(a="Tracks events: one", b="Tracks events: two")}parameters: {{x: {{sets: geometry.x}}}}
scan: {{x: [1 mm, 2 mm]}}
"""
    found = cost(make, study)
    assert (found.simulations, found.events, found.reconstructions) == (2, 200, 4)
    other = study.replace("two: {", "two: {simulation: {with: {physics.list: B}}, ")
    assert cost(make, other).simulations == 4
    own = study.replace("sets: geometry.x", "sets: samples.two.simulation.part.cut")
    assert cost(make, own).simulations == 3
    # a scan that passes through the value of the other sample, however it is written
    for written, different in ("2 mm", 2), ("0.2 cm", 2), ("2 um", 3):
        nominal = f"simulation: {{with: {{part.cut: {written}}}}}\n"
        assert cost(make, nominal + own).simulations == different
    bare = own.replace("part.cut}", "part.cut: mm}").replace("sets: samples", "sets: {samples")
    bare = "simulation: {with: {part.cut: 2.0}}\n" + bare.replace("mm}", "mm}}", 1)
    assert cost(make, bare).simulations == 2


def test_what_a_formula_gives_a_setting_is_compared_for_each_candidate(make: Make) -> None:
    study = f"""{BASE}{HITS}parameters:
  x: {{}}
  cut: {{formula: x - 1 GeV, sets: measurements.a.threshold}}
scan: {{x: [VALUES]}}
"""
    with pytest.raises(StudyError, match=r"cut is -0\.9 GeV, but threshold must be at least 0"):
        cost(make, study.replace("VALUES", "0.1 GeV, 0.2 GeV"))
    assert cost(make, study.replace("VALUES", "2 GeV, 3 GeV")).notes == ()
    [note] = cost(make, study.replace("VALUES", "0.5 GeV, 3 GeV")).notes
    assert note.startswith("a refuses some candidates: cut is -0.5 GeV, but threshold must be")


def test_a_scan_of_which_nothing_can_be_built_is_refused(make: Make) -> None:
    study = f"""{BASE}{HITS}parameters:
  x: {{sets: geometry.x}}
  gap: {{formula: 10 mm - x, min: 5 mm, sets: geometry.gap}}
scan: {{x: [6 mm, 7 mm]}}
"""
    with pytest.raises(StudyError, match="no candidate can be built: gap is 4 mm, below its min"):
        cost(make, study)


# --- what cannot work -----------------------------------------------------------------------------

HITS = measures(a="Hits events: g")


@pytest.mark.parametrize(
    ("study", "message"),
    [
        (BASE.replace(GEOMETRY, "") + HITS, "nothing says in which detector"),
        (BASE.replace("seed: 1\n", "") + HITS, "seed: is missing"),
        (BASE.replace("events_per_point: 100\n", "") + HITS, "how many events of g"),
        (BASE + measures(a="Tracks events: g"), "after its reconstruction, and nothing says which"),
        (BASE + measures(a="Hits events: g, cutoff: 1 GeV"), "a takes no cutoff"),
        (BASE + measures(a="Hits events: g, threshold: 1 mm"), "takes a value in GeV, got 1 mm"),
        (BASE + measures(a="Hits events: g, threshold: geometry.cut"), "{geometry: cut}"),
        (BASE + measures(a="Hits events: g, threshold: {sample: g}"), "takes a value, no sample"),
        (BASE + measures(a="Hits events: g, layers: 2.5"), "layers takes a whole number"),
        (BASE + measures(a="Hits events: g, model: {geometry: x}"), "model takes no number"),
        (BASE + measures(a="Hits events: g, c: 3"), "c takes the name of a collection"),
        (BASE + measures(a="Hits threshold: 1 GeV"), "a needs events"),
        (BASE + measures(a="Hadrons events: g"), "a needs c, the name of a SimCalorimeterHit"),
        (measures(a="Radii "), "a needs radii"),
        (measures(a="Radii radii: [1 mm, 2 GeV]"), "got 2 GeV"),
        (measures(a="Radii radii: [{geometry: r}, 2 GeV]"), "got 2 GeV"),
        (measures(a="Radii radii: {geometry: r}"), "a reads the detector, and nothing says which"),
        (measures(a="Volume name: x"), "a reads the detector, and nothing says which"),
        (measures(a="Range where: 3 deg"), "where takes {min: ..., max: ...}"),
        (measures(a="Range where: {file: m.py}"), "where takes no file"),
        (BASE + measures(a="Hadrons events: g, c: x"), "a: g is gamma, not a pi-"),
        (
            BASE.replace("gamma", "pi-") + measures(a="Hadrons events: g, c: x, low: 3 GeV"),
            "a: low must be below high",
        ),
        (
            BASE + RECO + measures(a="Curve events: g, bins: [1 GeV, {geometry: x}, 3 GeV]"),
            "a.efficiency is a curve along bins, so its values are fixed",
        ),
        (measures(a="Nothing "), "has no 'Nothing'"),
        (measures(a="Plain "), "Plain is no measurement"),
        (measures(a="Unfinished "), "Unfinished has no measure()"),
        (measures(a="Radii ").replace("m.py", "n.py"), "n.py does not exist"),
        (measures(a="Radii ").replace("m.py", "../m.py"), "must not go up"),
    ],
)
def test_what_cannot_work_is_refused(make: Make, study: str, message: str) -> None:
    assert message in str(refused(make, study))


@pytest.mark.parametrize(
    ("parameters", "scan", "message"),
    [
        ("p: {sets: measurements.a.cutoff}", "p: [1 GeV]", "a has no setting cutoff"),
        ("p: {sets: measurements.a.c}", "p: [Hits]", "c is a collection of a, which no parameter"),
        ("p: {sets: measurements.a.events}", "p: [g]", "events is an input of a, which no param"),
        ("p: {sets: measurements.a.threshold}", "p: [1 mm]", "takes a value in GeV, and p is in m"),
        (
            "p: {sets: measurements.a.threshold}",
            "p: [1]",
            "takes a value in GeV, and p has no unit",
        ),
        ("p: {sets: measurements.a.threshold}", "p: [low]", "takes a number, and p has other"),
        (
            "p: {sets: measurements.a.threshold}",
            "p: [-1 GeV]",
            "p is -1 GeV, but threshold must be",
        ),
        ("p: {sets: measurements.a.layers}", "p: [1, 1.5]", "p is 1.5, but layers takes a whole"),
        (
            "p: {sets: reconstruction.A.b}",
            "p: [1, 2]",
            "p is varied, and no measurement depends on",
        ),
        (
            "p: {sets: samples.h.simulation.x}",
            "p: [1, 2]",
            "p is varied, and no measurement depends",
        ),
    ],
)
def test_a_parameter_has_to_fit_what_it_sets(
    make: Make, parameters: str, scan: str, message: str
) -> None:
    samples = f"samples: {{g: {GUN}, h: {GUN.replace('10', '20')}}}\n"
    study = f"{GEOMETRY}seed: 1\nevents_per_point: 100\n{samples}{HITS}{RECO}"
    study += f"parameters: {{{parameters}}}\nscan: {{{scan}}}\n"
    assert message in str(refused(make, study))


TWO = (
    f"{GEOMETRY}seed: 1\nevents_per_point: 100\n{RECO}samples:\n"
    "  g: {particle: gamma, energy: [1 GeV, 2 GeV], theta: 90 deg, G}\n"
    "  h: {particle: gamma, energy: [5 GeV, 9 GeV], theta: 90 deg, H}\n"
    f"{measures(a='Fit events: [g, h]')}"
).replace(", G", "")
ONE = "simulation: {with: {physics.rangecut: 1}}"


@pytest.mark.parametrize(
    ("own", "parameters", "message"),
    [
        (
            "",
            "{cut: {sets: samples.h.simulation.physics.rangecut}}\nscan: {cut: [1, 2]}",
            "simulation.physics.rangecut: not given, the parameter cut",
        ),
        (
            "",
            "{cut: {sets: samples.h.simulation.physics.rangecut, value: 2}}",
            "simulation.physics.rangecut: not given, 2",
        ),
        (
            "",
            "{q: {sets: samples.g.reconstruction.A.b}}\nscan: {q: [1, 2]}",
            "reconstruction.A.b: the parameter q, not given",
        ),
        (ONE, "{cut: {sets: samples.g.simulation.physics.rangecut, value: 1.0}}", None),
        (
            "",
            "{cut: {sets: [samples.g.simulation.x, samples.h.simulation.x]}}\nscan: {cut: [1, 2]}",
            None,
        ),
        ("", "{cut: {sets: simulation.physics.rangecut}}\nscan: {cut: [1, 2]}", None),
    ],
)
def test_a_parameter_can_make_samples_different_that_are_combined(
    make: Make, own: str, parameters: str, message: str | None
) -> None:
    study = f"{TWO.replace(', H', f', {own}' if own else '')}parameters: {parameters}\n"
    if message is None:
        assert len(make(study).measurements["a"].runs) == 1
        return
    error = refused(make, study)
    assert error.code == "points-mixed"
    assert error.message == f"events combines g and h, which differ in {message}"


def test_whole_numbers_are_varied_in_steps(make: Make) -> None:
    study = f"""{BASE}{HITS}parameters: {{n: {{sets: measurements.a.layers}}}}
optimize:
  parameters: {{n: {{min: 1, max: 5STEP}}}}
  objectives: [{{maximize: a.count}}]
  strategy: optuna
  trials: 5
"""
    assert "add step: 1" in str(refused(make, study.replace("STEP", "")))
    make(study.replace("STEP", ", step: 1"))
    assert "but layers takes" in str(refused(make, study.replace("STEP", ", step: 0.5")))


@pytest.mark.parametrize(
    ("sets", "sample", "works"),
    [
        ("geometry.x", "simulated", False),
        ("geometry.x", "reconstructed", False),
        ("simulation.x", "simulated", False),
        ("samples.g.simulation.x", "simulated", False),
        ("reconstruction.A.b", "simulated", True),
        ("reconstruction.A.b", "reconstructed", False),
        ("geometry.x", "generated", True),
    ],
)
def test_events_that_are_made_already_cannot_change(
    make: Make, sets: str, sample: str, works: bool
) -> None:
    study = f"""{GEOMETRY}{RECO}seed: 1
samples: {{g: {{{sample}: f.root}}}}
{measures(a="Tracks events: g")}parameters: {{p: {{sets: {sets}}}}}
scan: {{p: [1, 2]}}
"""
    if works:
        assert cost_of(make(study)).reconstructions == 2
        return
    error = refused(make, study)
    assert f"p cannot change g: its events are already {sample}" in str(error)
    assert error.place is not None
    assert error.place.line == 9


def test_a_parameter_without_a_value_leaves_the_setting_alone(make: Make) -> None:
    study = f"{BASE}{HITS}parameters: {{p: {{sets: measurements.a.threshold}}}}\n"
    assert make(study).measurements["a"].settings.known == {}


def test_a_fixed_parameter_gives_the_setting_its_value(make: Make) -> None:
    study = BASE + HITS + "parameters: {p: {sets: measurements.a.threshold, value: 3 GeV}}\n"
    plan = make(study)
    assert plan.measurements["a"].settings.known == {"threshold": "3 GeV"}
    assert "Fixed\n  p  3 GeV  measurements.a.threshold" in explain(plan, cost_of(plan))


def test_a_file_is_given_as_its_whole_path(make: Make, tmp_path: Path) -> None:
    plan = make(BASE + measures(a="Hits events: g, model: {file: models/net.onnx}"))
    assert plan.measurements["a"].settings.known["model"] == str(tmp_path / "models/net.onnx")


def test_the_detector_decides_a_setting(make: Make) -> None:
    plan = make(GEOMETRY + measures(a="Radii radii: [{geometry: r1}, 20 mm]"))
    settings = plan.measurements["a"].settings
    assert settings.open == {"radii"}
    assert settings.geometry


def test_a_curve_has_the_bins_of_the_study(make: Make) -> None:
    plan = make(BASE + RECO + measures(a="Curve events: g, bins: [1 GeV, 2 GeV, 5 GeV]"))
    points = plan.outputs["a.efficiency"].points
    assert [str(point.get("bins")) for point in points] == [
        "{min: 1 GeV, max: 2 GeV}",
        "{min: 2 GeV, max: 5 GeV}",
    ]


# --- what is not known here -----------------------------------------------------------------------


def test_a_class_that_needs_what_is_not_installed_leaves_the_rest(
    make: Make, tmp_path: Path
) -> None:
    text = "import not_installed_here\n"
    (tmp_path / "other.py").write_text(text)
    more = "  far: {use: 'other.py:X', with: {events: g}}\n"
    more += "  reads: {use: 'm.py:Sum', with: {a: far.x, b: a.count}}\n"
    plan = make(BASE + HITS + more)
    assert list(plan.measurements) == ["a"]
    assert plan.unknown == {
        "far": "other.py needs not_installed_here: it is not installed here, "
        "and there is no not_installed_here.py",
        "reads": "it reads far",
    }
    text = explain(plan, cost_of(plan))
    assert "far: other.py needs not_installed_here" in text
    assert "more for what is not known here" in text


def test_a_missing_part_of_a_package_that_is_there(make: Make, tmp_path: Path) -> None:
    (tmp_path / "other.py").write_text("import numpy.not_there\n")
    plan = make(BASE + HITS + "  far: {use: 'other.py:X', with: {events: g}}\n")
    assert plan.unknown["far"].endswith("and there is no numpy/not_there.py")


def test_a_module_of_the_workspace_is_not_called_missing(make: Make, tmp_path: Path) -> None:
    (tmp_path / "own").mkdir()
    (tmp_path / "own" / "calo.py").write_text(CLASSES)
    error = refused(make, BASE + HITS.replace("m.py:", "own.calo:"))
    assert error.message == "own.calo needs own, which is no installed module"
    assert error.hint == "the workspace has own/: a study names a class of it as own/FILE.py:CLASS"


@pytest.mark.parametrize("line", ["from own.fits import fit", "import fits"])
def test_a_class_is_told_how_it_reaches_its_helpers(make: Make, tmp_path: Path, line: str) -> None:
    (tmp_path / "own").mkdir()
    (tmp_path / "own" / "calo.py").write_text(f"{line}\n{CLASSES}")
    (tmp_path / "own" / "fits.py").write_text("fit = 1\n")
    study = BASE + HITS.replace("m.py:", "own/calo.py:")
    if line == "import fits":
        make(study)
        return
    error = refused(make, study)
    assert error.message == "own/calo.py needs own, which is no installed module"
    assert error.hint is not None
    assert error.hint.endswith("by their names alone: import NAME for own/NAME.py")


@pytest.mark.parametrize("where", ["", "    def check(self):\n        "])
def test_a_class_cannot_end_the_program(make: Make, tmp_path: Path, where: str) -> None:
    text = f"{CLASSES}\n\nclass Leaves(Radii):\n    x = 1\n{where}raise SystemExit(1)\n"
    (tmp_path / "leaves.py").write_text(text)
    refused(make, "measurements: {a: {use: 'leaves.py:Leaves', with: {radii: [1 mm]}}}\n")


def test_a_check_that_waits_for_a_candidate_is_noted(make: Make) -> None:
    study = BASE.replace("gamma", "pi-") + measures(a="Hadrons events: g, c: x")
    note = "a: whether its settings fit together is not checked here"
    assert note not in make(study).notes
    study += "parameters: {cut: {sets: measurements.a.low}}\nscan: {cut: [1 GeV, 3 GeV]}\n"
    assert note in make(study).notes


def test_a_variable_that_is_not_set_is_noted(make: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MY_DETECTOR", raising=False)
    study = BASE.replace("detector.xml", "$MY_DETECTOR/a.xml") + HITS
    assert "$MY_DETECTOR is not set here" in make(study).notes
    monkeypatch.setenv("MY_DETECTOR", "/x")
    assert "$MY_DETECTOR is not set here" not in make(study).notes


@pytest.mark.parametrize("where", ["geometry", "simulation", "reconstruction", "measurement"])
def test_a_variable_in_the_path_of_an_option_is_noted(
    make: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    monkeypatch.delenv("MY_FILES", raising=False)
    text = f"{CLASSES}\n\nclass Network(Hits):\n    network: str\n\n"
    text += "    def check(self):\n        open(self.network)\n"
    (tmp_path / "network.py").write_text(text)
    file = "{file: $MY_FILES/a.txt}"
    study = BASE + measures(a="Tracks events: g") + RECO.replace("}", f", with: {{A.b: {file}}}}}")
    if where == "simulation":
        study = f"{BASE}{HITS}simulation: {{with: {{field.map: {file}}}}}\n"
    elif where == "geometry":
        detector = f"geometry: {{use: detector.xml, with: {{map: {file}}}}}\n"
        study = BASE.replace(GEOMETRY, detector) + HITS
    elif where == "measurement":
        study = BASE + HITS.replace("m.py:Hits", "network.py:Network")
        study = study.replace("events: g", f"events: g, network: {file}")
    assert "$MY_FILES is not set here" in make(study).notes


# --- explain --------------------------------------------------------------------------------------


def test_explain_says_what_is_measured_and_what_was_replaced(make: Make) -> None:
    base = f"{GEOMETRY}simulation: {{with: {{physics.list: A}}}}\n"
    study = f"""title: Two angles
include: base.yaml
simulation: {{with: {{physics.list: B}}}}
seed: 1
events_per_point: 1000
samples: {{g: {{particle: gamma, energy: 10 GeV, theta: [80 deg, 90 deg]}}}}
{HITS}parameters: {{x: {{sets: geometry.x}}}}
scan: {{x: [1 mm, 2 mm]}}
"""
    plan = make(study, base=base)
    assert (
        explain(plan, cost_of(plan))
        == """study.yaml: scan of 2 candidates
Two angles

Detector
  detector.xml

Events
  g           2 points, 1,000 events each
    particle  gamma
    energy    10 GeV
    theta     80 deg; 90 deg

Measured for each candidate
  a         m.py:Hits, 2x, for each theta
    events  g

Varied
  x  1 mm; 2 mm  geometry.x

Replaced
  simulation.with.physics.list: A (base.yaml:3:21), now B (study.yaml:4:21)

Cost
  4 simulations (4,000 events)
"""
    )


def test_explain_says_what_a_parameter_replaces(make: Make) -> None:
    study = BASE.replace("detector.xml", "{use: detector.xml, with: {x: 5 mm}}")
    study += measures(a="Hits events: g, threshold: 5 GeV")
    study += "parameters: {x: {sets: geometry.x}, cut: {sets: measurements.a.threshold}}\n"
    plan = make(study + "scan: {x: [1 mm], cut: [1 GeV, 2 GeV]}\n")
    text = explain(plan, cost_of(plan))
    assert "x: from x\n" in text
    assert "threshold  from cut\n" in text


def test_explained_is_plain_data(make: Make) -> None:
    plan = plan_of(load(WORKSPACE / "studies/18_vertex_tracking.yaml"))
    data = explained(plan, cost_of(plan))
    again = json.loads(json.dumps(data))
    assert again["kind"] == "scan"
    assert again["cost"]["simulations"] == 56
    assert again["parameters"]["pitch"]["varied"] == ["10.4 um", "17.3 um", "24.2 um"]
    [lowest] = again["measurements"]["lowest"]["runs"]
    assert [each["of"] for each in lowest["inputs"]["values"]] == ["lowest_by_angle.lowest"] * 2
    first = again["samples"]["muons"]["points"][0]
    assert first == {
        "particle": "mu-",
        "momentum": "1 GeV",
        "theta": {"min": "88.5 deg", "max": "89.5 deg"},
        "distribution": "uniform",
    }


@pytest.mark.parametrize("last", ["Tracks", "Hits"])
def test_every_point_of_a_sample_is_looked_at(make: Make, last: str) -> None:
    samples = "samples: {g: {particle: mu-, momentum: [1 GeV, 2 GeV], theta: 90 deg}}\n"
    first = "Hits" if last == "Tracks" else "Tracks"
    at = "events: {{sample: g, at: {{momentum: {} GeV}}}}"
    study = f"{GEOMETRY}seed: 1\nevents_per_point: 100\n{samples}"
    study += measures(a=f"{first} {at.format(1)}", b=f"{last} {at.format(2)}")
    assert "g is measured after its reconstruction" in str(refused(make, study))
