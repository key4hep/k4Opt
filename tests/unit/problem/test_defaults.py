"""A parameter's reference value, ``default``: given in the problem, or read from the geometry it
starts from (``default: geometry``), and what a candidate that gives a parameter no value takes."""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.problem import CandidateError, ProblemConfigError, parse_problem
from k4opt.problem.candidate import validate_candidate, with_defaults
from k4opt.problem.config import resolve_problem
from k4opt.problem.models import ResolvedProblem, essential
from tests.support.geometry import MINI_COMPACT, MINI_GEO

SHOWER = "calo.single_particle_shower"


def reject(data: object, message: str) -> None:
    with pytest.raises(ProblemConfigError, match=re.escape(message)):
        parse_problem(data)


def add(doc: dict[str, Any], name: str, **fields: Any) -> dict[str, Any]:
    doc["parameters"][name] = fields
    return doc


@pytest.mark.parametrize(
    ("fields", "default"),
    [
        ({"type": "continuous", "unit": "mm", "targets": {"geometry": "X"}}, 2.5),
        ({"type": "continuous", "targets": {"geometry": "X"}}, 3),  # an integer is a number
        ({"type": "integer", "targets": {"geometry": "N"}}, 40),
        ({"type": "categorical", "choices": ["a", "b"], "targets": {"geometry": "M"}}, "b"),
        ({"type": "categorical", "choices": [True, False], "targets": {"geometry": "F"}}, False),
        ({"type": "categorical", "choices": [1, 2.5], "targets": {"geometry": "C"}}, 2.5),
    ],
)
def test_a_default_the_parameter_takes_is_kept_and_written_back(
    doc: dict[str, Any], fields: dict[str, Any], default: object
) -> None:
    spec = parse_problem(add(doc, "x", **fields, default=default))
    parameter = spec.parameters[1]
    assert (parameter.default, parameter.geometry_default) == (default, False)
    assert spec.to_dict()["parameters"]["x"]["default"] == default  # type: ignore[index]
    assert parse_problem(spec.to_dict()) == spec


@pytest.mark.parametrize(
    ("fields", "default", "message"),
    [
        ({"type": "continuous", "targets": {"geometry": "X"}}, "big", "expected a number"),
        ({"type": "continuous", "targets": {"geometry": "X"}}, True, "expected a number"),
        ({"type": "continuous", "targets": {"geometry": "X"}}, float("nan"), "finite"),
        ({"type": "integer", "targets": {"geometry": "N"}}, 2.5, "expected an integer, got 2.5"),
        ({"type": "integer", "targets": {"geometry": "N"}}, True, "expected an integer"),
        (
            {"type": "categorical", "choices": ["a", "b"], "targets": {"geometry": "M"}},
            "c",
            "'c' is not one of ['a', 'b']",
        ),
        (
            {"type": "categorical", "choices": [1, 2.5], "targets": {"geometry": "C"}},
            True,  # a boolean is no number, even where 1 is a choice
            "expected a number, got True",
        ),
    ],
)
def test_a_default_the_parameter_does_not_take_is_refused(
    doc: dict[str, Any], fields: dict[str, Any], default: object, message: str
) -> None:
    add(doc, "x", **fields, default=default)
    with pytest.raises(
        ProblemConfigError, match=r"parameters\.x\.default: .*" + re.escape(message)
    ):
        parse_problem(doc)


def test_the_default_is_part_of_the_scientific_definition(doc: dict[str, Any]) -> None:
    # what a study that neither searches nor fixes it evaluates: another default, another problem
    first = parse_problem(doc).to_dict()
    doc["parameters"]["ecal_cell_size"]["default"] = 7.0
    assert essential(parse_problem(doc).to_dict()) != essential(first)


def test_a_candidate_takes_the_default_of_each_parameter_it_gives_no_value(
    doc: dict[str, Any],
) -> None:
    add(doc, "n", type="integer", targets={"evaluators": {SHOWER: "n"}})
    spec = parse_problem(doc)
    assert with_defaults(spec, {"n": 3}) == {"n": 3, "ecal_cell_size": 6.0}
    assert with_defaults(spec, {"n": 3, "ecal_cell_size": 5.0})["ecal_cell_size"] == 5.0
    # those the session read from the geometry before the problem's own
    assert with_defaults(spec, {"n": 3}, {"ecal_cell_size": 5.1})["ecal_cell_size"] == 5.1
    with pytest.raises(
        CandidateError, match=re.escape("missing parameter(s): n, which have no default")
    ):
        validate_candidate(spec, with_defaults(spec, {}))


