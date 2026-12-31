"""Root conftest; helpers live in tests/support.

A session warns when its workers may not fit in the machine's memory
(:func:`k4opt.execution._where.crowding`). The tests do not depend on the machine they
run on: they see as much memory as any number of workers needs, unless one says otherwise.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest


@pytest.fixture(scope="session", autouse=True)
def no_settings(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """The tests, and every ``k4opt`` they start, find no settings of the user who runs them: no
    batch profiles, and no key of ``k4opt auth``, which a study started by a test would otherwise
    run with, under the user's ``k5start``; nor what k4opt keeps in the user's cache."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("no-settings")))
        patch.setenv("XDG_CACHE_HOME", str(tmp_path_factory.mktemp("cache")))
        patch.delenv("K4OPT_PROFILES", raising=False)  # names a file of them anywhere
        yield


@pytest.fixture(autouse=True)
def ample_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    from k4opt.execution import _where

    monkeypatch.setattr(_where, "usable_memory", lambda: None)


@pytest.fixture(autouse=True)
def no_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """What the tests are told does not depend on whether this machine could make a key, nor on
    whether they run with a Kerberos ticket (tests/unit/execution/test_kerberos.py tests both)."""
    from k4opt.execution import _placement

    monkeypatch.setattr(_placement, "offered", lambda: False)
    monkeypatch.setattr(_placement, "needs_ticket", lambda profile, paths: False)


@pytest.fixture(scope="session", autouse=True)
def from_copies() -> Iterator[Callable[..., Any]]:
    """What starts k4opt from copies, taken out for the whole session: also for a fixture that a
    module or session shares, which runs before those of its first test (:func:`in_place`)."""
    from k4opt.execution import cli

    starts: Callable[..., Any] = cli._started_here
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(cli, "_started_here", lambda args, workers, *rest: workers)
        yield starts


@pytest.fixture(autouse=True)
def in_place(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
    from_copies: Callable[..., Any],
) -> None:
    """A command a test gives in its own process runs there, as a program that calls k4opt does: it
    does not become the k4opt started from copies, which ends the test. A test marked ``copies``
    looks at that start itself (tests/unit/run/test_copies.py runs it whole)."""
    from k4opt import revision, workspace
    from k4opt.execution import _where, cli

    # what a process started so is told of itself
    monkeypatch.setattr(_where, "_LAUNCH", [None])
    monkeypatch.setattr(_where, "_CONTAINER", [()])
    monkeypatch.setattr(revision, "_COPIES", {})
    monkeypatch.setattr(workspace, "_COPIES", {})
    if request.node.get_closest_marker("copies") is not None:
        monkeypatch.setattr(cli, "_started_here", from_copies)
