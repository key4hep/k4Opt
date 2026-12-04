"""Problems the unit tests start from, and the order a session with one job runs a plan in."""

from __future__ import annotations

import copy
from collections.abc import Callable, Mapping
from typing import Any

from k4opt.execution._schedule import Scheduler
from k4opt.problem import Criteria, ProblemSpec
from k4opt.problem.config import constraints_of, objectives_of
from k4opt.problem.plan import Judging, Plan, Task, TaskId
from k4opt.record.results import TaskResult

_BASE: dict[str, object] = {
    "schema_version": "k4opt.problem/v1alpha1",
    "name": "demo",
    "geometry": "FCCee/CLD/compact/CLD_o2_v09/CLD_o2_v09.xml",
    "parameters": {
        "ecal_cell_size": {
            "type": "continuous",
            "unit": "mm",
            "default": 6.0,
            "targets": {"geometry": "ECal_cell_size"},
        }
    },
    "samples": {
        "gamma": {
            "generation": {
                "executor": "gun",
                "particle": "gamma",
                "energy": {"value": 10, "unit": "GeV"},
                "direction": {
                    "distribution": "uniform",
                    "theta": [80, 100],
                    "phi": [0, 360],
                    "unit": "deg",
                },
            },
            "simulation": {
                "executor": "ddsim",
                "events": 1000,
                "seed": 42,
                "physics.list": "FTFP_BERT",
            },
        },
    },
    "evaluators": {
        "calo.single_particle_shower": {
            "stage": "simulation",
            "settings": {"collection": "ECalBarrelCollection"},
        }
    },
}
_STUDY: dict[str, object] = {
    "parameters": {"ecal_cell_size": {"bounds": [4.0, 8.0]}},
    "objectives": [{"stage": "simulation", "metric": "a.rms", "direction": "minimize"}],
    "constraints": [{"stage": "simulation", "metric": "a.cells", "max": 100}],
}


BASE = _BASE
"""A valid problem document; :func:`document` gives a copy to change."""


def optimization() -> dict[str, Any]:
    """The ``optimization`` of a study of :func:`document`: its cell size in [4, 8] mm, the
    objective ``a.rms`` and the limit ``a.cells <= 100``; a fresh copy a test may change."""
    return copy.deepcopy(_STUDY)  # type: ignore[return-value]


def judging(
    spec: ProblemSpec,
    objectives: object,
    constraints: object = (),
    *,
    diagnostics: bool = True,
) -> Judging:
    """What a study of ``spec`` with these ``objectives`` and ``constraints`` (as a study's
    ``optimization`` lists them) judges a candidate by."""
    listed = constraints_of(spec, constraints) if constraints else ()
    return Judging(Criteria(objectives_of(spec, objectives), listed), diagnostics)


def document() -> dict[str, object]:
    """A fresh, valid problem document (plain dict) that a test may mutate."""
    return copy.deepcopy(_BASE)


def run_in_order(
    plan: Plan, run: Callable[[Task, Mapping[TaskId, TaskResult]], TaskResult]
) -> dict[TaskId, TaskResult]:
    """The result of each task of ``plan``, in plan order, from ``run`` called by the scheduler
    with one slot, as a session with one job runs them: each task once, after what it reads,
    given the results of those tasks only; a task whose needs did not all succeed is blocked and
    not run."""
    scheduler = Scheduler(1)
    scheduler.add("candidate", plan)
    while (item := scheduler.next()) is not None:
        _, task = item
        done = scheduler.results("candidate")
        scheduler.finished("candidate", run(task, {need: done[need] for need in task.needs}))
    results = scheduler.remove("candidate")
    return {task.id: results[task.id] for task in plan.tasks}


def two_samples(doc: dict[str, Any]) -> dict[str, Any]:
    """``doc`` with a second sample, ``pion``, which the evaluator measures too."""
    pion = copy.deepcopy(doc["samples"]["gamma"])
    pion["generation"]["particle"] = "pi-"
    pion["simulation"]["seed"] = 43
    doc["samples"]["pion"] = pion
    for entry in doc["evaluators"].values():
        if entry.get("stage") is not None:
            entry["samples"] = ["gamma", "pion"]
    for item in (*doc.get("objectives", ()), *doc.get("constraints", ())):
        item["sample"] = "gamma"
    return doc


def add_targets(parameter: dict[str, Any], **kinds: Any) -> dict[str, Any]:
    """``parameter`` (a document's) whose ``targets`` also have ``kinds``: ``evaluators`` merged by
    binding, a geometry or stage target added to those of its kind (a list, then)."""
    targets = parameter.setdefault("targets", {})
    for kind, value in kinds.items():
        if kind == "evaluators":
            bindings = targets.setdefault("evaluators", {})
            for binding, setting in value.items():
                given = bindings.get(binding)
                if given is None:
                    bindings[binding] = setting
                else:
                    bindings[binding] = [*(given if isinstance(given, list) else [given]), setting]
        elif kind in targets:
            given = targets[kind]
            targets[kind] = [*(given if isinstance(given, list) else [given]), value]
        else:
            targets[kind] = value
    return parameter
