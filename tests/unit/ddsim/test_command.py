"""The ddsim command line: generator translation, managed options, option translation, and
what a parameter of a problem can set."""

from __future__ import annotations

import copy
import math
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from k4opt.ddsim import (
    DdsimError,
    check_arguments,
    check_options,
    check_particle_gun,
    output_collections,
    settable_gun,
    settable_option,
    threads,
)
from k4opt.ddsim.command import ddsim_arguments, managed_conflict, option_args, particle_gun_args
from k4opt.frozen import freeze
from k4opt.program import Settable

GENERATOR: dict[str, Any] = {
    "particle": "gamma",
    "energy": {"value": 10, "unit": "GeV"},
    "vertex": {"value": [0, 0, 0], "unit": "mm"},
    "direction": {
        "distribution": "uniform",
        "theta": [60, 120],
        "phi": [0, 360],
        "unit": "deg",
    },
}


def args(generator: dict[str, Any]) -> tuple[str, ...]:
    return particle_gun_args(freeze(generator, "generator", DdsimError))


def test_generator_arguments_with_units() -> None:
    assert args(GENERATOR) == (
        "--enableGun",
        "--gun.particle=gamma",
        "--gun.multiplicity=1",
        "--gun.momentumMin=10*GeV",
        "--gun.momentumMax=10*GeV",
        "--gun.position=0*mm 0*mm 0*mm",
        "--gun.distribution=uniform",
        "--gun.thetaMin=60*deg",
        "--gun.thetaMax=120*deg",
        "--gun.phiMin=0*deg",
        "--gun.phiMax=360*deg",
    )


@pytest.mark.parametrize("distribution", ["cos(theta)", "uniform"])
def test_the_distribution_is_passed_to_ddsim_unchanged(distribution: str) -> None:
    generator = copy.deepcopy(GENERATOR)
    generator["direction"]["distribution"] = distribution
    assert f"--gun.distribution={distribution}" in args(generator)


def test_units_are_carried_into_the_expressions() -> None:
    generator = copy.deepcopy(GENERATOR)
    generator["energy"] = {"value": 500.5, "unit": "MeV"}
    generator["vertex"] = {"value": [1, -2.5, 3], "unit": "cm"}
    generator["direction"].update(theta=[0.5, 2.5], phi=[-1, 1], unit="rad")
    generated = args(generator)
    assert "--gun.momentumMin=500.5*MeV" in generated
    assert "--gun.momentumMax=500.5*MeV" in generated
    assert "--gun.position=1*cm -2.5*cm 3*cm" in generated
    assert "--gun.thetaMin=0.5*rad" in generated
    assert "--gun.phiMin=-1*rad" in generated


def test_a_range_of_momentum_is_filled_evenly() -> None:
    gun = GENERATOR | {"energy": {"min": 1, "max": 2.5, "unit": "GeV"}}
    assert {"--gun.momentumMin=1*GeV", "--gun.momentumMax=2.5*GeV"} <= set(args(gun))
    for wrong in ({"min": 0, "max": 1}, {"min": 2, "max": 1}, {"min": 1}):
        with pytest.raises(DdsimError, match=r"generation\.energy"):
            args(GENERATOR | {"energy": {**wrong, "unit": "GeV"}})


def test_a_particle_with_a_mass_is_fired_by_its_momentum() -> None:
    """ddsim's own ``--gun.energy`` is a momentum: with an energy, a proton would have another."""
    gun = GENERATOR | {"particle": "proton"}
    with pytest.raises(DdsimError, match=r"generation\.energy: is only for photons.*momentum"):
        args(gun)
    gun["momentum"] = gun.pop("energy")
    assert {"--gun.momentumMin=10*GeV", "--gun.momentumMax=10*GeV"} <= set(args(gun))
    assert args(gun | {"particle": "gamma"}) == args(GENERATOR)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_numbers_are_rejected(bad: float) -> None:
    energy = copy.deepcopy(GENERATOR)
    energy["energy"]["value"] = bad
    with pytest.raises(DdsimError, match="finite"):
        particle_gun_args(energy)  # a plain dict, as the public API accepts
    vertex = copy.deepcopy(GENERATOR)
    vertex["vertex"]["value"] = [0, bad, 0]
    with pytest.raises(DdsimError, match="finite"):
        particle_gun_args(vertex)


