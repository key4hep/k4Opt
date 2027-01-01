"""Fixtures and helpers of the session tests: ``run_candidate`` and ``EvaluationSession`` with a
fake ddsim, on the mini geometry."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.execution import RunOutcome
from k4opt.execution.results import Scalar
from k4opt.execution.spec import Criteria
from k4opt.execution.tasks import Judging
from k4opt.geometry import GeometrySource
from tests.support import simulation
from tests.support.alone import evaluate_alone
from tests.support.geometry import MINI_COMPACT, MINI_GEO
from tests.support.measurements import beside, entry
from tests.support.simulation import events_with

RADIUS = "radius"


def run_candidate(
    problem: Path, candidate: Mapping[str, Scalar], output: Path, **changes: Any
) -> RunOutcome:
    """``candidate`` of the problem file ``problem``
    (:func:`~tests.support.alone.evaluate_alone`)."""
    return evaluate_alone(problem, candidate, output, **changes)


@pytest.fixture(autouse=True)
def mini_k4geo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("K4GEO", str(MINI_GEO))


@pytest.fixture(autouse=True)
def measurements(tmp_path: Path) -> None:
    """The measurement classes beside the problems of the tests."""
    beside(tmp_path)


@pytest.fixture
def problem_file(tmp_path: Path, doc: dict[str, Any]) -> Path:
    """A problem of the mini geometry's radius, measured by ``test.cell_count`` on ``gamma``: no
    criteria, so a candidate evaluated alone is judged by its workflow (:data:`BY_CELLS` judges
    it as a study would)."""
    doc["geometry"] = MINI_COMPACT
    doc["parameters"] = {
        RADIUS: {
            "targets": {"geometry": "InnerTracker_Barrel_radius_1"},
            "type": "continuous",
            "unit": "mm",
        }
    }
    doc["evaluators"] = {"test.cell_count": entry("CellCount", {"events": "gamma"})}
    path = tmp_path / "problem.yaml"
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return path


BY_CELLS = Judging(Criteria(("test.cell_count",)))
"""How a study judges a candidate of :func:`problem_file`: by its cell count, which must
succeed."""


def requiring(*bindings: str) -> Judging:
    """:data:`BY_CELLS`, where these evaluators have to succeed as well."""
    return Judging(Criteria(("test.cell_count", *bindings)))


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> simulation.FakeDdsim:
    return simulation.install(monkeypatch, events_with([1, 1, 2, 3], [4, 5], [6, 7, 8, 9]))


@pytest.fixture
def guard(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Records every discovery and materialization (and lets them run)."""
    calls: list[str] = []
    discover, materialize = GeometrySource.discover, GeometrySource.materialize

    def spy_discover(self: GeometrySource) -> Any:
        calls.append("discover")
        return discover(self)

    def spy_materialize(self: GeometrySource, *args: Any, **kwargs: Any) -> Any:
        calls.append("materialize")
        return materialize(self, *args, **kwargs)

    monkeypatch.setattr(GeometrySource, "discover", spy_discover)
    monkeypatch.setattr(GeometrySource, "materialize", spy_materialize)
    return calls


CELLS = "cells"
ENERGY = "energy"
ECHO = "radius"
CLASSES = {
    "test.cell_count": "CellCount",
    "test.hit_energy": "HitEnergy",
    "test.parameter_echo": "Echo",
}


OWNERS = {CELLS: "test.cell_count", ENERGY: "test.hit_energy", ECHO: "test.parameter_echo"}


def declare(problem_file: Path, names: list[str], metrics: list[str]) -> Judging:
    """Make the problem bind the test evaluators ``names``, each as its name; what a study
    judges by that minimizes these ``metrics``, each of the evaluator that measures it
    (:data:`OWNERS`)."""
    doc = yaml.safe_load(problem_file.read_text())
    doc["evaluators"] = {
        name: entry(CLASSES[name], None if name == "test.parameter_echo" else {"events": "gamma"})
        for name in names
    }
    problem_file.write_text(yaml.safe_dump(doc))
    return Judging(Criteria(tuple(dict.fromkeys(OWNERS[metric] for metric in metrics))))


def change(data: dict[str, Any], path: str, value: Any) -> None:
    """Set the entry at ``path`` of ``data``, its keys separated by ``/`` (list items by index),
    to ``value``."""
    *parents, last = path.split("/")
    for key in parents:
        data = data[int(key)] if isinstance(data, list) else data[key]
    if isinstance(data, list):
        data[int(last)] = value
    else:
        data[last] = value


def two_samples(problem_file: Path, **pion: Any) -> dict[str, Any]:
    """Give the problem a second sample, ``pion`` (negative pions, unless ``pion`` says other
    stages), whose cells ``pion.cells`` counts (:data:`EACH_SAMPLE` judges both); the
    document."""
    doc = yaml.safe_load(problem_file.read_text())
    if not pion:
        pion = copy.deepcopy(doc["samples"]["gamma"])
        pion["generation"]["particle"] = "pi-"
        pion["generation"]["momentum"] = pion["generation"].pop("energy")
    doc["samples"]["pion"] = pion
    doc["evaluators"][PION_CELLS] = entry("CellCount", {"events": "pion"})
    problem_file.write_text(yaml.safe_dump(doc))
    return doc


PION_CELLS = "pion.cells"
EACH_SAMPLE = Judging(Criteria(("test.cell_count", PION_CELLS)))
"""How a study of :func:`two_samples` judges: by the cell count of each sample."""


def particle(argv: list[str]) -> str:
    """The particle a ddsim command line fires."""
    return next(a for a in argv if a.startswith("--gun.particle=")).partition("=")[2]


SIGNIFICANCE = "significance"
YIELDS = {"sig": 200, "zz": 1360, "ww": 16400}
"""The samples of :func:`combined`, each with its cross section in fb."""


def combined(problem_file: Path, **changes: Any) -> dict[str, Any]:
    """Make the problem a toy signal over two backgrounds: the samples ``sig`` (photons), ``zz``
    and ``ww`` (pions), each measured by ``yields.<sample>`` and combined by ``significance``
    (:data:`SIGNIFICANT` requires it) with the cross section of each; ``changes`` replace entries
    of the document. The document."""
    doc = yaml.safe_load(problem_file.read_text())
    gamma = doc["samples"].pop("gamma")
    for name, particle in (("sig", "gamma"), ("zz", "pi-"), ("ww", "pi+")):
        stages = copy.deepcopy(gamma)
        stages["generation"]["particle"] = particle
        stages["generation"]["momentum"] = stages["generation"].pop("energy")
        doc["samples"][name] = stages
    doc["evaluators"] = {f"yields.{name}": entry("Yields", {"events": name}) for name in YIELDS}

    def read(metric: str) -> list[Any]:
        return [
            (f"yields.{name}", {"metric": metric, "cross_section": f"{fb} fb"})
            for name, fb in YIELDS.items()
        ]

    doc["evaluators"]["significance"] = entry(
        "ToySignificance", {"selected": read("selected"), "generated": read("generated")}
    )
    doc |= changes
    problem_file.write_text(yaml.safe_dump(doc, sort_keys=False))
    return doc


SIGNIFICANT = Judging(Criteria(("significance",)))
"""How a study of :func:`combined` judges: by the significance."""
