"""What an evaluator offers, as data: what it reads, its settings and what it measures, from its
class, and what each of them is in words, from its Markdown file.

It is what ``k4opt evaluator show`` prints and what k4OptHub's catalog holds of an evaluator."""

from __future__ import annotations

from typing import Any

from k4opt.evaluation.base import Evaluator
from k4opt.evaluation.declaration import Declaration, declared_inputs
from k4opt.evaluation.description import Description
from k4opt.evaluation.inputs import Events
from k4opt.evaluation.settings import declared_settings
from k4opt.frozen import thaw


def define(cls: type[Evaluator], words: Description | None = None) -> dict[str, Any]:
    """What the evaluator ``cls`` offers in any problem, as JSON holds it, with ``words`` for each
    name (``None`` for one without). Raises :class:`~k4opt.evaluation.EvaluationContractError` for
    a class that cannot be read."""
    declaration = Declaration.of(cls)
    lines = {} if words is None else words.said
    names_metrics = cls.extra_metrics is not Evaluator.extra_metrics

    def said(section: str, name: str) -> str | None:
        return None if words is None else words.of(section, name)

    return {
        "class": cls.__name__,
        "title": (words and words.title) or cls.__name__,
        "summary": words and words.summary,
        "applies": words and words.applicability,
        "required": cls.required,
        "stage": declaration.stage,
        # the inputs k4opt gives by itself: the events of the sample measured, and the geometry
        "given": [
            {"name": name, "stage": getattr(each, "stage", None), "about": said("inputs", name)}
            for name, each in declared_inputs(cls).items()
            if name not in (declaration.roles or {})
        ],
        "collections": [
            {
                "name": name,
                "input": of,
                "type": each.type,
                "default": each.default,
                "about": said("collections", name),
            }
            for of, read in declared_inputs(cls).items()
            if isinstance(read, Events)
            for name, each in read.collections.items()
        ],
        "roles": [
            {
                "name": name,
                "many": role.many,
                "stage": role.stage,
                "metrics": _metrics(role.metrics),
                "artifacts": list(role.artifacts),
                "about": said("inputs", name),
            }
            for name, role in (declaration.roles or {}).items()
        ],
        "settings": [
            {
                "name": each.name,
                "type": each.kind,
                "unit": each.unit,
                "limits": dict(each.limits),
                "required": each.required,
                "about": said("settings", each.name),
                **({} if each.required else {"default": thaw(each.default)}),
            }
            for each in declared_settings(cls).values()
        ],
        "metrics": described_metrics(declaration, words),
        # whether its settings name further ones
        "namesMetrics": names_metrics,
        # the words for those, such as resolution_at_*, and for diagnostics, which no class names
        "metricPatterns": [
            {"name": name, "about": about}
            for name, about in lines.get("metrics", {}).items()
            if name.endswith("*") and names_metrics
        ],
        "diagnostics": [
            {"name": name, "about": about} for name, about in lines.get("diagnostics", {}).items()
        ],
        "artifacts": [
            {"name": name, "about": said("artifacts", name)} for name in declaration.artifacts or ()
        ],
    }


def described_metrics(declaration: Declaration, words: Description | None) -> list[dict[str, Any]]:
    """The metrics of ``declaration``, each with its unit and its line in ``words``."""
    return [
        {**each, "about": None if words is None else words.of("metrics", each["name"])}
        for each in _metrics(declaration.metrics or {})
    ]


def _metrics(units: Any) -> list[dict[str, str]]:
    return [{"name": name, "unit": unit} for name, unit in units.items()]
