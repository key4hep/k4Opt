"""Whether a study can run: its detector, files, collections and settings. Two of the detector's
constants are ``InnerTracker_Barrel_radius_0`` (127 mm) and ``_radius_1`` (400 mm)."""

from __future__ import annotations

import shutil
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from k4opt import event_files, k4run
from k4opt.event_files import EventFile
from k4opt.hashing import stat_of
from k4opt.plan import Checked, candidate_of, check, plan_of, settings_with
from k4opt.study import StudyError, load
from tests.support import stack
from tests.support.geometry import MINI_COMPACT, MINI_GEO

CLASSES = '''
"""Classes for the tests."""

from k4opt import Collection, Events, Geometry, Measurement, Metric, Results, Setting


class Hits(Measurement):
    hits = Collection("SimTrackerHit", default="InnerTrackerBarrelCollection")
    events = Events("simulation", hits)
    radius: float = Setting("mm", default="1 mm", min=0)
    window: float = Setting("ns", default="1 ns")
    outer: float = Setting("mm", default="10 m")
    area: float = Setting("1", default=1)
    radii: list[float] = Setting("mm", default=["1 mm"])
    model: str = "none"
    count = Metric("1")

    def check(self):
        if self.radius >= self.outer:
            raise ValueError("radius must be below outer")

    def measure(self): ...


class Tracks(Measurement):
    tracks = Collection("Track", default="Tracks")
    events = Events("reconstruction", tracks, min_events=20)
    size = Metric("mm")

    def measure(self): ...


class Ratio(Measurement):
    a = Results()
    b = Results(follows=True)
    ratio = Metric("1")

    def measure(self): ...
'''
LINKS = """

class Links(Measurement):
    links = Collection("Link<Track,MCParticle>", default="L")
    weights = Collection("float", default="W")
    events = Events("reconstruction", links, weights)
    count = Metric("1")

    def measure(self): ...
"""
SHARES = """

class Shares(Measurement):
    events = Events("simulation")
    angle: float = Setting("rad", default="1 rad")
    tilt: float = Setting("rad", default="1 rad")
    share: float = Setting("%", default="1 %")
    count = Metric("1")

    def measure(self): ...
"""
GEOMETRY = f"geometry: {MINI_COMPACT}\n"
GUN = "samples: {g: {particle: mu-, energy: 10 GeV, theta: 90 deg}}\n"
R0, R1 = "InnerTracker_Barrel_radius_0", "InnerTracker_Barrel_radius_1"
TRACKS = {"MCParticles": "edm4hep::MCParticle", "Tracks": "edm4hep::Track"}

type Make = Callable[..., Checked]


def study(more: str = "", hits: str = "events: g", samples: str = GUN, cls: str = "Hits") -> str:
    measurements = f"measurements: {{m: {{use: 'm.py:{cls}', with: {{{hits}}}}}}}\n"
    return f"{GEOMETRY}seed: 1\nevents_per_point: 100\n{samples}{measurements}{more}"


