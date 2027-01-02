"""The engine's problem (:class:`~k4opt.execution.spec.ProblemSpec`) of a compact description, and
sessions open on it, for the tests of what executes candidates.

A description is a plain mapping in the shape of :meth:`ProblemSpec.to_dict` (``geometry``,
``parameters``, ``samples``, ``evaluators``), with what tests leave out filled in: a stage's
default executor, an evaluator's or a stage target's only sample. Nothing is checked here: the
study checker checks what a study asks for, and the engine what it runs.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from k4opt.event_files import FILES
from k4opt.execution.spec import (
    Destination,
    EvaluatorSpec,
    FileDestination,
    GeometryChange,
    GeometryDestination,
    Parameter,
    ProblemSpec,
    Reference,
    Sample,
    SettingDestination,
    Stage,
    StageDestination,
)
from k4opt.execution.stages import STAGE_TYPES, default_executor
from k4opt.workspace import find_root

if TYPE_CHECKING:
    from k4opt.execution import EvaluationSession

type Given = ProblemSpec | Mapping[str, Any] | os.PathLike[str]
"""A problem as a test gives it: built, described, or described in a YAML file."""


def spec_of(problem: Given) -> ProblemSpec:
    """The problem ``problem`` stands for."""
    if isinstance(problem, ProblemSpec):
        return problem
    if isinstance(problem, os.PathLike):
        problem = yaml.safe_load(Path(problem).read_text(encoding="utf-8"))
    assert isinstance(problem, Mapping)
    samples = {name: _sample(name, entry) for name, entry in problem.get("samples", {}).items()}
    geometry = problem["geometry"]
    if not isinstance(geometry, Mapping):
        geometry = {"file": geometry}
    changes = tuple(
        GeometryChange(each["title"], each["set"], each.get("description"))
        for each in geometry.get("changes", ())
    )
    return ProblemSpec(
        geometry=geometry["file"],
        parameters=tuple(
            _parameter(name, entry, tuple(samples)) for name, entry in problem["parameters"].items()
        ),
        evaluators=tuple(
            _evaluator(name, entry, tuple(samples)) for name, entry in problem["evaluators"].items()
        ),
        samples=samples,
        name=problem.get("name"),
        timeout=problem.get("timeout"),
        geometry_root=geometry.get("root"),
        geometry_description=geometry.get("description"),
        geometry_set={key: _text(value) for key, value in geometry.get("set", {}).items()},
        geometry_changes=changes,
    )


def open_spec(
    problem: Given, *, root: str | os.PathLike[str] | None = None, **options: Any
) -> EvaluationSession:
    """:meth:`EvaluationSession.open` of ``problem``, whose workspace is ``root``: by default that
    of its file, or the working directory. Only this loads the engine."""
    from k4opt.execution import EvaluationSession

    if root is None:
        root = find_root(problem) if isinstance(problem, os.PathLike) else Path.cwd()
    return EvaluationSession.open(spec_of(problem), root=root, **options)


def _text(value: object) -> str:
    """What a value of ``geometry.set`` writes: YAML's ``true`` and integers as text."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _sample(name: str, entry: Mapping[str, Any]) -> Sample:
    stages = {}
    for stage in STAGE_TYPES:
        if stage not in entry:
            continue
        own = dict(entry[stage])
        if "file" in own:
            stages[stage] = Stage(stage, file=own["file"])
            continue
        executor = own.pop("executor", FILES if FILES in own else default_executor(stage))
        timeout = own.pop("timeout", None)
        stages[stage] = Stage(stage, executor=executor, options=own, timeout=timeout)
    return Sample(name, stages, entry.get("properties", {}), entry.get("title"))


def _parameter(name: str, entry: Mapping[str, Any], samples: tuple[str, ...]) -> Parameter:
    default = entry.get("default")
    choices = entry.get("choices")
    return Parameter(
        name,
        entry["type"],
        _targets(entry["targets"], samples),
        choices=None if choices is None else tuple(choices),
        unit=entry.get("unit"),
        title=entry.get("title"),
        default=None if default == "geometry" else default,
        geometry_default=default == "geometry",
        open=entry.get("open", False),
    )


def _each(value: object) -> list[Any]:
    return list(value) if isinstance(value, list | tuple) else [value]


def _targets(targets: Mapping[str, Any], samples: tuple[str, ...]) -> tuple[Destination, ...]:
    """The destinations of ``targets``, by kind in the order of the kinds."""
    found: list[Destination] = []
    for kind in ("geometry", *STAGE_TYPES, "evaluators"):
        if kind not in targets:
            continue
        if kind == "geometry":
            found += [GeometryDestination(each) for each in _each(targets[kind])]
        elif kind == "evaluators":
            found += [
                SettingDestination(binding, setting)
                for binding, settings in targets[kind].items()
                for setting in _each(settings)
            ]
        else:
            for each in _each(targets[kind]):
                each = each if isinstance(each, Mapping) else {"option": each}
                named = tuple(each.get("samples", samples))
                if "option" in each:
                    found.append(StageDestination(kind, each["option"], named))
                else:
                    found.append(FileDestination(kind, each["file"], each["xpath"], named))
    return tuple(found)


def _evaluator(name: str, entry: Mapping[str, Any], samples: tuple[str, ...]) -> EvaluatorSpec:
    stage = entry.get("stage")
    roles = {
        role: tuple(item for reference in _each(value) for item in _references(reference))
        for role, value in entry.get("inputs", {}).items()
    }
    return EvaluatorSpec(
        name,
        settings=entry.get("settings", {}),
        stage=stage,
        collections=entry.get("collections", {}),
        samples=tuple(entry.get("samples", samples if stage is not None else ())),
        roles=roles,
        timeout=entry.get("timeout"),
        implementation=entry.get("implementation"),
    )


def _references(reference: Mapping[str, Any]) -> list[Reference]:
    """The items one reference of a role stands for: one per sample it names."""
    named = reference.get("samples", [reference.get("sample")])
    if "evaluator" in reference:
        return [Reference(sample, evaluator=reference["evaluator"]) for sample in named]
    return [Reference(sample, stage=reference["stage"]) for sample in named]