def test_vertex_defaults_to_the_origin_explicitly() -> None:
    generator = copy.deepcopy(GENERATOR)
    del generator["vertex"]
    assert "--gun.position=0*mm 0*mm 0*mm" in args(generator)


def edit(path: str, value: object) -> dict[str, Any]:
    generator = copy.deepcopy(GENERATOR)
    node = generator
    *parents, last = path.split(".")
    for key in parents:
        node = node[key]
    if value is KeyError:
        del node[last]
    else:
        node[last] = value
    return generator


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        ("direction.distribution", "ffbar", "cos"),
        ("direction.distribution", "uniform_solid_angle", "cos"),
        ("direction.distribution", KeyError, "missing"),
        ("direction.unit", "grad", "unit"),
        ("direction.theta", [120, 60], "larger"),
        ("direction.theta", [-10, 60], r"within \[0, 180\]"),
        ("direction.theta", [60, 181], r"within \[0, 180\]"),
        ("direction.phi", [0, 361], "full turn"),
        ("direction.extra", 1, "unknown"),
        ("energy.value", 0, "positive"),
        ("energy.value", "10", "number"),
        ("energy.unit", "eV", "unit"),
        ("vertex.value", [0, 0], "x, y, z"),
        ("vertex.unit", "km", "unit"),
        ("particle", "", "particle"),
        ("particle", "-x", "particle"),
        ("particle", 22, "particle"),
        ("particle", KeyError, "missing"),
        ("momentum", 1, "either energy or momentum, not both"),
        ("multiplicity", 2, "unknown"),
    ],
)
def test_unsupported_generator_settings_fail_instead_of_falling_back(
    path: str, value: object, message: str
) -> None:
    with pytest.raises(DdsimError, match=message):
        args(edit(path, value))


@pytest.mark.parametrize(
    "arg",
    [
        "--compactFile",
        "--compactFile=other.xml",
        "--outputFile=x.root",
        "-O",
        "-Ox.root",
        "--numberOfEvents",
        "-N",
        "-N5",
        "--random.seed",
        "--random.seed=1",
        "--random.enableEventSeed",
        "--enableGun",
        "-G",
        "--gun.energy=1*GeV",
        "--gun.distribution",
        "--gun",  # an abbreviation of managed options
        "--inputFiles",
        "-I",
        "--macroFile",
        "--runType",
        "--enableG4Gun",
        "--vertexSigma",
        "--compact",  # argparse accepts unique prefixes
        "--numberOf",
    ],
)
def test_managed_options_are_recognized_in_every_spelling(arg: str) -> None:
    assert managed_conflict(arg)


@pytest.mark.parametrize(
    "arg",
    [
        "--physics.list",
        "FTFP_BERT",
        "--crossingAngleBoost=0.015",
        "--part.keepAllParticles",
        "--steeringFile",
        "-S",
        "-j",
        "-j4",
        "-v",
        "--printLevel",
        "--action.calo",
        "--output.kernel",
        "--",
        "-",
        "-5",
        "",
    ],
)
def test_other_options_pass_through(arg: str) -> None:
    assert not managed_conflict(arg)


def build(options: Mapping[str, Any] | None = None, seed: int | None = 42) -> tuple[str, ...]:
    return ddsim_arguments(
        compact=Path("/run/geometry/c.xml"),
        output=Path("/run/simulation/out.root"),
        events=7,
        seed=seed,
        particle_gun=freeze(GENERATOR, "generator", DdsimError),
        options=options or {},
    )


