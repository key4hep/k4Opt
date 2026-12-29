"""A sample whose particle gun gives ``values`` stands for one ordinary sample per value."""

from __future__ import annotations

import copy
import re
from collections.abc import Callable
from typing import Any

import pytest

from k4opt.problem import (
    ProblemConfigError,
    ProblemSpec,
    Statistics,
    parse_problem,
)
from k4opt.problem.candidate import configure
from k4opt.problem.config import objectives_of
from k4opt.problem.statistics import check_statistics
from tests.support.problems import document

SHOWER = "calo.single_particle_shower"


@pytest.fixture
def doc() -> dict[str, Any]:
    """Photons of two energies, and pions of one."""
    made: dict[str, Any] = document()
    photons = made["samples"].pop("gamma")
    pions = copy.deepcopy(photons)
    pions["generation"] |= {"particle": "pi-", "momentum": pions["generation"].pop("energy")}
    photons["generation"]["energy"] = {"values": [10, 45.6], "unit": "GeV"}
    made["samples"] = {"photons": photons, "pions": pions}
    made["evaluators"][SHOWER] |= {"samples": ["photons", "pions"], "settings": {}}
    return made


def gun(doc: dict[str, Any]) -> dict[str, Any]:
    generation: dict[str, Any] = doc["samples"]["photons"]["generation"]
    return generation


def seeds(spec: ProblemSpec) -> dict[str, int | None]:
    given = Statistics(42, dict.fromkeys(spec.samples, 10))
    samples = configure(spec, {"ecal_cell_size": 6.0}, given).samples
    return {name: sample.stages["simulation"].seed for name, sample in samples.items()}


def test_each_value_is_a_sample_as_if_written_so(doc: dict[str, Any]) -> None:
    scanned = parse_problem(doc)
    assert scanned.scans == {"photons": ("photons_10gev", "photons_45p6gev")}
    photons = doc["samples"].pop("photons")
    for name, value in (("photons_10gev", 10), ("photons_45p6gev", 45.6)):
        each = copy.deepcopy(photons)
        each["generation"]["energy"] = {"value": value, "unit": "GeV"}
        doc["samples"][name] = each
    doc["samples"]["pions"] = doc["samples"].pop("pions")  # in the same order
    doc["evaluators"][SHOWER]["samples"] = ["photons_10gev", "photons_45p6gev", "pions"]
    written = parse_problem(doc)
    # what is planned, run and recorded knows of no scan
    assert scanned.to_dict() == written.to_dict()
    assert parse_problem(scanned.to_dict()) == scanned
    assert seeds(scanned) == seeds(written)


def test_another_value_leaves_the_others_as_they_are(doc: dict[str, Any]) -> None:
    before = parse_problem(doc)
    gun(doc)["energy"]["values"].insert(0, 1)
    after = parse_problem(doc)
    assert list(after.samples)[:3] == ["photons_1gev", "photons_10gev", "photons_45p6gev"]
    assert all(after.samples[name] == before.samples[name] for name in before.samples)
    assert seeds(before).items() <= seeds(after).items()


@pytest.mark.parametrize(
    ("change", "suffixes", "titles"),
    [
        (
            {"particle": {"values": ["gamma", "e-"]}, "energy": None, "momentum": 5},
            ["gamma", "eminus"],
            ["gamma", "e-"],
        ),
        ({"theta": [[10, 25], [89.5, 89.5]]}, ["10to25deg", "89p5deg"], ["10–25 deg", "89.5 deg"]),
        ({"phi": [[-10, 0.0]]}, ["m10to0deg"], ["-10–0 deg"]),
        (
            {"vertex": {"values": [[0, 0, 0], [0, 0, -1.5]], "unit": "cm"}},
            ["0_0_0cm", "0_0_m1p5cm"],
            ["[0, 0, 0] cm", "[0, 0, -1.5] cm"],
        ),
        (
            {"energy": {"values": [1, 2], "unit": "TeV"}, "theta": [[10, 20], [20, 30]]},
            ["1tev_10to20deg", "1tev_20to30deg", "2tev_10to20deg", "2tev_20to30deg"],
            ["1 TeV, 10–20 deg", "1 TeV, 20–30 deg", "2 TeV, 10–20 deg", "2 TeV, 20–30 deg"],
        ),
    ],
)
def test_every_setting_of_the_gun_takes_values_and_several_multiply(
    doc: dict[str, Any], change: dict[str, Any], suffixes: list[str], titles: list[str]
) -> None:
    doc["samples"]["photons"]["title"] = "Shots"
    gun(doc)["energy"] = {"value": 10, "unit": "GeV"}
    for key, value in change.items():
        if key in ("theta", "phi"):
            gun(doc)["direction"][key] = {"values": value}
        elif value is None:
            del gun(doc)[key]
        else:
            gun(doc)[key] = {"value": value, "unit": "GeV"} if key == "momentum" else value
    spec = parse_problem(doc)
    assert spec.scans["photons"] == tuple(f"photons_{suffix}" for suffix in suffixes)
    assert [spec.samples[name].title for name in spec.scans["photons"]] == [
        f"Shots ({title})" for title in titles
    ]


