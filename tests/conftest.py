"""Root conftest; helpers live in tests/support.

A session warns when its workers may not fit in the machine's memory
(:func:`k4opt.execution._where.crowding`). The tests do not depend on the machine they
run on: they see as much memory as any number of workers needs, unless one says otherwise.
"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def ample_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    from k4opt.execution import _where

    monkeypatch.setattr(_where, "usable_memory", lambda: None)


@pytest.fixture(autouse=True)
def no_kerberos(monkeypatch: pytest.MonkeyPatch) -> None:
    """A study gets a Kerberos ticket of its own (:mod:`k4opt.execution._kerberos`): not in the
    tests, which neither use nor touch the user's (tests/unit/execution/test_kerberos.py tests
    it, with Kerberos played by programs of its own)."""
    from k4opt.execution import _kerberos

    monkeypatch.setattr(_kerberos, "keep", lambda *args, **kwargs: None)
