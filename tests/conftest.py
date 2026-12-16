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
def no_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """A study runs under ``k5start`` where the user set up a key: not in the tests, which never
    use the user's (tests/unit/execution/test_kerberos.py tests it, with a ``k5start`` of its
    own), nor does what they are told depend on whether this machine could make one."""
    from k4opt.execution import _kerberos, _placement

    monkeypatch.setattr(_kerberos, "keep", lambda args, err: None)
    monkeypatch.setattr(_placement, "offered", lambda: False)
    monkeypatch.setattr(_placement, "said_ticket", lambda steps, profile, paths: False)
