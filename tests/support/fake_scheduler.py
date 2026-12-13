"""A kind of batch system k4opt does not ship, for tests: what a third scheduler (PBS, LSF) adds,
and all it adds. Its jobs run on the fake batch system of :mod:`tests.support.batch`.

A test registers it by the one line a scheduler of k4opt's own adds
(``k4opt.execution.batch._KNOWN["fake"] = "tests.support.fake_scheduler"``): profiles, the
command line, launch records and the cleanup of a study's jobs then know it, through its
:data:`SCHEDULER` alone.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from k4opt.execution.batch import Scheduler, register_manager
from tests.support.batch import FakeJobs

checked: list[tuple[int | None, int | None]] = []
"""What :data:`SCHEDULER` was asked to check: the run time and memory of each check."""


def _settings(fields: Any, given: object, where: str) -> dict[str, Any]:
    section = fields.mapping(given, where, ("directory", "schedd"))
    return {key: Path(fields.text(value, f"{where}.{key}")) for key, value in section.items()}


def _check_settings(settings: Mapping[str, Any]) -> None:
    pass


def _manager(settings: Mapping[str, Any], runtime: int | None, name: str | None) -> FakeJobs:
    jobs = FakeJobs(Path(settings["schedd"]))
    jobs.runtime = None if runtime is None else float(runtime)
    return jobs


def _check(settings: Mapping[str, Any], runtime: int | None, memory: int | None) -> None:
    checked.append((runtime, memory))


SCHEDULER = Scheduler(
    kind="fake",
    title="Fake",
    profile="fake",
    settings=_settings,
    check_settings=_check_settings,
    defaults=lambda home: {"directory": home / ".cache" / "k4opt" / "fake"},
    limited=lambda settings: False,
    limits=(),
    limit=lambda settings: None,
    named={},
    manager=_manager,
    check=_check,
    client=lambda: {},
    described=lambda settings: [("schedd", str(settings["schedd"]), "a fake one")],
    by_hand=lambda where, owner: f"; to remove them by hand: rm -r {where['schedd']}",
)

register_manager("fake", lambda where: FakeJobs(Path(where["schedd"])))