def test_shared_stages_give_values_to_every_sample_that_takes_them(doc: dict[str, Any]) -> None:
    doc["samples"]["pions"]["generation"].pop("momentum")
    doc["stages"] = {"generation": {"momentum": gun(doc).pop("energy")}}
    spec = parse_problem(doc)
    assert {name: len(points) for name, points in spec.scans.items()} == {"photons": 2, "pions": 2}
    doc["stages"]["generation"]["momentum"]["values"][1] = -3
    with pytest.raises(
        ProblemConfigError, match=r"^stages\.generation\.momentum\.values\[1\]: must be positive"
    ):
        parse_problem(doc)


def test_the_name_stands_for_all_wherever_samples_are_listed(doc: dict[str, Any]) -> None:
    both = ("photons_10gev", "photons_45p6gev")
    doc["parameters"]["cut"] = {
        "type": "continuous",
        "unit": "mm",
        "targets": {"simulation": {"option": "physics.rangecut", "samples": ["photons"]}},
    }
    doc["evaluators"]["fit"] = {
        "inputs": {"energies": {"samples": ["photons"], "evaluator": SHOWER}}
    }
    spec = parse_problem(doc)
    assert spec.evaluators[0].samples == (*both, "pions")
    assert tuple(item.sample for item in spec.evaluators[1].roles["energies"]) == both
    assert spec.parameters[1].targets[0].samples == both  # type: ignore[union-attr]
    # and the only sample is all of its points
    del doc["samples"]["pions"], doc["evaluators"][SHOWER]["samples"]
    doc["parameters"]["cut"]["targets"]["simulation"] = "physics.rangecut"
    spec = parse_problem(doc)
    assert spec.evaluators[0].samples == spec.parameters[1].targets[0].samples == both  # type: ignore[union-attr]


