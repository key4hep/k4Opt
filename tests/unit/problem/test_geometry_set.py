"""A problem's ``geometry.set`` and ``geometry.changes``: values written into the geometry for every
candidate, read and resolved with the problem, and refused where they would be ambiguous or fight a
parameter."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.problem import GeometryChange, ProblemConfigError, parse_problem
from k4opt.problem.candidate import configure, geometry_overrides
from k4opt.problem.config import resolve_problem
from k4opt.problem.models import essential, same_problem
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
        r".*which geometry\.set 'InnerTracker_Barrel_radius_1' writes for every candidate: an "
        r"attribute is either written for every candidate or varied by a parameter; remove it "
        r"from one of them",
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


# --- explained in groups (geometry.changes) -------------------------------------------------

INNER = "constants.InnerTracker_Barrel_radius_0"
WORLD: dict[str, Any] = {"title": "World", "set": {"world_side": "7*m"}}


def explained(doc: dict[str, Any]) -> dict[str, Any]:
    """``doc`` with what its ``set`` writes explained in two groups, the last reference first."""
    values = doc["geometry"]["set"]
    return doc | {
        "geometry": {
            "file": MINI_COMPACT,
            "description": "The world follows the tracker.\nThe inner radius stays.",
            "changes": [
                {
                    "title": "World size",
                    "description": "Room for the tracker.",
                    "set": {"world_side": values["world_side"]},
                },
                {"title": "Inner radius", "set": {INNER: values[INNER]}},
            ],
        }
    }


def test_changes_are_read_in_the_order_of_the_author_and_written_back(
    problem_doc: dict[str, Any],
) -> None:
    doc = explained(problem_doc)
    spec = parse_problem(doc)
    assert spec.geometry_description == doc["geometry"]["description"]
    assert [(c.title, c.description) for c in spec.geometry_changes] == [
        ("World size", "Room for the tracker."),
        ("Inner radius", None),
    ]
    assert spec.to_dict()["geometry"] == doc["geometry"]
    assert parse_problem(spec.to_dict()) == spec


def test_changes_write_what_set_writes(tmp_path: Path, problem_doc: dict[str, Any]) -> None:
    plain = parse_problem(problem_doc)
    spec = parse_problem(explained(problem_doc))
    assert list(spec.geometry_values.items()) == list(plain.geometry_values.items())
    overrides = []
    for name, doc in (("plain", problem_doc), ("explained", explained(problem_doc))):
        (tmp_path / name).mkdir()
        problem = resolve_problem(write(tmp_path / name, doc))
        configuration = configure(problem.spec, {"radius": 450.0}, statistics(problem.spec))
        overrides.append(geometry_overrides(problem, configuration))
    assert overrides[0] == overrides[1]


def test_what_the_author_says_is_no_part_of_what_two_problems_are_compared_by(
    problem_doc: dict[str, Any],
) -> None:
    plain, grouped = parse_problem(problem_doc), parse_problem(explained(problem_doc))
    assert essential(plain.to_dict()) == essential(grouped.to_dict())
    assert json.dumps(essential(plain.to_dict())) == json.dumps(essential(grouped.to_dict()))
    assert not same_problem(plain, grouped)  # a file that changed while it is read
    other = explained(problem_doc)
    other["geometry"]["changes"][0]["set"]["world_side"] = "9*m"
    assert essential(parse_problem(other).to_dict()) != essential(grouped.to_dict())


@pytest.mark.parametrize(
    "damaged",
    [
        {"set": {"world_side": "7*m"}},
        {"file": {"file": MINI_COMPACT, "set": WORLD["set"]}},
        {"file": MINI_COMPACT, "changes": []},
        {"file": MINI_COMPACT, "changes": ["x"]},
        {"file": MINI_COMPACT, "changes": [{"title": "World", "set": ["world_side"]}]},
        {"file": MINI_COMPACT, "changes": [WORLD], "set": {}},
        {"file": MINI_COMPACT, "changes": [WORLD, WORLD]},
        {"file": MINI_COMPACT, "changes": [WORLD | {"later": 1}]},
        {"file": MINI_COMPACT, "changes": [WORLD], "later": 1},
    ],
)
def test_a_damaged_or_later_geometry_is_another_one(
    problem_doc: dict[str, Any], damaged: dict[str, Any]
) -> None:
    geometry = {"file": MINI_COMPACT, "changes": [WORLD]}
    definition = parse_problem(problem_doc | {"geometry": geometry}).to_dict()
    assert essential(definition | {"geometry": damaged}) != essential(definition)


def test_a_description_alone_changes_nothing(problem_doc: dict[str, Any]) -> None:
    alone = parse_problem(problem_doc | {"geometry": MINI_COMPACT})
    said = {"file": MINI_COMPACT, "description": "As it is."}
    spec = parse_problem(problem_doc | {"geometry": said})
    assert spec.to_dict()["geometry"] == said
    assert parse_problem(spec.to_dict()) == spec
    assert essential(spec.to_dict()) == essential(alone.to_dict())


def test_two_changes_may_have_one_title(problem_doc: dict[str, Any]) -> None:
    doc = explained(problem_doc)
    doc["geometry"]["changes"][1]["title"] = "World size"
    assert len(parse_problem(doc).geometry_changes) == 2


@pytest.mark.parametrize(
    ("geometry", "message"),
    [
        ({"set": {}, "changes": [WORLD]}, r"geometry: has both set and changes; move what set"),
        ({"changes": []}, r"geometry\.changes: must list at least one change"),
        ({"changes": WORLD}, r"geometry\.changes: must be a list"),
        (
            {"changes": [{"set": WORLD["set"]}]},
            r"geometry\.changes\[0\]: missing required key\(s\) \['title'\]",
        ),
        ({"changes": [WORLD | {"title": " "}]}, r"changes\[0\]\.title: must be a non-empty"),
        ({"changes": [WORLD | {"title": "a\nb"}]}, r"changes\[0\]\.title: must be one line"),
        ({"changes": [WORLD | {"set": {}}]}, r"changes\[0\]\.set: must write at least one"),
        (
            {"changes": [WORLD | {"set": {"world_side": 2.5}}]},
            r"geometry\.changes\[0\]\.set\.world_side: 2\.5 has no unit",
        ),
        (
            {"changes": [WORLD, WORLD | {"set": {"constants.world_side": "8*m"}}]},
            r"geometry\.changes\[1\]\.set\.constants\.world_side: constants\.world_side is written "
            r"by geometry\.changes\[0\] \('World'\) already; keep one of them",
        ),
    ],
)
def test_malformed_changes_say_what_to_write(
    problem_doc: dict[str, Any], geometry: dict[str, Any], message: str
) -> None:
    problem_doc["geometry"] = {"file": MINI_COMPACT, **geometry}
    with pytest.raises(ProblemConfigError, match=message):
        parse_problem(problem_doc)


def test_a_problem_changed_in_python_writes_what_it_says_or_is_refused(
    problem_doc: dict[str, Any],
) -> None:
    spec = parse_problem(explained(problem_doc))
    with pytest.raises(ProblemConfigError, match="geometry: has both set and changes"):
        replace(spec, geometry_set={"world_side": "9*m"})
    world = GeometryChange("World", {"world_side": "9*m"})
    assert dict(replace(spec, geometry_changes=(world,)).geometry_values) == {"world_side": "9*m"}
    plain = replace(spec, geometry_changes=(), geometry_set={"world_side": "9*m"})
    assert dict(plain.geometry_values) == {"world_side": "9*m"}
    again = GeometryChange("Again", {"constants.world_side": "8*m"})
    with pytest.raises(ProblemConfigError, match=r"changes\[1\].*is written by .*\[0\]"):
        replace(spec, geometry_changes=(world, again))


def test_errors_name_the_change_and_the_file_it_is_included_from(
    tmp_path: Path, problem_doc: dict[str, Any]
) -> None:
    path = write(tmp_path, problem_doc | {"geometry": "GEOMETRY"})
    path.write_text(
        path.read_text().replace(
            "geometry: GEOMETRY",
            f"geometry: {{file: {MINI_COMPACT}, changes: !join [!include changes.yaml]}}",
        )
    )

    def refused(*values: str) -> str:
        entries = [f"- title: World\n  set: {{{value}}}\n" for value in values]
        (tmp_path / "changes.yaml").write_text("".join(entries))
        with pytest.raises(ProblemConfigError) as caught:
            resolve_problem(path, tmp_path)
        return str(caught.value)

    said = refused("world_side: 7*m", "Study_layers: 2.5")
    assert "geometry.changes[1].set.Study_layers: 2.5 has no unit" in said
    assert "(in changes.yaml, line 4)" in said
    said = refused("world_side: 7*m", "constants.world_side: 8*m")
    assert "geometry.changes[1].set.constants.world_side: constants.world_side is written" in said
    assert "(in changes.yaml, line 4)" in said
    said = refused("world_side: 7*m", "world_sides: 7*m")
    assert "geometry.changes[1].set: 'world_sides' (in changes.yaml, line 4) cannot be" in said
    assert "which geometry.changes[0].set 'InnerTracker_Barrel_radius_1' writes" in refused(
        "InnerTracker_Barrel_radius_1: 400*mm"
    )