@pytest.fixture
def checked(
    workspace: Callable[..., Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Make]:
    monkeypatch.setenv("K4GEO", str(MINI_GEO))
    (tmp_path / "m.py").write_text(CLASSES)
    return lambda text, **files: check(plan_of(load(workspace(study=text, **files))))


@pytest.fixture
def refused(checked: Make) -> Callable[..., StudyError]:
    def refuse(text: str) -> StudyError:
        with pytest.raises(StudyError) as caught:
            checked(text)
        return caught.value

    return refuse


type Files = Callable[..., None]


@pytest.fixture
def files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Files:
    """Writes files of events, given as ``name=count``: what is read of them is made up."""
    events: dict[str, int] = {}
    held: dict[str, str] = {}
    compact: list[str] = []

    def find(paths: list[Path], enough: int) -> list[EventFile]:
        found: list[EventFile] = []
        for path in paths:
            if sum(file.events for file in found) >= enough:
                break
            stat = stat_of(path)
            found.append(EventFile(path, events[path.stem], tuple(compact), stat, held))
        return found

    monkeypatch.setattr(event_files, "find", find)

    def write(
        collections: dict[str, str] | None = None, detector: str = "det_v1.xml", **counts: int
    ) -> None:
        held.update(TRACKS if collections is None else collections)
        compact[:] = [f"/elsewhere/{detector}"]
        for name, count in counts.items():
            (tmp_path / f"{name}.root").touch()
            events[name] = count

    return write


# --- the detector ---------------------------------------------------------------------------------


def test_a_study_that_can_run(checked: Make) -> None:
    more = f"parameters: {{r: {{sets: geometry.{R0}}}}}\nscan: {{r: [10 cm, 120 mm]}}\n"
    found = checked(study(more))
    assert found.detector is not None and found.detector.compact == MINI_COMPACT
    assert found.catalog is not None and found.files == {} and found.notes == ()
    made = candidate_of(found.plan, found.plan.parameters.values({"r": _quantity("10 cm")})[0])
    assert made.geometry == {f"constants.{R0}": "100*mm"}


def _quantity(text: str):  # type: ignore[no-untyped-def]
    from k4opt.study.errors import Place
    from k4opt.study.values import value_of

    return value_of(text, Place("", 1, 1))


@pytest.mark.parametrize(
    ("sets", "values", "message"),
    [
        (
            "InnerTracker_Barrel_radius_2",
            "1 mm",
            "the detector has no constant InnerTracker_Barrel",
        ),
        (R0, "1 GeV", "is a length in the detector, 127*mm, got 1*GeV"),
        (R0, "5", "is a length in the detector, 127*mm, got 5, which would be read in cm"),
        ("Study_window", "1 mm", "Study_window is a time in the detector"),
        ("Study_window", "3", "got 3, which would be read in s"),
        ("SolenoidField", "2", "is a magnetic field in the detector, 2*tesla, got 2, which would"),
        ("Study_area", "4", "25*mm2, got 4, which would be read in a unit of its own"),
        ("constants.nothing", "1 mm", "constants.nothing"),
    ],
)
def test_what_the_detector_does_not_have(  # type: ignore[no-untyped-def]
    refused, sets: str, values: str, message: str
) -> None:
    more = f"parameters: {{r: {{sets: geometry.{sets}}}}}\nscan: {{r: [{values}]}}\n"
    assert message in refused(study(more)).message
    written = study().replace(MINI_COMPACT, f"{{use: {MINI_COMPACT}, with: {{{sets}: {values}}}}}")
    assert message in refused(written).message


def test_two_places_that_differ_get_no_common_value(refused: Callable[..., StudyError]) -> None:
    more = f"parameters: {{r: {{sets: [geometry.{R0}, geometry.{R1}]}}}}\nscan: {{r: [1 mm]}}\n"
    error = refused(study(more))
    assert f"{R0} is 127*mm, {R1} is 400*mm" in error.message
    assert error.hint == "to keep their relation, give the second a parameter with a formula"


def test_one_attribute_under_two_names_is_refused(refused: Callable[..., StudyError]) -> None:
    both = f"{{{R0}: 1 mm, constants.{R0}: 2 mm}}"
    written = study().replace(MINI_COMPACT, f"{{use: {MINI_COMPACT}, with: {both}}}")
    assert "is also given as" in refused(written).message


def test_a_detector_that_is_not_there(refused: Callable[..., StudyError]) -> None:
    error = refused(study().replace(MINI_COMPACT, "no/such.xml"))
    assert error.code == "detector-invalid" and error.place.line == 2


def detector(given: str, more: str = "", hits: str = "events: g") -> str:
    changed = f"geometry: {{use: {MINI_COMPACT}, with: {{{given}}}}}\n"
    return study(more, hits).replace(GEOMETRY, changed)


def scan(values: str, sets: str = f"geometry.{R0}") -> str:
    return f"parameters: {{r: {{sets: {sets}}}}}\nscan: {{r: {values}}}\n"


def search(low: str, high: str, sets: str = f"geometry.{R0}") -> str:
    return (
        f"parameters: {{r: {{sets: {sets}}}}}\noptimize:\n"
        f"  parameters: {{r: {{min: {low}, max: {high}}}}}\n"
        "  objectives: [{maximize: m.count}]\n  strategy: optuna\n  trials: 5\n"
    )


def test_a_scan_around_a_value_of_the_study(checked: Make, refused) -> None:  # type: ignore[no-untyped-def]
    found = checked(detector(f"{R0}: 130 mm", scan("[120 mm, 140 mm]")))
    values = found.plan.parameters.values({"r": _quantity("120 mm")})[0]
    assert candidate_of(found.plan, {}).geometry == {f"constants.{R0}": "130*mm"}
    assert candidate_of(found.plan, values).geometry == {f"constants.{R0}": "120*mm"}
    both = scan("[120 mm, 140 mm]", f"[geometry.{R0}, geometry.{R1}]")
    checked(detector(f"{R0}: 130 mm, {R1}: 13 cm", both))
    assert "now they differ" in refused(detector(f"{R0}: 130 mm", both)).message


@pytest.mark.parametrize("more", [scan("[0, 5]"), search("0", "5"), search("-5", "0")])
def test_every_value_of_a_length_needs_a_unit(
    refused: Callable[..., StudyError], more: str
) -> None:
    assert "which would be read in cm" in refused(study(more)).message


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("5 mmm", "is no quantity"),
        ("10mm", "'10mm' is not how a quantity is written"),
        ("5*mm+", "'5*mm+' has no value"),
        ("true", "is 127*mm in the detector, and the constant true is not defined"),
        ("''", "'' has no value"),
        ("2*unknown", "the constant unknown is not defined"),
        ("5 pb", "5 pb is in no unit that a detector or a simulation has"),
    ],
)
def test_a_text_that_is_no_length(refused, text: str, message: str) -> None:  # type: ignore[no-untyped-def]
    error = refused(detector(f"{R0}: {text}"))
    assert message in error.message
    assert error.place is not None and error.place.line == 2


def test_an_expression_of_other_constants(checked: Make) -> None:
    given = f"radius: {{geometry: {R0}}}"
    given = given.replace(R0, R1)
    found = checked(detector(f"{R0}: 100 mm, {R1}: 4*{R0} + 2*mm", hits=f"events: g, {given}"))
    [measured] = found.plan.measurements.values()
    settings = settings_with(measured, candidate_of(found.plan, {}), found.catalog)
    assert settings["radius"] == "402 mm"


@pytest.mark.parametrize(
    ("text", "length"),
    [("1*cm", "10 mm"), ("0", "0 mm"), ("2*SharedThickness", "2 mm"), ("0.5*cm + 1*mm", "6 mm")],
)
def test_a_length_written_as_the_detector_writes_one(checked: Make, text: str, length: str) -> None:
    found = checked(detector(f"{R1}: {text}", hits=f"events: g, radius: {{geometry: {R1}}}"))
    [measured] = found.plan.measurements.values()
    settings = settings_with(measured, candidate_of(found.plan, {}), found.catalog)
    assert settings["radius"] == length


