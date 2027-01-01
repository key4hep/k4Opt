"""The example workspace, copied for a test to change."""

from __future__ import annotations

import importlib.util
import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.support.geometry import CLD_COMPACT

WORKSPACE = Path(__file__).parents[2] / "examples" / "workspace"


def copy_workspace(target: Path) -> Path:
    """A copy of the example workspace at ``target`` (which must not exist), without results."""
    shutil.copytree(WORKSPACE, target, ignore=shutil.ignore_patterns("__pycache__", "runs"))
    return target


def needs_cld(*programs: str) -> None:
    """Skip the test unless the CLD detector, podio and ``programs`` of Key4hep are here."""
    k4geo = os.environ.get("K4GEO")
    if not k4geo or not (Path(k4geo) / CLD_COMPACT).is_file():
        pytest.skip("$K4GEO with the CLD detector is required")
    missing = [each for each in programs if shutil.which(each) is None]
    if missing or importlib.util.find_spec("podio") is None:
        pytest.skip(f"{', '.join([*missing, 'podio'])} from the Key4hep stack is required")


def edit(path: Path, change: Callable[[dict[str, Any]], None]) -> Path:
    """``path``, a YAML file, changed by ``change`` in place."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def replace(path: Path, old: str, new: str) -> Path:
    """``path`` with the one occurrence of ``old`` replaced by ``new``."""
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"{old!r} is not once in {path}"
    path.write_text(text.replace(old, new), encoding="utf-8")
    return path