def test_options_follow_the_managed_ones_in_order() -> None:
    built = build({"physics.list": "FTFP_BERT", "part.keepAllParticles": True, "printLevel": 3})
    user = ("--physics.list=FTFP_BERT", "--part.keepAllParticles=True", "--printLevel=3")
    assert built[-len(user) :] == user
    assert built[0] == "--compactFile=/run/geometry/c.xml"
    assert "--outputFile=/run/simulation/out.root" in built
    assert "--numberOfEvents=7" in built
    assert built[len(built) - len(user) - 2] == "--random.seed=42"


def test_each_event_has_a_seed_of_its_own_so_that_candidates_share_their_primaries() -> None:
    assert "--random.enableEventSeed" in build(seed=42)


def test_seed_is_optional() -> None:
    assert not any(a.startswith("--random") for a in build(seed=None))


# ddsim's argparse (nightly 2026-10-20): flags take no value, a few options repeat or take
# several values, every other option takes one
@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ({"physics.list": "FTFP_BERT"}, ("--physics.list=FTFP_BERT",)),
        ({"physics.rangecut": 0.7}, ("--physics.rangecut=0.7",)),
        ({"numberOfThreads": 4}, ("--numberOfThreads=4",)),
        ({"crossingAngleBoost": 0.015}, ("--crossingAngleBoost=0.015",)),
        ({"crossingAngleBoost": -0.015}, ("--crossingAngleBoost=-0.015",)),
        ({"part.minimalKineticEnergy": "1*MeV"}, ("--part.minimalKineticEnergy=1*MeV",)),
        ({"part.keepAllParticles": False}, ("--part.keepAllParticles=False",)),
        ({"enableDetailedShowerMode": True}, ("--enableDetailedShowerMode",)),
        ({"geometry.enableDebugVolumes": True}, ("--geometry.enableDebugVolumes",)),
        ({"outputConfig.forceEDM4HEP": True}, ("--outputConfig.forceEDM4HEP",)),
        ({"action.run": ["A", "B"]}, ("--action.run=A", "--action.run=B")),
        ({"action.event": "A"}, ("--action.event=A",)),
        (
            {"meta.eventParameters": ["a/F=1", "b/I=2"]},
            ("--meta.eventParameters", "a/F=1", "b/I=2"),
        ),
        (
            {"physics.list": "QGSP_BERT", "printLevel": 4},
            ("--physics.list=QGSP_BERT", "--printLevel=4"),
        ),
    ],
)
def test_options_are_written_the_way_ddsim_reads_them(
    options: dict[str, Any], expected: tuple[str, ...]
) -> None:
    assert option_args(options) == expected


