"""What the evaluators of a k4OptHub checkout declare: their classes, loaded as for a study."""

from __future__ import annotations

import ast
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from k4opt.errors import CodeLoadError, K4OptError
from k4opt.evaluation import (
    Declaration,
    Quantity,
    Role,
    Setting,
    check_class,
    declared_artifacts,
    declared_collections,
    declared_labels,
    declared_settings,
)
from k4opt.execution import check_evaluators, implementations_of
from k4opt.hub.checkout import (
    Entry,
    Hub,
    HubError,
    applicability,
    first_sentence,
    paragraphs,
    without_example,
)
from k4opt.problem import Criteria, ProblemSpec, is_binding_name
from k4opt.problem.plan import RESERVED_NAMES
from k4opt.problem.stages import STAGE_TYPES
from k4opt.usercode import code_of, load_class


def load_evaluators(hub: Hub) -> dict[str, type]:
    """The evaluators of the checkout, by ``FILE.py:Class`` as a problem names them. This runs
    their files, as a study does."""
    found: dict[str, type] = {}
    names: dict[str, str] = {}
    for path in hub.files("evaluators", "*.py"):
        try:
            module = ast.parse(hub.text(path), path)
        except SyntaxError as exc:
            raise HubError(f"{path}, line {exc.lineno}: {exc.msg}") from None
        for node in module.body:
            if not isinstance(node, ast.ClassDef) or not (node.bases or _evaluates(node)):
                continue
            reference = f"{path}:{node.name}"
            try:
                cls = load_class(str(hub.root / reference), "evaluator")
            except CodeLoadError as exc:
                raise HubError(f"{path} cannot be loaded: {exc}") from exc
            evaluate = getattr(cls, "evaluate", None)
            if (
                not hasattr(cls, "name")
                or not callable(evaluate)
                or getattr(evaluate, "__isabstractmethod__", False)
            ):
                continue  # a base or a helper, which measures nothing itself
            try:
                name = str(getattr(check_class(cls), "name", ""))
            except K4OptError as exc:
                raise HubError(f"{path}: {exc}") from exc
            if not is_binding_name(name) or name in RESERVED_NAMES:
                raise HubError(
                    f"{path}: a problem cannot use the name {name!r} of {node.name}: take letters, "
                    "digits, '.', '_' and '-', and not the name of a stage"
                )
            if other := names.get(name):
                raise HubError(
                    f"{other} and {reference} both declare the evaluator {name!r}: "
                    "give each a name of its own"
                )
            names[name], found[reference] = reference, cls
    return found


def _evaluates(node: ast.ClassDef) -> bool:
    return any(isinstance(each, ast.FunctionDef) and each.name == "evaluate" for each in node.body)


def metrics_of(declaration: Declaration) -> list[Entry]:
    return [
        {
            "stage": stage,
            "name": metric,
            "unit": unit,
            "about": declaration.said.get((stage, metric)),
        }
        for (stage, metric), unit in (declaration.metrics or {}).items()
    ]


def implementations(
    hub: Hub, problem: ProblemSpec, criteria: Sequence[Criteria] = ()
) -> dict[str, Entry]:
    """The class each binding of ``problem`` names, with the metrics it has with the settings the
    problem gives it, by binding. The problem's settings, collections and roles, and the metrics
    ``criteria`` name, are checked as before a study runs."""
    classes = implementations_of(problem, hub.root)
    return {
        binding: {
            "class": classes[binding].__name__,
            "title": declaration.title,
            "about": declaration.about,
            "metrics": metrics_of(declaration),
        }
        for binding, declaration in check_evaluators(problem, classes, criteria).items()
    }


def code_files(hub: Hub, cls: type, path: str) -> list[str]:
    """The files of k4OptHub that the class ``cls`` of the file ``path`` runs: that file and the
    local modules it imports."""
    held = {each for file in code_of(cls) for each in hub.part(Path(file).resolve(), path)}
    return sorted(held)


