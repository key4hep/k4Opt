"""How often a measurement is made, and on which points."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from k4opt import Bins, Collection, Events, Measurement, Metric, Results, Setting
from k4opt.plan import Output, Parameters, Run, outputs_of, runs_of
from k4opt.study import StudyError, load
from k4opt.study.reading import Map
from k4opt.study.samples import samples_of
from k4opt.study.values import value_of

type Write = Callable[..., Path]
FULL = "{min: 0 deg, max: 360 deg}"


class Alone(Measurement):
    p = Collection("Track")
    events = Events("reconstruction", p)
    size = Metric("mm")


class Fit(Measurement):
    p = Collection("Track")
    showers = Events("simulation", p, along="energy", min_points=2, min_events=100)
    calibration = Events("simulation", p, follows=True)
    term = Metric("%")
    curve = Metric("%", along="energy")


class Compare(Measurement):
    p = Collection("Track")
    a = Events("reconstruction", p)
    b = Events("reconstruction", p, follows=True)
    difference = Metric("1")


class CompareB(Compare):
    a = Events("reconstruction", Compare.p, follows=True)
    b = Events("reconstruction", Compare.p)


class TwoCalibrations(Measurement):
    p = Collection("Track")
    jets = Events("simulation", p, along="energy", min_points=2)
    em = Events("simulation", p, follows=True)
    had = Events("simulation", p, along="energy", follows=True)
    term = Metric("%")


class OverTheta(Measurement):
    p = Collection("Track")
    s = Events("simulation", p, along="theta")
    c = Events("simulation", p, follows=True)
    worst = Metric("%")


class Angles(OverTheta):
    c = Events("simulation", OverTheta.p, along="theta", follows=True)


class Selection(Measurement):
    p = Collection("ReconstructedParticle")
    signal = Events("reconstruction", p)
    backgrounds = Events("reconstruction", p, along="sample", follows=True)
    significance = Metric("1")


class Curve(Measurement):
    p = Collection("Track")
    events = Events("reconstruction", p)
    momentum: Bins = Setting("GeV")
    efficiency = Metric("%", along="momentum")


class Worst(Measurement):
    values = Results(along="theta")
    worst = Metric(values)


class Ratio(Measurement):
    x = Results("mm")
    y = Results("mm", follows=True)
    ratio = Metric("1")


class Count(Measurement):
    channels = Metric("1")


class FitResults(Measurement):
    values = Results(along="energy", min_points=3)
    slope = Metric("1")


class Calibrated(Measurement):
    p = Collection("Track")
    e = Events("simulation", p)
    cal = Events("simulation", p, along="theta", follows=True)
    size = Metric("mm")


class Response(Measurement):
    p = Collection("Track")
    e = Events("simulation", p)
    cal = Events("simulation", p, along="energy", follows=True)
    response = Metric("1", along="energy")


class Contributions(Selection):
    contribution = Metric("1", along="sample")


class Found(Measurement):
    p = Collection("Track")
    events = Events("reconstruction", p)
    found = Metric("1")
    lost = Metric("1")


class Total(Measurement):
    values = Results("1", along="sample")
    total = Metric("1")


class Each(Measurement):
    value = Results("1")
    size = Metric("mm")


class WithResult(Measurement):
    p = Collection("Track")
    e = Events("reconstruction", p)
    w = Results("mm", follows=True)
    size = Metric("mm")


CLASSES = {
    each.__name__: each
    for each in (
        *(Alone, Fit, Compare, CompareB, TwoCalibrations, OverTheta, Selection, Curve),
        *(Worst, Ratio, Count, FitResults, Calibrated, Response, Contributions, Each, WithResult),
        *(Total, Found, Angles),
    )
}


class Planned:
    """A study's measurements, planned one after another."""

    def __init__(self, study: Path) -> None:
        document = load(study)
        self.samples = samples_of(document)
        self.runs: dict[str, tuple[Run, ...]] = {}
        self.outputs: dict[str, Output] = {}
        self.notes: list[str] = []
        measurements = document.data["measurements"]
        assert isinstance(measurements, Map)
        for name, entry in measurements.items():
            assert isinstance(entry, Map)
            declared = CLASSES[str(entry["use"]).rpartition(":")[2]].k4opt
            given = entry.get("with", Map())
            assert isinstance(given, Map)
            place = measurements.places[name]
            runs, notes = runs_of(
                name, declared, given, place, self.samples, self.outputs, Parameters({}, ())
            )
            lists = {}
            if "momentum" in given:
                lists["momentum"] = (value_of("1 GeV", place), value_of("5 GeV", place))
            self.outputs |= outputs_of(name, declared, runs, given, self.outputs, lists)
            self.runs[name] = runs
            self.notes += notes

    def of(self, name: str = "m") -> list[dict[str, list[str]]]:
        return [
            {key: [show(point) for point in points] for key, points in run.inputs.items()}
            for run in self.runs[name]
        ]


def show(point) -> str:  # type: ignore[no-untyped-def]
    axes = [str(point.get(axis)) for axis in ("particle", "energy", "theta", "phi")]
    return " ".join([point.sample, *(x for x in axes if x not in ("None", FULL))])


@pytest.fixture
def planned(workspace: Write) -> Callable[..., Planned]:
    def plan(cls: str, given: str, samples: str, more: str = "") -> Planned:
        text = f"seed: 1\nevents_per_point: 1000\nsamples:\n{samples}"
        text += f"measurements:\n  m: {{use: 'm.py:{cls}', with: {given}}}\n{more}"
        return Planned(workspace(study=text))

    return plan


@pytest.fixture
def refused(planned: Callable[..., Planned]) -> Callable[..., StudyError]:
    def refuse(*args: str) -> StudyError:
        with pytest.raises(StudyError) as caught:
            planned(*args)
        return caught.value

    return refuse