@pytest.mark.parametrize(
    ("options", "match"),
    [
        ({"enableDetailedShowerMode": False}, "cannot switch a flag off"),
        ({"geometry.enableDebugVolumes": "yes"}, "is a flag: write true"),
        ({"physics.list": ["FTFP_BERT"]}, "reads a single value"),
        ({"physics": {"list": "FTFP_BERT"}}, "full ddsim name"),
        ({"physics.list": None}, "must be the name of a physics list, such as FTFP_BERT, got None"),
        ({"physics.list": " "}, "must be the name of a physics list"),
        ({"physics.list": False}, "must be the name of a physics list"),
        ({"physics.list": 3}, "must be the name of a physics list"),
        ({"physics.pdgfile": False}, "must be the path of a file, got False"),
        ({"part.userParticleHandler": None}, "must be a text, a number or a boolean"),
        ({"part.userParticleHandler": " "}, "must be a text, a number or a boolean"),
        ({"physics.rangecut": float("nan")}, "finite"),
        ({"action.run": []}, "must not be an empty list"),
        ({"--physics.list": "x"}, "without the leading --"),
        ({"physics.list.x": "x"}, "as `ddsim --help` names it"),
        ({"enableDetailed": True}, "full option name"),
        ({"steeringFile": "steer.py"}, "executes it as Python"),
        ({"steering": "steer.py"}, "executes it as Python"),  # ddsim accepts the prefix
        ({"skipNEvents": 3}, "k4opt chooses the events"),
        ({"ui.commandsConfigure": "/control/execute /abs/y.mac"}, "/control/execute is not"),
        ({"ui.commands": "/run/verbose 1; /control/shell rm x"}, "/control/shell is not"),
        ({"ui.commandsPostRun": "/control/loop m.mac i 0 3 1"}, "/control/loop is not"),
        ({"dumpParameter": True}, "exits without simulating"),
        ({"physicsList": "QGSP_BERT"}, "overrides physics.list; write physics.list"),
        ({"physicsL": "QGSP_BERT"}, "overrides physics.list; write physics.list"),
        ({"numberOfEvents": 3}, "the events are the study's"),
        ({"numberOf": 3}, "the events are the study's"),
        ({"random.seed": 3}, "derived from the study's seed"),
        ({"compactFile": "c.xml"}, "the geometry comes from the problem"),
        ({"outputFile": "o.root"}, "chooses the output file"),
        ({"outputConfig.forceLCIO": True}, "reads the output as EDM4hep"),
        ({"outputConfig.forceDD4HEP": True}, "reads the output as EDM4hep"),
        ({"runType": "vis"}, "batch mode"),
        ({"gun.energy": "1*GeV"}, "primaries come from the generation stage"),
        ({"inputFiles": "other.hepmc"}, "primaries come from the generation stage"),
        ({"enableGun": True}, "primaries come from the generation stage"),
        ({"numberOfThreads": 0}, "must be a positive integer of threads, got 0"),
        ({"numberOfThreads": "4"}, "must be a positive integer of threads, got '4'"),
        ({"numberOfThreads": True}, "must be a positive integer of threads"),
        ({"numberOfThreads": 2.0}, "must be a positive integer of threads"),
        ({"numberOfThr": 2}, r"write the full option name \(numberOfThreads\)"),
        ({"crossingAngleBoost": "15*mrad"}, r"plain number in rad.*got '15\*mrad'"),
        ({"crossingAngleBoost": 15}, "plain number in rad.*got 15"),  # meant in mrad
        ({"crossingAngleBoost": True}, "plain number in rad"),
        ({"crossingAngleBoost": math.nan}, "plain number in rad"),
        ({"crossingAngleBoost": -math.pi / 2}, "plain number in rad"),
        ({"crossingAngle": 0.015}, r"write the full option name \(crossingAngleBoost\)"),
    ],
)
def test_options_that_cannot_be_written_faithfully_are_rejected(
    options: dict[str, Any], match: str
) -> None:
    with pytest.raises(DdsimError, match=match) as raised:
        build(options)
    assert str(raised.value).startswith(f"simulation.{next(iter(options))}: ")


def test_the_threads_ddsim_simulates_with_are_its_number_of_threads() -> None:
    assert threads({}) == 1
    assert threads({"physics.list": "FTFP_BERT", "numberOfThreads": 4}) == 4
    assert build({"numberOfThreads": 4})[-1] == "--numberOfThreads=4"
    with pytest.raises(DdsimError, match="positive integer of threads"):
        threads({"numberOfThreads": -1})


def test_plain_python_lists_are_accepted() -> None:
    assert particle_gun_args(GENERATOR) == args(GENERATOR)


def test_ui_commands_that_read_no_file_are_passed_on() -> None:
    assert "--ui.commandsConfigure=/run/verbose 1" in build(
        {"ui.commandsConfigure": "/run/verbose 1"}
    )


@pytest.mark.parametrize("key", ["meta.eventParameters", "meta.runParameters"])
@pytest.mark.parametrize(
    "injected", ["--random.seed=999", "--compactFile=other.xml", "-N1", "--steeringFile=x.py", "--"]
)
def test_metadata_cannot_introduce_another_option(key: str, injected: str) -> None:
    with pytest.raises(DdsimError, match="metadata values must not start"):
        build({key: ["tag/I=1", injected]})


