"""A problem's ``geometry.set``: values written into the geometry for every candidate, read and
resolved with the problem, and refused where they would be ambiguous or fight a parameter."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.problem import ProblemConfigError, parse_problem
from k4opt.problem.candidate import configure, geometry_overrides
from k4opt.problem.config import resolve_problem
from tests.support.geometry import MINI_COMPACT, MINI_GEO
from tests.support.problems import statistics


@pytest.fixture(autouse=True)
def mini_k4geo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("K4GEO", str(MINI_GEO))


@pytest.fixture
def problem_doc(doc: dict[str, Any]) -> dict[str, Any]:
    cell = doc["parameters"].pop("ecal_cell_size")
    doc["parameters"]["radius"] = cell | {"targets": {"geometry": "InnerTracker_Barrel_radius_1"}}
    doc["geometry"] = {
        "file": MINI_COMPACT,
        # a constant by its name, a constant by its reference, a DD4hep expression of the value
        # the parameter sets
        "set": {
            "world_side": "2*InnerTracker_Barrel_radius_1 + 1*m",
            "constants.InnerTracker_Barrel_radius_0": "127*mm",
        },
    }
    return doc


def write(tmp_path: Path, doc: dict[str, Any]) -> Path:
    path = tmp_path / "problem.yaml"
    path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    return path


def test_the_compact_file_alone_is_a_geometry_without_set(doc: dict[str, Any]) -> None:
    doc["geometry"] = MINI_COMPACT
    spec = parse_problem(doc)
    assert spec.geometry == MINI_COMPACT
    assert dict(spec.geometry_set) == {}
    assert spec.to_dict()["geometry"] == MINI_COMPACT  # written back as it was


def test_set_is_read_by_reference_and_written_back(problem_doc: dict[str, Any]) -> None:
    spec = parse_problem(problem_doc)
    assert spec.geometry == MINI_COMPACT
    # ordered by the reference each stands for, whatever order the file writes them in
    assert list(spec.geometry_set.items()) == [
        ("constants.InnerTracker_Barrel_radius_0", "127*mm"),
        ("world_side", "2*InnerTracker_Barrel_radius_1 + 1*m"),
    ]
    assert spec.to_dict()["geometry"] == problem_doc["geometry"]
    assert parse_problem(spec.to_dict()) == spec


def test_the_order_set_is_written_in_does_not_matter(problem_doc: dict[str, Any]) -> None:
    spec = parse_problem(problem_doc)
    problem_doc["geometry"]["set"] = dict(reversed(problem_doc["geometry"]["set"].items()))
    other = parse_problem(problem_doc)
    assert other == spec
    assert list(other.to_dict()["geometry"]["set"]) == list(spec.to_dict()["geometry"]["set"])


def test_a_changed_value_is_another_problem(problem_doc: dict[str, Any]) -> None:
    # what a study is made with is the problem's definition: another value of set is another
    # problem, which a study resumed with it refuses
    spec = parse_problem(problem_doc)
    problem_doc["geometry"]["set"]["world_side"] = "2*InnerTracker_Barrel_radius_1 + 2*m"
    other = parse_problem(problem_doc)
    assert other != spec
    assert other.to_dict() != spec.to_dict()


@pytest.mark.parametrize(
    ("value", "written"), [(True, "true"), (False, "false"), (1536, "1536"), ("1.2*mm", "1.2*mm")]
)
def test_booleans_and_integers_are_written_as_yaml_gives_them(
    problem_doc: dict[str, Any], value: object, written: str
) -> None:
    problem_doc["geometry"]["set"] = {"world_side": value}
    assert parse_problem(problem_doc).geometry_set["world_side"] == written


@pytest.mark.parametrize(
    ("geometry", "message"),
    [
        ({"set": {}}, r"geometry: missing required key\(s\) \['file'\]"),
        ({"file": MINI_COMPACT, "sets": {}}, r"geometry: unknown key\(s\) \['sets'\]"),
        (
            {"file": MINI_COMPACT, "set": ["world_side"]},
            r"geometry\.set: must map the reference of each attribute",
        ),
        (
            {"file": MINI_COMPACT, "set": {"world_side": 2.5}},
            r"geometry\.set\.world_side: 2\.5 has no unit.*e\.g\. '2\.5\*mm'",
        ),
        (
            {"file": MINI_COMPACT, "set": {"world_side": " "}},
            r"geometry\.set\.world_side: must be a non-empty string",
        ),
        (
            {"file": MINI_COMPACT, "set": {"not a [reference": "1"}},
            r"geometry\.set\.not a \[reference: invalid",
        ),
        (42, r"geometry: must be a non-empty string, got int 42; quote it"),
    ],
)
def test_a_malformed_geometry_says_what_to_write(
    problem_doc: dict[str, Any], geometry: object, message: str
) -> None:
    problem_doc["geometry"] = geometry
    with pytest.raises(ProblemConfigError, match=message):
        parse_problem(problem_doc)


def test_set_resolves_to_the_attributes_of_the_geometry(
    tmp_path: Path, problem_doc: dict[str, Any]
) -> None:
    problem = resolve_problem(write(tmp_path, problem_doc))
    assert [(t.target, t.value) for t in problem.set_targets] == [
        ("constants.InnerTracker_Barrel_radius_0", "127*mm"),
        ("constants.world_side", "6100*mm"),
    ]
    assert [t.target for t in problem.targets] == ["constants.InnerTracker_Barrel_radius_1"]


def test_every_candidate_writes_set_before_its_parameters(
    tmp_path: Path, problem_doc: dict[str, Any]
) -> None:
    problem = resolve_problem(write(tmp_path, problem_doc))
    configuration = configure(problem.spec, {"radius": 450.0}, statistics(problem.spec))
    overrides = geometry_overrides(problem, configuration)
    assert [(o.target, o.value) for o in overrides] == [
        ("constants.InnerTracker_Barrel_radius_0", "127*mm"),
        ("constants.world_side", "2*InnerTracker_Barrel_radius_1 + 1*m"),
        ("constants.InnerTracker_Barrel_radius_1", "450.0*mm"),
    ]


def test_an_attribute_is_either_fixed_or_varied(
    tmp_path: Path, problem_doc: dict[str, Any]
) -> None:
    problem_doc["geometry"]["set"]["InnerTracker_Barrel_radius_1"] = "400*mm"
    with pytest.raises(
        ProblemConfigError,
        match=r"parameters\.radius\.targets\.geometry: 'constants\.InnerTracker_Barrel_radius_1' "
        r"selects "
        r".*which geometry\.set 'InnerTracker_Barrel_radius_1' fixes for every candidate: an "
        r"attribute is either fixed in geometry\.set or varied by a parameter; remove it from "
        r"one of them",
    ):
        resolve_problem(write(tmp_path, problem_doc))


def test_one_attribute_is_set_once(tmp_path: Path, problem_doc: dict[str, Any]) -> None:
    problem_doc["geometry"]["set"]["constants.world_side"] = "7*m"  # world_side, once more
    with pytest.raises(
        ProblemConfigError,
        match=r"geometry\.set: 'constants\.world_side' selects .* which geometry\.set "
        r"'world_side' sets already; keep one of them",
    ):
        resolve_problem(write(tmp_path, problem_doc))


@pytest.mark.parametrize(
    ("reference", "message"),
    [
        ("world_sides", r"geometry\.set: 'world_sides' cannot be resolved in .*unknown target"),
        ("Tracker_cooling_gap", r"geometry\.set: 'Tracker_cooling_gap' matches 2 attributes"),
    ],
)
def test_an_unknown_or_ambiguous_reference_is_refused(
    tmp_path: Path, problem_doc: dict[str, Any], reference: str, message: str
) -> None:
    problem_doc["geometry"]["set"] = {reference: "1*mm"}
    with pytest.raises(ProblemConfigError, match=message):
        resolve_problem(write(tmp_path, problem_doc))


def test_an_angle_in_degrees_is_written_deg(problem_doc: dict[str, Any]) -> None:
    # the geometry writes 50.18*degree; a parameter's values are written <value>*deg, which
    # DD4hep reads alike
    problem_doc["parameters"]["radius"]["unit"] = "degree"
    with pytest.raises(
        ProblemConfigError, match=r"unit 'degree' cannot be written .*\(write 'deg'\)"
    ):
        parse_problem(problem_doc)