def gun(name: str, energy: str, theta: str, more: str = "", particle: str = "gamma") -> str:
    return f"  {name}: {{particle: {particle}, energy: {energy}, theta: {theta}{more}}}\n"


CAL = gun("cal", "9 GeV", "90 deg")
SHOWERS = gun("showers", "[1 GeV, 5 GeV, 10 GeV]", "[90 deg, 40 deg]")
FIT = "{showers: showers, calibration: {sample: cal, every: energy}}"

# --- the table of what happens --------------------------------------------------------------------


def test_one_result_for_each_angle_with_its_own_calibration(planned) -> None:  # type: ignore[no-untyped-def]
    plan = planned("Fit", FIT, SHOWERS + gun("cal", "20 GeV", "[40 deg, 90 deg]"))
    assert plan.of() == [
        {
            "showers": [f"showers gamma {e} GeV {theta} deg" for e in (1, 5, 10)],
            "calibration": [f"cal gamma 20 GeV {theta} deg"],
        }
        for theta in (90, 40)
    ]
    assert [str(run.at) for run in plan.runs["m"]] == ["m[theta: 90 deg]", "m[theta: 40 deg]"]
    assert plan.notes == ["m: calibration is used for every energy"]


def test_a_calibration_at_one_angle_is_not_taken_for_the_other(planned, refused) -> None:  # type: ignore[no-untyped-def]
    samples = SHOWERS + gun("cal", "20 GeV", "90 deg")
    error = refused("Fit", FIT, samples)
    assert error.code == "points-unmatched"
    assert error.message == "showers is at theta: 40 deg, and calibration has 90 deg"
    assert error.hint == ("if cal serves all, write it as {sample: cal, every: [energy, theta]}")
    plan = planned("Fit", FIT.replace("energy", "[energy, theta]"), samples)
    assert [run["calibration"] for run in plan.of()] == [["cal gamma 20 GeV 90 deg"]] * 2
    assert plan.notes == ["m: calibration is used for every energy and theta"]


@pytest.mark.parametrize("energy", ["20 GeV", "5 GeV"])
def test_a_calibration_at_one_energy_has_to_say_so(refused, energy: str) -> None:  # type: ignore[no-untyped-def]
    error = refused(
        "Fit",
        "{showers: showers, calibration: cal}",
        SHOWERS + gun("cal", energy, "[90 deg, 40 deg]"),
    )
    assert error.code == "points-unmatched"
    assert (
        error.message
        == f"showers combines energy: 1 GeV; 5 GeV; 10 GeV, but calibration has {energy}"
    )
    assert error.hint == "if cal serves all, write it as {sample: cal, every: energy}"


def test_what_nobody_measures_would_be_simulated_for_nothing(refused) -> None:  # type: ignore[no-untyped-def]
    error = refused("Fit", FIT, SHOWERS + gun("cal", "20 GeV", "[90 deg, 40 deg, 20 deg]"))
    assert error.code == "points-unmatched"
    assert "cal at particle: gamma, energy: 20 GeV, theta: 20 deg is given to" in error.message
    assert "no showers goes with it" in error.message
    assert error.hint == (
        "leave it out: write [{sample: cal, at: {theta: 90 deg}, every: energy}, "
        "{sample: cal, at: {theta: 40 deg}, every: energy}]"
    )


def test_a_fit_combines_only_what_was_made_alike(planned, refused) -> None:  # type: ignore[no-untyped-def]
    low, high = gun("low", "[1 GeV, 2 GeV]", "90 deg"), "[20 GeV, 50 GeV]"
    cal = gun("cal", "20 GeV", "90 deg", ", stream: c")
    given = FIT.replace("showers: showers", "showers: [low, high]")
    assert len(planned("Fit", given, low + gun("high", high, "90 deg") + cal).runs["m"]) == 1

    options = ", simulation: {with: {physics.list: QGSP_BERT}}"
    error = refused("Fit", given, low + gun("high", high, "90 deg", options) + cal)
    assert error.code == "points-mixed"
    assert error.message == (
        "showers combines low and high, which differ in simulation.physics.list: "
        "not given, QGSP_BERT"
    )
    error = refused(
        "Fit", given, low + gun("high", "[2 GeV, 9 GeV]", "90 deg", ", stream: h") + cal
    )
    assert error.message == "showers has energy: 2 GeV twice, in low and high"


def test_an_incomplete_grid_is_fitted_with_what_it_has(planned) -> None:  # type: ignore[no-untyped-def]
    samples = (
        gun("a", "[10 GeV, 50 GeV, 100 GeV]", "90 deg")
        + gun("b", "[5 GeV, 10 GeV]", "20 deg")
        + gun("cal", "20 GeV", "[90 deg, 20 deg]")
    )
    plan = planned("Fit", FIT.replace("showers: showers", "showers: [a, b]"), samples)
    assert [len(run["showers"]) for run in plan.of()] == [3, 2]
    assert plan.notes[1] == (
        "m: showers has not the same values of energy everywhere: "
        "3 at theta: 90 deg; 2 at theta: 20 deg"
    )


FILES = """\
  zh_240: {generated: zh_240.hepmc}
  zh_365: {generated: zh_365.hepmc}
  ww_240: {generated: ww_240.hepmc}
  ww_365: {generated: ww_365.hepmc}
  zz_240: {generated: zz_240.hepmc}
"""


