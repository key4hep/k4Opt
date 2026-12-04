"""The example workspace, copied for a test to change: its problems, fragments, evaluators,
strategies and studies, with the same root marker, so that every reference in it resolves as in
``examples/workspace``."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from tests.support.evaluators import EXAMPLES

WORKSPACE = EXAMPLES / "workspace"


def copy_workspace(target: Path) -> Path:
    """A copy of the example workspace at ``target`` (which must not exist), without caches."""
    shutil.copytree(WORKSPACE, target, ignore=shutil.ignore_patterns("__pycache__"))
    return target


def edit(path: Path, change: Callable[[dict[str, Any]], None]) -> Path:
    """``path``, a YAML file without tags (a study, a fragment), changed by ``change`` in place."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def replace(path: Path, old: str, new: str) -> Path:
    """``path`` with the one occurrence of ``old`` replaced by ``new``: for a file with tags (a
    composed problem), which :func:`edit` cannot read."""
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"{old!r} is not once in {path}"
    path.write_text(text.replace(old, new), encoding="utf-8")
    return path
