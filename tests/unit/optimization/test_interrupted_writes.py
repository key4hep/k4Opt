"""A study interrupted at any write to its ledger stays readable and resumable, and loses or
repeats no trial.

The ledger is written one line per event: the study, each session, each proposal, each ending.
The tests run a study once to count the lines, then once for each line, interrupted there: by
Ctrl-C or SIGTERM (a ``KeyboardInterrupt``, after which k4opt keeps the trials whose records were
published and leaves the others running; ``synced``: it came as the line was synced, so the line
is on disk), by
a SIGKILL (nothing more is written, so the trial is left as far as it got; ``torn``: with half of
the line on disk), or by an ordinary error of that one write (a disk that fills up, after which
nothing more is written and k4opt stops the study). Every such study must then be read by
``load_study`` and resumed, each trial reading as its own kind or, until the resume evaluated it
again, as ``running``; every trial proposed once and ended once, with a result, and a grid's
points proposed in order, none twice.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from k4opt.optimization import OptimizationError, load_results
from k4opt.optimization._ledger import LedgerWriter
from tests.support.evaluators import trade_off
from tests.support.studies import budget, optimize_problem
from tests.unit.optimization.conftest import RADIUS, ledger
from tests.unit.optimization.test_resume import rejecting

TRIALS = 4


class Killed(BaseException):
    """What a SIGKILL is to the test: nothing of the process runs after it, so neither does any
    write to the ledger."""


def _graded(write_problem: Callable[..., Path]) -> Path:
    """Trials of every kind but rejected: valid feasible and infeasible ones, invalid and failed."""
    return write_problem(
        evaluators=[
            {
                "name": "test.trade_off",
                "version": "1",
                "settings": {"invalid_below": 250.0, "failed_below": 180.0},
            }
        ],
        constraints=[{"stage": "analysis", "metric": "a", "max": 400, "unit": "mm"}],
    )


PROBLEMS: dict[str, tuple[Callable[[Callable[..., Path]], Path], str]] = {
    "graded": (_graded, "trade_off"),
    "rejecting": (rejecting, "candidate_check"),
}
GRIDS = {
    "graded": {RADIUS: [500.0, 300.0, 200.0, 150.0, 450.0, 350.0, 100.0, 600.0]},
    "rejecting": {RADIUS: [150, 250, *range(300, 600, 50)]},  # categorical: 250 is rejected
}


def _evaluators(kind: str) -> list[Any]:
    from tests.support import evaluators

    return [getattr(evaluators, kind)()]


@contextmanager
def _writes(at: int | None, how: str) -> Iterator[list[str]]:
    """Count the lines written to ledgers, by event; interrupt the line numbered ``at`` (from 0)
    as ``how`` says, and for a kill every line after it too."""
    seen: list[str] = []
    real = LedgerWriter._write
    dead = False

    def write(self: LedgerWriter, line: str) -> None:
        nonlocal dead
        if dead:
            raise Killed
        what = str(json.loads(line)["event"])
        if at is None or len(seen) != at:
            seen.append(what)
            real(self, line)
            return
        seen.append(what)
        if how == "sigterm":
            raise KeyboardInterrupt(f"interrupted at write {at}: {what}")
        if how == "synced":  # it came as the line was synced: the line is on disk
            sync = os.fsync

            def synced(descriptor: int) -> None:
                sync(descriptor)
                raise KeyboardInterrupt(f"interrupted at write {at}: {what}")

            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(os, "fsync", synced)
                real(self, line)
            raise AssertionError("the sync raises")
        if how == "error":  # the write fails as a disk that fills up fails it
            self._broken = "No space left on device"
            raise OptimizationError(f"cannot write {self.path}: No space left on device")
        dead = True
        if how == "torn":  # half of the line reached the disk
            assert self._descriptor is not None
            os.write(self._descriptor, line.encode()[: len(line) // 2])
        raise Killed

    patch = pytest.MonkeyPatch()
    patch.setattr(LedgerWriter, "_write", write)
    try:
        yield seen
    finally:
        patch.undo()


def _study(problem: Path, output: Path, kind: str, name: str, strategy: str, **kwargs: Any) -> Any:
    if not kwargs.get("resume"):
        if strategy == "grid":
            kwargs |= {"strategy": "grid", "grid": GRIDS[name]}
        else:
            pytest.importorskip("optuna")
            kwargs["seed"] = 3
    # a resume goes to as many more trials than the study has, those left without a result too
    total = {"more": TRIALS} if kwargs.get("resume") else {"trials": TRIALS}
    return optimize_problem(problem, _evaluators(kind), output, **total, **kwargs)


def _accounted(output: Path, strategy: str, name: str, before: int, where: str) -> None:
    """Every trial was proposed once, in number order, and ended once (the ledger refuses
    anything else); the resume added as many as it was asked for, or, for a grid, as many as it
    had points left; a grid's points were proposed in its order, none twice."""
    entries = ledger(output).entries
    assert [e.number for e in entries] == list(range(len(entries))), where
    assert all(e.ending is not None for e in entries), where
    if strategy == "grid":
        points = GRIDS[name][RADIUS]
        assert len(entries) == min(before + TRIALS, len(points)), where
        values = [e.values[RADIUS] for e in entries]
        assert values == points[: len(values)], where
        assert [e.proposal for e in entries] == [{"point": n} for n in range(len(entries))], where
    else:
        assert len(entries) == before + TRIALS, where


