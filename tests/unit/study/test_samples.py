"""Samples, their points, and which events they are."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

import pytest

from k4opt.study import StudyError, load
from k4opt.study.samples import (
    Point,
    Sample,
    check_events,
    identity,
    random_seed,
    samples_of,
)

type Write = Callable[..., Path]
GUN = "particle: gamma, energy: 10 GeV, theta: 90 deg"


def samples(write: Write, text: str, top: str = "") -> dict[str, Sample]:
    return samples_of(load(write(study=f"measurements: {{m: m.py:M}}\n{top}samples: {{{text}}}\n")))


def sample(write: Write, text: str, top: str = "") -> Sample:
    return samples(write, f"a: {{{text}}}", top)["a"]


def points(write: Write, text: str) -> tuple[Point, ...]:
    return sample(write, text).points


def refused(write: Write, text: str, top: str = "") -> StudyError:
    def check() -> None:
        found = samples(write, text, top)
        check_events(found, [point for each in found.values() for point in each.points])

    with pytest.raises(StudyError) as caught:
        check()
    return caught.value


def test_a_point_is_every_combination_of_the_lists(workspace: Write) -> None:
    found = points(
        workspace,
        "particle: [e-, gamma], energy: [1 GeV, 2 GeV], distribution: uniform, "
        "theta: [90 deg, {min: 10 deg, max: 20 deg}, {min: 30 deg, max: 50 deg, step: 10 deg}]",
    )
    assert len(found) == 2 * 2 * 5
    assert str(found[0]) == "a[particle: e-, energy: 1 GeV, theta: 90 deg]"
    assert str(found[1]) == "a[particle: e-, energy: 1 GeV, theta: {min: 10 deg, max: 20 deg}]"
    # how an interval is filled says nothing of a fixed angle
    assert [str(point.get("distribution")) for point in found[:2]] == ["None", "uniform"]


def test_a_list_of_one_is_that_one(workspace: Write) -> None:
    assert points(workspace, GUN) == points(workspace, GUN.replace("10 GeV", "[10 GeV]"))
    assert str(points(workspace, GUN)[0]) == "a"


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("particle: gamma, theta: 90 deg", "needs energy or momentum"),
        (f"{GUN}, momentum: 5 GeV", "has both energy and momentum"),
        ("particle: gamma, energy: 1 GeV", "samples.a needs theta"),
        ("particle: gama, energy: 1 GeV, theta: 9 deg", "did you mean gamma?"),
        ("particle: photon, energy: 1 GeV, theta: 9 deg", "write gamma"),
        ("particle: Pion, energy: 1 GeV, theta: 9 deg", "write pi-, pi+ or pi0"),
        ("particle: gamma, energy: 1, theta: 9 deg", "write 1 GeV"),
        ("particle: gamma, energy: 1 mm, theta: 9 deg", "takes a value in GeV, got 1 mm"),
        ("particle: gamma, energy: 0 GeV, theta: 9 deg", "must be larger than 0"),
        ("particle: gamma, energy: [1 GeV, 1000 MeV], theta: 9 deg", "has 1000 MeV twice"),
        ("particle: pi-, energy: 100 MeV, theta: 9 deg", "not above the mass of pi-"),
        (
            "particle: pi-, energy: {min: 1 GeV, max: 2 GeV}, theta: 9 deg",
            "write momentum: {min: ..., max: ...}",
        ),
        ("particle: gamma, energy: 1 GeV, theta: 190 deg", "from 0 deg to 180 deg"),
        (f"{GUN}, phi: {{min: 0 deg, max: 540 deg}}", "more than a full circle"),
        (f"{GUN}, phi: {{min: 0 deg, max: 360 deg, step: 90 deg}}", "0 deg and 360 deg are one"),
        ("particle: gamma, energy: 1 GeV, theta: {min: 1 deg, max: 2 deg}", "say how it is filled"),
        (
            "particle: gamma, energy: 1 GeV, distribution: eta, theta: {min: 0 deg, max: 2 deg}",
            "eta has no limit",
        ),
        (f"{GUN}, phi: [1.1 deg, 361.1 deg]", "1.1 deg and 361.1 deg are one"),
        (f"{GUN}, vertex: [1 mm, 2 mm, 3]", "write 3 mm"),
        (f"{GUN}, vertex: [1 mm, 2 mm, 3 mm], at: {{x: 1}}", "at is for files"),
        (f"{GUN}, skip: 5", "skip is for files"),
        ("simulated: a.root, energy: 1 GeV", "goes under at: {energy: ...}"),
        ("simulated: [a.root, a.root]", "reads a.root twice"),
        ("simulated: a.root, properties: {sqrt_s: 91 GeV}", "it goes under at:"),
        ("simulated: a.root, at: {vertex: 5 mm}", "files have none"),
        ("simulated: a.root, at: {sqrt_s: 91}", "write 91 GeV"),
        ("simulated: a.root, at: {x: 1}, properties: {x: 1}", "given under at: too"),
        ("simulated: a.root, simulation: {with: {a.b: 1}}", "already simulated"),
        ("reconstructed: a.root, reconstruction: x.py", "already reconstructed"),
        (f"{GUN}, simulation: {{with: {{random.seed: 5}}}}", "seed: at the top"),
        (f"{GUN}, simulation: {{with: {{numberOfEv: 5}}}}", "events_per_point:"),
        (f"{GUN}, simulation: {{with: {{gun.energy: 5}}}}", "the keys of the sample"),
        ("generated: a, simulation: {with: {vertexOffset: abc}}", "takes four numbers"),
        ("generated: a, simulation: {with: {crossingAngleBoost: true}}", "in rad"),
        ("generated: a, simulation: {with: {crossingAngleBoost: 15}}", "crossingAngleBoost"),
        (f"{GUN}, simulation: {{with: {{skipNEvents: 5}}}}", "skip: in a sample"),
        ('generated: "a\\nb"', "takes a path"),
        (f"{GUN}, simulation: {{with: {{steeringFile: x.py}}}}", "not supported"),
        (f"{GUN}, simulation: {{with: {{ui.commandsRun: x}}}}", "runs commands of Geant4"),
        (f"{GUN}, simulation: {{with: {{vertexOffset: 1}}}}", "a gun has vertex:"),
    ],
)
def test_a_sample_that_cannot_be_is_refused(workspace: Write, text: str, words: str) -> None:
    error = refused(workspace, f"a: {{{text}}}")
    assert words in str(error) and error.place is not None and error.place.line == 3


def test_an_option_that_changes_events_is_for_generated_events_of_one_sample(
    workspace: Write,
) -> None:
    options = "simulation: {with: {crossingAngleBoost: 0.015, vertexSigma: [0.01, 0, 3, 0]}}"
    found = sample(workspace, f"generated: a.hepmc, {options}")
    assert found.simulation == {"crossingAngleBoost": 0.015, "vertexSigma": [0.01, 0, 3, 0]}
    error = refused(workspace, f"a: {{{GUN}}}", f"{options}\n")
    assert error.code == "option-refused" and "of their sample" in str(error)


def test_more_points_than_meant_need_a_word(workspace: Write) -> None:
    text = "a: {particle: gamma, energy: {min: 1 GeV, max: 1000 GeV, step: 1 GeV}, theta: %s}"
    angles = text % "{min: 1 deg, max: 179 deg, step: 1 deg}"
    error = refused(workspace, angles)
    assert error.code == "points-many"
    assert "179,000 points, at most 100,000" in error.message
    assert error.hint == "if that is meant: --max-points 179000"
    study = load(workspace(study=f"measurements: {{m: m.py:M}}\nsamples: {{{angles}}}\n"))
    assert len(samples_of(study, 179_000)["a"].points) == 179_000


def test_a_hundred_thousand_points_take_seconds(workspace: Write) -> None:
    start = time.perf_counter()
    found = samples(
        workspace,
        "a: {particle: gamma, energy: {min: 1 GeV, max: 400 GeV, step: 1 GeV}, "
        "theta: {min: 1 deg, max: 125.5 deg, step: 0.5 deg}}",
    )
    check_events(found, found["a"].points)
    assert len(found["a"].points) == 100_000
    assert time.perf_counter() - start < 60


def test_files_are_one_point_with_its_conditions(workspace: Write) -> None:
    found = sample(
        workspace,
        "generated: [a.hepmc, b.hepmc], at: {sqrt_s: 240 GeV, tune: monash}, "
        "properties: {cross_section: 0.2 pb}, skip: 10",
        "events_per_point: 5\n",
    )
    [point] = found.points
    assert (found.source, found.files) == ("generated", ("a.hepmc", "b.hepmc"))
    assert (found.skip, found.events) == (10, 5)
    assert str(point.get("sqrt_s")) == "240 GeV" and point.get("tune") == "monash"
    assert [name for name, _ in point.properties] == ["cross_section"]
    assert point.get("cross_section") is None


def test_a_full_circle_may_start_anywhere(workspace: Write) -> None:
    [point] = points(workspace, f"{GUN}, phi: {{min: 152.07 deg, max: 512.07 deg}}")
    assert str(point.get("phi")).startswith("{min: 152.07 deg")


def test_reconstructed_events_are_not_reconstructed_again(workspace: Write) -> None:
    text = "simulated: x", "reconstructed: x"
    jobs = [sample(workspace, each, "reconstruction: r.py\n").reconstruction for each in text]
    assert jobs == [{"use": "r.py"}, None]


def test_a_sample_has_what_all_have_with_its_own_over_it(workspace: Write) -> None:
    top = (
        "events_per_point: 5\n"
        "simulation: {with: {physics.list: Q, physics.rangecut: 1*mm}}\n"
        "reconstruction: {use: a.py, directory: d, with: {A.b: 1, C.d: 2}}\n"
    )
    own = "simulation: {with: {physics.list: null, part.x: 3}}, reconstruction: "
    found = sample(
        workspace, f"{GUN}, events_per_point: 7, {own}{{with: {{A.b: 5, C.d: null}}}}", top
    )
    assert found.events == 7
    assert found.simulation == {"physics.rangecut": "1*mm", "part.x": 3}
    assert found.reconstruction == {"use": "a.py", "directory": "d", "with": {"A.b": 5}}
    assert sample(workspace, f"{GUN}, {own}b.py", top).reconstruction == {"use": "b.py"}
    assert sample(workspace, GUN, top).events == 5
    assert sample(workspace, GUN).reconstruction is None


def test_the_time_limit_of_a_reconstruction_is_for_its_job(workspace: Write) -> None:
    top = "reconstruction: {use: a.py, timeout: 1 h}\n"
    assert sample(workspace, GUN, top).timeouts == {"reconstruction": 3600}
    assert sample(workspace, f"{GUN}, reconstruction: b.py", top).timeouts == {}
    own = f"{GUN}, reconstruction: {{use: b.py, timeout: 2 h}}"
    assert sample(workspace, own, top).timeouts == {"reconstruction": 7200}


# --- which events ------------------------------------------------------------------------------


def events(write: Write, text: str, seed: int = 1, use: str = "search") -> int:
    found = sample(write, text)
    return random_seed(seed, identity(found, found.points[0]), "simulation", use)


@pytest.mark.parametrize(
    ("one", "other"),
    [
        (GUN, GUN.replace("10 GeV", "10000 MeV")),
        (GUN, GUN.replace("90 deg", "90.0 deg")),
        (GUN, f"{GUN}, phi: {{min: 0 deg, max: 360 deg}}"),
        (GUN, f"{GUN}, vertex: [0 mm, 0 cm, -0 mm]"),
        (GUN, f"{GUN}, distribution: uniform"),
        (GUN, f"{GUN}, events_per_point: 7"),
        (GUN, f"{GUN}, simulation: {{with: {{physics.list: Q}}}}"),
    ],
)
def test_the_way_it_is_written_changes_no_event(workspace: Write, one: str, other: str) -> None:
    assert events(workspace, one) == events(workspace, other)


@pytest.mark.parametrize(
    "other",
    [
        GUN.replace("10 GeV", "11 GeV"),
        GUN.replace("energy", "momentum"),
        GUN.replace("gamma", "e-"),
        f"{GUN}, stream: other",
        f"{GUN}, vertex: [0 mm, 0 mm, 1 mm]",
        f"{GUN}, phi: 0 deg",
    ],
)
def test_another_gun_or_stream_is_other_events(workspace: Write, other: str) -> None:
    assert events(workspace, GUN) != events(workspace, other)


def test_seed_use_and_stage_are_other_events_and_the_name_is_not(workspace: Write) -> None:
    found = samples(workspace, f"photons: {{{GUN}}}, cal: {{{GUN}}}")
    photons, cal = (identity(each, each.points[0]) for each in found.values())
    assert photons == cal
    seeds = {
        random_seed(seed, photons, stage, use)
        for seed in (1, 2)
        for stage in ("simulation", "reconstruction")
        for use in ("search", "inner", "confirm 1", "confirm 2")
    }
    assert len(seeds) == 16 and all(0 < seed < 2**31 for seed in seeds)


def test_the_events_of_a_gun_never_change(workspace: Write) -> None:
    """Results are compared across versions of k4Opt: these numbers are part of the format."""
    assert events(workspace, GUN) == 1334444335
    text = "particle: pi-, momentum: 5 GeV, theta: {min: 1 deg, max: 2 deg}, distribution: eta"
    assert events(workspace, f"{text}, stream: s, vertex: [0 mm, 0 mm, 5 cm]", 7) == 1539332442
    text = "particle: e-, momentum: {min: 1 GeV, max: 2 GeV}, theta: {min: 0.1 rad, max: 0.2 rad}"
    gun = sample(workspace, f"{text}, phi: 90 deg, distribution: cos(theta)")
    assert identity(gun, gun.points[0]) == (
        "",
        "distribution=cos(theta)",
        "momentum=1 GeV..2 GeV",
        "particle=e-",
        "phi=90 deg",
        "theta=0.1 rad..0.2 rad",
    )
    files = sample(workspace, "generated: [b.hepmc, a.hepmc], skip: 5")
    assert identity(files, files.points[0]) == (
        "",
        "first=5",
        "generated=a.hepmc",
        "generated=b.hepmc",
    )
    assert random_seed(7, ("", "generated=a"), "reconstruction", "confirm 1") == 5004848


def test_two_blocks_of_a_file_are_simulated_with_other_random_numbers(workspace: Write) -> None:
    text = "generated: x, events_per_point: 5"
    assert events(workspace, text) != events(workspace, f"{text}, skip: 5")
    assert events(workspace, text) == events(workspace, f"{text}, skip: 0")
    assert events(workspace, "generated: [x, y]") == events(workspace, "generated: [y, x]")


def test_adding_points_changes_no_other(workspace: Write) -> None:
    few = sample(workspace, GUN)
    many = sample(workspace, GUN.replace("10 GeV", "[5 GeV, 10 GeV]"))
    assert identity(few, few.points[0]) == identity(many, many.points[1])


@pytest.mark.parametrize(
    ("one", "other", "which"),
    [
        (GUN, GUN, "at particle: gamma, energy: 10 GeV, theta: 90 deg"),
        (GUN, GUN.replace("10 GeV", "[1 GeV, 10000 MeV]"), "at particle: gamma, energy: 10000 MeV"),
        (GUN, f"{GUN}, phi: {{min: 0 deg, max: 360 deg}}", "at particle: gamma"),
        (GUN, f"{GUN}, simulation: {{with: {{physics.list: Q}}}}", "at particle: gamma"),
        ("generated: x", "generated: x", "in x"),
        ("simulated: x, events_per_point: 5", "simulated: x, skip: 4", "in x"),
        ("simulated: x, stream: s", "simulated: x", "in x"),
        ("simulated: [x, y]", "simulated: [y, x]", "in x, y"),
        ("simulated: [x, y]", "simulated: y", "in y"),
        ("simulated: [x, y], events_per_point: 5", "simulated: x", "in x"),
        ("simulated: [x, y]", "simulated: y, skip: 5", "in y"),
        ("simulated: [x, y]", "simulated: y, events_per_point: 5", "in y"),
        ("simulated: [w, y], skip: 7", "simulated: [x, y], skip: 5", "in y"),
        ("simulated: [a, b, c, d, e]", "simulated: [e, d, c, b, a]", "in a, b, c and 2 more"),
        (f"{GUN}, phi: [1 deg, 9 deg]", f"{GUN}, phi: 9 deg", "at particle: gamma, energy: 10 GeV"),
    ],
)
def test_the_same_events_by_accident_are_refused(
    workspace: Write, one: str, other: str, which: str
) -> None:
    error = refused(workspace, f"photons: {{{one}}}, cal: {{{other}}}")
    assert error.code == "events-shared"
    assert error.message.startswith(f"photons and cal ask for the same events {which}")
    assert "the same events on purpose: give both the same stream" in (error.hint or "")


@pytest.mark.parametrize(
    ("one", "other"),
    [
        (GUN, f"{GUN}, stream: cal"),
        (f"{GUN}, stream: s", f"{GUN}, stream: s"),
        ("simulated: x, events_per_point: 5", "simulated: x, skip: 5"),
        ("simulated: x, stream: s", "simulated: x, stream: s"),
        ("simulated: x", "simulated: y"),
        # known when x is opened
        ("simulated: [x, y], events_per_point: 5", "simulated: y"),
        ("simulated: x", "simulated: [x, y], skip: 5"),
        ("simulated: x, events_per_point: 5", "simulated: [x, y], skip: 5"),
    ],
)
def test_other_events_and_the_same_on_purpose_are_allowed(
    workspace: Write, one: str, other: str
) -> None:
    found = samples(workspace, f"photons: {{{one}}}, cal: {{{other}}}")
    check_events(found, [point for each in found.values() for point in each.points])


def test_two_measurements_may_read_one_sample(workspace: Write) -> None:
    for text in (GUN, "simulated: x"):
        found = samples(workspace, f"a: {{{text}}}")
        check_events(found, [*found["a"].points, *found["a"].points])


def test_the_stream_that_is_advised_is_not_taken(workspace: Write) -> None:
    error = refused(workspace, f"x: {{{GUN}, stream: c}}, a: {{{GUN}}}, c: {{{GUN}}}")
    assert "give c a stream of its own, stream: c_2" in str(error)


def test_advice_for_a_file_read_to_its_end_says_what_has_to_change(workspace: Write) -> None:
    error = refused(workspace, "a: {simulated: x}, b: {simulated: x, skip: 5}")
    assert "give a events_per_point:, for now it reads all, and b a skip: beyond" in str(error)
    error = refused(workspace, "a: {simulated: [x, y]}, b: {simulated: y, skip: 5}")
    assert "independent events: give each files of its own" in str(error)


def test_files_have_to_last_for_every_use(workspace: Write) -> None:
    found = samples(
        workspace,
        "a: {simulated: x, events_per_point: 5}, b: {simulated: x, skip: 5, events_per_point: 5}",
    )
    used = [point for each in found.values() for point in each.points]
    check_events(found, used, blocks=1)
    with pytest.raises(StudyError, match="a and b ask for the same events in x") as caught:
        check_events(found, used, blocks=11)
    assert "give b skip: 55, because the confirmations of a read that far" in str(caught.value)
