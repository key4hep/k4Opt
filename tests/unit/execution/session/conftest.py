"""Fixtures and helpers of the session tests: ``run_candidate``, ``k4opt evaluate``
and ``EvaluationSession`` with a fake ddsim, on the mini geometry."""

from __future__ import annotations

import copy
import io
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.cli import main
from k4opt.evaluation import Quantity
from k4opt.execution import RunOutcome
from k4opt.geometry import GeometrySource
from k4opt.optimization import evaluate as evaluate_study
from k4opt.optimization import load_study
from k4opt.optimization._config import is_study
from k4opt.optimization.cli import _inputs as parse_inputs
from k4opt.problem import Criteria, Objective, parse_problem
from k4opt.problem.candidate import parse_candidate
from k4opt.problem.plan import Judging
from tests.support import simulation
from tests.support.evaluators import (
    CELL_COUNT,
    cell_count,
    implementations,
    toy_significance,
    yields,
)
from tests.support.geometry import MINI_COMPACT, MINI_GEO
from tests.support.problems import add_targets, judging
from tests.support.simulation import COLLECTION, events_with
from tests.support.studies import evaluation_study

RADIUS = "radius"


# the mini geometry has no calorimeter, so ddsim is not expected to write the collection the test
# evaluator reads; the fake ddsim writes it anyway, and the output decides
UNEXPECTED = (
    f"evaluator 'test.cell_count': ddsim is not expected to write the collection {COLLECTION!r} "
    f"(hits) for {MINI_COMPACT}"
)


def run_candidate(
    problem: Path, assignments: list[str], output: Path, **changes: Any
) -> RunOutcome:
    """``k4opt evaluate`` from Python: the candidate of ``NAME=VALUE`` strings of the problem file
    ``problem``, evaluated by the study beside it that fixes nothing
    (:func:`~tests.support.studies.evaluation_study`, its ``events`` if given), with the test
    evaluator unless the test passes ``evaluators`` of its own (classes, or instances to watch);
    ``inputs`` as ``SAMPLE/STAGE=FILE`` strings. The other ``changes`` are those of
    :func:`k4opt.optimization.evaluate`."""
    changes["implementations"] = implementations(*changes.pop("evaluators", [cell_count()]))
    study = load_study(evaluation_study(problem, changes.pop("events", None)))
    values = parse_candidate(study.problem, assignments)
    inputs = parse_inputs(changes.pop("inputs", [])) or None  # as k4opt evaluate reads them
    return evaluate_study(study, output, values=values, inputs=inputs, **changes)


@pytest.fixture(autouse=True)
def mini_k4geo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("K4GEO", str(MINI_GEO))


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
    doc["evaluators"] = {
        "test.cell_count": {"stage": "simulation", "collections": {"hits": COLLECTION}}
    }
    path = tmp_path / "problem.yaml"
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return path


BY_CELLS = Judging(
    Criteria(
        (
            Objective(
                "test.cell_count", "simulation", "ecal_barrel.mean_hit_cells", "minimize", "gamma"
            ),
        )
    )
)
"""How a study judges a candidate of :func:`problem_file`: by its mean hit cells, minimized."""


def judged(
    problem_file: Path,
    objectives: list[dict[str, Any]],
    constraints: list[dict[str, Any]] | None = None,
) -> Judging:
    """What a study of ``problem_file`` with these ``objectives`` and ``constraints`` (as its
    ``optimization`` lists them) judges by."""
    spec = parse_problem(yaml.safe_load(problem_file.read_text()))
    return judging(spec, objectives, constraints or ())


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


def errors(err: str) -> str:
    """``err`` without the warnings printed before the run."""
    return "".join(line for line in err.splitlines(True) if not line.startswith("k4opt: warning:"))