LINES = 12
"""More than the lines an uninterrupted study of :data:`TRIALS` trials writes to its ledger, of
either problem with either strategy: each interrupted line is a test of its own, so that they run
at once; those past the last are skipped."""


@dataclass(frozen=True)
class _Clean:
    """An uninterrupted study an interruption is compared with: its problem, the lines it wrote
    to its ledger, by event, and how its trials ended."""

    problem: Path
    writes: list[str]
    statuses: set[str]


@pytest.fixture(scope="module")
def clean(tmp_path_factory: pytest.TempPathFactory) -> Callable[[str, str], _Clean]:
    """The uninterrupted study of a problem with a strategy, made once per process for each."""
    import yaml

    from tests.support.geometry import MINI_GEO
    from tests.support.software import VIEW
    from tests.unit.optimization.conftest import problem_document

    made: dict[tuple[str, str], _Clean] = {}

    def of(name: str, strategy: str) -> _Clean:
        if (name, strategy) in made:
            return made[name, strategy]
        root = tmp_path_factory.mktemp(f"{name}-{strategy}")

        def write_problem(**changes: Any) -> Path:
            path = root / "problem.yaml"
            path.write_text(yaml.safe_dump(problem_document(**changes)), encoding="utf-8")
            return path

        make, kind = PROBLEMS[name]
        problem = make(write_problem)
        with pytest.MonkeyPatch.context() as patch:  # as the autouse fixture sets it for each test
            patch.setenv("K4GEO", str(MINI_GEO))
            patch.setenv("KEY4HEP_STACK", str(VIEW))
            with _writes(None, "sigterm") as writes:
                _study(problem, root / "clean", kind, name, strategy)
            statuses = {t.status for t in load_results(root / "clean").trials}
        assert len(writes) <= LINES, f"{name} with {strategy} writes {len(writes)} lines"
        made[name, strategy] = _Clean(problem, list(writes), statuses)
        return made[name, strategy]

    return of


