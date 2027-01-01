"""A problem's geometry, resolved once (:func:`~k4opt.execution.resolve.resolve`): the attribute
each value the problem writes and each geometry destination of a parameter sets, refused where it
would be ambiguous, fight another or hold a quantity of another kind."""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from k4opt.execution.candidate import configure, geometry_overrides
from k4opt.execution.errors import ProblemConfigError
from k4opt.execution.resolve import resolve
from k4opt.execution.spec import ResolvedProblem
from k4opt.geometry import Catalog, GeometryError, GeometrySource, IncludeError, SourceError
from tests.support.geometry import MINI_COMPACT, MINI_GEO
from tests.support.problems import statistics
from tests.support.specs import spec_of

RADIUS = "InnerTracker_Barrel_radius_1"  # 400*mm


@pytest.fixture(autouse=True)
def mini_k4geo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("K4GEO", str(MINI_GEO))


@pytest.fixture
def problem_doc(doc: dict[str, Any]) -> dict[str, Any]:
    doc["geometry"] = MINI_COMPACT
    cell = doc["parameters"].pop("ecal_cell_size")
    doc["parameters"]["radius"] = cell | {"targets": {"geometry": RADIUS}}
    return doc


def resolved(doc: dict[str, Any], root: Path) -> ResolvedProblem:
    return resolve(spec_of(doc), root)


def test_a_constant_resolves_to_its_attribute(tmp_path: Path, problem_doc: dict[str, Any]) -> None:
    problem = resolved(problem_doc, tmp_path)
    (target,) = problem.targets
    assert target.target == f"constants.{RADIUS}"
    assert target.value == "400*mm"  # raw text, neither evaluated nor converted
    assert target.file == "compact/det_v1/tracker.xml"
    assert target.line is not None
    assert problem.source == GeometrySource(MINI_COMPACT)
    assert problem.root == tmp_path


def test_a_structured_target_resolves(tmp_path: Path, problem_doc: dict[str, Any]) -> None:
    ref = "InnerTrackerBarrel.layer[id=1].rphi_layout.nphi"
    problem_doc["parameters"]["radius"] = {"targets": {"geometry": ref}, "type": "integer"}
    (target,) = resolved(problem_doc, tmp_path).targets
    assert (target.target, target.attribute, target.value) == (ref, "nphi", "43*2")