@pytest.mark.parametrize("events", [0, -4, True, 2.0, "3"])
def test_invalid_event_counts_are_rejected(events: Any) -> None:
    with pytest.raises(DdsimError, match="events"):
        ddsim_arguments(
            compact=Path("c.xml"),
            output=Path("o.root"),
            events=events,
            seed=None,
            particle_gun=GENERATOR,
            options={},
        )


@pytest.mark.parametrize("seed", [True, 1.5, "1"])
def test_invalid_seeds_are_rejected(seed: Any) -> None:
    with pytest.raises(DdsimError, match="seed"):
        ddsim_arguments(
            compact=Path("c.xml"),
            output=Path("o.root"),
            events=1,
            seed=seed,
            particle_gun=GENERATOR,
            options={},
        )


def test_an_input_file_replaces_the_particle_gun() -> None:
    built = ddsim_arguments(
        compact=Path("/run/c.xml"),
        output=Path("/run/o.root"),
        events=7,
        seed=42,
        input_file=Path("/data/zh.hepmc"),
        options={"physics.list": "FTFP_BERT"},
    )
    assert "--inputFiles=/data/zh.hepmc" in built
    assert not any(a.startswith(("--gun", "--enableGun")) for a in built)
    assert built[-1] == "--physics.list=FTFP_BERT"


@pytest.mark.parametrize("input_file", [None, Path("/data/zh.hepmc")])
def test_exactly_one_of_particle_gun_and_input_file_is_needed(input_file: Path | None) -> None:
    gun = None if input_file is None else GENERATOR
    # neither (file None, gun None) and both (file given, gun given) are refused
    with pytest.raises(DdsimError, match="exactly one of particle_gun and input_file"):
        ddsim_arguments(
            compact=Path("c.xml"),
            output=Path("o.root"),
            events=1,
            seed=None,
            particle_gun=gun,
            input_file=input_file,
            options={},
        )


def test_the_expected_output_names_a_collection_after_each_readout() -> None:
    # as ddsim wrote them for CLD_o2_v09: a hit collection per readout, contributions next to
    # the calorimeter ones, and the particles and the event header
    assert output_collections(["ECalBarrelCollection", "VertexBarrelCollection"]) == {
        "ECalBarrelCollection",
        "ECalBarrelCollectionContributions",
        "VertexBarrelCollection",
        "VertexBarrelCollectionContributions",
        "MCParticles",
        "EventHeader",
    }


# --- what a parameter of a problem can set -------------------------------------------------


def test_a_parameter_can_set_the_particle_energy_and_momentum_of_the_gun() -> None:
    assert settable_gun("particle") == Settable("text")
    for key in ("energy", "momentum"):
        assert settable_gun(key) == Settable("quantity", ("MeV", "GeV", "TeV"))
    for key in ("direction", "vertex", "multiplicity"):
        with pytest.raises(DdsimError, match="can set only the particle, energy and momentum"):
            settable_gun(key)


def test_a_parameter_can_set_a_single_valued_ddsim_option() -> None:
    assert settable_option("physics.rangecut") == Settable("expression")
    assert settable_option("part.minimalKineticEnergy") == Settable("expression")


@pytest.mark.parametrize(
    ("key", "reason"),
    [
        ("physics.pdgfile", "it names a file"),
        ("numberOfThreads", "how many processors the simulation keeps busy"),
        ("enableDetailedShowerMode", "it is a flag"),
        ("part.enableDetailedHitsAndParticleInfo", "it is a flag"),
        ("action.run", "it takes a list of values"),
        ("meta.eventParameters", "it takes a list of values"),
        ("random.seed", "an option that k4opt sets itself"),
        ("gun.energy", "an option that k4opt sets itself"),
        ("steeringFile", "--steeringFile is not supported"),
        ("physics.pdg", "write the full option name"),
    ],
)
def test_options_a_parameter_cannot_set(key: str, reason: str) -> None:
    with pytest.raises(DdsimError, match=reason):
        settable_option(key)