def test_signals_say_at_which_condition_they_are(planned, refused) -> None:  # type: ignore[no-untyped-def]
    given = "{signal: [zh_240, zh_365], backgrounds: [ww_240, ww_365, zz_240]}"
    error = refused("Selection", given, FILES)
    assert error.code == "points-ambiguous"
    assert error.message == (
        "signal gets zh_240 and zh_365, which differ only in their name: "
        "nothing says what of backgrounds belongs to which"
    )
    assert error.hint == (
        "if ww_240 and ww_365 and zz_240 serve all, write [{sample: ww_240, every: sample}, "
        "{sample: ww_365, every: sample}, {sample: zz_240, every: sample}]; otherwise write one "
        "measurement for each, or say with at: in the samples what differs"
    )
    at = FILES
    for energy in ("240", "365"):
        at = at.replace(f"_{energy}.hepmc", f"_{energy}.hepmc, at: {{sqrt_s: {energy} GeV}}")
    plan = planned("Selection", given, at)
    assert plan.of() == [
        {"signal": ["zh_240"], "backgrounds": ["ww_240", "zz_240"]},
        {"signal": ["zh_365"], "backgrounds": ["ww_365"]},
    ]
    # with one signal nothing is ambiguous, but nothing says that the conditions are the same
    plan = planned("Selection", "{signal: zh_240, backgrounds: [ww_240, zz_240]}", FILES)
    assert plan.of() == [{"signal": ["zh_240"], "backgrounds": ["ww_240", "zz_240"]}]
    assert plan.notes == [
        "m: nothing says at which conditions ww_240 and zh_240 and zz_240 were made (at:)"
    ]


def test_conditions_may_be_written_in_any_order(planned) -> None:  # type: ignore[no-untyped-def]
    samples = (
        "  zh: {generated: zh.hepmc, at: {sqrt_s: 240 GeV, tune: A}}\n"
        "  ww: {generated: ww.hepmc, at: {tune: A, sqrt_s: 240 GeV}}\n"
        "  zz: {generated: zz.hepmc, at: {sqrt_s: 0.24 TeV, tune: A}}\n"
    )
    plan = planned("Selection", "{signal: zh, backgrounds: [ww, zz]}", samples)
    assert plan.of() == [{"signal": ["zh"], "backgrounds": ["ww", "zz"]}]


@pytest.mark.parametrize("cls", ["Compare", "CompareB"])
def test_two_reconstructions_of_the_same_events(planned, refused, cls: str) -> None:  # type: ignore[no-untyped-def]
    new = ", stream: s, reconstruction: {with: {x: 1}}"
    old = gun("old", "[10 GeV, 50 GeV]", "90 deg", ", stream: s")
    plan = planned(cls, "{a: old, b: new}", old + gun("new", "[10 GeV, 50 GeV]", "90 deg", new))
    assert plan.of() == [
        {"a": [f"old gamma {e} GeV 90 deg"], "b": [f"new gamma {e} GeV 90 deg"]} for e in (10, 50)
    ]
    names = ("a", "b") if cls == "Compare" else ("b", "a")
    assert f"m: {' and '.join(names)} read the same events" in plan.notes
    assert any("made differently: reconstruction.x" in note for note in plan.notes)
    more = gun("new", "[10 GeV, 50 GeV, 100 GeV]", "90 deg", new)
    assert refused(cls, "{a: old, b: new}", old + more).code == "points-unmatched"


def test_a_point_is_given_once(refused) -> None:  # type: ignore[no-untyped-def]
    given = "{signal: zh_240, backgrounds: [ww_240, zz_240, ww_240]}"
    error = refused("Selection", given, FILES)
    assert (error.code, error.message) == ("points-mixed", "ww_240 is given twice to backgrounds")


# --- harder cases ---------------------------------------------------------------------------------


def test_three_axes_and_two_calibrations(planned, refused) -> None:  # type: ignore[no-untyped-def]
    angles = "[90 deg, 40 deg, 20 deg]"
    samples = (
        gun("jet", "[10 GeV, 50 GeV]", angles, ", phi: [0 deg, 90 deg]", "pi-")
        + gun("em", "20 GeV", angles, "", "e-")
        + gun("had", "[10 GeV, 50 GeV]", angles, "", "proton")
    )
    error = refused("TwoCalibrations", "{jets: jet, em: em, had: had}", samples)
    assert error.message == f"jets is at phi: 0 deg, and em has {FULL}"
    given = "{jets: jet, em: {sample: em, every: [energy, phi]}, had: {sample: had, every: phi}}"
    plan = planned("TwoCalibrations", given, samples)
    assert len(plan.runs["m"]) == 6
    assert plan.of()[3] == {
        "jets": ["jet pi- 10 GeV 40 deg 90 deg", "jet pi- 50 GeV 40 deg 90 deg"],
        "em": ["em e- 20 GeV 40 deg"],
        "had": ["had proton 10 GeV 40 deg", "had proton 50 GeV 40 deg"],
    }
    assert "m: jets is pi-, em is e-" in plan.notes
    fewer = samples.replace("proton, energy: [10 GeV, 50 GeV]", "proton, energy: 10 GeV")
    assert refused("TwoCalibrations", given, fewer).message == (
        "jets combines energy: 10 GeV; 50 GeV, but had combines 10 GeV"
    )


def test_combining_an_axis_does_not_hide_it(planned, refused) -> None:  # type: ignore[no-untyped-def]
    samples = gun("s", "10 GeV", "[90 deg, 20 deg]") + gun("c", "10 GeV", "90 deg", ", stream: c")
    error = refused("OverTheta", "{s: s, c: c}", samples)
    assert error.message == "s combines theta: 90 deg; 20 deg, but c has 90 deg"
    assert len(planned("OverTheta", "{s: s, c: {sample: c, every: theta}}", samples).of()) == 1
    error = refused("OverTheta", "{s: s, c: {sample: c, every: [theta, thetta]}}", samples)
    assert (error.message, error.hint) == (
        "every: thetta is no axis of s or c",
        "did you mean theta?",
    )


