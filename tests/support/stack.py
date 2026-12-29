"""A fake Key4hep stack for tests whose tasks run in worker processes: a ``ddsim`` script and a
``podio`` package (``fake_stack/``), which the workers find as the real ones, on ``PATH`` and
the coordinator's ``sys.path``. The coordinator itself reads the same files through a patched
:func:`k4opt.evaluation.edm4hep._frames`, so the real ``podio`` it may import stays untouched."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from k4opt.evaluation import edm4hep

FAKE_STACK = Path(__file__).with_name("fake_stack")


def _fake(name: str) -> ModuleType:
    """The module ``name`` of the fake ``podio`` (``reading``), loaded from its file under a name of
    its own, so that this process reads the fake files as the workers do without importing a
    ``podio``."""
    path = FAKE_STACK / "python" / "podio" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"k4opt_tests_fake_podio_{name}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


READING = _fake("reading")


def install(monkeypatch: pytest.MonkeyPatch, marks: Path | None = None, **told: Any) -> None:
    """Run the fake ``ddsim`` and read its files with the fake ``podio``, here and in every
    worker started from now on. ``marks`` is the directory the fake ``ddsim`` marks its start and
    end in; ``told`` says what it does for each sample (see ``fake_stack/bin/ddsim``)."""
    monkeypatch.setenv("PATH", f"{FAKE_STACK / 'bin'}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.syspath_prepend(str(FAKE_STACK / "python"))
    monkeypatch.setattr(edm4hep, "_frames", lambda path: READING.Reader(str(path)).events)
    # and what this process imports of podio itself, also where the real one was imported before
    monkeypatch.setitem(sys.modules, "podio", ModuleType("podio"))
    monkeypatch.setitem(sys.modules, "podio.reading", READING)
    monkeypatch.setitem(sys.modules, "podio.root_io", _fake("root_io"))
    control = dict(told) | ({} if marks is None else {"dir": str(marks)})
    monkeypatch.setenv("PYTEST_FAKE_DDSIM", json.dumps(control))


def install_k4run(monkeypatch: pytest.MonkeyPatch, **told: Any) -> None:
    """Run the fake ``k4run`` of ``fake_stack/bin``, here and in every worker started from now
    on; ``told`` says what it does (see ``fake_stack/bin/k4run``)."""
    monkeypatch.setenv("PATH", f"{FAKE_STACK / 'bin'}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("PYTEST_FAKE_K4RUN", json.dumps(told))


def eventually(condition: Callable[[], bool], timeout: float = 30.0) -> bool:
    """Whether ``condition`` holds within ``timeout`` seconds, asked every few milliseconds."""
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.01)
    return True


def alive(pid: int) -> bool:
    """Whether the process ``pid`` exists and is no zombie."""
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0]
    except (FileNotFoundError, ProcessLookupError):
        return False
    return state != "Z"


def workers(parent: int | None = None) -> list[int]:
    """The worker processes (:mod:`k4opt.execution._worker`) of the process ``parent`` (this one by
    default) that are alive."""
    parent = os.getpid() if parent is None else parent
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text()
            command = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        ppid = int(stat.rpartition(")")[2].split()[1])
        if ppid == parent and b"k4opt.execution._worker" in command and alive(int(entry.name)):
            found.append(int(entry.name))
    return found


def started(marks: Path) -> dict[str, int]:
    """The pid of each fake ddsim that started, by ``<run>.<sample>``."""
    return {
        path.name.removesuffix(".started"): int(path.read_text())
        for path in marks.glob("*.started")
    }
