"""Shared fixtures of the problem unit tests."""

from __future__ import annotations

import pytest

from k4opt.problem import SCHEMA_VERSION
from tests.support.problems import document


def problem_document() -> dict[str, object]:
    """A fresh, valid problem document (plain dict) that a test may mutate."""
    return {"schema_version": SCHEMA_VERSION, **document()}


@pytest.fixture
def doc() -> dict[str, object]:
    """A fresh, valid problem document (plain dict) that a test may mutate."""
    return problem_document()
