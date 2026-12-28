"""What the evaluators of a k4OptHub checkout declare: their classes, loaded as for a study."""

from __future__ import annotations

import ast
from collections.abc import Mapping, Sequence
from inspect import isabstract
from pathlib import Path
from typing import Any

from k4opt.errors import CodeLoadError, K4OptError
from k4opt.evaluation import Evaluator, define, description_of
from k4opt.evaluation.definition import described_metrics
from k4opt.execution import check_evaluators, implementations_of
from k4opt.hub.checkout import (
    Entry,
    Hub,
    HubError,
)
from k4opt.optimization import StudySpec
from k4opt.problem import ProblemSpec
from k4opt.problem.stages import STAGE_TYPES
from k4opt.usercode import code_of, load_class


def load_evaluators(hub: Hub) -> dict[str, type]:
    """The evaluators of the checkout, by ``FILE.py:Class`` as a problem names them. This runs
    their files, as a study does."""
    found: dict[str, type] = {}
    for path in hub.files("evaluators", "*.py"):
        try:
            module = ast.parse(hub.text(path), path)
        except SyntaxError as exc:
            raise HubError(f"{path}, line {exc.lineno}: {exc.msg}") from None
        for node in module.body:
            if not isinstance(node, ast.ClassDef) or not node.bases or node.name.startswith("_"):
                continue
            reference = f"{path}:{node.name}"
            try:
                cls = load_class(str(hub.root / reference), "evaluator")
            except CodeLoadError as exc:
                raise HubError(f"{path} cannot be loaded: {exc}") from exc
            if not issubclass(cls, Evaluator) or isabstract(cls):
                continue  # a helper or a base, which measures nothing itself
            if not getattr(cls.evaluate, "__isabstractmethod__", False):
                found[reference] = cls
    return found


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
            "metrics": described_metrics(declaration, words),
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
        words = description_of(cls)
        found = define(cls, words)
        mistakes = [] if words is None else words.mistakes(cls)
    except K4OptError as exc:
        raise HubError(f"{path}: {exc}") from exc
    for stage in (found["stage"], *(role["stage"] for role in found["roles"])):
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
        "key": reference,
        "file": path,
        "helpers": [each for each in code_files(hub, cls, path) if each != path],
        "page": page,
        "labels": [] if words is None else _labels(hub, page or path, words.labels),
        **found,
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
