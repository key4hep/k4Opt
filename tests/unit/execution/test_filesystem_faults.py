"""Every look k4opt takes at a file of a candidate's, failed in turn: the filesystem's failure
never says anything about the candidate.

A candidate is evaluated once and every ``os.stat`` and ``os.lstat`` of the files of its
problem, of its run directory and of the geometry it starts from is noted, with the line of
k4opt that took it: the event file it reads, an option's file, a reconstruction's job, options
and data, its directory and what is made in it, each wherever k4opt looks at it (its second look
as much as its first). Then, for each of those looks, a candidate is evaluated with that look
failing (an I/O error, a stale handle, in turn). Each must end as the machine's failure (a
:class:`~k4opt.execution.errors.LostError`, which evaluates it again), or as the valid candidate
it is where k4opt could do without the look; never with a verdict (failed, invalid, rejected)
nor with an error that would end its trial for good."""

from __future__ import annotations

import errno
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import k4opt
from k4opt.execution import EvaluationSession, RunOutcome
from k4opt.execution.errors import LostError
from tests.support import simulation, stack
from tests.support.evaluators import reco_cells
from tests.support.geometry import MINI_COMPACT, MINI_GEO
from tests.support.problems import evaluated
from tests.support.simulation import COLLECTION, events_with
from tests.support.stack import install_k4run
from tests.unit.execution.test_parallel import RADIUS

FAULTS = (
    OSError(errno.EIO, "Input/output error"),
    OSError(errno.ESTALE, "Stale file handle"),
)
_K4OPT = str(Path(k4opt.__file__).parent)

type Look = tuple[str, str, str]
"""A look: the function (``stat``, ``lstat``), the path, and the line of k4opt that took it."""


def _site() -> str:
    """The line of k4opt whose call (through pathlib, os.path, shutil) looks now."""
    frame = sys._getframe(2)
    while frame is not None and not frame.f_code.co_filename.startswith(_K4OPT):
        frame = frame.f_back
    if frame is None:
        return "?"
    return f"{os.path.relpath(frame.f_code.co_filename, _K4OPT)}:{frame.f_lineno}"


def _looks(
    monkeypatch: pytest.MonkeyPatch,
    roots: list[Path],
    failing: Look | None = None,
    fault: OSError | None = None,
) -> list[Look]:
    """Watch every ``os.stat`` and ``os.lstat`` of a path below ``roots``: each look, in the
    order it is first taken; with ``failing``, that look raises ``fault``, the first time."""
    seen: list[Look] = []
    failed: list[Look] = []
    prefixes = tuple(str(root) for root in roots)
    for name in ("stat", "lstat"):
        real = getattr(os, name)

        def watched(path: Any, *args: Any, real: Any = real, name: str = name, **more: Any) -> Any:
            if isinstance(path, str | os.PathLike):
                text = os.fspath(path)
                if isinstance(text, str) and text.startswith(prefixes):
                    look = (name, text, _site())
                    if look not in seen:
                        seen.append(look)
                    if look == failing and not failed:
                        failed.append(look)
                        assert fault is not None
                        raise OSError(fault.errno, fault.strerror, text)
            return real(path, *args, **more)

        monkeypatch.setattr(os, name, watched)
    return seen


@pytest.fixture
def problem(tmp_path: Path, doc: dict[str, Any]) -> Path:
    """A problem whose sample reads its events from a file, a ddsim option from another, and is
    reconstructed by a job from its directory, with data it names."""
    import yaml

    inputs = tmp_path / "inputs"
    job = inputs / "CLDConfig"
    (job / "PandoraSettingsCLD").mkdir(parents=True)
    (job / "CLDReconstruction.py").write_text("# the job\n")
    (job / "PandoraSettingsCLD" / "Likelihood.xml").write_text("<data/>\n")
    (inputs / "calibration").mkdir()
    (inputs / "calibration" / "map.root").write_bytes(b"calibration")
    (inputs / "events.hepmc").write_text("HepMC::Version 3\n")
    (inputs / "particle.tbl").write_text("# particles\n")
    doc["geometry"] = MINI_COMPACT
    doc["parameters"] = {
        RADIUS: {
            "targets": {"geometry": "InnerTracker_Barrel_radius_1"},
            "type": "continuous",
            "unit": "mm",
        }
    }
    sample = doc["samples"]["gamma"]
    sample["generation"] = {"file": str(inputs / "events.hepmc")}
    sample["simulation"]["physics.pdgfile"] = str(inputs / "particle.tbl")
    sample["reconstruction"] = {
        "executor": "k4run",
        "directory": str(job),
        "options": "CLDReconstruction.py",
        "geometry": "compactFile",
        "data": {"dataFolder": str(inputs / "calibration")},
    }
    doc["evaluators"] = {
        "test.reco_cells": {"stage": "reconstruction", "collections": {"hits": COLLECTION}}
    }
    path = tmp_path / "problem.yaml"
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return path


@pytest.fixture
def session(problem: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[EvaluationSession]:
    """A session of ``problem`` whose tasks run in this process, where a look can be failed."""
    monkeypatch.setenv("K4GEO", str(MINI_GEO))
    stack.install(monkeypatch)
    simulation.install(monkeypatch, events_with([1, 1, 2], [4, 5], [6, 7, 8, 9]))
    install_k4run(monkeypatch)
    with EvaluationSession.open(problem, [reco_cells()], observe="none") as opened:
        yield opened


SHARDS = 4
"""The looks are failed in this many tests, each failing every ``SHARDS``-th: a few hundred
evaluations in all, which run side by side."""


@pytest.mark.parametrize("shard", range(SHARDS))
def test_no_look_at_a_file_the_filesystem_fails_is_a_verdict_on_the_candidate(
    tmp_path: Path, session: EvaluationSession, monkeypatch: pytest.MonkeyPatch, shard: int
) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    roots = [tmp_path / "inputs", runs, MINI_GEO]
    with monkeypatch.context() as patched:
        seen = _looks(patched, roots)
        first = evaluated(session, {RADIUS: 450.0}, runs / "first")
    assert isinstance(first, RunOutcome) and first.candidate.status == "valid"
    looks = [(name, path.replace(str(runs / "first"), "{run}"), at) for name, path, at in seen]
    named = {path for _, path, _ in looks}
    # each of what the problem gives its stages is looked at: the review's cases among them
    given = ("events.hepmc", "particle.tbl", "CLDConfig", "CLDReconstruction.py", "calibration")
    for name in given:
        assert any(path.endswith(name) for path in named), name
    assert "{run}" in named and "{run}/geometry" in named  # its directory, and its geometry's
    wrong = []
    for index, (name, path, at) in enumerate(looks):
        if index % SHARDS != shard:
            continue
        run = runs / f"{index}"
        fault = FAULTS[index // SHARDS % len(FAULTS)]  # each kind, in turn
        with monkeypatch.context() as patched:
            _looks(patched, roots, (name, path.replace("{run}", str(run)), at), fault)
            try:
                outcome = evaluated(session, {RADIUS: 450.0}, run)
            except LostError:
                continue  # the machine's: evaluated again
            except Exception as exc:  # an error, which ends the trial for good
                wrong.append(f"{name}({path}) at {at}: {type(exc).__name__}: {exc}")
                continue
        said = outcome.candidate.status if isinstance(outcome, RunOutcome) else outcome
        if said != "valid":
            wrong.append(f"{name}({path}) at {at}: {said}")
    assert not wrong, "\n".join(wrong)