def test_parameters_resolve_in_order_with_one_discovery(
    tmp_path: Path, problem_doc: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    problem_doc["parameters"]["world_side"] = {
        "unit": "mm",
        "targets": {"geometry": "world_side"},
        "type": "continuous",
    }
    calls: list[GeometrySource] = []
    discover = GeometrySource.discover

    def counting(self: GeometrySource) -> Any:
        calls.append(self)
        return discover(self)

    monkeypatch.setattr(GeometrySource, "discover", counting)
    problem = resolved(problem_doc, tmp_path)
    assert len(calls) == 1
    assert [t.target for t in problem.targets] == [f"constants.{RADIUS}", "constants.world_side"]
    assert problem.catalog.root == problem.source.root


def test_one_parameter_sets_several_attributes(tmp_path: Path, problem_doc: dict[str, Any]) -> None:
    problem_doc["parameters"]["radius"]["targets"] = {"geometry": [RADIUS, "world_side"]}
    problem = resolved(problem_doc, tmp_path)
    assert [t.target for t in problem.targets] == [f"constants.{RADIUS}", "constants.world_side"]
    assert [p.name for p, _ in problem.spec.geometry_destinations] == ["radius", "radius"]


def test_two_destinations_of_one_attribute_are_refused(
    tmp_path: Path, problem_doc: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    # two references that a geometry resolves to one attribute: refused when it is resolved,
    # not when the first candidate's geometry is made
    problem_doc["parameters"]["side"] = {
        "type": "continuous",
        "targets": {"geometry": "world_side"},
    }
    lookup = Catalog.lookup

    def same(self: Catalog, target: str, file: str | None = None) -> Any:
        return lookup(self, f"constants.{RADIUS}", file)

    monkeypatch.setattr(Catalog, "lookup", same)
    with pytest.raises(ProblemConfigError, match=r"which parameters\.radius sets already"):
        resolved(problem_doc, tmp_path)


@pytest.mark.parametrize(
    ("selector", "message"),
    [
        ("InnerTracker_Barrel_radius_9", "unknown target"),
        ("constants.InnerTracker_Barrel_radius_9", "unknown target"),
        ("not a [reference", "not a [reference"),
    ],
)
def test_a_missing_or_malformed_target_is_refused_with_its_cause(
    tmp_path: Path, problem_doc: dict[str, Any], selector: str, message: str
) -> None:
    problem_doc["parameters"]["other"] = problem_doc["parameters"]["radius"] | {
        "targets": {"geometry": selector}
    }
    with pytest.raises(ProblemConfigError, match=r"parameters\.other\.targets") as info:
        resolved(problem_doc, tmp_path)
    assert message in str(info.value)
    assert isinstance(info.value.__cause__, GeometryError)


def test_an_ambiguous_target_is_not_guessed(tmp_path: Path, problem_doc: dict[str, Any]) -> None:
    problem_doc["parameters"]["radius"]["targets"] = {"geometry": "Tracker_cooling_gap"}
    with pytest.raises(ProblemConfigError) as info:
        resolved(problem_doc, tmp_path)
    message = str(info.value)
    assert "parameters.radius.targets.geometry" in message
    assert "'constants.Tracker_cooling_gap'" in message
    assert "cannot currently be selected unambiguously" in message
    assert "compact/det_v1/tracker.xml" in message
    assert "compact/common/shared_constants.xml" in message


def test_a_geometry_that_cannot_be_read_is_refused(
    tmp_path: Path, problem_doc: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(SourceError, match="not found"):
        resolved(problem_doc | {"geometry": "compact/det_v1/nope.xml"}, tmp_path)
    tree = tmp_path / "k4geo"
    shutil.copytree(MINI_GEO, tree)
    (tree / "compact/det_v1/tracker.xml").unlink()
    monkeypatch.setenv("K4GEO", str(tree))
    with pytest.raises(IncludeError, match=r"tracker\.xml"):
        resolved(problem_doc, tmp_path)
    monkeypatch.delenv("K4GEO")
    with pytest.raises(SourceError, match=r"\$K4GEO is not set"):
        resolved(problem_doc, tmp_path)


def _tree_hash(root: Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def test_resolving_is_read_only_and_runs_no_tools(
    tmp_path: Path, problem_doc: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError(f"unexpected process: {args}")

    monkeypatch.setattr(subprocess, "Popen", forbidden)
    before = _tree_hash(MINI_GEO)
    resolved(problem_doc, tmp_path)
    assert _tree_hash(MINI_GEO) == before
    assert list(tmp_path.iterdir()) == []  # no snapshot


@pytest.mark.parametrize(
    ("target", "parameter", "message"),
    [
        (RADIUS, {"type": "continuous"}, "a length, but the parameter has no unit, so DD4hep would "
         "read it in cm; give the parameter one, e.g. unit: mm"),
        (RADIUS, {"type": "integer"}, "but the parameter has no unit"),
        (RADIUS, {"type": "continuous", "unit": "GeV"}, "but the parameter is an energy; give"),
        (RADIUS, {"type": "categorical", "choices": [5.1, 10.0]}, "but '5.1' has no unit, so "
         "DD4hep would read it in cm; write e.g. '5*mm'"),
        (RADIUS, {"type": "categorical", "choices": ["1*cm", "2"]}, "but '2' has no unit"),
        ("SolenoidField", {"type": "continuous"}, "a magnetic field, but the parameter has no "
         "unit, so DD4hep would read it in a unit of its own; give the parameter one, e.g. unit: "
         "tesla"),
        ("Study_window", {"type": "continuous"}, "a time, but the parameter has no unit, so DD4hep "
         "would read it in s; give the parameter one, e.g. unit: ns"),
        ("Study_area", {"type": "continuous"}, "a quantity with a unit, but the parameter has no "
         "unit, so DD4hep would read it in a unit of its own; use a categorical parameter, with "
         "the unit in each choice"),
    ],
)  # fmt: skip
def test_a_value_that_is_no_quantity_of_the_geometry_s_kind_is_refused(
    tmp_path: Path,
    problem_doc: dict[str, Any],
    target: str,
    parameter: dict[str, Any],
    message: str,
) -> None:
    """``5.1*mm`` became ``6.0``, which is 6 cm, and nothing said so."""
    problem_doc["parameters"]["radius"] = parameter | {"targets": {"geometry": target}}
    with pytest.raises(ProblemConfigError, match=re.escape(message)):
        resolved(problem_doc, tmp_path)


@pytest.mark.parametrize(
    ("target", "parameter"),
    [
        (RADIUS, {"type": "continuous", "unit": "cm"}),  # another unit of the same kind
        (RADIUS, {"type": "integer", "unit": "mm"}),
        (RADIUS, {"type": "categorical", "choices": ["1*cm", "2*Tracker_cooling_gap", "0"]}),
        ("SolenoidField", {"type": "continuous", "unit": "tesla"}),
        ("Study_window", {"type": "continuous", "unit": "ns"}),
        ("Study_area", {"type": "categorical", "choices": ["4*mm2", "0.1*cm2"]}),
        ("Study_layers", {"type": "integer"}),  # a number, of whatever it is one
        ("Study_layers", {"type": "continuous", "unit": "mm"}),
    ],
)
def test_a_value_of_the_geometry_s_kind_is_taken(
    tmp_path: Path, problem_doc: dict[str, Any], target: str, parameter: dict[str, Any]
) -> None:
    problem_doc["parameters"]["radius"] = parameter | {"targets": {"geometry": target}}
    assert resolved(problem_doc, tmp_path).targets


# --- what the problem writes for every candidate (geometry.set) ----------------------------------


@pytest.fixture
def fixed_doc(problem_doc: dict[str, Any]) -> dict[str, Any]:
    # a constant by its name, a constant by its reference, a DD4hep expression of the value the
    # parameter sets
    problem_doc["geometry"] = {
        "file": MINI_COMPACT,
        "set": {
            "world_side": f"2*{RADIUS} + 1*m",
            "constants.InnerTracker_Barrel_radius_0": "127*mm",
        },
    }
    return problem_doc


def test_set_is_written_before_the_parameters_by_every_candidate(
    tmp_path: Path, fixed_doc: dict[str, Any]
) -> None:
    problem = resolved(fixed_doc, tmp_path)
    assert [(t.target, t.value) for t in problem.set_targets] == [
        ("constants.InnerTracker_Barrel_radius_0", "127*mm"),
        ("constants.world_side", "6100*mm"),
    ]
    configuration = configure(problem.spec, {"radius": 450.0}, statistics(problem.spec))
    overrides = geometry_overrides(problem, configuration)
    assert [(o.target, o.value) for o in overrides] == [
        ("constants.InnerTracker_Barrel_radius_0", "127*mm"),
        ("constants.world_side", f"2*{RADIUS} + 1*m"),
        (f"constants.{RADIUS}", "450.0*mm"),
    ]


def test_an_attribute_is_either_fixed_or_varied(tmp_path: Path, fixed_doc: dict[str, Any]) -> None:
    fixed_doc["geometry"]["set"][RADIUS] = "400*mm"
    with pytest.raises(
        ProblemConfigError,
        match=rf"parameters\.radius\.targets\.geometry: 'constants\.{RADIUS}' selects .*which "
        rf"geometry\.set '{RADIUS}' writes for every candidate: an attribute is either written "
        r"for every candidate or varied by a parameter; remove it from one of them",
    ):
        resolved(fixed_doc, tmp_path)


def test_one_attribute_is_set_once(tmp_path: Path, fixed_doc: dict[str, Any]) -> None:
    fixed_doc["geometry"]["set"]["constants.world_side"] = "7*m"  # world_side, once more
    with pytest.raises(
        ProblemConfigError,
        match=r"geometry\.set: 'constants\.world_side' selects .* which geometry\.set "
        r"'world_side' sets already; keep one of them",
    ):
        resolved(fixed_doc, tmp_path)


@pytest.mark.parametrize(
    ("reference", "message"),
    [
        ("world_sides", r"geometry\.set: 'world_sides' cannot be resolved in .*unknown target"),
        ("Tracker_cooling_gap", r"geometry\.set: 'Tracker_cooling_gap' matches 2 attributes"),
        ("world_side", r"geometry\.set: 'world_side' is '6100\*mm'.* '6' "),  # no unit
    ],
)
def test_an_unknown_ambiguous_or_unitless_fixed_value_is_refused(
    tmp_path: Path, fixed_doc: dict[str, Any], reference: str, message: str
) -> None:
    fixed_doc["geometry"]["set"] = {reference: "6" if reference == "world_side" else "1*mm"}
    with pytest.raises(ProblemConfigError, match=message):
        resolved(fixed_doc, tmp_path)
