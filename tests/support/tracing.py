"""Whether ``strace`` can observe the programs of stages here (:func:`k4opt.program.unobservable`):
a test that needs the ``files`` level (a complete footprint, which reuse across studies and the
check of edited files rely on) is marked :data:`needs_tracing`, and skipped where ``strace`` is
missing or may not trace (a container that forbids ``ptrace``). A test of how k4opt falls back
where it cannot fakes that instead, so it runs everywhere."""

from __future__ import annotations

import pytest

from k4opt import program
from k4opt.program import Observation

UNTRACEABLE = program.unobservable("files")
"""Why programs cannot be observed at the files level here, ``None`` if they can."""

needs_tracing = pytest.mark.skipif(
    UNTRACEABLE is not None, reason=f"strace cannot trace here: {UNTRACEABLE}"
)

OBSERVE: Observation = "files" if UNTRACEABLE is None else "none"
"""How closely a test that does not depend on the observation asks its session to observe: the
``files`` level where ``strace`` can trace, else none, asked for explicitly, which a session whose
parameters set values in files accepts (it refuses only a level it fell back to)."""
