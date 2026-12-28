"""Internal: which stages an evaluator reads, from the source text of its class.

An evaluator says it once, in its class: ``events = Events("simulation", ...)``. A problem is read
without running the code it names, so this looks at the text only: at the inputs written in the
class, or in a base class in the same file, with the stage in quotes. What it cannot tell the
problem has to say (``stage:``). A session compares the result with the class it loads
(:func:`~k4opt.problem.contract.check_entries`), so a wrong answer cannot go unnoticed.
"""

from __future__ import annotations

import ast
from collections.abc import Mapping
from pathlib import Path
from typing import NamedTuple

from k4opt._imports import locate


class StageUnknownError(Exception):
    """The source text does not say what the class reads; the message says why."""


class ClassUnusableError(StageUnknownError):
    """There is no such file or no such class in it, or it is not valid Python."""


class Read(NamedTuple):
    """An input of an evaluator: the events of a ``stage``, or the results of others (``None``)."""

    stage: str | None
    many: bool


def reads_of(reference: str, root: Path) -> dict[str, Read]:
    """The inputs of the class ``reference`` names (``FILE.py:Class``, relative to ``root``, or
    ``package.module:Class``) that read events or results, by name. Raises
    :class:`StageUnknownError`."""
    where, _, name = reference.rpartition(":")
    if where.endswith(".py") or "/" in where:
        file = root / Path(where).expanduser()
    elif (located := locate(where).get(where)) is not None:
        file = located
    else:
        raise StageUnknownError(
            f"there is no source file of the module {where} (is the name right?)"
        )
    try:
        tree = ast.parse(file.read_bytes(), str(file))
    except FileNotFoundError:
        raise ClassUnusableError(f"{file} does not exist") from None
    except OSError as exc:
        raise StageUnknownError(f"cannot read {file}: {exc.strerror}") from None
    except (SyntaxError, ValueError) as exc:
        raise ClassUnusableError(f"{file} is not valid Python: {exc}") from None
    classes = {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}
    if name not in classes:
        text = f"{file} does not define the class {name}"
        for node in ast.walk(tree):  # where it may come from
            if isinstance(node, ast.Name) and node.id == name:
                raise StageUnknownError(text)
            if isinstance(node, ast.alias) and (node.asname or node.name) in (name, "*"):
                raise StageUnknownError(text)
            if isinstance(node, ast.ClassDef) and node.name == name:
                raise StageUnknownError(f"{file} defines {name} only inside another block")
        raise ClassUnusableError(text)
    imported = {
        alias.asname or name: name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("k4opt.evaluation")
        for alias in node.names
        for name in (("Evaluator", "Events", "Results") if alias.name == "*" else (alias.name,))
    }
    found, elsewhere = _inputs(name, classes, imported)
    if elsewhere and not found:
        raise StageUnknownError(
            f"{name} may inherit it from {elsewhere[0]}, which is in another file"
        )
    return found


def _inputs(
    name: str, classes: Mapping[str, ast.ClassDef], imported: Mapping[str, str]
) -> tuple[dict[str, Read], list[str]]:
    """The inputs of the class ``name``, and its bases that are not among ``classes``."""
    found: dict[str, Read] = {}
    elsewhere: list[str] = []
    others = {key: node for key, node in classes.items() if key != name}
    for base in reversed(classes[name].bases):
        if isinstance(base, ast.Name) and base.id in others:
            inherited, unknown = _inputs(base.id, others, imported)
            found |= inherited
            elsewhere += unknown
        elif _called(base, imported) != "Evaluator":
            elsewhere.append(ast.unparse(base))
    for node in classes[name].body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
            if isinstance(target, ast.Name):
                found.pop(target.id, None)
                if (read := _input(target.id, node.value, imported)) is not None:
                    found[target.id] = read
    return found, elsewhere


def _input(name: str, value: ast.expr | None, imported: Mapping[str, str]) -> Read | None:
    """The input that ``name = value`` in a class declares, if it is one of these."""
    if not isinstance(value, ast.Call):
        return None
    kind = _called(value.func, imported)
    if kind not in ("Events", "Results"):
        return None
    given = {keyword.arg: keyword.value for keyword in value.keywords}
    many = given.get("many", ast.Constant(False))
    if not isinstance(many, ast.Constant) or not isinstance(many.value, bool):
        raise StageUnknownError(f"many of {name} is {ast.unparse(many)}, not True or False")
    if kind == "Results":
        return Read(None, many.value)
    stage = value.args[0] if value.args else given.get("stage")
    if not isinstance(stage, ast.Constant) or not isinstance(stage.value, str):
        written = "missing" if stage is None else ast.unparse(stage)
        raise StageUnknownError(f"the stage of {name} is {written}, not a text in quotes")
    return Read(stage.value, many.value)


def _called(node: ast.expr, imported: Mapping[str, str]) -> str | None:
    """What ``node`` is called in :mod:`k4opt.evaluation`, if it is of it."""
    if isinstance(node, ast.Attribute):  # evaluation.Events
        return node.attr
    return imported.get(node.id) if isinstance(node, ast.Name) else None
