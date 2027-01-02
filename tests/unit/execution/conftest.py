"""Shared fixtures of the execution unit tests."""

from __future__ import annotations

import pytest

from tests.support.problems import description


@pytest.fixture
def doc() -> dict[str, object]:
    """A fresh description of a problem that a test may mutate (:func:`description`)."""
    return description()