def evaluator_entry(hub: Hub, reference: str, cls: Any) -> Entry:
    path, _, name = reference.rpartition(":")
    try:
        declaration = Declaration.of(cls)
        labels = _labels(hub, path, declared_labels(cls))
        collections, artifacts = declared_collections(cls), declared_artifacts(cls) or {}
        settings = [_setting(key, each) for key, each in declared_settings(cls).items()]
    except HubError:
        raise
    except K4OptError as exc:
        raise HubError(f"{path}: {exc}") from exc
    for stage in (declaration.stage, *(role.stage for role in (declaration.roles or {}).values())):
        if stage is not None and stage not in STAGE_TYPES:
            raise HubError(
                f"{path}: {name} reads the stage {stage!r}, which no problem has; "
                f"the stages are {', '.join(STAGE_TYPES)}"
            )
    docstring = sys.modules[cls.__module__].__doc__ or cls.__doc__ or ""
    described = paragraphs(docstring)
    summary = re.sub(r"^(`[^`]+`|[\w.]+):\s+", "", described[0]) if described else ""
    summary = without_example(summary) or summary
    summary = summary[:1].upper() + summary[1:]
    return {
        "key": declaration.name,
        "title": getattr(cls, "title", None) or first_sentence(summary) or declaration.name,
        "version": declaration.version,
        "file": path,
        "class": name,
        "helpers": [each for each in code_files(hub, cls, path) if each != path],
        "about": declaration.about,
        "summary": declaration.about or summary or None,
        "applies": applicability(docstring),
        "labels": labels,
        "required": getattr(cls, "required", False),
        "stage": declaration.stage,
        "collections": [
            {"name": role, "type": each.type, "default": each.default, "about": each.about}
            for role, each in collections.items()
        ],
        "roles": [_role(role, each) for role, each in (declaration.roles or {}).items()],
        "settings": settings,
        "metrics": metrics_of(declaration),
        # whether its settings name further ones: those of a problem are with its binding
        "namesMetrics": hasattr(cls, "metrics_for"),
        "artifacts": [{"name": key, "about": each} for key, each in artifacts.items()],
        "usedBy": [],
    }


def _setting(name: str, declared: Any) -> Entry:
    """A setting: its type (``None``: said by its default), its unit, its default and what its
    evaluator says it is."""
    about = getattr(declared, "about", None)
    if isinstance(declared, Setting):
        declared = declared.value
    if isinstance(declared, Quantity):
        required = declared.default is None
        given = {} if required else {"default": declared.default}
        return {
            "name": name,
            "type": "number",
            "unit": declared.unit,
            "required": required,
            "about": about,
            **given,
        }
    if isinstance(declared, type):
        kind, given = declared.__name__, {}
    else:
        kind, given = type(declared).__name__, {"default": declared}
    said = {"name": name, "type": kind, "unit": None, "required": not given, "about": about}
    return {**said, **given}


def _labels(hub: Hub, path: str, declared: Mapping[str, Sequence[str]]) -> list[Entry]:
    """The labels an evaluator of the file ``path`` declares, in the order of labels.yaml. One
    that is not in it is refused: it would be a typo, or found by nobody."""
    for group, names in declared.items():
        if group not in hub.labels:
            known = ", ".join(hub.labels) or "none"
            raise HubError(f"{path}: labels.yaml has no group {group!r}; it has {known}")
        if unknown := [name for name in names if name not in hub.labels[group]]:
            known = ", ".join(hub.labels[group])
            raise HubError(f"{path}: {group} in labels.yaml has no {unknown[0]!r}; it has {known}")
    return [
        {"group": group, "labels": [label for label in known if label in declared[group]]}
        for group, known in hub.labels.items()
        if declared.get(group)
    ]


def _role(name: str, role: Role) -> Entry:
    metrics = [{"stage": stage, "name": metric} for stage, metric in role.metrics]
    return {
        "name": name,
        "many": role.many,
        "stage": role.stage,
        "metrics": metrics,
        "artifacts": list(role.artifacts),
        "about": role.about,
    }
