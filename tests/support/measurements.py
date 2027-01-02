"""The measurements of :mod:`tests.support.measured` bound to a problem, as
:mod:`k4opt.run.spec` binds a study's, and what they measured."""

from __future__ import annotations

import json
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from k4opt.execution import RESULT, RunOutcome
from k4opt.record.results import CandidateRecord

STAGES = {
    "CellCount": "simulation",
    "Cautious": "simulation",
    "HitEnergy": "simulation",
    "Yields": "simulation",
    "Probe": "simulation",
    "Reader": "simulation",
    "Slow": "simulation",
    "RecoCells": "reconstruction",
}
"""The stage each class with events reads them of."""

type Read = str | tuple[str, Mapping[str, Any]]
"""What an input reads: a sample (``gamma``), or a sample with its values (``("sig",
{"cross_section": "200 fb"})``); for a class that reads results, the binding with the metric and
its unit (``("yields.sig", {"metric": "selected"})``)."""


FILE = Path(__file__).with_name("measured.py")


def ref(cls: str) -> str:
    """The reference of the class ``cls`` of :mod:`tests.support.measured`, of its copy in the
    workspace of the problem (:func:`beside`)."""
    return f"{FILE.name}:{cls}"


def beside(directory: Path) -> Path:
    """A copy of :mod:`tests.support.measured` in ``directory``, the workspace of a test's
    problem, which names its classes as a study names those of its workspace."""
    return Path(shutil.copy(FILE, directory / FILE.name))


def entry(
    cls: str,
    reads: Mapping[str, Read | Sequence[Read]] | None = None,
    given: Mapping[str, Any] | None = None,
    random: int = 0,
) -> dict[str, Any]:
    """The entry of ``measurements`` that measures with ``cls``: each of its inputs ``reads`` a
    sample or several (:data:`Read`), it is ``given`` these settings and collections, and draws
    with ``random``. An input of a class with events reads the events of its stage
    (:data:`STAGES`), any other the results of other bindings."""
    inputs: dict[str, list[dict[str, Any]]] = {}
    points: dict[str, list[dict[str, Any]]] = {}
    for name, read in (reads or {}).items():
        items = [read] if isinstance(read, str | tuple) else list(read)
        inputs[name], points[name] = [], []
        for place, item in enumerate(items):
            of, at = (item, {}) if isinstance(item, str) else (item[0], dict(item[1]))
            if cls in STAGES:
                inputs[name].append({"sample": of, "stage": STAGES[cls]})
                point = {"place": place, "of": of, "sample": of, "at": at}
            else:
                metric, unit = at.pop("metric"), at.pop("unit", "1")
                if {"measurement": of} not in inputs[name]:
                    inputs[name].append({"measurement": of})
                point = {"place": place, "of": of, "sample": of, "metric": metric}
                point |= {"entry": 0, "unit": unit, "at": at}
            points[name].append(point)
    settings = {"points": json.dumps(points), "given": json.dumps(given or {}), "random": random}
    return {
        "implementation": ref(cls),
        **({"inputs": inputs} if inputs else {}),
        "settings": settings,
    }


def result_of(found: RunOutcome | CandidateRecord, binding: str, run: Path | None = None) -> Any:
    """What the measurement ``binding`` of a candidate wrote into its result: ``metrics`` and
    ``files``. A record's paths are relative to its ``run`` directory."""
    candidate = found.candidate if isinstance(found, RunOutcome) else found
    path = candidate.record(binding).result.artifacts[RESULT]
    if not path.is_absolute():
        assert run is not None, "the run directory of a record's relative paths"
        path = run / path
    return json.loads(path.read_text())


def measured(found: RunOutcome | CandidateRecord, binding: str, run: Path | None = None) -> Any:
    """The value of each metric the measurement ``binding`` measured (the first of a curve), or why
    there is none."""
    metrics = result_of(found, binding, run)["metrics"]
    return {
        name: each if isinstance(each, str) else each[0]["value"] for name, each in metrics.items()
    }