def evaluate(*argv: str) -> tuple[int, str, str]:
    """``k4opt evaluate`` with the test evaluator; a problem file in ``argv`` stands for the
    study beside it that fixes nothing (:func:`~tests.support.studies.evaluation_study`)."""
    out, err = io.StringIO(), io.StringIO()
    flag = f"test.cell_count={CELL_COUNT}"
    given = [
        str(evaluation_study(arg)) if arg.endswith(".yaml") and not is_study(arg) else arg
        for arg in argv
    ]
    code = main(["evaluate", "--evaluator", flag, *given], stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


class Spy(cell_count()):  # type: ignore[misc]
    """The test evaluator, recording the requests of check() and evaluate() (watched, see
    :func:`~tests.support.evaluators.implementations`)."""

    # the candidate's radius, where the problem sets it (spied())
    settings: dict[str, Any] = {RADIUS: Quantity("mm", default=0.0)}

    def __init__(self) -> None:
        self.checked: list[Any] = []
        self.evaluated: list[Any] = []

    @classmethod
    def check(cls, request: Any) -> None:
        watched = getattr(cls, "watched", None)
        if watched is not None:
            watched.checked.append(request)
        super().check(request)

    def evaluate(self, request: Any) -> Any:
        self.evaluated.append(request)
        return super().evaluate(request)


def spied(problem_file: Path) -> Path:
    """``problem_file`` whose radius also sets the setting of that name of ``test.cell_count``,
    which a :class:`Spy` declares."""
    doc = yaml.safe_load(problem_file.read_text())
    add_targets(doc["parameters"][RADIUS], evaluators={"test.cell_count": RADIUS})
    problem_file.write_text(yaml.safe_dump(doc))
    return problem_file


CELLS = ("simulation", "ecal_barrel.mean_hit_cells")


ENERGY = ("simulation", "ecal_barrel.mean_hit_energy")


ECHO = ("analysis", "candidate.first_value")


OWNERS = {CELLS: "test.cell_count", ENERGY: "test.hit_energy", ECHO: "test.parameter_echo"}


def declare(problem_file: Path, names: list[str], objectives: list[tuple[str, str]]) -> Judging:
    """Make the problem bind the test evaluators ``names``, each as its name; what a study
    judges by that minimizes these objectives, each on the metric of the evaluator that measures
    it (:data:`OWNERS`)."""
    doc = yaml.safe_load(problem_file.read_text())
    reads = {"stage": "simulation", "collections": {"hits": COLLECTION}}
    doc["evaluators"] = {
        name: {} if name == "test.parameter_echo" else copy.deepcopy(reads) for name in names
    }
    if "test.parameter_echo" in names:
        echo(doc)
    problem_file.write_text(yaml.safe_dump(doc))
    return judged(
        problem_file,
        [
            {"evaluator": OWNERS[(s, m)], "stage": s, "metric": m, "direction": "minimize"}
            for s, m in objectives
        ],
    )


def echo(doc: dict[str, Any], binding: str = "test.parameter_echo") -> dict[str, Any]:
    """``doc`` whose parameter also sets the setting ``x`` of ``binding``, which echoes it."""
    add_targets(doc["parameters"][RADIUS], evaluators={binding: "x"})
    return doc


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
    stages), which the evaluator measures too (:data:`EACH_SAMPLE` judges both); the
    document."""
    doc = yaml.safe_load(problem_file.read_text())
    stages = copy.deepcopy(doc["samples"]["gamma"])
    stages["generation"]["particle"] = "pi-"
    doc["samples"]["pion"] = pion or stages
    doc["evaluators"]["test.cell_count"]["samples"] = ["gamma", "pion"]
    problem_file.write_text(yaml.safe_dump(doc))
    return doc


EACH_SAMPLE = Judging(
    Criteria(
        tuple(
            Objective("test.cell_count", *CELLS, "minimize", sample) for sample in ("gamma", "pion")
        )
    )
)
"""How a study of :func:`two_samples` judges: the mean hit cells of each sample, minimized."""


def particle(argv: list[str]) -> str:
    """The particle a ddsim command line fires."""
    return next(a for a in argv if a.startswith("--gun.particle=")).partition("=")[2]


SIGNIFICANCE = ("analysis", "expected_significance")


def combined(problem_file: Path, **changes: Any) -> dict[str, Any]:
    """Make the problem a toy signal over two backgrounds: the samples ``sig`` (photons), ``zz``
    and ``ww`` (pions), each with a cross section, measured by ``test.yields`` and combined by
    ``test.toy_significance`` as ``significance`` (:data:`SIGNIFICANT` maximizes its
    significance); ``changes`` replace entries of the document. The document."""
    doc = yaml.safe_load(problem_file.read_text())
    gamma = doc["samples"].pop("gamma")
    for name, particle, cross_section in (
        ("sig", "gamma", 200),
        ("zz", "pi-", 1360),
        ("ww", "pi+", 16400),
    ):
        stages = copy.deepcopy(gamma)
        stages["generation"]["particle"] = particle
        properties = {"cross_section": {"value": cross_section, "unit": "fb"}}
        doc["samples"][name] = {"properties": properties, **stages}
    doc["evaluators"] = {
        "test.yields": {
            "stage": "simulation",
            "samples": ["sig", "zz", "ww"],
            "collections": {"hits": COLLECTION},
        },
        "significance": {
            # in another order than the evaluator declares them, which does not matter
            "roles": {
                "backgrounds": {"samples": ["zz", "ww"], "evaluator": "test.yields"},
                "signal": {"sample": "sig", "evaluator": "test.yields"},
            },
            "settings": {"luminosity_invab": 10.8},
        },
    }
    doc |= changes
    problem_file.write_text(yaml.safe_dump(doc, sort_keys=False))
    return doc


SIGNIFICANT = Judging(Criteria((Objective("significance", *SIGNIFICANCE, "maximize"),)))
"""How a study of :func:`combined` judges: by the significance, maximized."""


def combined_classes() -> dict[str, type[Any]]:
    """The classes of the bindings of :func:`combined`."""
    return {"test.yields": yields(), "significance": toy_significance()}