def test_each_particle_goes_with_its_own(planned, refused) -> None:  # type: ignore[no-untyped-def]
    two = gun("s", "10 GeV", "90 deg", "", "[pi-, proton]")
    own = two + gun("c", "10 GeV", "90 deg", ", stream: c", "[proton, pi-]")
    assert planned("Compare", "{a: s, b: c}", own).of() == [
        {"a": [f"s {x} 10 GeV 90 deg"], "b": [f"c {x} 10 GeV 90 deg"]} for x in ("pi-", "proton")
    ]
    one = two + gun("c", "10 GeV", "90 deg", ", stream: c", "pi-")
    error = refused("Compare", "{a: s, b: c}", one)
    assert error.hint == "if c serves all, write it as {sample: c, every: particle}"
    assert len(planned("Compare", "{a: s, b: {sample: c, every: particle}}", one).of()) == 2


def test_backgrounds_are_whatever_particle(planned) -> None:  # type: ignore[no-untyped-def]
    samples = (
        gun("s", "10 GeV", "90 deg", "", "[pi-, proton]")
        + gun("e", "10 GeV", "90 deg", "", "e-")
        + gun("k", "10 GeV", "90 deg", "", "kaon-")
    )
    plan = planned("Selection", "{signal: s, backgrounds: [e, k]}", samples)
    assert [run["backgrounds"] for run in plan.of()] == [
        ["e e- 10 GeV 90 deg", "k kaon- 10 GeV 90 deg"]
    ] * 2


def test_two_ways_to_simulate_share_one_calibration(planned, refused) -> None:  # type: ignore[no-untyped-def]
    samples = (
        gun("old", "[1 GeV, 5 GeV]", "90 deg", ", stream: s")
        + gun("new", "[1 GeV, 5 GeV]", "90 deg", ", stream: s, reconstruction: {with: {x: 1}}")
        + gun("cal", "[1 GeV, 5 GeV]", "90 deg", ", stream: c")
    )
    error = refused("Compare", "{a: [old, new], b: cal}", samples)
    assert error.code == "points-ambiguous"
    assert error.hint == (
        "if cal serves all, write it as {sample: cal, every: sample}; "
        "otherwise write one measurement for each"
    )
    plan = planned("Compare", "{a: [old, new], b: {sample: cal, every: sample}}", samples)
    assert [run["a"][0].split()[0] for run in plan.of()] == ["old", "old", "new", "new"]
    assert [run.at.get("sample") for run in plan.runs["m"]] == ["old"] * 2 + ["new"] * 2


def test_at_selects_points(planned, refused) -> None:  # type: ignore[no-untyped-def]
    samples = SHOWERS + gun("cal", "[20 GeV, 30 GeV]", "[90 deg, 40 deg]")
    error = refused("Fit", FIT, samples)
    assert error.code == "points-ambiguous"
    assert error.message == "calibration has 2 for each showers, one is needed"
    assert error.hint == (
        "leave out every: energy, so that each goes with its own, "
        "or select one with at: {energy: ...}; it has 20 GeV; 30 GeV"
    )
    given = "{showers: showers, calibration: {sample: cal, at: {energy: 30000 MeV}, every: energy}}"
    assert planned("Fit", given, samples).of()[0]["calibration"] == ["cal gamma 30 GeV 90 deg"]
    error = refused("Fit", given.replace("30000 MeV", "40 GeV"), samples)
    assert (error.message, error.hint) == ("cal has no energy: 40 GeV", "it has 20 GeV; 30 GeV")
    error = refused("Fit", given.replace("energy: 30000 MeV", "momentum: 1 GeV"), samples)
    assert error.message == "cal has no momentum"


@pytest.mark.parametrize(
    ("cls", "given", "samples", "message", "hint"),
    [
        (
            "Alone",
            "{events: muon}",
            gun("muons", "1 GeV", "90 deg"),
            "there is no sample muon",
            "did you mean muons?",
        ),
        ("Alone", "{}", gun("muons", "1 GeV", "90 deg"), "m needs events", "a sample: muons"),
        (
            "Alone",
            "{events: 5}",
            gun("muons", "1 GeV", "90 deg"),
            "events takes a sample, got 5",
            None,
        ),
        (
            "Fit",
            FIT,
            gun("showers", "1 GeV", "90 deg") + CAL,
            "showers needs 2 values of energy, and has 1",
            None,
        ),
        (
            "Fit",
            FIT,
            SHOWERS.replace("energy", "momentum") + CAL,
            "showers is combined along energy, which showers does not have",
            "write energy: in the sample instead of momentum:",
        ),
        (
            "Fit",
            FIT,
            gun("showers", "[1 GeV, {min: 2 GeV, max: 3 GeV}]", "90 deg") + CAL,
            "showers is combined along energy, so each point needs one value; "
            "showers has {min: 2 GeV, max: 3 GeV}",
            None,
        ),
        (
            "Fit",
            FIT,
            gun("showers", "[1 GeV, 2 GeV]", "90 deg", ", events_per_point: 50") + CAL,
            "showers needs 100 events per point, showers has 50",
            None,
        ),
        (
            "Compare",
            "{a: {sample: x, every: theta}, b: x}",
            gun("x", "1 GeV", "90 deg"),
            "a leads, so every: has no meaning for it",
            None,
        ),
    ],
)
def test_what_cannot_be_measured(refused, cls, given, samples, message, hint) -> None:  # type: ignore[no-untyped-def]
    error = refused(cls, given, samples)
    assert (error.message, error.hint) == (message, hint)


# --- results of other measurements ----------------------------------------------------------------

THETAS = gun("s", "[1 GeV, 5 GeV]", "[90 deg, 40 deg, 20 deg]", "", "mu-")