def test_an_expression_of_a_constant_that_is_defined_later(refused) -> None:  # type: ignore[no-untyped-def]
    error = refused(detector(f"{R0}: {R1}/4"))
    assert error.message.endswith(f"uses {R1}, which the detector defines only after it")


def test_a_place_without_a_unit(checked: Make) -> None:
    both = f"[geometry.{R1}, {{geometry.Study_radius: mm}}]"  # 400*mm and 400
    checked(study(scan("[380 mm, 42 cm]", both)))


def test_a_material(checked: Make, refused) -> None:  # type: ignore[no-untyped-def]
    place = "geometry.InnerTrackers.shape.material"
    checked(study(scan("[Air, Silicon]", place)))
    error = refused(study(scan("[Air, Silicium]", place)))
    assert error.message == f"the detector has no material Silicium, which {place} would be"
    assert "Silicon" in error.hint


def test_a_quantity_beside_a_unit_of_the_detector(
    checked: Make,
    refused: Callable[..., StudyError],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    geo = tmp_path / "geo"
    shutil.copytree(MINI_GEO, geo)
    compact = geo / MINI_COMPACT
    text = compact.read_text()
    limit = '<limits><limitset name="tracks"><limit name="step" particles="*" value="5.0" '
    limit += 'unit="mm"/></limitset></limits>'
    compact.write_text(text.replace("</lccdd>", f"{limit}</lccdd>"))
    monkeypatch.setenv("K4GEO", str(geo))
    error = refused(detector("step.value: 2 mm"))
    assert error.code == "unit-wrong" and 'which says unit="mm" beside it' in error.message
    assert not checked(detector("step.value: 2")).notes
    assert not checked(study(scan("[1 mm, 0.2 cm]", "{geometry.step.value: mm}"))).notes
    error = refused(study(scan("[1 mm, 0.2 cm]", "{geometry.step.value: cm}")))
    assert "gets a number in cm" in error.message and "{geometry.step.value: mm}" in str(error.hint)
    [note] = checked(detector("Study_radius: 30 mm")).notes
    assert "is 400 in the detector, without a unit" in note and "in cm" in note


def test_angles_and_shares(checked: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    geo = tmp_path / "geo"
    shutil.copytree(MINI_GEO, geo)
    compact = geo / MINI_COMPACT
    more = '<constant name="tilt" value="45*deg"/><constant name="phi" value="pi/8"/>'
    more += '<constant name="share" value="0.2"/>'
    text = compact.read_text()
    compact.write_text(
        text.replace('<constant name="world_side"', f'{more}<constant name="world_side"')
    )
    monkeypatch.setenv("K4GEO", str(geo))
    with (tmp_path / "m.py").open("a") as file:
        file.write(SHARES)
    given = "events: g, angle: {geometry: phi}, tilt: {geometry: tilt}, share: {geometry: share}"
    written = detector("tilt: pi/4", hits=given)
    found = checked(written.replace("m.py:Hits", "m.py:Shares"))
    [measured] = found.plan.measurements.values()
    settings = settings_with(measured, candidate_of(found.plan, {}), found.catalog)
    assert settings == {
        "angle": "0.392699081699 rad",
        "tilt": "0.785398163397 rad",
        "share": "20 %",
    }


def test_a_detector_that_nothing_needs(checked: Make, files: Files) -> None:
    files(a=50)
    checked("geometry: $NOT_SET_HERE/x.xml\n" + of_files("a.root").replace(GEOMETRY, ""))


# --- settings from the detector -------------------------------------------------------------------


COUNTS = """

class Counts(Measurement):
    events = Events("simulation")
    layers: int = Setting("1", default=1, max=35)
    radius: float = Setting("mm", default="1 mm")
    edges: list[int] = Setting("um", default=["1 um"])
    count = Metric("1")

    def measure(self): ...
"""


def test_a_number_of_layers_is_varied_in_steps(checked: Make, refused, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    (tmp_path / "m.py").write_text(CLASSES + COUNTS)
    given = f"events: g, layers: {{geometry: Study_layers}}, radius: {{geometry: {R0}}}, "
    given += "edges: [50 um, 0.2 mm]"  # whole in the unit of the setting
    count, note = (
        "vary it with step: 1, and compute the rest from it with a formula",
        "if it counts",
    )

    def varied(layers: str, more: str = "") -> str:
        return (
            f"parameters:\n  l: {{{layers}sets: geometry.Study_layers}}\n"
            f"  r: {{sets: geometry.{R0}}}\noptimize:\n  parameters: {{{more}r: {{min: 100 mm, "
            "max: 140 mm}}\n  objectives: [{maximize: m.count}]\n  strategy: optuna\n  trials: 5\n"
        )

    for more in (
        varied("", "l: {min: 20, max: 30}, "),
        varied("", "l: {min: 20, max: 30, step: 2.5}, "),
        varied("formula: 3000 mm / r, "),
    ):
        error = refused(study(more, given, cls="Counts"))
        assert error.message.startswith("m.layers takes whole numbers, and also gets 2")
        assert error.hint == count
        [said] = checked(study(more)).notes
        assert note in said and said.endswith(count)
    steps = varied("", "l: {min: 20, max: 30, step: 1}, ")
    assert not checked(study(steps, given, cls="Counts")).notes
    [said] = checked(study(steps.replace("max: 30", "max: 40"), given, cls="Counts")).notes
    assert said.startswith("m refuses some candidates: ") and "at most 35" in said


def test_the_settings_of_a_candidate_have_its_dimensions(checked: Make) -> None:
    more = f"parameters: {{r: {{sets: geometry.{R0}}}}}\nscan: {{r: [10 cm, 120 mm]}}\n"
    given = (
        f"events: g, radius: {{geometry: {R0}}}, radii: [{{geometry: {R0}}}, {{geometry: {R1}}}]"
    )
    found = checked(study(more, f"{given}, window: {{geometry: Study_window}}"))
    [measured] = found.plan.measurements.values()
    values = found.plan.parameters.values({"r": _quantity("10 cm")})[0]
    settings = settings_with(measured, candidate_of(found.plan, values), found.catalog)
    assert settings["radius"] == "100 mm" and settings["radii"] == ["100 mm", "400 mm"]
    assert settings["window"] == "2.8 ns"


@pytest.mark.parametrize(
    ("given", "message"),
    [
        (
            "radius: {geometry: Study_window}",
            "takes a value in mm, and Study_window of the detector",
        ),
        ("area: {geometry: InnerTracker_Barrel_radius_0}", "area takes a bare number, and"),
        ("radius: {geometry: nothing}", "nothing"),
        (f"radius: {{geometry: {R1}}}, outer: 300 mm", "radius must be below outer"),
    ],
)
def test_a_dimension_that_the_class_cannot_take(  # type: ignore[no-untyped-def]
    refused, given: str, message: str
) -> None:
    assert message in refused(study(hits=f"events: g, {given}")).message


def test_a_class_that_refuses_some_candidates_is_noted(checked: Make, refused) -> None:  # type: ignore[no-untyped-def]
    given = f"events: g, radius: {{geometry: {R0}}}, outer: 20 cm"
    more = f"parameters: {{r: {{sets: geometry.{R0}}}}}\nscan: {{r: VALUES}}\n"
    [note] = checked(study(more.replace("VALUES", "[10 cm, 30 cm]"), given)).notes
    assert note.startswith("m refuses some candidates: ") and "radius must be below" in note
    assert (
        "radius must be below" in refused(study(more.replace("VALUES", "[30 cm]"), given)).message
    )


def test_a_unit_that_no_value_of_a_range_makes_right(refused) -> None:  # type: ignore[no-untyped-def]
    more = search("120 mm", "140 mm", f"geometry.{R0}")
    given = "events: g, radius: {geometry: Study_window}"
    assert "takes a value in mm, and Study_window" in refused(study(more, given)).message


GAP = f"""parameters:
  o: {{}}
  i: {{}}
  gap: {{formula: o - i, min: 5 mm, max: MAX, sets: geometry.{R0}}}
optimize:
  parameters: {{o: {{min: 100 mm, max: 200 mm}}, i: {{min: 100 mm, max: 200 mm}}}}
  objectives: [{{maximize: m.count}}]
  strategy: optuna
  trials: 5
"""


def test_a_formula_that_excludes_the_ends_of_all_ranges(checked: Make, refused) -> None:  # type: ignore[no-untyped-def]
    more = GAP.replace("MAX", "10 mm")
    assert not checked(study(more)).notes
    given = "events: g, radius: {geometry: Study_window}"
    assert "takes a value in mm" in refused(study(more, given)).message
    found = refused(study(GAP.replace("MAX", "5.0001 mm")))
    assert "none is within the limits of all formulas" in found.message


@pytest.mark.parametrize("outer", ["[100 mm, 400 mm]", "[400 mm, 100 mm]"])
def test_a_formula_that_excludes_the_first_values_of_lists(refused, outer: str) -> None:  # type: ignore[no-untyped-def]
    more = "parameters:\n  o: {}\n  i: {}\n  gap: {formula: o - i, min: 5 mm, "
    more += f"sets: geometry.{R0}}}\nscan: {{o: {outer}, i: [150 mm, 200 mm]}}\n"
    given = "events: g, radius: {geometry: Study_window}"
    assert "takes a value in mm" in refused(study(more, given)).message
    given = f"events: g, radius: {{geometry: {R1}}}, outer: 300 mm"
    assert "radius must be below outer" in refused(study(more, given)).message


@pytest.mark.parametrize("cell", ["[10 mm, 2 mm]", "[2 mm, 10 mm]"])
def test_a_formula_that_excludes_what_the_class_takes(checked: Make, cell: str) -> None:
    more = "parameters:\n  window: {sets: measurements.m.radius}\n"
    more += f"  cell: {{sets: geometry.{R0}}}\n  ratio: {{formula: window / cell, min: 2}}\n"
    more += f"scan: {{window: [5 mm, 20 mm, 50 mm], cell: {cell}}}\n"
    [note] = checked(study(more, "events: g, outer: 15 mm")).notes
    assert note.startswith("m refuses some candidates: ")


def test_a_constant_that_two_files_define(
    checked: Make,
    refused: Callable[..., StudyError],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    geo = tmp_path / "geo"
    shutil.copytree(MINI_GEO, geo)
    monkeypatch.setenv("K4GEO", str(geo))
    compact = geo / MINI_COMPACT
    text = compact.read_text()
    include = compact.with_name("more.xml")
    more = '<include ref="more.xml"/>\n  <define><constant name="twice" value="3*cm"/>'
    assert "<define>" in text
    compact.write_text(text.replace("<define>", more, 1))
    given = "events: g, radius: {geometry: twice}"
    for value, message in (("3*cm", ""), ("4*cm", "twice is 3*cm in ")):
        constant = f'<constant name="twice" value="{value}"/>'
        include.write_text(f"<lccdd><define>{constant}</define></lccdd>")
        if message:
            assert message in refused(study(hits=given)).message
            continue
        found = checked(study(hits=given))
        [measured] = found.plan.measurements.values()
        settings = settings_with(measured, candidate_of(found.plan, {}), found.catalog)
        assert settings["radius"] == "30 mm"


def test_a_class_that_refuses_the_ends_of_a_range(checked: Make) -> None:
    sets = "measurements.m.radius"
    [note] = checked(study(search("0 mm", "300 mm", sets), "events: g, outer: 0 mm")).notes
    assert note.startswith("m refuses all candidates that were tried: ")
    [note] = checked(study(search("0 mm", "300 mm", sets), "events: g, outer: 20 cm")).notes
    assert note.startswith("m refuses some candidates: ")


def test_a_search_with_many_parameters_is_checked_quickly(checked: Make) -> None:
    more = "parameters:\n  o: {}\n  i: {}\n"
    more += f"  gap: {{formula: o - i, min: 5 mm, sets: geometry.{R0}}}\n"
    more += "".join(f"  p{k}: {{sets: simulation.x{k}}}\n" for k in range(22))
    more += "optimize:\n  objectives: [{maximize: m.count}]\n  strategy: optuna\n  trials: 5\n"
    more += "  parameters:\n    i: {min: 98 mm, max: 150 mm}\n    o: {min: 100 mm, max: 200 mm}\n"
    more += "".join(f"    p{k}: {{min: 1, max: 2}}\n" for k in range(22))
    checked(study(more))


# --- files and options ----------------------------------------------------------------------------


def test_files_that_are_not_there(refused, monkeypatch, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    assert "no file a/b.onnx" in refused(study(hits="events: g, model: {file: a/b.onnx}")).message
    monkeypatch.delenv("MY_MODELS", raising=False)
    error = refused(study(hits="events: g, model: {file: $MY_MODELS/b.onnx}"))
    assert error.message == "$MY_MODELS is not set here, in $MY_MODELS/b.onnx"
    (tmp_path / "b.onnx").touch()
    error = refused(study(hits="events: g, model: b.onnx"))
    assert error.message == "b.onnx is a file, and is written as a text"
    assert error.hint == "write {file: b.onnx}"


def test_files_are_not_varied(refused, checked: Make, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    (tmp_path / "b.onnx").touch()
    error = refused(study(scan("[none, b.onnx]", "measurements.m.model")))
    assert error.message == "b.onnx is a file, and a parameter gives no files"
    assert error.hint.startswith("write {file: b.onnx} where it is used")
    error = refused(study(scan("[{file: b.onnx}]", "measurements.m.model")))
    assert error.message == "this takes a value or a range of values, and no file"
    checked(study(scan("[none, other]", "measurements.m.model")))


def test_a_reconstruction_that_is_not_there(checked: Make, refused, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    text = study("reconstruction: {use: reco.py, geometry_option: g}\n", cls="Tracks")
    assert "there is no reco.py" in refused(text).message
    (tmp_path / "reco.py").touch()
    [note] = checked(text).notes
    assert note.startswith("m: whether the reconstruction of g writes Tracks is not checked")


def test_the_options_of_a_reconstruction(checked: Make, refused, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    for name in ("reco.py", "a.xml", "b.xml"):
        (tmp_path / name).touch()

    def job(given: str) -> str:
        return study(f"reconstruction: {{use: reco.py, with: {{{given}}}}}\n", cls="Tracks")

    a, b = str(tmp_path / "a.xml"), str(tmp_path / "b.xml")
    given = "'Pan.Parameters[Settings]': {file: a.xml}, one: {file: b.xml}, more: [{file: b.xml}]"
    found = candidate_of(checked(job(given)).plan, {}).reconstruction["g"]
    assert found == {
        "options": str(tmp_path / "reco.py"),
        "data": {"one": b},
        "Pan.Parameters[Settings]": a,
        "more": (b,),
    }
    error = refused(job("geometry: a"))
    assert error.message.startswith("geometry is a name of k4Opt's own")
    assert error.hint is not None and "geometry_option:" in error.hint


def _job(given: str, more: str = "") -> str:
    return study(f"reconstruction: {{use: reco.py, with: {{{given}}}}}\n{more}", cls="Tracks")


def test_the_job_is_tried(  # type: ignore[no-untyped-def]
    workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("K4GEO", str(MINI_GEO))
    (tmp_path / "m.py").write_text(CLASSES)
    (tmp_path / "reco.py").touch()
    stack.install_k4run(
        monkeypatch, components={"MyDDMarlinPandora_10ns": {"Parameters": ["ECalMip"]}}
    )

    told: list[str] = []

    def tried(text: str) -> Checked:
        return check(plan_of(load(workspace(study=text))), trying=told.append)

    [note] = tried(_job("'MyDDMarlinPandora_10ns.Parameters[ECalMip]': 1")).notes
    assert note == (
        "m: whether the reconstruction of g writes Tracks is not checked: only its first event "
        "shows it"
    )
    assert told == ["trying the reconstruction job (k4run --dry-run)"]
    with pytest.raises(StudyError) as caught:
        tried(_job("cms: 91, 'MyDDMarlinPandora_10s.Parameters[ECalMip]': 1"))
    error = caught.value
    assert error.code == "option-refused"
    assert error.message == (
        "the reconstruction of g fails its dry run: the job has no component MyDDMarlinPandora_10s"
    )
    assert error.hint == "close: MyDDMarlinPandora_10ns"
    assert str(error.place) == "study.yaml:7:48"  # the option, not cms
    with pytest.raises(StudyError) as caught:
        tried(_job("'MyDDMarlinPandora_10ns.Parameters[ECalMipp]': 1"))
    assert caught.value.message.endswith("MyDDMarlinPandora_10ns.Parameters has no key ECalMipp")
    assert caught.value.hint == "close: ECalMip"
    # the key it names, not the first of its component
    stack.install_k4run(monkeypatch, components={"P": {"Parameters": ["A"]}})
    with pytest.raises(StudyError) as caught:
        tried(_job("\n  'P.Parameters[A]': 1,\n  'P.Parameters[Bx]': 2"))
    assert caught.value.message.endswith("P.Parameters has no key Bx")
    assert str(caught.value.place) == "study.yaml:9:3"
    # the study's own key, not what a parameter sets, of the same component
    more = "parameters: {c: {sets: 'reconstruction.P.Parameters[A]'}}\nscan: {c: [1, 2]}\n"
    with pytest.raises(StudyError) as caught:
        tried(_job("'P.Parameters[Bx]': 2", more))
    assert caught.value.message.endswith("P.Parameters has no key Bx")
    assert str(caught.value.place) == "study.yaml:7:39"

    # a value of a parameter that the job refuses: at the parameter, with its value
    stack.install_k4run(monkeypatch, refuse_args={"--cms=250": "argument --cms: invalid choice"})
    more = "parameters: {c: {sets: reconstruction.cms}}\nscan: {c: [91, 250]}\n"
    with pytest.raises(StudyError) as caught:
        tried(_job("", more))
    error = caught.value
    assert error.message == (
        "the reconstruction of g fails its dry run: the job does not take its arguments: "
        "k4run: error: argument --cms: invalid choice (with c = 250)"
    )
    assert str(error.place) == "study.yaml:8:18"  # what the parameter sets
    with pytest.raises(StudyError) as caught:  # in the first candidate too
        tried(_job("", more.replace("[91, 250]", "[250, 91]")))
    assert caught.value.message.endswith("invalid choice (with c = 250)")
    assert told[-1] == "trying 2 reconstruction jobs (k4run --dry-run)"
    # a first candidate that fails for a reason no option is named in blames no parameter
    stack.install_k4run(monkeypatch, refuse_args={"--cms=250": "the beam is gone"})
    with pytest.raises(StudyError) as caught:
        tried(_job("", more.replace("[91, 250]", "[250, 91]")))
    assert caught.value.message.endswith("k4run: error: the beam is gone")

    # a dry run the machine fails: the others are not tried, and it says so
    def failed(**_: object) -> None:
        raise OSError("k4run ran out of its time")

    monkeypatch.setattr(k4run, "dry_run", failed)
    assert tried(_job("", more)).notes[-1] == (
        "the reconstruction job of g could not be tried: k4run ran out of its time; "
        "1 more is not tried"
    )

    # where k4run is not found, the job is not tried
    monkeypatch.setenv("PATH", str(tmp_path / "nothing"))
    notes = tried(_job("'MyDDMarlinPandora_10s.Parameters[ECalMip]': 1")).notes
    assert "k4run is not found here, so the reconstruction jobs are not tried" in notes


def test_the_options_of_ddsim_are_asked_once_for_each_build(  # type: ignore[no-untyped-def]
    workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("K4GEO", str(MINI_GEO))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    (tmp_path / "m.py").write_text(CLASSES)
    (tmp_path / "asked").mkdir()
    stack.install(monkeypatch, dump={"dir": str(tmp_path / "asked")})

    def tried(text: str) -> Checked:
        return check(plan_of(load(workspace(study=text))), trying=lambda said: None)

    def refused(text: str) -> StudyError:
        with pytest.raises(StudyError) as caught:
            tried(text)
        return caught.value

    tried(study("simulation: {with: {physics.list: QGSP_BERT_EMZ, part.keepAllParticles: true}}"))
    assert not tried(study("simulation: {with: {physics.list: FTFP_BERT__LE}}")).notes
    error = refused(study("simulation: {with: {physics.rangcut: 0.7}}"))
    assert error.message == "simulation.with.physics.rangcut: ddsim has no option physics.rangcut"
    assert (error.hint, str(error.place)) == ("did you mean physics.rangecut?", "study.yaml:7:21")
    own = GUN.replace("}}", ", simulation: {with: {physics.rangcut: 1}}}}")
    error = refused(study(samples=own))
    said = "samples.g.simulation.with.physics.rangcut: ddsim has no option physics.rangcut"
    assert error.message == said
    error = refused(
        study("parameters: {c: {sets: simulation.part.minimalKinetic}}\nscan: {c: [1]}")
    )
    assert error.message == "parameters.c.sets: ddsim has no option part.minimalKinetic"
    assert error.hint == "did you mean part.minimalKineticEnergy?"
    # a physics list k4opt does not know is said: Geant4's own list decides when ddsim starts
    notes = " ".join(tried(study("simulation: {with: {physics.list: FTFP_BRT}}")).notes)
    assert "the physics list FTFP_BRT is none that k4opt knows (did you mean FTFP_BERT?)" in notes
    more = "parameters: {l: {sets: simulation.physics.list}}\nscan: {l: [FTFP_BERT, QGSP_BRT]}"
    assert any("QGSP_BRT" in note for note in tried(study(more)).notes)
    assert len(list((tmp_path / "asked").iterdir())) == 1  # kept for this build
    assert len(list((tmp_path / "cache" / "k4opt" / "ddsim").iterdir())) == 1

    # where ddsim cannot say, or is not there, the names are not checked, and that is noted
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "other"))
    stack.install(monkeypatch, dump={"exit": 1})
    notes = tried(study("simulation: {with: {physics.rangcut: 0.7}}")).notes
    assert (
        "ddsim --dumpSteeringFile failed: fake ddsim: cannot dump, so the names of its options are "
        "not checked"
    ) in notes
    monkeypatch.setenv("PATH", str(tmp_path / "nothing"))
    notes = tried(study()).notes
    assert "ddsim is not found here, so the names of its options are not checked" in notes


def test_a_value_in_a_file_of_the_job(checked: Make, refused, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    job = tmp_path / "job"
    (job / "P").mkdir(parents=True)
    (job / "reco.py").touch()
    (tmp_path / "reco.py").touch()
    (job / "P" / "S.xml").write_text("<p><a n='x'>1</a><a n='y'>2</a><a n='y'>3</a></p>\n")
    (job / "P" / "bad.xml").write_text("<p>")

    def text(*xpaths: str, file: str = "P/S.xml", directory: str = ", directory: job") -> str:
        sets = ", ".join(f'{{reconstruction.file: {file}, xpath: "{each}"}}' for each in xpaths)
        reconstruction = f"reconstruction: {{use: reco.py{directory}}}\n"
        return study(
            f"{reconstruction}parameters: {{c: {{sets: [{sets}]}}}}\nscan: {{c: [1, 2]}}\n",
            cls="Tracks",
        )

    candidate = candidate_of(checked(text("//a[@n='x']")).plan, {"c": _quantity(2)})
    assert candidate.files == {"g": {("P/S.xml", "//a[@n='x']"): 2}}
    for given, code, words in [
        (text("//a", file="P/T.xml"), "file-missing", "there is no P/T.xml in"),
        (text("//a", file="P/bad.xml"), "place-invalid", "P/bad.xml"),
        (text("//b"), "place-invalid", "'//b' selects nothing"),
        (text("//a[@n='y']"), "place-invalid", "selects 2 values"),
        (
            text("//a", directory=""),
            "place-invalid",
            "the reconstruction of g runs from no directory",
        ),
        (text("//a[@n='x']", "/p/a[1]"), "place-shared", "select the same value, /p/a[1]"),
    ]:
        error = refused(given)
        assert (error.code, words in error.message) == (code, True), error.message
        assert str(error.place).startswith("study.yaml:8:")


@pytest.mark.parametrize(
    ("option", "message"),
    [
        ("physics.rangecut: 5 mm", "ddsim cannot read 5 mm"),
        ("outputFile: a.root", "outputFile"),
        ("steeringFile: a.py", "steeringFile"),
    ],
)
def test_options_that_ddsim_is_not_given(  # type: ignore[no-untyped-def]
    refused, option: str, message: str
) -> None:
    error = refused(study(f"simulation: {{with: {{{option}}}}}\n"))
    assert error.code == "option-refused" and message in error.message


def test_a_flag_is_no_parameter(refused: Callable[..., StudyError]) -> None:
    more = (
        "parameters: {f: {sets: simulation.enableDetailedShowerMode}}\nscan: {f: [true, false]}\n"
    )
    assert "it is a flag" in refused(study(more)).message


# --- files of events ------------------------------------------------------------------------------


def of_files(files: str, more: str = "", cls: str = "Tracks", at: str = "reconstructed") -> str:
    text = study(more, "events: a", f"samples: {{a: {{{at}: {files}}}}}\n", cls)
    return text.replace("events_per_point: 100\n", "").replace("seed: 1\n", "")


def test_the_files_that_are_needed_are_kept(checked: Make, files: Files) -> None:
    files(a1=30, a2=30, a3=30)
    found = checked(of_files("'a*.root'")).files["a"]
    assert [(Path(str(file.path)).name, file.events) for file in found] == [
        ("a1.root", 30),
        ("a2.root", 30),
        ("a3.root", 30),
    ]
    found = checked(of_files("'a*.root', events_per_point: 40")).files["a"]
    assert len(found) == 2 and all(file.stat is not None for file in found)


@pytest.mark.parametrize(
    ("given", "message"),
    [
        ("a.root", "the files of a hold 10 events, and m needs 20"),
        ("[a.root, b.root], events_per_point: 100", "hold 90 events, and the study needs 100"),
        ("b.root, events_per_point: 50, skip: 60", "hold 20 events after the first 60, and the st"),
        ("none.root", "none.root"),
        ("'none*.root'", "none*.root"),
        ("b.txt", "samples.a.reconstructed: 'b.txt' is no EDM4hep file"),
    ],
)
def test_files_that_do_not_hold_enough(  # type: ignore[no-untyped-def]
    refused, files: Files, given: str, message: str
) -> None:
    files(a=10, b=80)
    assert message in refused(of_files(given)).message


def test_the_collections_of_a_file(checked: Make, refused, files: Files) -> None:  # type: ignore[no-untyped-def]
    files(a=50)
    assert checked(of_files("a.root")).notes == ()
    text = of_files("a.root").replace("events: a", "events: a, tracks: Track")
    error = refused(text)
    assert error.message == "m reads Track, which is not in the events of a"
    assert error.hint is not None and "Tracks" in error.hint
    error = refused(text.replace("tracks: Track", "tracks: MCParticles"))
    assert error.message.endswith("as Track, and in the events of a it is a MCParticle")


def test_associations_and_numbers_of_a_file(checked: Make, files: Files, tmp_path: Path) -> None:
    files({"L": "podio::Link<edm4hep::Track,edm4hep::MCParticle>", "W": "float"}, a=50)
    with (tmp_path / "m.py").open("a") as file:
        file.write(LINKS)
    assert checked(of_files("a.root", cls="Links")).notes == ()


def test_one_file_twice(refused, files: Files, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    files(a=50)
    (tmp_path / "b.root").symlink_to(tmp_path / "a.root")
    assert "a would read one file twice" in refused(of_files("'*.root'")).message


def test_the_collections_of_a_simulation(checked: Make, refused) -> None:  # type: ignore[no-untyped-def]
    error = refused(study(hits="events: g, hits: ECalBarrel"))
    assert error.message == "m reads ECalBarrel, which is not in the events of g"
    [note] = checked(
        study("simulation: {with: {action.event: MyAction}}\n", "events: g, hits: ECalBarrel")
    ).notes
    assert "unless an action of its simulation writes it" in note


def test_files_of_another_detector(checked: Make, refused, files: Files, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    files(detector="det_v2.xml", a=50)
    (tmp_path / "reco.py").touch()
    reco = "reconstruction: {use: reco.py, geometry_option: g}\n"
    error = refused(of_files("a.root", reco, at="simulated") + "seed: 1\n")
    assert error.message == (
        "a was simulated with det_v2.xml, and the detector of the study is det_v1.xml"
    )
    files(detector="det_v1.xml")
    [note] = checked(of_files("a.root", reco, at="simulated") + "seed: 1\n").notes
    assert note.startswith("m: whether the reconstruction of a writes Tracks")


def test_two_samples_that_read_the_same_events(checked: Make, refused, files: Files) -> None:  # type: ignore[no-untyped-def]
    files(a=100, b=100)

    def two(one: str, other: str) -> str:
        with_ = "measurements:\n"
        with_ += "".join(f"  {n}: {{use: 'm.py:Tracks', with: {{events: s{n}}}}}\n" for n in "xy")
        return (
            f"samples:\n  sx: {{reconstructed: {one}}}\n  sy: {{reconstructed: {other}}}\n{with_}"
        )

    error = refused(two("'?.root'", "b.root"))
    assert error.code == "events-shared" and "sx and sy read the same events of" in error.message
    assert error.hint is not None and "stream" in error.hint
    checked(two("a.root", "b.root"))
    checked(two("a.root, stream: s", "a.root, stream: s"))
    half = "a.root, events_per_point: 50"
    checked(two(half, f"{half}, skip: 50"))
    refused(two(half, f"{half}, skip: 49"))
    # the first file is all that the first sample needs
    checked(two("[a.root, b.root], events_per_point: 100", "b.root"))


def test_files_of_a_generator(checked: Make, refused, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    for name in "ab":
        (tmp_path / f"{name}.hepmc").write_text("E 0 1 2\n" * 5)
    (tmp_path / "c.stdhep").write_text("binary")

    def of(files: str, events: str = "") -> str:
        text = study(samples=f"samples: {{g: {{generated: {files}}}}}\n")
        return text.replace("events_per_point: 100\n", events)

    [file] = checked(of("a.hepmc")).files["g"]
    assert file.events == 5
    assert len(checked(of("'*.hepmc'", "events_per_point: 4\n")).files["g"]) == 1
    for events in ("", "events_per_point: 8\n"):
        assert "needs 2 files, and ddsim reads one" in refused(of("'*.hepmc'", events)).message
    error = refused(of("c.stdhep"))
    assert error.message == "nothing says how many events of g are simulated"
    assert error.hint is not None and "events_per_point" in error.hint


def test_an_edited_file_of_events_is_named_from_the_workspace_reached_by_a_link(
    tmp_path: Path,
) -> None:
    from types import SimpleNamespace

    from k4opt.plan.check import InputFile, _unchanged

    (tmp_path / "real").mkdir()
    (tmp_path / "real" / "a.root").write_text("1")
    (tmp_path / "space").symlink_to(tmp_path / "real")
    was = (0, 0, 0, 0)  # another size and time than it has now
    file = InputFile(str(tmp_path / "real" / "a.root"), 1, was)
    sample = SimpleNamespace(name="g", place=None)
    with pytest.raises(StudyError) as caught:
        _unchanged(sample, [file], tmp_path / "space")  # type: ignore[arg-type]
    assert caught.value.message == "a.root, a file of g, was edited"
    (tmp_path / "space2").mkdir()  # a directory of events in the workspace links elsewhere
    (tmp_path / "space2" / "events").symlink_to(tmp_path / "real")
    file = InputFile(str(tmp_path / "space2" / "events" / "a.root"), 1, was)
    with pytest.raises(StudyError) as caught:
        _unchanged(sample, [file], tmp_path / "space2")  # type: ignore[arg-type]
    assert caught.value.message == "events/a.root, a file of g, was edited"


def test_an_unset_variable_in_a_path_of_events_is_said(  # type: ignore[no-untyped-def]
    refused, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("MY_EVENTS", raising=False)
    monkeypatch.setenv("MY_DATA", str(tmp_path))
    error = refused(study(samples="samples: {g: {simulated: $MY_DATA/$MY_EVENTS/a.root}}\n"))
    assert error.message == "$MY_EVENTS is not set here, in $MY_DATA/$MY_EVENTS/a.root"
