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
    with_defaults,
)
from k4opt.hub.checkout import (
    Entry,
    Hub,
    HubError,
    applicability,
    first_sentence,
    paragraphs,
    without_example,
)
from k4opt.problem import ProblemSpec
from k4opt.problem.models import EvaluatorSpec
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
            if not isinstance(node, ast.ClassDef) or not node.bases:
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
            if "/" in name:
                raise HubError(f"{path}: the name of {node.name} must be a text without '/'")
            if other := names.get(name):
                raise HubError(
                    f"{other} and {reference} both declare the evaluator {name!r}: "
                    "give each a name of its own"
                )
            names[name], found[reference] = reference, cls
    return found


def metrics_of(declaration: Declaration) -> list[Entry]:
    return [
        {"stage": stage, "name": metric, "unit": unit}
        for (stage, metric), unit in (declaration.metrics or {}).items()
    ]


def implementations(problem: ProblemSpec, classes: Mapping[str, type]) -> dict[str, Entry]:
    """The class each binding of ``problem`` names, with the metrics it has with the settings the
    problem gives it, by binding; without a binding of another package's class."""
    given: dict[str, list[EvaluatorSpec]] = {}
    for entry in problem.evaluators:
        given.setdefault(entry.binding, []).append(entry)
    found = {}
    for binding, entries in given.items():
        if (cls := classes.get(str(entries[0].implementation))) is not None:
            settings = [with_defaults(cls, entry.settings) for entry in entries]
            metrics = metrics_of(Declaration.of(cls, settings))
            found[binding] = {"class": cls.__name__, "metrics": metrics}
    return found


def evaluator_entry(hub: Hub, reference: str, cls: Any) -> Entry:
    path, _, name = reference.rpartition(":")
    try:
        declaration = Declaration.of(cls)
        labels = _labels(hub, path, declared_labels(cls))
        collections, artifacts = declared_collections(cls), declared_artifacts(cls) or {}
    except HubError:
        raise
    except K4OptError as exc:
        raise HubError(f"{path}: {exc}") from exc
    docstring = sys.modules[cls.__module__].__doc__ or cls.__doc__ or ""
    described = paragraphs(docstring)
    summary = re.sub(r"^(`[^`]+`|[\w.]+):\s+", "", described[0]) if described else ""
    summary = without_example(summary) or summary
    summary = summary[:1].upper() + summary[1:]
    helpers = {Path(file).resolve() for file in code_of(cls)} - {(hub.root / path).resolve()}
    beside = {f.relative_to(hub.root).as_posix() for f in helpers if f.is_relative_to(hub.root)}
    return {
        "key": declaration.name,
        "title": cls.title or first_sentence(summary) or declaration.name,
        "version": declaration.version,
        "file": path,
        "class": name,
        "helpers": sorted(beside & hub.tracked),
        "summary": summary or None,
        "applies": applicability(docstring),
        "labels": labels,
        "stage": declaration.stage,
        "collections": [
            {"name": role, "type": each.type, "default": each.default, "about": each.about}
            for role, each in collections.items()
        ],
        "roles": [_role(role, each) for role, each in (declaration.roles or {}).items()],
        "settings": [_setting(key, each) for key, each in (cls.settings or {}).items()],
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
