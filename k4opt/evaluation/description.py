"""What an evaluator is in words: the Markdown file beside its Python file.

``energy_resolution.md`` describes the evaluator of ``energy_resolution.py``::

    ---
    title: Calorimeter energy resolution
    labels: {Detector: [ECAL]}
    settings:
      bootstrap: Number of resamplings for the uncertainties
    metrics:
      constant_term: c in σ/E = √(a²/E + c²)
      resolution_at_*: σ/E from the fit, at this energy
    ---
    Half of the events calibrate the calorimeter, the other half are measured.

    ## Applicability
    Sampling calorimeters whose readout also records the passive material.

Every part of it is optional, as is the file. Between the lines ``---`` stand the title, the labels
and a line for each name the class declares (:data:`SECTIONS`); a trailing ``*`` covers the names
that settings make. The first paragraph after them is the summary, the rest is free. Types, units
and defaults stand in the class alone. Nothing here changes what is measured: a run keeps the words
for its readers, and changing them changes no study.
"""

from __future__ import annotations

import difflib
import re
import sys
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from k4opt.errors import K4OptError
from k4opt.evaluation.base import Evaluator
from k4opt.evaluation.declaration import (
    declared_artifacts,
    declared_collections,
    declared_inputs,
    declared_metrics,
)
from k4opt.evaluation.settings import declared_settings

SECTIONS = {
    "inputs": "input",
    "collections": "collection",
    "settings": "setting",
    "metrics": "metric",
    "diagnostics": "diagnostic",
    "artifacts": "artifact",
}
"""What has a line for each name, and what one of them is called."""


class DescriptionError(K4OptError):
    """The Markdown file of an evaluator cannot be read; the message says where."""


@dataclass(frozen=True)
class Description:
    """The words of one evaluator. ``said`` has the line of each name, by section, ``summary`` is
    the first paragraph of the text and ``applicability`` its section of that name."""

    path: Path
    title: str | None = None
    labels: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    said: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    summary: str | None = None
    applicability: str | None = None
    at: Mapping[tuple[str, str], int] = field(default_factory=dict)  # the line each name is in

    def of(self, section: str, name: str) -> str | None:
        """What the ``name`` of ``section`` is: its own line, else that of the longest pattern
        it fits."""
        said = self.said.get(section, {})
        if name in said:
            return said[name]
        best = max((each for each in said if _fits(name, each)), key=len, default=None)
        return None if best is None else said[best]

    def mistakes(self, cls: type[Evaluator]) -> list[str]:
        """The names that ``cls`` does not declare, each as a message with its line. Diagnostics
        are declared nowhere, so theirs are not checked."""
        metrics = declared_metrics(cls) or {}
        has_more = cls.extra_metrics is not Evaluator.extra_metrics
        declared: dict[str, Collection[str]] = {
            "inputs": declared_inputs(cls),
            "collections": declared_collections(cls),
            "settings": declared_settings(cls),
            "metrics": metrics,
            "artifacts": declared_artifacts(cls) or (),
        }
        found = []
        for section, names in declared.items():
            for name in self.said.get(section, {}):
                if any(name == each or _fits(each, name) for each in names):
                    continue
                if section == "metrics" and has_more and name.endswith("*"):
                    continue
                where = f"{self.path.name}, line {self.at[section, name]}"
                said = f"{cls.__qualname__} has no {SECTIONS[section]} {name!r}"
                if close := difflib.get_close_matches(name, names, 1):
                    said += f"; did you mean {close[0]!r}?"
                elif section == "metrics" and has_more:
                    said += "; end a name that settings make with *, such as resolution_at_*"
                found.append(f"{where}: {said}")
        return found


def _fits(name: str, pattern: str) -> bool:
    return pattern.endswith("*") and name.startswith(pattern[:-1])


def description_of(cls: type[Evaluator]) -> Description | None:
    """The words of ``cls``, if there is a Markdown file beside its Python file;
    :class:`DescriptionError` for one that cannot be read, or that could be of several evaluators
    of that Python file (one without ``evaluate()``, or whose name starts with ``_``, does not
    count)."""
    module: Any = sys.modules.get(cls.__module__)
    file = getattr(module, "__file__", None)
    if file is None or not (path := Path(file).with_suffix(".md")).is_file():
        return None
    evaluators = [
        each
        for each in vars(module).values()
        if isinstance(each, type)
        and issubclass(each, Evaluator)
        and each.__module__ == cls.__module__
        and not each.__name__.startswith("_")
        and not getattr(each.evaluate, "__isabstractmethod__", False)
    ]
    evaluators = list(dict.fromkeys(evaluators))  # a class with two names is one
    if len(evaluators) > 1:
        names = ", ".join(each.__name__ for each in evaluators)
        raise DescriptionError(
            f"{path.name} is not used: {path.stem}.py holds several evaluators ({names}); give "
            "each a file of its own, or begin the names of those that are only a base with _"
        )
    return read_description(path) if evaluators == [cls] else None


