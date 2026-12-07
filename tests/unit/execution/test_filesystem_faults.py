"""Every look k4opt takes at a file of a candidate's, failed in turn: the filesystem's failure
never says anything about the candidate.

A candidate is evaluated and every look at the files of its problem (a ``stat``, an ``open``, a
listing), of
its run directory, of the geometry it starts from and of the session's scratch directory is
noted, with the line of k4opt that took it: the event file it reads, an option's file, a
reconstruction's job, options and data, the XML settings a parameter sets in the job's copy (its
dry run's too), its directory and what is made in it, each wherever k4opt looks at it. Paths are
compared as templates: the run directory, the attempts' ids and the scratch directories are
named alike in every evaluation. Then each of those looks is failed (an I/O error, then a stale
handle) while a candidate is evaluated: one of other values every time, so that nothing is
reused or kept from another (a stage's output, a dry run's answer), and the look is taken as it
was. That it was failed is checked. Each candidate must end as the machine's failure (a
:class:`~k4opt.execution.errors.LostError`, which evaluates it again), or as the valid candidate
it is where k4opt could do without the look; never with a verdict (failed, invalid, rejected)
nor with an error that would end its trial for good. Each line of k4opt that looks is failed so,
at the first path it looks at (one that looks at each file of a tree handles them alike); a line
the session takes for its first candidate alone is failed in a session of its own."""

from __future__ import annotations

import builtins
import errno
import io
import os
import re
import sys
import tempfile
from collections.abc import Iterator
from itertools import count
from pathlib import Path
from typing import Any

import pytest

import k4opt
from k4opt.execution import EvaluationSession, Rejected, RunOutcome
from k4opt.execution.errors import LostError
from tests.support import simulation, stack
from tests.support.evaluators import implementations, reco_cells
from tests.support.geometry import MINI_COMPACT, MINI_GEO
from tests.support.problems import statistics
from tests.support.simulation import COLLECTION, events_with
from tests.support.stack import install_k4run
from tests.unit.execution.test_parallel import RADIUS

FAULTS = (
    OSError(errno.EIO, "Input/output error"),
    OSError(errno.ESTALE, "Stale file handle"),
)
SETTINGS = "PandoraSettingsCLD/Settings.xml"
CUT = "/pandora/algorithm[@type='A']/Cut"
_K4OPT = str(Path(k4opt.__file__).parent)

type Look = tuple[str, str, str]
"""A look: the call (``os.stat``, ``io.open``), the path as a template, and the line of k4opt
that took it."""

_IDS = re.compile(r"(?<=[/.-])[0-9a-f]{12,}(?=$|[./-])")
_TEMPORARY = re.compile(r"(?<=\.)[a-z0-9_]{8}(?=\.k4opt-tmp(?:$|/))")
_SCRATCH = re.compile(r"k4opt-[a-z-]+?-[a-z0-9_]{8}(?=$|/)")
_COUNTED = re.compile(r"(?<=/)dry-run-\d+(?=$|/)")


def _template(path: str, run: Path) -> str:
    """``path`` with what differs from one evaluation to the next named alike: the run
    directory ``run``, each attempt's (or file's) id, the session's scratch directories."""
    text = path.replace(str(run), "{run}")
    text = _SCRATCH.sub("{scratch}", text)
    text = _COUNTED.sub("dry-run-{n}", text)
    text = _TEMPORARY.sub("{tmp}", text)  # what a file is written as before it is renamed
    return _IDS.sub("{id}", text)


_HELPERS = tuple(os.path.join(_K4OPT, name) for name in ("errors.py", "hashing.py"))
"""Where k4opt's helpers that look at any path are: a look is said by the line that asked them."""


def _site() -> str:
    """The line of k4opt whose call (through pathlib, os.path, shutil, k4opt's helpers) looks
    now."""
    frame = sys._getframe(2)
    while frame is not None and (
        not frame.f_code.co_filename.startswith(_K4OPT) or frame.f_code.co_filename in _HELPERS
    ):
        frame = frame.f_back
    if frame is None:
        return "?"
    return f"{os.path.relpath(frame.f_code.co_filename, _K4OPT)}:{frame.f_lineno}"