def test_a_pending_key_of_the_gun_is_not_missing() -> None:
    gun = {key: value for key, value in GENERATOR.items() if key != "energy"}
    with pytest.raises(DdsimError, match=r"missing required key\(s\) \['momentum \(or energy"):
        check_particle_gun(gun)
    check_particle_gun(gun, pending={"energy"})
    check_particle_gun(gun | {"particle": "pi0"}, pending={"momentum"})
    with pytest.raises(DdsimError, match="is only for photons"):
        check_particle_gun(gun | {"particle": "pi0"}, pending={"energy"})
    with pytest.raises(DdsimError, match="let the parameter set the momentum of pi0"):
        check_particle_gun(gun | {"particle": "pi0"}, pending={"energy"})
    with pytest.raises(DdsimError, match="either energy or momentum, not both"):
        check_particle_gun(GENERATOR, pending={"momentum"})
    with pytest.raises(DdsimError, match=r"generation\.energy: is given, but a parameter sets it"):
        check_particle_gun(GENERATOR, pending={"energy"})
    with pytest.raises(DdsimError, match="can set only the particle, energy and momentum"):
        check_particle_gun(gun, pending={"energy", "vertex"})
    bad = gun | {"direction": GENERATOR["direction"] | {"theta": [60, 200]}}
    with pytest.raises(DdsimError, match=r"direction\.theta: must lie within"):
        check_particle_gun(bad, pending={"energy"})  # what the gun gives is checked in full


def test_a_pending_option_is_settable_and_not_given() -> None:
    check_options({"physics.list": "FTFP_BERT"}, pending={"physics.rangecut"})
    with pytest.raises(DdsimError, match=r"simulation\.physics\.list: is given, but a parameter"):
        check_options({"physics.list": "FTFP_BERT"}, pending={"physics.list"})
    with pytest.raises(DdsimError, match="it is a flag"):
        check_options({}, pending={"enableDetailedShowerMode"})


def test_the_arguments_are_checked_with_what_parameters_set() -> None:
    gun = {key: value for key, value in GENERATOR.items() if key != "energy"}
    check_arguments(events=1, seed=None, particle_gun=gun, options={}, pending_gun={"energy"})
    with pytest.raises(DdsimError, match="missing required"):
        check_arguments(events=1, seed=None, particle_gun=gun, options={})
    with pytest.raises(DdsimError, match="events must be a positive integer"):
        check_arguments(events=0, seed=None, particle_gun=GENERATOR, options={})
    # a gun that a file replaces is not read
    check_arguments(events=1, seed=None, input_file=Path("e.hepmc"), options={})


@pytest.mark.parametrize("first", [0, -1, True, 1.5, "5"])
def test_the_first_event_is_a_later_one_of_a_file(first: Any) -> None:
    with pytest.raises(DdsimError, match="first_event"):
        ddsim_arguments(
            compact=Path("d.xml"),
            output=Path("o.root"),
            events=1,
            seed=None,
            input_file=Path("a.hepmc"),
            first_event=first,
            options={},
        )


def test_the_particles_of_a_gun_are_not_boosted() -> None:
    event_file = Path("e.hepmc")
    boost = {"crossingAngleBoost": 0.015}
    check_arguments(events=1, seed=None, input_file=event_file, options=boost)
    check_arguments(
        events=1,
        seed=None,
        input_file=event_file,
        options={},
        pending_options={"crossingAngleBoost"},
    )
    build({"crossingAngleBoost": 0})
    refused = "simulation.crossingAngleBoost: is for samples with an event file"
    with pytest.raises(DdsimError, match=refused):
        build(boost)
    with pytest.raises(DdsimError, match=refused):
        check_arguments(events=1, seed=None, particle_gun=GENERATOR, options=boost)
    with pytest.raises(DdsimError, match=f"{refused}.*take this sample out of the parameter"):
        check_arguments(
            events=1,
            seed=None,
            particle_gun=GENERATOR,
            options={},
            pending_options={"crossingAngleBoost"},
        )