def read_description(path: Path) -> Description:
    """The words in the Markdown file ``path``."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise DescriptionError(f"{path.name} cannot be read: {exc}") from exc
    front = re.match(r"\s*---[ \t]*\n(.*?)^---[ \t]*(?:\n|\Z)", text, re.S | re.M)
    if front is None and (start := re.match(r"\s*---[ \t]*\n", text)):
        line = start[0].count("\n")
        raise DescriptionError(
            f"{path.name}, line {line}: a second line --- must end what this starts"
        )
    body = re.sub(r"\A\s*#[ \t].*", "", text[front.end() :] if front else text)  # a title there
    # a comment in a block of code is no heading
    body = re.sub(
        r"^[ \t]*(`{3,}|~{3,}).*?^[ \t]*\1[`~]*[ \t]*$",
        lambda code: code[0].replace("\n#", "\n\0"),
        body,
        flags=re.S | re.M,
    )
    lead, *sections = (
        part.replace("\0", "#") for part in re.split(r"^##?[ \t]+", body, flags=re.M)
    )
    summary = next(filter(None, map(str.strip, re.split(r"\n[ \t]*\n", lead))), None)
    applicability = None
    for section in sections:
        heading, _, under = section.partition("\n")
        if heading.strip().lower() == "applicability":
            applicability = under.strip() or None
    # as many lines before it as in the file, so that a mistake is said with its line there
    yaml_text = "\n" * text.count("\n", 0, front.start(1)) + front[1] if front else ""
    title, labels, said, at = _front(path.name, yaml_text)
    return Description(
        path, title, labels, said, summary and " ".join(summary.split()), applicability, at
    )


type _Front = tuple[
    str | None,
    dict[str, tuple[str, ...]],
    dict[str, dict[str, str]],
    dict[tuple[str, str], int],
]


def _front(file: str, text: str) -> _Front:
    """The title, labels and lines in the YAML ``text`` of ``file``, and the line each name is
    in."""
    title: str | None = None
    labels: dict[str, tuple[str, ...]] = {}
    said: dict[str, dict[str, str]] = {}
    at: dict[tuple[str, str], int] = {}

    def fail(node: yaml.Node, message: str) -> DescriptionError:
        return DescriptionError(f"{file}, line {node.start_mark.line + 1}: {message}")

    def is_null(node: yaml.Node) -> bool:  # left out, ~ or null
        return node.tag == "tag:yaml.org,2002:null"

    def entries(node: yaml.Node, what: str) -> dict[str, tuple[yaml.Node, yaml.Node]]:
        if is_null(node):
            return {}
        if not isinstance(node, yaml.MappingNode):
            raise fail(node, f"{what} must be a mapping")
        found: dict[str, tuple[yaml.Node, yaml.Node]] = {}
        for key, value in node.value:
            if not isinstance(key, yaml.ScalarNode):
                raise fail(key, f"{what} must map names")
            if key.value in found:
                raise fail(key, f"{key.value!r} is there twice")
            found[key.value] = key, value
        return found

    def line(node: yaml.Node, what: str) -> str:
        if not isinstance(node, yaml.ScalarNode) or is_null(node) or not node.value.strip():
            raise fail(node, f"{what} must be a text")
        return " ".join(node.value.split())

    try:
        root = yaml.compose(text, yaml.SafeLoader)
    except yaml.MarkedYAMLError as exc:
        where = f", line {exc.problem_mark.line + 1}" if exc.problem_mark else ""
        raise DescriptionError(
            f"{file}{where}: {exc.problem or exc}; put a text that holds ': ' or starts with a "
            "special character in quotes"
        ) from exc
    except yaml.YAMLError as exc:
        raise DescriptionError(f"{file}: {exc}") from exc
    for section, (key, value) in entries(root, "the front matter").items() if root else ():
        if section == "title":
            title = line(value, "title")
        elif section == "labels":
            for group, (_, names) in entries(value, "labels").items():
                if not isinstance(names, yaml.SequenceNode):
                    raise fail(names, f"labels.{group} must be a list, such as [ECAL]")
                labels[group] = tuple(line(each, f"labels.{group}") for each in names.value)
        elif section in SECTIONS:
            said[section] = {}
            for name, (written, words) in entries(value, section).items():
                said[section][name] = line(words, f"{section}.{name}")
                at[section, name] = written.start_mark.line + 1
        else:
            known = ", ".join(("title", "labels", *SECTIONS))
            raise fail(key, f"{section!r} is none of {known}")
    return title, labels, said, at