# --- default: geometry --------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["continuous", "integer"])
def test_default_geometry_is_read_when_the_problem_is_loaded(
    doc: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    monkeypatch.setenv("K4GEO", str(MINI_GEO))
    doc["geometry"] = MINI_COMPACT
    doc["parameters"] = {
        "radius": {
            "type": kind,
            "unit": "mm",
            "default": "geometry",
            "targets": {"geometry": "InnerTracker_Barrel_radius_1"},  # 400*mm
        }
    }
    spec = parse_problem(doc)  # parsed alone, the value is not known yet
    (radius,) = spec.parameters
    assert (radius.default, radius.geometry_default) == (None, True)
    assert spec.to_dict()["parameters"]["radius"]["default"] == "geometry"  # type: ignore[index]
    assert parse_problem(spec.to_dict()) == spec
    path = tmp_path / "problem.yaml"
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    resolved = resolve_problem(path)
    assert resolved.defaults == {"radius": 400.0 if kind == "continuous" else 400}
    assert type(resolved.defaults["radius"]) is (float if kind == "continuous" else int)


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        (
            {"type": "continuous", "targets": {"evaluators": {SHOWER: "size"}}},
            "parameters.x.default: geometry: the value the geometry holds, but the parameter sets "
            "nothing of it",
        ),
        (
            {"type": "integer", "targets": {"simulation": "physics.rangecut"}},
            "geometry: the value the geometry holds, but the parameter sets nothing of it",
        ),
        (
            # a categorical parameter's default is one of its choices
            {"type": "categorical", "choices": ["a", "b"], "targets": {"geometry": "M"}},
            "parameters.x.default: 'geometry' is not one of ['a', 'b']",
        ),
    ],
)
def test_default_geometry_needs_a_number_the_geometry_holds(
    doc: dict[str, Any], fields: dict[str, Any], message: str
) -> None:
    reject(add(doc, "x", **fields, default="geometry"), message)


def mini_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, radius: str) -> None:
    """A copy of the mini geometry, the one ``$K4GEO`` names, whose radius 1 is ``radius``."""
    tree = tmp_path / "k4geo"
    shutil.copytree(MINI_GEO, tree)
    tracker = tree / "compact" / "det_v1" / "tracker.xml"
    text = tracker.read_text()
    tracker.write_text(text.replace('value="400*mm"', f'value="{radius}"'))
    monkeypatch.setenv("K4GEO", str(tree))


def resolved_radius(
    doc: dict[str, Any], tmp_path: Path, targets: object, kind: str = "continuous", **unit: str
) -> ResolvedProblem:
    """The problem of ``doc`` with one parameter, ``radius``, whose default is the geometry's,
    set at ``targets`` of the mini geometry, resolved."""
    doc["geometry"] = MINI_COMPACT
    doc["parameters"] = {
        "radius": {"type": kind, "default": "geometry", "targets": {"geometry": targets}} | unit
    }
    path = tmp_path / "problem.yaml"
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return resolve_problem(path)


def unsettled(problem: ResolvedProblem, message: str) -> None:
    """``radius`` has no reference value, for why ``message`` says: a candidate that gives it a
    value needs none, one that does not is refused, saying why."""
    assert "radius" not in problem.defaults
    why = problem.unsettled["radius"]
    assert why.startswith(f"{problem.path}: parameters.radius.default: geometry: ")
    assert message in why
    spec = problem.spec
    given = with_defaults(spec, {"radius": 3.0}, problem.defaults, problem.unsettled)
    assert given == {"radius": 3.0}
    with pytest.raises(CandidateError, match=re.escape(why)):
        with_defaults(spec, {}, problem.defaults, problem.unsettled)


@pytest.mark.parametrize(
    ("kind", "unit", "value", "message"),
    [
        (
            "continuous",
            "cm",
            "400*mm",
            "is '400*mm' in compact/det_v1/tracker.xml, which is no "
            "number in cm; give the default as a number",
        ),
        ("continuous", "mm", "2*200*mm", "which is no number in mm"),  # an expression
        ("continuous", "mm", "Tracker_cooling_gap*80", "which is no number in mm"),
        ("continuous", None, "2*Unknown", "which is no number without a unit"),
        ("integer", "mm", "400.5*mm", "is '400.5*mm' in compact/det_v1/tracker.xml, no integer"),
        ("continuous", "mm", "1e999*mm", "which no double holds"),  # no finite default
    ],
)
def test_a_geometry_value_that_is_no_plain_number_in_the_unit_is_refused_where_needed(
    doc: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    unit: str | None,
    value: str,
    message: str,
) -> None:
    mini_copy(tmp_path, monkeypatch, value)
    units = {} if unit is None else {"unit": unit}
    # the problem loads: a study that searches the parameter needs no default
    problem = resolved_radius(doc, tmp_path, "InnerTracker_Barrel_radius_1", kind, **units)
    unsettled(problem, message)


def test_a_default_from_several_geometry_targets_is_their_one_value(
    doc: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    both = ["InnerTracker_Barrel_radius_0", "InnerTracker_Barrel_radius_1"]
    monkeypatch.setenv("K4GEO", str(MINI_GEO))  # 127*mm and 400*mm
    problem = resolved_radius(doc, tmp_path, both, unit="mm")
    # neither is the reference: writing either to both would change the geometry it starts from
    unsettled(
        problem,
        "the geometry holds different values where the parameter sets it "
        "(constants.InnerTracker_Barrel_radius_0 = '127*mm', "
        "constants.InnerTracker_Barrel_radius_1 = '400*mm')",
    )
    # nor does their order choose one
    unsettled(resolved_radius(doc, tmp_path, both[::-1], unit="mm"), "holds different values")
    mini_copy(tmp_path, monkeypatch, "127*mm")  # now both hold 127*mm
    agreed = resolved_radius(doc, tmp_path, both, unit="mm")
    assert dict(agreed.defaults) == {"radius": 127.0} and not agreed.unsettled
