"""Whether a study can run: its detector, files, collections and settings. Two of the detector's
constants are ``InnerTracker_Barrel_radius_0`` (127 mm) and ``_radius_1`` (400 mm)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from k4opt import event_files
from k4opt.event_files import EventFile
from k4opt.hashing import stat_of
from k4opt.plan import Checked, candidate_of, check, plan_of, settings_with
from k4opt.study import StudyError, load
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


# --- settings from the detector -------------------------------------------------------------------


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


def test_a_reconstruction_that_is_not_there(checked: Make, refused, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    text = study("reconstruction: {use: reco.py, geometry_option: g}\n", cls="Tracks")
    assert "there is no reco.py" in refused(text).message
    (tmp_path / "reco.py").touch()
    [note] = checked(text).notes
    assert note.startswith("m: whether the reconstruction of g writes Tracks is not checked")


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
        ("b.txt", "b.txt"),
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
