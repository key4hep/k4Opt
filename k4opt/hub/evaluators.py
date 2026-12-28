"""What the evaluators of a k4OptHub checkout declare: their classes, loaded as for a study."""

from __future__ import annotations

import ast
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from k4opt.errors import CodeLoadError, K4OptError
from k4opt.evaluation import (
    Declaration,
    Description,
    Evaluator,
    Role,
    SettingSpec,
    check_class,
    declared_artifacts,
    declared_collections,
    declared_settings,
    description_of,
)
from k4opt.execution import check_evaluators, implementations_of
from k4opt.frozen import thaw
from k4opt.hub.checkout import (
    Entry,
    Hub,
    HubError,
)
from k4opt.optimization import StudySpec
from k4opt.problem import ProblemSpec, is_binding_name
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


def metrics_of(declaration: Declaration, words: Description | None) -> list[Entry]:
    return [
        {
            "name": metric,
            "unit": unit,
            "about": _said(words, "metrics", metric),
        }
        for metric, unit in (declaration.metrics or {}).items()
    ]


def implementations(
    hub: Hub, problem: ProblemSpec, study: StudySpec | None = None
) -> dict[str, Entry]:
    """The class each binding of ``problem`` names, with the metrics it has with the settings the
    problem gives it, by binding. The problem's settings, collections and roles, and the metrics
    and values of ``study``, are checked as before it runs."""
    held = {p.name: p.default for p in problem.parameters if p.default is not None}
    criteria = [] if study is None else [j.criteria for j in study.judgings if j.criteria]
    domains = {} if study is None else study.all_domains
    held |= {} if study is None else study.fixed
    classes = implementations_of(problem, hub.root)
    return {
        binding: {
            "class": classes[binding].__name__,
            "title": words and words.title,
            "summary": words and words.summary,
            "metrics": metrics_of(declaration, words),
        }
        for binding, declaration in check_evaluators(
            problem, classes, criteria, domains, held, hub.root
        ).items()
        for words in [description_of(classes[binding])]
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
        words = description_of(cls)
        collections, artifacts = declared_collections(cls), declared_artifacts(cls) or ()
        settings = [_setting(each, words) for each in declared_settings(cls).values()]
        mistakes = [] if words is None else words.mistakes(cls)
    except K4OptError as exc:
        raise HubError(f"{path}: {exc}") from exc
    for stage in (declaration.stage, *(role.stage for role in (declaration.roles or {}).values())):
        if stage is not None and stage not in STAGE_TYPES:
            raise HubError(
                f"{path}: {name} reads the stage {stage!r}, which no problem has; "
                f"the stages are {', '.join(STAGE_TYPES)}"
            )
    if mistakes:
        raise HubError(f"{Path(path).parent.as_posix()}/{mistakes[0]}")
    page = None
    if words is not None:
        page = words.path.resolve().relative_to(hub.root).as_posix()
        hub.check_tracked([page], path)
    return {
        "key": declaration.name,
        "title": (words and words.title) or name,
        "version": declaration.version,
        "file": path,
        "class": name,
        "helpers": [each for each in code_files(hub, cls, path) if each != path],
        "page": page,
        "summary": words and words.summary,
        "applies": words and words.applicability,
        "labels": [] if words is None else _labels(hub, page or path, words.labels),
        "required": getattr(cls, "required", False),
        "stage": declaration.stage,
        "collections": [
            {
                "name": role,
                "type": each.type,
                "default": each.default,
                "about": _said(words, "collections", role),
            }
            for role, each in collections.items()
        ],
        "roles": [_role(role, each, words) for role, each in (declaration.roles or {}).items()],
        "settings": settings,
        "metrics": metrics_of(declaration, words),
        # whether its settings name further ones: those of a problem are with its binding
        "namesMetrics": cls.extra_metrics is not Evaluator.extra_metrics,
        "artifacts": [{"name": key, "about": _said(words, "artifacts", key)} for key in artifacts],
    }


def _said(words: Description | None, section: str, name: str) -> str | None:
    return None if words is None else words.of(section, name)


def _setting(declared: SettingSpec, words: Description | None) -> Entry:
    """A setting: its type as the evaluator writes it, its unit, its default and what
    it is in words."""
    return {
        "name": declared.name,
        "type": declared.kind,
        "unit": declared.unit,
        "required": declared.required,
        "about": _said(words, "settings", declared.name),
        **({} if declared.required else {"default": thaw(declared.default)}),
    }


def _labels(hub: Hub, path: str, declared: Mapping[str, Sequence[str]]) -> list[Entry]:
    """The labels that the Markdown file ``path`` gives, in the order of labels.yaml. One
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


def _role(name: str, role: Role, words: Description | None) -> Entry:
    return {
        "name": name,
        "many": role.many,
        "stage": role.stage,
        "metrics": [{"name": key, "unit": unit} for key, unit in role.metrics.items()],
        "artifacts": list(role.artifacts),
        "about": _said(words, "inputs", name),
    }
