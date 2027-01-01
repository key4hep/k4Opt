"""The files of the example studies, and studies made of a few lines."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

WORKSPACE = Path(__file__).with_name("workspace")


@pytest.fixture
def workspace(tmp_path: Path) -> Callable[..., Path]:
    """Writes files, given as ``name="text"`` (each begins with ``k4opt: 1``, which is added), into
    a workspace; returns the path of ``study``."""

    def write(**files: str) -> Path:
        (tmp_path / ".k4opt-root").touch()
        for name, text in files.items():
            (tmp_path / f"{name}.yaml").write_text(f"k4opt: 1\n{text}")
        return tmp_path / "study.yaml"

    return write