def test_a_metric_has_the_points_of_its_measurement(planned) -> None:  # type: ignore[no-untyped-def]
    more = "  worst: {use: 'm.py:Worst', with: {values: m.size}}\n"
    plan = planned("Alone", "{events: s}", THETAS, more)
    assert len(plan.outputs["m.size"].points) == 6
    assert [str(run.at) for run in plan.runs["worst"]] == [
        "worst[energy: 1 GeV]",
        "worst[energy: 5 GeV]",
    ]
    assert plan.outputs["worst.worst"].unit == "mm"


def test_a_curve_has_a_point_for_each_entry(planned) -> None:  # type: ignore[no-untyped-def]
    plan = planned("Fit", FIT, SHOWERS + gun("cal", "20 GeV", "[90 deg, 40 deg]"))
    points = plan.outputs["m.curve"].points
    assert [str(point) for point in points[:2]] == [
        "m.curve[theta: 90 deg, energy: 1 GeV]",
        "m.curve[theta: 90 deg, energy: 5 GeV]",
    ]
    assert len(points) == 6
    given = "{events: s, momentum: [1 GeV, 5 GeV, 9 GeV]}"
    curve = planned("Curve", given, gun("s", "5 GeV", "[90 deg, 20 deg]"))
    assert len(curve.outputs["m.efficiency"].points) == 4


def test_a_curve_cannot_have_an_axis_of_its_events(refused) -> None:  # type: ignore[no-untyped-def]
    given = "{events: s, momentum: [1 GeV, 5 GeV, 9 GeV]}"
    samples = gun("s", "5 GeV", "90 deg").replace("energy", "momentum")
    error = refused("Curve", given, samples)
    assert error.message == (
        "m.efficiency is a curve along momentum, in which events has a value too"
    )


def test_results_are_matched_like_events(planned, refused) -> None:  # type: ignore[no-untyped-def]
    two = gun("old", "[1 GeV, 5 GeV]", "90 deg", ", stream: s") + gun(
        "new", "[1 GeV, 5 GeV]", "90 deg", ", stream: s, reconstruction: {with: {x: 1}}"
    )
    more = (
        "  n: {use: 'm.py:Alone', with: {events: [new, old]}}\n"
        "  r: {use: 'm.py:Ratio', with: {x: m.size, y: n.size}}\n"
    )
    plan = planned("Alone", "{events: [old, new]}", two, more)
    pairs = [
        [str(run.inputs[name][0].get("sample")) for name in ("x", "y")] for run in plan.runs["r"]
    ]
    assert pairs == [["old", "old"]] * 2 + [["new", "new"]] * 2
    one = (
        "  r: {use: 'm.py:Ratio', with: {x: {metric: m.size, at: {sample: new}}, "
        "y: {metric: m.size, at: {sample: old}}}}\n"
    )
    error = refused("Alone", "{events: [old, new]}", two, one)
    assert error.message == "x is at sample: new, and y has old"
    both = one.replace("sample: old}}", "sample: old}, every: sample}")
    assert len(planned("Alone", "{events: [old, new]}", two, both).runs["r"]) == 2


def test_results_of_two_samples_of_one_measurement_are_read_apart(planned) -> None:  # type: ignore[no-untyped-def]
    samples = gun("photons", "50 GeV", "90 deg") + gun("pions", "50 GeV", "90 deg", "", "pi0")
    pick = "{{metric: m.size, at: {{sample: {}}}}}"
    given = f"x: {pick.format('photons')}, y: {pick.format('pions')}"
    more = f"  r: {{use: 'm.py:Ratio', with: {{{given}}}}}\n"
    plan = planned("Alone", "{events: [photons, pions]}", samples, more)
    [run] = plan.runs["r"]
    assert [run.inputs[name][0].get("particle") for name in "xy"] == ["gamma", "pi0"]


def test_results_have_the_unit_that_is_read(refused, planned) -> None:  # type: ignore[no-untyped-def]
    ratio = "  r: {use: 'm.py:Ratio', with: {x: m.significance, y: m.significance}}\n"
    samples = gun("s", "1 GeV", "90 deg") + gun("b", "1 GeV", "90 deg", "", "e-")
    error = refused("Selection", "{signal: s, backgrounds: b}", samples, ratio)
    assert (error.code, error.message) == ("unit-wrong", "x takes results in mm, got 1")


def test_a_measurement_without_inputs_is_made_once(planned) -> None:  # type: ignore[no-untyped-def]
    plan = planned("Count", "{}", gun("s", "1 GeV", "90 deg"))
    assert plan.runs["m"] == (Run(plan.runs["m"][0].at, {}),)
    assert [str(point) for point in plan.outputs["m.channels"].points] == ["m.channels"]


def test_many_points_are_matched_quickly(planned) -> None:  # type: ignore[no-untyped-def]
    many = "{min: 1 GeV, max: 100 GeV, step: 1 GeV}"
    angles = "{min: 10 deg, max: 170 deg, step: 2 deg}"
    samples = gun("a", many, angles) + gun("b", many, angles, ", stream: b")
    assert len(planned("Compare", "{a: a, b: b}", samples).runs["m"]) == 8100


def test_results_are_combined_over_samples_that_continue_each_other(planned) -> None:  # type: ignore[no-untyped-def]
    samples = gun("barrel", "[1 GeV, 2 GeV]", "[90 deg, 70 deg]") + gun(
        "forward", "[1 GeV, 2 GeV]", "[40 deg, 20 deg]"
    )
    more = "  worst: {use: 'm.py:Worst', with: {values: m.size}}\n"
    plan = planned("Alone", "{events: [barrel, forward]}", samples, more)
    assert [len(run.inputs["values"]) for run in plan.runs["worst"]] == [4, 4]
    one = "  worst: {use: 'm.py:Worst', with: {values: {metric: m.size, at: {sample: barrel}}}}\n"
    plan = planned("Alone", "{events: [barrel, forward]}", samples, one)
    assert [len(run.inputs["values"]) for run in plan.runs["worst"]] == [2, 2]

    samples = gun("low", "[1 GeV, 2 GeV]", "90 deg") + gun("high", "[50 GeV, 99 GeV]", "90 deg")
    more = "  fit: {use: 'm.py:FitResults', with: {values: m.size}}\n"
    plan = planned("Alone", "{events: [low, high]}", samples, more)
    assert [len(run.inputs["values"]) for run in plan.runs["fit"]] == [4]


