"""What the authors of a study say of it, corrected after it was started.

``study.json`` records the title, description, topics and authors the study was started with and
is never changed. A correction is kept beside it in ``about.json``, the whole of what they say now:
``k4opt publish --about FILE`` writes it, and every later publication or export of the study uses
it.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path

from k4opt import jsonio
from k4opt.errors import ConfigError
from k4opt.optimization._config import about_of, recorded_about
from k4opt.optimization._spec import About
from k4opt.optimization._study import looked
from k4opt.optimization.errors import OptimizationError, StudyConfigError
from k4opt.workspace import find_root
from k4opt.yamlio import compose

ABOUT_NAME = "about.json"


def load_about(path: str | os.PathLike[str]) -> About:
    """What the file ``path`` says of a study: its ``title``, ``description``, ``topics`` and
    ``authors``, as a study file writes them. Its other keys are not looked at, so the study's own
    file serves as well as one of these keys alone. Raises :class:`StudyConfigError`."""
    file = Path(path).expanduser()
    if not file.is_file():
        raise StudyConfigError(f"{file}: file not found")
    try:
        composed = compose(file, find_root(file))
    except ConfigError as exc:
        raise StudyConfigError(str(exc)) from None
    data = composed.data
    if not isinstance(data, Mapping):
        raise StudyConfigError(f"{file}: must be a mapping, such as a study file")
    try:
        return about_of(data)
    except StudyConfigError as exc:
        raise StudyConfigError(f"{file}: {exc}{composed.located(exc.path)}") from None


def corrected(directory: Path) -> About | None:
    """What ``about.json`` in the study directory ``directory`` says, checked; ``None`` without
    one."""
    path = directory / ABOUT_NAME
    if not looked(path):
        return None
    try:
        about = recorded_about(json.loads(path.read_text(encoding="utf-8")))
        if about is None:
            raise ValueError("it says nothing of the study")
    except (OSError, ValueError, StudyConfigError) as exc:
        raise OptimizationError(
            f"cannot read {path}: {exc}; if it is damaged, remove it and publish the study with "
            "--about FILE"
        ) from None
    return about


def checked(about: About) -> About:
    """``about`` as a study file could say it; raises :class:`StudyConfigError` otherwise."""
    found = recorded_about(about.to_dict())
    assert found is not None
    return found


def correct(directory: Path, about: About) -> None:
    """Keep ``about`` as what the authors of the study in ``directory`` say of it from now on."""
    path = directory / ABOUT_NAME
    text = json.dumps(about.to_dict(), indent=2, ensure_ascii=False) + "\n"
    try:
        jsonio.replace(path, text)
    except OSError as exc:
        raise OptimizationError(f"cannot write {path}: {exc}") from exc