_CALLS = (
    (os, "stat"),
    (os, "lstat"),
    (os, "open"),
    (os, "listdir"),
    (os, "scandir"),
    (io, "open"),  # pathlib's read_bytes, write_text and open
    (builtins, "open"),
)
"""Each call that looks at a file, or into a directory: by its module and name."""


class Looks:
    """Every call of :data:`_CALLS` on a path below ``roots``, while it watches: each look as a
    template, in the order it is first taken; with ``failing``, that look raises ``fault`` the
    first time it is taken, which :attr:`failed` says."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        roots: list[Path],
        run: Path,
        failing: Look | None = None,
        fault: OSError | None = None,
    ) -> None:
        self.seen: list[Look] = []
        self.failed = False
        prefixes = tuple(str(root) for root in roots)
        for module, name in _CALLS:
            real = getattr(module, name)
            label = f"{module.__name__}.{name}"

            def watched(
                path: Any = ".", *args: Any, real: Any = real, label: str = label, **more: Any
            ) -> Any:
                if isinstance(path, str | os.PathLike):
                    text = os.fspath(path)
                    at = _site()  # none for a look of the test's own
                    if isinstance(text, str) and text.startswith(prefixes) and at != "?":
                        look = (label, _template(text, run), at)
                        if look not in self.seen:
                            self.seen.append(look)
                        if look == failing and not self.failed:
                            self.failed = True
                            assert fault is not None
                            raise OSError(fault.errno, fault.strerror, text)
                return real(path, *args, **more)

            monkeypatch.setattr(module, name, watched)


@pytest.fixture
def problem(tmp_path: Path, doc: dict[str, Any]) -> Path:
    """A problem whose sample reads its events from a file, a ddsim option from another, and is
    reconstructed by a job from its directory, with data it names and a cut a parameter sets in
    the job's XML settings."""
    import yaml

    inputs = tmp_path / "inputs"
    job = inputs / "CLDConfig"
    (job / "PandoraSettingsCLD").mkdir(parents=True)
    (job / "CLDReconstruction.py").write_text("# the job\n")
    (job / SETTINGS).write_text(
        '<pandora>\n  <algorithm type="A">\n    <Cut>1.5</Cut>\n  </algorithm>\n</pandora>\n'
    )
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
        },
        "cut": {
            "type": "continuous",
            "targets": {"reconstruction": {"file": SETTINGS, "xpath": CUT}},
        },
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
def opening(tmp_path: Path, problem: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """Open sessions of ``problem``, whose tasks run in this process (where a look can be
    failed), each candidate's reconstruction dry-run (none is tried when one opens), its scratch
    directory below ``tmp_path``; each closed after the test."""
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    monkeypatch.setenv("K4GEO", str(MINI_GEO))
    stack.install(monkeypatch)
    simulation.install(monkeypatch, events_with([1, 1, 2], [4, 5], [6, 7, 8, 9]))
    install_k4run(monkeypatch, read=[SETTINGS])
    opened: list[EvaluationSession] = []

    def open_() -> EvaluationSession:
        session = EvaluationSession.open(problem, implementations(reco_cells()), observe="none")
        opened.append(session)
        return session

    yield open_
    for session in opened:
        session.close()


_VALUES = count()


def _evaluate(session: EvaluationSession, run: Path) -> RunOutcome | Rejected:
    """A candidate of values no other candidate of the test had: nothing of another's is reused."""
    step = next(_VALUES)
    candidate = {RADIUS: 400.0 + step * 0.01, "cut": 1.0 + step * 0.001}
    return session.evaluate(candidate, run, statistics(session.spec))


def _verdict(session: EvaluationSession, run: Path) -> str | None:
    """What evaluating a candidate into ``run`` ended with, ``None`` if it is a loss or valid."""
    try:
        outcome = _evaluate(session, run)
    except LostError:
        return None  # the machine's: evaluated again
    except Exception as exc:  # an error, which ends the trial for good
        return f"{type(exc).__name__}: {exc}"
    if isinstance(outcome, Rejected):
        return str(outcome)
    return None if outcome.candidate.status == "valid" else outcome.candidate.status


def _recorded(
    monkeypatch: pytest.MonkeyPatch, session: EvaluationSession, roots: list[Path], run: Path
) -> list[Look]:
    with monkeypatch.context() as patched:
        looks = Looks(patched, roots, run)
        assert _verdict(session, run) is None and (run / "summary.json").is_file()
    return looks.seen


SHARDS = 4
"""The looks are failed in this many tests, each failing every ``SHARDS``-th: some hundreds of
evaluations in all, which run side by side."""


@pytest.mark.parametrize("shard", range(SHARDS))
def test_no_look_at_a_file_the_filesystem_fails_is_a_verdict_on_the_candidate(
    tmp_path: Path, opening: Any, monkeypatch: pytest.MonkeyPatch, shard: int
) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    roots = [tmp_path / "inputs", runs, tmp_path / "scratch", MINI_GEO]
    session = opening()
    first = _recorded(monkeypatch, session, roots, runs / "first")
    looks = _recorded(monkeypatch, session, roots, runs / "second")  # as every later candidate
    paths = {path for _, path, _ in looks}
    # each of what the problem gives its stages is looked at, and what is made of it
    for name in ("events.hepmc", "particle.tbl", "CLDReconstruction.py", "calibration"):
        assert any(path.endswith(name) for path in paths), name
    assert {"{run}", "{run}/geometry"} <= paths
    assert any("/attempts/{id}" in path for path in paths)  # an attempt's own files
    assert any(path.endswith(SETTINGS) and "{run}" in path for path in paths)  # its XML copy
    assert any(path.startswith(str(tmp_path / "scratch")) for path in paths)  # its dry run
    # each line of k4opt that looks, at the first path it looks at: the lines that look at each
    # file of a tree (the geometry's) handle every one of them alike
    sites: dict[tuple[str, str], Look] = {}
    for look in looks:
        sites.setdefault((look[0], look[2]), look)
    wrong = []
    for index, look in enumerate(sites.values()):
        for kind, fault in enumerate(FAULTS):
            if (2 * index + kind) % SHARDS != shard:
                continue
            run = runs / f"{index}-{kind}"
            with monkeypatch.context() as patched:
                failing = Looks(patched, roots, run, look, fault)
                said = _verdict(session, run)
            name, path, at = look
            if not failing.failed:
                wrong.append(f"{name}({path}) at {at}: never taken, so never failed")
            elif said is not None:
                wrong.append(f"{name}({path}) at {at}, {fault.strerror}: {said}")
    # what the session looks at for its first candidate alone, failed in a session of its own
    once = [look for look in first if (look[0], look[2]) not in sites]
    for index, look in enumerate(once):
        if index % SHARDS != shard:
            continue
        run = runs / f"once-{index}"
        with monkeypatch.context() as patched:
            failing = Looks(patched, roots, run, look, FAULTS[index % len(FAULTS)])
            said = _verdict(opening(), run)
        name, path, at = look
        if not failing.failed:
            wrong.append(f"{name}({path}) at {at}, first: never taken, so never failed")
        elif said is not None:
            wrong.append(f"{name}({path}) at {at}, first: {said}")
    assert not wrong, "\n".join(wrong)


def test_a_dry_run_the_filesystem_failed_keeps_no_answer_for_the_candidate(
    tmp_path: Path, opening: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the dry run of the candidate's values cannot read the XML settings it sets them in: no
    # answer of the job, and none kept. It was a rejection, kept for every later candidate of the
    # same values: the same candidate, evaluated again, was rejected without being tried
    session = opening()
    candidate = {RADIUS: 450.0, "cut": 2.0}
    real, failed = io.open, []

    def failing(path: Any, *args: Any, **more: Any) -> Any:
        text = os.fspath(path) if isinstance(path, str | os.PathLike) else ""
        if isinstance(text, str) and "dry-run-" in text and text.endswith(SETTINGS) and not failed:
            failed.append(text)
            raise OSError(errno.EIO, "Input/output error", text)
        return real(path, *args, **more)

    with monkeypatch.context() as patched:
        patched.setattr(io, "open", failing)
        with pytest.raises(LostError, match="Input/output error"):
            session.evaluate(candidate, tmp_path / "a", statistics(session.spec))
    assert failed
    outcome = session.evaluate(candidate, tmp_path / "b", statistics(session.spec))
    assert isinstance(outcome, RunOutcome) and outcome.candidate.status == "valid"