def test_two_detector_responses_are_not_combined(planned) -> None:  # type: ignore[no-untyped-def]
    samples = gun("old", "1 GeV", "[90 deg, 40 deg]", ", stream: s") + gun(
        "new", "1 GeV", "[90 deg, 40 deg]", ", stream: s"
    )
    more = "  worst: {use: 'm.py:Worst', with: {values: m.size}}\n"
    plan = planned("Alone", "{events: [old, new]}", samples, more)
    assert [str(run.at) for run in plan.runs["worst"]] == [
        "worst[sample: old]",
        "worst[sample: new]",
    ]


def test_what_a_follower_combines_is_where_the_leading_input_is(planned, refused) -> None:  # type: ignore[no-untyped-def]
    samples = gun("e", "10 GeV", "[90 deg, 40 deg]") + gun(
        "cal", "10 GeV", "[20 deg, 30 deg]", ", stream: c"
    )
    error = refused("Calibrated", "{e: e, cal: cal}", samples)
    assert error.message == "e has theta: 90 deg, but cal combines 20 deg; 30 deg"
    assert error.hint == "if cal serves all, write it as {sample: cal, every: theta}"
    plan = planned("Calibrated", "{e: e, cal: {sample: cal, every: theta}}", samples)
    assert [len(run["cal"]) for run in plan.of()] == [2, 2]
    assert plan.notes == ["m: cal is used for every theta"]


def test_the_name_of_a_signal_is_not_that_of_a_background(planned, refused) -> None:  # type: ignore[no-untyped-def]
    same = "at: {sqrt_s: 240 GeV}}\n"
    samples = "".join(
        f"  {name}: {{generated: {name}.hepmc, {same}" for name in ("zh", "hnunu", "ww", "zz")
    )
    every = "[{sample: ww, every: sample}, {sample: zz, every: sample}]"
    error = refused("Contributions", f"{{signal: [zh, hnunu], backgrounds: {every}}}", samples)
    assert error.message == (
        "m.contribution is a curve along sample, in which signal has a value too"
    )
    assert error.hint == "write one measurement for each signal"
    plan = planned("Selection", f"{{signal: [zh, hnunu], backgrounds: {every}}}", samples)
    assert len(plan.runs["m"]) == 2
    error = refused("Selection", "{signal: [zh, hnunu], backgrounds: [ww, zz]}", samples)
    assert error.hint == (
        "if ww and zz serve all, write [{sample: ww, every: sample}, "
        "{sample: zz, every: sample}]; otherwise write one measurement for each, "
        "or say with at: in the samples what differs"
    )

    at = FILES
    for energy in ("240", "365"):
        at = at.replace(f"_{energy}.hepmc", f"_{energy}.hepmc, at: {{sqrt_s: {energy} GeV}}")
    given = "{signal: [zh_240, zh_365], backgrounds: [ww_240, ww_365, zz_240]}"
    more = "  each: {use: 'm.py:Each', with: {value: m.contribution}}\n"
    plan = planned("Contributions", given, at, more)
    assert [str(run.at.get("sample")) for run in plan.runs["each"]] == [
        "ww_240",
        "zz_240",
        "ww_365",
    ]


def test_every_belongs_to_the_sample_it_is_written_for(planned, refused) -> None:  # type: ignore[no-untyped-def]
    at = "  cosmics: {generated: cosmics.hepmc}\n"
    for name in ("zh", "ww"):
        for energy in (240, 365):
            file = f"{name}{energy}"
            at += f"  {file}: {{generated: {file}.hepmc, at: {{sqrt_s: {energy} GeV}}}}\n"
    given = "{signal: [zh240, zh365], backgrounds: [ww240, ww365, COSMICS]}"
    error = refused("Selection", given.replace("COSMICS", "cosmics"), at)
    assert error.message == "cosmics is given to backgrounds, but no signal goes with it"
    assert (
        error.hint
        == "leave it out, or write it as {sample: cosmics, every: sqrt_s} to use it for all"
    )
    given = given.replace("COSMICS", "{sample: cosmics, every: sqrt_s}")
    plan = planned("Selection", given, at)
    assert [run["backgrounds"] for run in plan.of()] == [["ww240", "cosmics"], ["ww365", "cosmics"]]
    assert "m: cosmics in backgrounds is used for every sqrt_s" in plan.notes


def test_a_hint_can_be_followed_one_sample_at_a_time(planned, refused) -> None:  # type: ignore[no-untyped-def]
    samples = (
        gun("s", "[10 GeV, 50 GeV]", "[90 deg, 40 deg]")
        + gun("cal_b", "20 GeV", "90 deg")
        + gun("cal_e", "[5 GeV, 20 GeV]", "40 deg")
    )
    b, e = "cal_b", "{sample: cal_e, at: {energy: 20 GeV}}"
    error = refused("Fit", f"{{showers: s, calibration: [{b}, {e}]}}", samples)
    b = "{sample: cal_b, every: energy}"
    assert error.hint == f"if cal_b serves all, write it as {b}"
    error = refused("Fit", f"{{showers: s, calibration: [{b}, {e}]}}", samples)
    e = "{sample: cal_e, at: {energy: 20 GeV}, every: energy}"
    assert error.hint == f"if cal_e serves all, write it as {e}"
    plan = planned("Fit", f"{{showers: s, calibration: [{b}, {e}]}}", samples)
    assert [run["calibration"] for run in plan.of()] == [
        ["cal_b gamma 20 GeV 90 deg"],
        ["cal_e gamma 20 GeV 40 deg"],
    ]