def _shower(**changes: Any) -> Callable[[dict[str, Any]], None]:
    return lambda doc: doc["evaluators"][SHOWER].update(changes)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            lambda d: gun(d)["energy"]["values"].append(-1),
            "samples.photons.generation.energy.values[2]: must be positive, got -1",
        ),
        (
            lambda d: gun(d)["energy"].update(value=3),
            "samples.photons.generation.energy: needs either value or values, not both",
        ),
        (
            lambda d: gun(d)["energy"].update(values=10),
            "samples.photons.generation.energy.values: must be a list of at least one value",
        ),
        (
            lambda d: gun(d)["energy"].update(values=[]),
            "samples.photons.generation.energy.values: must be a list of at least one value",
        ),
        (
            lambda d: gun(d)["energy"].update(values=[10, 10.0]),
            "samples.photons.generation.energy.values[1]: 10.0 is listed twice",
        ),
        (
            lambda d: gun(d)["direction"].update(theta={"values": [[80, 100], [20, 10]]}),
            "samples.photons.generation.direction.theta.values[1]: low must not be larger",
        ),
        (
            lambda d: gun(d)["direction"].update(theta={"values": [[80, 100]], "unit": "deg"}),
            "samples.photons.generation.direction.theta: with values, it takes no ['unit']",
        ),
        (
            lambda d: gun(d).update(particle={"values": ["gamma", "pi0"]}),
            "samples.photons.generation.energy: is only for photons",
        ),
        (
            lambda d: d["samples"].update(photons_10gev=d["samples"]["pions"]),
            "samples.photons: two samples would be called photons_10gev; rename one",
        ),
        (
            lambda d: d["samples"].update({"p" * 60: d["samples"].pop("photons")}),
            "over 64 characters: shorten pppp",
        ),
        (
            lambda d: gun(d).update(energy=[1, 10]),
            "samples.photons.generation.energy: for several, write {values: [...], unit: ...}",
        ),
        (
            lambda d: (
                gun(d)["energy"].update(value=[1, 10], values=None)
                or gun(d)["energy"].pop("values")
            ),
            "samples.photons.generation.energy: for several, write {values: [...], unit: ...}",
        ),
        (
            lambda d: gun(d).update(vertex=[0, 0, 10]),
            "samples.photons.generation.vertex: write {value: [x, y, z], unit: ...}",
        ),
        (
            lambda d: gun(d).update(vertex=[[0, 0, 0], [0, 0, 10]]),
            "samples.photons.generation.vertex: for several, write {values: [...], unit: ...}",
        ),
        (
            lambda d: gun(d).update(particle=["gamma", "e-"]),
            "samples.photons.generation.particle: for several, write {values: [...]}",
        ),
        (
            _shower(stage="reconstruction"),
            "sample photons defines no reconstruction stage; add samples.photons.reconstruction",
        ),
        (
            _shower(samples=["photons", "photons_10gev"]),
            f"evaluators.{SHOWER}.samples[1]: 'photons_10gev' is listed twice",
        ),
        (
            _shower(samples=["photons_10gev", "pions"]),
            "samples.photons: its photons_45p6gev is measured by no evaluator; list it",
        ),
        (
            lambda d: d["parameters"].update(
                cut={
                    "type": "continuous",
                    "targets": {"reconstruction": {"option": "cut", "samples": ["photons"]}},
                }
            ),
            "sample photons defines no reconstruction stage; add samples.photons.reconstruction",
        ),
        (
            lambda d: gun(d)["direction"].update(theta={"values": [20, 40]}),
            "samples.photons.generation.direction.theta.values[0]: must be a list [low, high], for "
            "a fixed angle [90, 90], got 20",
        ),
        (
            _shower(samples=["electrons"]),
            "the problem has no sample 'electrons'; its samples are photons (photons_10gev, "
            "photons_45p6gev), pions",
        ),
        (
            lambda d: d["evaluators"].update(
                fit={"inputs": {"one": {"sample": "photons", "evaluator": SHOWER}}}
            ),
            "evaluators.fit.inputs.one.sample: 'photons' is a scan; name one of its samples "
            "photons_10gev, photons_45p6gev, or list it under samples:",
        ),
    ],
)
def test_what_a_scan_gets_wrong_is_said_where_it_is_written(
    doc: dict[str, Any], change: Callable[[dict[str, Any]], None], message: str
) -> None:
    change(doc)
    with pytest.raises(ProblemConfigError, match=re.escape(message)):
        parse_problem(doc)


def test_an_objective_is_on_one_of_the_samples(doc: dict[str, Any]) -> None:
    wanted = {"sample": "photons", "metric": "a", "direction": "minimize"}
    with pytest.raises(
        ProblemConfigError,
        match=r"'photons' is no single sample .*; name one of photons_10gev, photons_45p6gev$",
    ):
        objectives_of(parse_problem(doc), [wanted])


def test_events_that_are_missing_are_asked_for_once_by_the_name_written(
    doc: dict[str, Any],
) -> None:
    spec = parse_problem(doc)
    for given, asked in (
        ({}, "{photons: N, pions: N}"),
        ({"photons_10gev": 1}, "photons_45p6gev"),
        ({"photon": 1}, "its samples are photons (photons_10gev, photons_45p6gev), pions"),
    ):
        with pytest.raises(ProblemConfigError, match=re.escape(asked)):
            check_statistics(spec, Statistics(1, given))