@pytest.mark.parametrize("at", range(LINES))
@pytest.mark.parametrize("how", ["sigterm", "synced", "sigkill", "torn", "error"])
@pytest.mark.parametrize("name", list(PROBLEMS))
def test_an_interrupt_at_any_write_leaves_a_readable_and_resumable_study(
    tmp_path: Path,
    clean: Callable[[str, str], _Clean],
    name: str,
    how: str,
    strategy: str,
    at: int,
) -> None:
    reference = clean(name, strategy)
    if at >= len(reference.writes):
        pytest.skip(f"a study of {TRIALS} trials writes {len(reference.writes)} lines")
    # the problem gives the trials the test means to interrupt
    statuses = reference.statuses
    assert statuses >= ({"rejected", "valid"} if name == "rejecting" else {"valid", "invalid"})
    # an ordinary error stops the study with an error of its own (OptimizationError)
    interrupt = {"sigterm": KeyboardInterrupt, "synced": KeyboardInterrupt, "error": Exception}
    stops = interrupt.get(how, Killed)
    problem, kind = reference.problem, PROBLEMS[name][1]
    output = tmp_path / f"at-{at}"
    with _writes(at, how), pytest.raises(stops):
        _study(problem, output, kind, name, strategy)
    where = f"interrupted at write {at} ({reference.writes[at]})"
    (output / ".lock").unlink(missing_ok=True)  # a kill leaves it
    if at == 0 and how != "synced":  # its ledger names no study: a resume sets it up
        with pytest.raises(OptimizationError, match="never set up"):
            load_results(output)
        before = 0
    else:
        try:
            read = load_results(output)
        except Exception as exc:  # pragma: no cover - the failure is the message
            pytest.fail(f"{where}: load_study refuses the study: {exc}")
        assert {t.status for t in read.trials} <= {*statuses, "running"}, where
        before = len(read.trials)
    left = [] if at == 0 else [e.number for e in ledger(output).entries if e.running]
    try:
        resumed = _study(problem, output, kind, name, strategy, resume=True)
    except Exception as exc:  # pragma: no cover - the failure is the message
        pytest.fail(f"{where}: the resume refuses the study: {exc}")
    assert "running" not in {t.status for t in resumed.trials}, where
    final = load_results(output)
    assert final.to_dict() == resumed.to_dict(), where
    assert {t.status for t in final.trials} <= statuses, where  # each with a result of its own
    # what the interrupted session left running, the resume evaluated: those, and only those
    assert [t.number for t in final.trials if t.recovered] == left, where
    _accounted(output, strategy, name, before, where)


# --- a strategy that keeps a state of its own ---------------------------------------------------

ADAPTIVE = """
    import random

    from k4opt.optimization import Proposal

    CALLS = []  # every call any instance of it got in this process, in order


    class Adaptive:
        \"\"\"Draws each radius around its center from a generator of its own; a feasible value
        better than the best so far moves the center there.\"\"\"

        def __init__(self, study, *, seed=3):
            self.rng = random.Random(seed)
            self.center, self.best, self.open = 350.0, None, []

        def propose(self, trial):
            CALLS.append(("propose", trial))
            radius = min(max(self.center + self.rng.gauss(0.0, 120.0), 100.0), 600.0)
            return Proposal({"radius": round(radius, 6)})

        def proposed(self, trial, proposal):
            CALLS.append(("proposed", trial))
            self.open.append([trial, proposal.values["radius"]])

        def tell(self, trial, feedback):
            CALLS.append(("tell", trial))
            (radius,) = [r for t, r in self.open if t == trial]
            self.open = [[t, r] for t, r in self.open if t != trial]
            value = feedback.values[0] if feedback.values else None
            if feedback.feasible and (self.best is None or value < self.best):
                self.center, self.best = radius, value

        def checkpoint(self):
            version, internal, gauss = self.rng.getstate()
            return {
                "rng": [version, list(internal), gauss],
                "center": self.center,
                "best": self.best,
                "open": self.open,
            }

        def restore(self, state):
            CALLS.append(("restore", None))
            version, internal, gauss = state["rng"]
            self.rng.setstate((version, tuple(internal), gauss))
            self.center, self.best = state["center"], state["best"]
            self.open = [list(item) for item in state["open"]]
"""