def test_events_go_with_the_result_of_the_same_sample(planned) -> None:  # type: ignore[no-untyped-def]
    samples = gun("old", "1 GeV", "90 deg", ", stream: s") + gun(
        "new", "1 GeV", "90 deg", ", stream: s"
    )
    more = "  n: {use: 'm.py:WithResult', with: {e: [new, old], w: m.size}}\n"
    plan = planned("Alone", "{events: [old, new]}", samples, more)
    pairs = [
        (run.inputs["e"][0].sample, run.inputs["w"][0].get("sample")) for run in plan.runs["n"]
    ]
    assert pairs == [("new", "new"), ("old", "old")]


def test_a_curve_of_a_calibration_needs_a_class_of_its_own(refused) -> None:  # type: ignore[no-untyped-def]
    samples = gun("e", "10 GeV", "90 deg") + gun("cal", "[5 GeV, 20 GeV]", "90 deg")
    error = refused("Response", "{e: e, cal: {sample: cal, every: energy}}", samples)
    assert error.message == "m.response is a curve along energy, in which e has a value too"
    assert error.hint == "measure the curve of cal with a class of its own"


@pytest.mark.parametrize(
    "given", ["{signal: [], backgrounds: [ww_240]}", "{signal: zh_240, backgrounds: []}"]
)
def test_an_input_is_not_empty(refused, given: str) -> None:  # type: ignore[no-untyped-def]
    assert refused("Selection", given, FILES).message.endswith("is empty")


def test_the_hints_lead_to_the_calibration_of_the_same_angle(planned, refused) -> None:  # type: ignore[no-untyped-def]
    samples = (
        gun("old", "10 GeV", "[90 deg, 40 deg]", ", stream: s")
        + gun("new", "10 GeV", "[90 deg, 40 deg]", ", stream: s")
        + gun("cb", "10 GeV", "90 deg", ", stream: c")
        + gun("ce", "10 GeV", "40 deg", ", stream: c")
    )
    both = "[{sample: cb, every: sample}, {sample: ce, every: sample}]"
    error = refused("Compare", "{a: [old, new], b: [cb, ce]}", samples)
    assert error.message.startswith("a gets old and new, which differ only in their name")
    assert f"if cb and ce serve all, write {both};" in error.hint
    error = refused("Compare", "{a: [old, new], b: [{sample: cb, every: sample}, ce]}", samples)
    assert error.hint.startswith("if ce serves all, write it as {sample: ce, every: sample};")
    plan = planned("Compare", f"{{a: [old, new], b: {both}}}", samples)
    pairs = [(run["a"][0], run["b"][0]) for run in plan.of()]
    assert pairs == [
        ("old gamma 10 GeV 90 deg", "cb gamma 10 GeV 90 deg"),
        ("old gamma 10 GeV 40 deg", "ce gamma 10 GeV 40 deg"),
        ("new gamma 10 GeV 90 deg", "cb gamma 10 GeV 90 deg"),
        ("new gamma 10 GeV 40 deg", "ce gamma 10 GeV 40 deg"),
    ]


def test_a_background_without_conditions_can_serve_all_signals(refused) -> None:  # type: ignore[no-untyped-def]
    samples = "".join(f"  {n}: {{generated: {n}.hepmc}}\n" for n in ("zh", "hnn", "ww", "zz"))
    given = "{signal: [zh, hnn], backgrounds: [{sample: ww, every: sample}, zz]}"
    error = refused("Selection", given, samples)
    assert error.message == "zz is given to backgrounds, but no signal goes with it"
    assert "write it as {sample: zz, every: sample} to use it for all" in error.hint


def test_a_curve_over_samples_has_one_value_for_each(refused) -> None:  # type: ignore[no-untyped-def]
    samples = gun("s", "10 GeV", "90 deg") + gun("b", "10 GeV", "90 deg").replace(
        "gamma", "[e-, pi-]"
    )
    error = refused("Contributions", "{signal: s, backgrounds: b}", samples)
    assert error.message == (
        "m.contribution is a curve along sample, and backgrounds has several points of b"
    )


def test_a_sample_is_not_combined_with_itself(refused) -> None:  # type: ignore[no-untyped-def]
    samples = "".join(f"  {n}: {{generated: {n}.hepmc}}\n" for n in ("zh", "hnn", "ww", "zz"))
    more = (
        "  n: {use: 'm.py:Contributions', with: {signal: hnn, backgrounds: [ww, zz]}}\n"
        "  t: {use: 'm.py:Total', with: {values: [m.contribution, n.contribution]}}\n"
    )
    error = refused("Contributions", "{signal: zh, backgrounds: [ww, zz]}", samples, more)
    assert error.message == "values has sample: ww twice, in m.contribution and n.contribution"


def test_a_background_that_is_missing_at_one_energy_is_noted(planned) -> None:  # type: ignore[no-untyped-def]
    samples = "".join(
        f"  {n}{e}: {{generated: {n}{e}.hepmc, at: {{sqrt_s: {e} GeV}}}}\n"
        for n in ("zh", "ww", "zz")
        for e in (240, 365)
    )
    given = "{signal: [zh240, zh365], backgrounds: [ww240, ww365, zz240]}"
    assert planned("Selection", given, samples).notes == [
        "m: backgrounds has not the same number of samples everywhere: "
        "2 at sqrt_s: 240 GeV; 1 at sqrt_s: 365 GeV"
    ]


def test_a_value_and_an_interval_of_theta_are_on_one_axis(planned) -> None:  # type: ignore[no-untyped-def]
    theta = "[90 deg, {min: 10 deg, max: 80 deg}], distribution: uniform"
    samples = gun("s", "10 GeV", theta) + gun("c", "10 GeV", "90 deg", ", stream: c")
    more = "  worst: {use: 'm.py:Worst', with: {values: m.size}}\n"
    plan = planned("Alone", "{events: s}", samples, more)
    [run] = plan.runs["worst"]
    assert len(run.inputs["values"]) == 2
    assert plan.notes == []
    plan = planned("Compare", "{a: s, b: {sample: c, every: theta}}", samples)
    assert len(plan.runs["m"]) == 2


@pytest.mark.parametrize("cls", ["OverTheta", "Calibrated"])
def test_an_interval_filled_in_another_way_is_no_match(refused, cls: str) -> None:  # type: ignore[no-untyped-def]
    full, inputs = "{min: 10 deg, max: 80 deg}", CLASSES[cls].k4opt.inputs
    samples = gun("s", "10 GeV", full, ", distribution: uniform")
    samples += gun("c", "10 GeV", full, ", distribution: eta, stream: c")
    lead, follower = inputs
    error = refused(cls, f"{{{lead}: s, {follower}: c}}", samples)
    assert error.message == f"{lead} has distribution: uniform, but {follower} has eta"
    assert error.hint == "if c serves all, write it as {sample: c, every: distribution}"


def test_the_hint_names_the_axis_that_differs(planned, refused) -> None:  # type: ignore[no-untyped-def]
    samples = gun("a", "[1 GeV, 5 GeV]", "90 deg")
    samples += gun("b", "[1 GeV, 5 GeV]", "[90 deg, 40 deg]", ", stream: b")
    error = refused("Compare", "{a: a, b: b}", samples)
    needed = "{sample: b, at: {theta: 90 deg}}"
    assert error.hint == f"leave it out: write {needed}"
    plan = planned("Compare", f"{{a: a, b: {needed}}}", samples)
    assert [run["b"] for run in plan.of()] == [["b gamma 1 GeV 90 deg"], ["b gamma 5 GeV 90 deg"]]


def test_a_hint_names_the_sample_where_the_vertex_differs(planned, refused) -> None:  # type: ignore[no-untyped-def]
    samples = gun("prompt", "[1 GeV, 10 GeV]", "90 deg")
    samples += gun("displaced", "[1 GeV, 10 GeV]", "90 deg", ", vertex: [20 mm, 0 mm, 0 mm]")
    more = "  n: {use: 'm.py:Alone', with: {events: [prompt, displaced]}}\n"
    ratio = "  r: {{use: 'm.py:Ratio', with: {{x: m.size, y: {}}}}}\n"
    error = refused("Alone", "{events: prompt}", samples, more + ratio.format("n.size"))
    wanted = "{metric: n.size, at: {sample: prompt}}"
    assert error.hint == f"leave it out: write {wanted}"
    plan = planned("Alone", "{events: prompt}", samples, more + ratio.format(wanted))
    assert len(plan.runs["r"]) == 2
    every = ratio.format("{metric: n.size, every: vertex}")
    error = refused("Alone", "{events: prompt}", samples, more + every)
    assert "at: {sample: ...}" in error.hint


def test_different_metrics_of_one_measurement_are_combined(planned) -> None:  # type: ignore[no-untyped-def]
    samples = gun("barrel", "10 GeV", "90 deg") + gun("endcap", "10 GeV", "30 deg")
    more = "  t: {use: 'm.py:Total', with: {values: [m.found, m.lost]}}\n"
    plan = planned("Found", "{events: [barrel, endcap]}", samples, more)
    assert len(plan.runs["t"]) == 2


def test_what_differs_in_more_than_the_name_is_named(refused) -> None:  # type: ignore[no-untyped-def]
    samples = "".join(f"  {n}: {{generated: {n}.hepmc}}\n" for n in ("zh", "hnn"))
    samples += "".join(
        f"  {n}: {{generated: {n}.hepmc, at: {{sqrt_s: 240 GeV}}}}\n" for n in ("ww", "zz")
    )
    error = refused("Selection", "{signal: [zh, hnn], backgrounds: [ww, zz]}", samples)
    assert error.message == "backgrounds is at sqrt_s: 240 GeV, and signal says no sqrt_s"


def test_the_hint_for_one_sample_too_many_can_be_followed(planned, refused) -> None:  # type: ignore[no-untyped-def]
    same = [gun(name, "10 GeV", "90 deg", f", stream: {name}") for name in ("old", "new", "third")]
    more = "  n: {use: 'm.py:Alone', with: {events: [old, new, third]}}\n"
    ratio = "  r: {{use: 'm.py:Ratio', with: {{x: m.size, y: {}}}}}\n"
    study = "{events: [old, new]}", "".join(same)
    error = refused("Alone", *study, more + ratio.format("n.size"))
    wanted = "[{metric: n.size, at: {sample: old}}, {metric: n.size, at: {sample: new}}]"
    assert error.hint == f"leave it out: write {wanted}"
    assert len(planned("Alone", *study, more + ratio.format(wanted)).runs["r"]) == 2


def test_every_distribution_belongs_to_its_own_interval(planned, refused) -> None:  # type: ignore[no-untyped-def]
    low = "{min: 10 deg, max: 40 deg}, distribution: "
    samples = gun("e", "10 GeV", f"{low}uniform") + gun("b", "10 GeV", "90 deg")
    samples += gun("ce", "10 GeV", f"{low}eta") + gun("cb", "10 GeV", "90 deg", ", stream: c")
    error = refused("Angles", "{s: [e, b], c: [cb, ce]}", samples)
    wanted = "{sample: ce, every: distribution}"
    assert error.hint == f"if ce serves all, write it as {wanted}"
    plan = planned("Angles", f"{{s: [e, b], c: [cb, {wanted}]}}", samples)
    assert len(plan.runs["m"]) == 1