@contextmanager
def _stateful_writes(at: int | None, how: str) -> Iterator[list[str]]:
    """As :func:`_writes`, for the lines of the ledger and the state files of a strategy alike,
    counted in the order they are written: interrupt the write numbered ``at``. A state file
    ``torn`` leaves half of it staged beside where it would be; one ``synced`` is on disk, and
    no event names it."""
    from k4opt.optimization._checkpoint import StateFiles

    seen: list[str] = []
    line, state = LedgerWriter._write, StateFiles.write
    dead = False

    def interrupt(what: str, write: Callable[[], None], torn: Callable[[], None]) -> None:
        nonlocal dead
        if dead:
            raise Killed
        seen.append(what)
        if at is None or len(seen) - 1 != at:
            write()
            return
        message = f"interrupted at write {at}: {what}"
        if how == "sigterm":
            raise KeyboardInterrupt(message)
        if how == "synced":
            write()
            raise KeyboardInterrupt(message)
        if how == "error":
            raise OptimizationError(f"{message}: No space left on device")
        dead = True
        if how == "torn":
            torn()
        raise Killed

    def write_line(self: LedgerWriter, text: str) -> None:
        def torn() -> None:
            assert self._descriptor is not None
            os.write(self._descriptor, text.encode()[: len(text) // 2])

        def written() -> None:
            line(self, text)

        if how == "error" and at is not None and len(seen) == at and not dead:
            self._broken = "No space left on device"  # as a write that fails leaves the writer
        interrupt(str(json.loads(text)["event"]), written, torn)

    def write_state(self: StateFiles, data: bytes, sha256: str) -> None:
        def torn() -> None:
            self.directory.mkdir(mode=0o700, exist_ok=True)
            (self.directory / f".{sha256}.json.0123456789abcdef.tmp").write_bytes(
                data[: len(data) // 2]
            )

        interrupt("state file", lambda: state(self, data, sha256), torn)

    patch = pytest.MonkeyPatch()
    patch.setattr(LedgerWriter, "_write", write_line)
    patch.setattr(StateFiles, "write", write_state)
    try:
        yield seen
    finally:
        patch.undo()


def _history(output: Path) -> list[tuple[Any, ...]]:
    """Each trial as the ledger holds it: its number, values and how it ended."""
    return [
        (e.number, dict(e.values), None if e.ending is None else (e.ending.kind, e.ending.status))
        for e in ledger(output).entries
    ]


def _expected_replay(output: Path) -> list[tuple[str, int]] | None:
    """What a resume tells the strategy before it proposes, from the ledger as the interruption
    left it: the observations at or after the state committed last (``None`` before the first:
    it is made fresh), then how each trial left running ended."""
    held = ledger(output)
    if held.committed is None:
        return None
    since = held.committed[0]
    events = []
    for entry in held.entries:
        if entry.seq >= since:
            events.append((entry.seq, 0, "proposed", entry.number))
        if entry.ending is not None and entry.ending.seq >= since:
            events.append((entry.ending.seq, 1, "tell", entry.number))
    told = [(kind, number) for _, _, kind, number in sorted(events)]
    return told + [("tell", entry.number) for entry in held.entries if entry.running]


WRITES = 40
"""More than the writes a stateful study of :data:`TRIALS` trials makes (lines and state files):
each is a test of its own, so that they run at once; those past the last are skipped."""


@dataclass(frozen=True)
class _Reference:
    """What every interruption of a stateful study is compared with: its problem and strategy,
    the writes an uninterrupted study of :data:`TRIALS` trials makes, and the history of one of
    twice as many."""

    problem: Path
    strategy: Any
    calls: list[tuple[str, int | None]]
    writes: list[str]
    clean: list[tuple[Any, ...]]


@pytest.fixture(scope="module")
def reference(tmp_path_factory: pytest.TempPathFactory) -> _Reference:
    """Made once per process: the studies an interruption is compared with."""
    import sys

    import yaml

    from k4opt.optimization import load_strategy
    from tests.support.geometry import MINI_GEO
    from tests.support.software import VIEW
    from tests.unit.optimization.conftest import problem_document
    from tests.unit.optimization.test_custom_strategy import strategy_file

    root = tmp_path_factory.mktemp("stateful")
    document = problem_document(
        evaluators=[
            {
                "name": "test.trade_off",
                "version": "1",
                "settings": {"invalid_below": 250.0, "failed_below": 180.0},
            }
        ],
        constraints=[{"stage": "analysis", "metric": "a", "max": 400, "unit": "mm"}],
    )
    problem = root / "problem.yaml"
    problem.write_text(yaml.safe_dump(document), encoding="utf-8")
    adaptive = load_strategy(f"{strategy_file(root / 'code', ADAPTIVE, 'adaptive')}:Adaptive")
    with pytest.MonkeyPatch.context() as patch:  # as the autouse fixture sets it for each test
        patch.setenv("K4GEO", str(MINI_GEO))
        patch.setenv("KEY4HEP_STACK", str(VIEW))
        study = {"strategy": adaptive}
        optimize_problem(problem, [trade_off()], root / "clean", trials=2 * TRIALS, **study)
        with _stateful_writes(None, "sigkill") as writes:
            optimize_problem(problem, [trade_off()], root / "once", trials=TRIALS, **study)
    assert "state file" in writes and "state" in writes and len(writes) <= WRITES
    calls = sys.modules[adaptive.__module__].CALLS
    return _Reference(problem, adaptive, calls, list(writes), _history(root / "clean"))


@pytest.mark.parametrize("at", range(WRITES))
@pytest.mark.parametrize("how", ["sigterm", "synced", "sigkill", "torn", "error"])
def test_an_interrupt_at_any_write_of_a_stateful_strategy_restores_what_it_committed(
    tmp_path: Path, reference: _Reference, how: str, at: int
) -> None:
    """Interrupted at a line of the ledger or a state file: the study reads back and resumes;
    the strategy is made from the state it committed last and told exactly what came after it
    (no callback whose effects were committed is called again); and since a trial the
    interruption left without a result is evaluated again under its number, with its values,
    the resumed study's history is the uninterrupted run's, wherever it was interrupted."""
    if at >= len(reference.writes):
        pytest.skip(f"a study of {TRIALS} trials makes {len(reference.writes)} writes")
    interrupt = {"sigterm": KeyboardInterrupt, "synced": KeyboardInterrupt, "error": Exception}
    stops = interrupt.get(how, Killed)

    def study(output: Path, trials: int, resume: bool = False) -> Any:
        return optimize_problem(
            reference.problem,
            [trade_off()],
            output,
            **budget(trials, resume),
            strategy=reference.strategy,
            resume=resume,
        )

    output = tmp_path / "s"
    where = f"interrupted at write {at} ({reference.writes[at]})"
    with _stateful_writes(at, how), pytest.raises(stops):
        study(output, TRIALS)
    (output / ".lock").unlink(missing_ok=True)
    if at == 0 and how != "synced":
        before, expected = 0, None
    else:
        before, expected = len(ledger(output).entries), _expected_replay(output)
    reference.calls.clear()
    try:
        study(output, TRIALS, resume=True)
    except Exception as exc:  # pragma: no cover - the failure is the message
        pytest.fail(f"{where}: the resume refuses the study: {exc}")
    made = reference.calls[: reference.calls.index(("propose", before))]
    if expected is None:
        assert ("restore", None) not in made, where
    else:
        assert made == [("restore", None), *expected], where
    final = _history(output)
    assert len(final) == before + TRIALS and all(t[2] is not None for t in final), where
    assert final == reference.clean[: len(final)], where  # no trial lost, none in its place
    held = [p.name for p in (output / "strategy").iterdir()]
    assert held == [f"{ledger(output).committed[1]}.json"], where
