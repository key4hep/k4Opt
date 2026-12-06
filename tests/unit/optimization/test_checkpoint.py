"""A strategy that keeps a state of its own (``checkpoint`` and ``restore``): the study commits
that state with each decision and after each call, through its ledger, and a resume makes the
strategy from the state committed last, told only what came after it.

What is checked: the state a strategy changes as it proposes, as it waits and as it is told
survives a resume, a callback whose effects were committed is never called again, one whose
effects were not is called again (and only that one), a state that is gone, changed or cannot be
taken refuses the resume and leaves the ledger as it was, and nothing of it is required or read
to read a study back. A kill is a ``Died`` (a ``BaseException``) after which nothing is written.
"""

from __future__ import annotations

import json
import os
import stat
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from k4opt.optimization import OptimizationError, _checkpoint, load_results, load_strategy
from k4opt.optimization._checkpoint import DIRECTORY, SCHEMA, StateFiles
from k4opt.optimization._ledger import LEDGER_NAME, LedgerWriter
from tests.support.evaluators import trade_off
from tests.support.studies import budget, optimize_problem
from tests.unit.optimization.conftest import RADIUS, ledger
from tests.unit.optimization.test_custom_strategy import COMPASS, SETTINGS, strategy_file

STATEFUL = """
    import json
    import os
    import random
    import secrets
    import signal

    from k4opt.optimization import EXHAUSTED, WAITING, Proposal

    CALLS = []  # every call any instance of it got in this process, in order
    CONTROL = {}  # what the test makes it do


    class Died(BaseException):
        \"\"\"A kill: nothing of the process runs after it.\"\"\"


    class Stateful:
        \"\"\"Proposes radii its own generator draws, at most ``batch`` under way and ``limit`` in
        all; what it proposed, waited for, was told and made up at random is its state.\"\"\"

        def __init__(self, study, *, seed=1, limit=100, batch=1, noisy=False):
            self.rng = random.Random(seed)
            self.limit, self.batch, self.noisy = limit, batch, noisy
            self.proposals = 0  # changed as it proposes
            self.waits = 0  # changed as it answers WAITING
            self.open = []  # the trials under way, as it was told them
            self.told = []  # the trials it was told ended, in order
            self.noise = []  # what it made up as it was told

        def propose(self, trial):
            self._called("propose", trial)
            if self.proposals >= self.limit:
                return EXHAUSTED
            if len(self.open) >= self.batch:
                self.waits += 1
                self.rng.random()  # what it does as it waits draws too
                return WAITING
            self.proposals += 1
            radius = round(100.0 + 500.0 * self.rng.random(), 9)
            if CONTROL.get("malformed") == trial:  # outside the domain: no candidate
                radius = 900.0
            self._after("propose", trial)
            return Proposal({"radius": radius})

        def proposed(self, trial, proposal):
            self._called("proposed", trial)
            self.open.append(trial)
            self._after("proposed", trial)

        def tell(self, trial, feedback):
            self._called("tell", trial)
            self.told.append(trial)
            self._after("tell", trial)  # halfway: told, but still open
            self.open.remove(trial)
            if self.noisy:
                self.noise.append(secrets.token_hex(8))

        @property
        def exhausted(self):
            return self.proposals >= self.limit and not self.open

        def checkpoint(self):
            bad = CONTROL.get("state")
            if bad == "raise":
                raise RuntimeError("no state now")
            version, internal, gauss = self.rng.getstate()
            state = {
                "rng": [version, list(internal), gauss],
                "proposals": self.proposals,
                "waits": self.waits,
                "open": list(self.open),
                "told": list(self.told),
                "noise": list(self.noise),
                "marker": CONTROL.get("marker", ""),  # what it keeps privately
            }
            if bad == "set":
                state["bad"] = {1, 2}
            elif bad == "nan":
                state["bad"] = float("nan")
            elif bad == "object":
                state["bad"] = object()
            elif bad == "digits":  # an integer JSON does not write
                state["bad"] = 10**5000
            elif bad == "credential":  # put together here: no source reads as a secret
                state["bad"] = {"api" + "_key": "sk-ant-api03-" + "a1b2c3d4" * 4}
            return state

        def restore(self, state):
            if CONTROL.get("restore") == "raise":
                raise ValueError("cannot take it")
            state = json.loads(json.dumps(state))  # its own copy: CALLS keeps what it was given
            CALLS.append(("restore", None, json.loads(json.dumps(state))))
            version, internal, gauss = state["rng"]
            self.rng.setstate((version, tuple(internal), gauss))
            for key in ("proposals", "waits", "open", "told", "noise"):
                setattr(self, key, state[key])

        def _called(self, kind, trial):
            CALLS.append((kind, trial, None))
            if CONTROL.get("fail") == [kind, trial]:
                del CONTROL["fail"]
                raise ValueError(f"cannot take {kind} {trial}")
            if CONTROL.get("die") == [kind, trial]:
                CONTROL["dead"] = True
                raise Died(f"as it was called: {kind} {trial}")

        def _after(self, kind, trial):
            \"\"\"Fail halfway through a call, its state changed in part: by an error of its
            own, or SIGTERM, which a study turns into an interrupt.\"\"\"
            want = CONTROL.get("halfway")  # a trial of None: the first call of the kind
            if want is not None and want[0] == kind and want[1] in (trial, None):
                del CONTROL["halfway"]
                if CONTROL.get("how") == "sigterm":
                    os.kill(os.getpid(), signal.SIGTERM)
                raise ValueError(f"halfway through {kind} {trial}")
"""

CONSTANT = """
    from k4opt.optimization import Proposal


    class Constant:
        \"\"\"Proposes 300 every time; its state never changes.\"\"\"

        def __init__(self, study):
            pass

        def propose(self, trial):
            return Proposal({"radius": 300.0})

        def proposed(self, trial, proposal):
            pass

        def tell(self, trial, feedback):
            pass

        def checkpoint(self):
            return {"constant": True}

        def restore(self, state):
            assert state == {"constant": True}
"""


@pytest.fixture
def stateful(tmp_path: Path) -> Any:
    """The module of :data:`STATEFUL`, loaded from a file of this test's own; its ``Stateful``
    is the strategy, ``CALLS`` and ``CONTROL`` what the test reads and sets."""
    import sys

    cls = load_strategy(f"{strategy_file(tmp_path / 'code', STATEFUL, 'stateful')}:Stateful")
    module = sys.modules[cls.__module__]
    module.CALLS.clear()
    module.CONTROL.clear()
    return module


def run(
    problem: Path,
    output: Path,
    module: Any,
    trials: int,
    *,
    resume: bool = False,
    workers: int | str = "inline",
    warnings: list[str] | None = None,
    **settings: Any,
) -> Any:
    return optimize_problem(
        problem,
        [trade_off()],
        output,
        **budget(trials, resume),
        strategy=module.Stateful,
        strategy_settings=settings,
        resume=resume,
        workers=workers,  # type: ignore[arg-type]
        warn=(warnings.append if warnings is not None else lambda message: None),
    )


@contextmanager
def killed(module: Any, at: int | None = None) -> Iterator[None]:
    """A kill as line ``at`` of the ledger is written (nothing of it reaches the disk), or as
    the strategy says (``CONTROL["die"]``); nothing is written after it, neither a line nor a
    state file."""
    control = module.CONTROL
    write, keep = LedgerWriter._write, StateFiles.write

    def line(self: LedgerWriter, text: str) -> None:
        if control.get("dead"):
            raise module.Died("after the kill")
        if at is not None and json.loads(text)["seq"] == at:
            control["dead"] = True
            raise module.Died(f"as line {at} was written")
        write(self, text)

    def state(self: StateFiles, data: bytes, sha256: str) -> None:
        if control.get("dead"):
            raise module.Died("after the kill")
        keep(self, data, sha256)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(LedgerWriter, "_write", line)
        patch.setattr(StateFiles, "write", state)
        with pytest.raises(module.Died):
            yield
    control.pop("dead", None)
    control.pop("die", None)


def events(output: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (output / LEDGER_NAME).read_text().splitlines()]


def seq_of(output: Path, event: str, after: Callable[[dict[str, Any]], bool]) -> int:
    """The seq of the first ``event`` after the first event ``after`` is true of."""
    lines = events(output)
    start = next(e["seq"] for e in lines if after(e))
    return next(e["seq"] for e in lines if e["seq"] > start and e["event"] == event)


def committed(output: Path) -> dict[str, Any]:
    """The state the study's ledger committed last, as its file holds it."""
    at = ledger(output).committed
    assert at is not None
    held = json.loads((output / DIRECTORY / f"{at[1]}.json").read_bytes())
    assert held["schema"] == SCHEMA
    return held["state"]  # type: ignore[no-any-return]


def cursor_consistent(output: Path) -> dict[str, Any]:
    """The state committed last, checked against what its ledger says it took: the trials it
    proposed (one more, for a state a decision names: it proposed that one too), those it was
    told ended, in the order they ended, and those still open; nothing of a call that failed or
    was interrupted, and nothing it was not told."""
    held, lines = ledger(output), events(output)
    assert held.committed is not None
    since, sha256 = held.committed
    state = committed(output)
    deciding = lines[since] if since < len(lines) else {}
    decision = deciding.get("event") in ("proposed", "malformed") and deciding["state"] == sha256
    took = [e for e in held.entries if e.seq < since]
    ended = sorted(
        (e for e in held.entries if e.ending is not None and e.ending.seq < since),
        key=lambda e: e.ending.seq,  # type: ignore[union-attr]
    )
    assert state["proposals"] == len(took) + decision, (since, state)
    assert state["told"] == [e.number for e in ended], (since, state)
    assert sorted(state["open"]) == sorted(
        e.number for e in took if e.ending is None or e.ending.seq >= since
    ), (since, state)
    return state


def since_restore(module: Any) -> list[tuple[str, int | None]]:
    """The calls of the last strategy made, from its ``restore`` on (or from its first
    ``propose`` if it was made fresh), without what was restored."""
    calls = module.CALLS
    starts = [i for i, call in enumerate(calls) if call[0] == "restore"]
    return [(kind, trial) for kind, trial, _ in calls[starts[-1] :]] if starts else []


def restored(module: Any) -> dict[str, Any]:
    """The state the last ``restore`` was given."""
    (state,) = [call[2] for call in module.CALLS if call[0] == "restore"][-1:]
    return state  # type: ignore[no-any-return]


# --- what a study keeps of it -------------------------------------------------------------------


def test_a_stateful_strategy_commits_with_each_decision_and_after_each_call(
    tmp_path: Path, write_problem: Callable[..., Path], stateful: Any
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    run(problem, output, stateful, 3, seed=5)
    lines = events(output)
    assert lines[0]["states"] is True
    assert [e["event"] for e in lines[1:]] == [
        "session",
        *["proposed", "state", "recorded", "state"] * 3,
    ]
    # each event names the state the strategy had then: one file, the last, is kept
    named = [e["state"] for e in lines if "state" in e and e["event"] != "study"]
    assert all(isinstance(sha, str) and len(sha) == 64 for sha in named)
    held = sorted(path.name for path in (output / DIRECTORY).iterdir())
    assert held == [f"{named[-1]}.json"]
    assert stat.S_IMODE(os.stat(output / DIRECTORY).st_mode) == 0o700
    assert stat.S_IMODE(os.stat(output / DIRECTORY / held[0]).st_mode) == 0o600
    state = committed(output)
    assert (state["proposals"], state["told"], state["open"]) == (3, [0, 1, 2], [])
    # the state a decision names is the one before the strategy was told it was kept
    decision = next(e for e in lines if e["event"] == "proposed" and e["trial"] == 2)
    assert decision["state"] != lines[lines.index(decision) + 1]["state"]


def test_an_unchanged_state_is_committed_again_without_another_file(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    constant = load_strategy(f"{strategy_file(tmp_path / 'code', CONSTANT, 'constant')}:Constant")
    problem, output = write_problem(), tmp_path / "s"
    optimize_problem(problem, [trade_off()], output, trials=2, strategy=constant)
    named = {e["state"] for e in events(output) if e["event"] in ("proposed", "state")}
    assert len(named) == 1
    assert [e["event"] for e in events(output)].count("state") == 4  # after each call it took
    assert [path.name for path in (output / DIRECTORY).iterdir()] == [f"{named.pop()}.json"]


def test_a_strategy_that_keeps_no_state_commits_none(
    tmp_path: Path, write_problem: Callable[..., Path], strategy: str
) -> None:
    from tests.unit.optimization.conftest import STRATEGY_KWARGS

    problem, output = write_problem(), tmp_path / "s"
    optimize_problem(problem, [trade_off()], output, trials=2, **STRATEGY_KWARGS[strategy])
    compass = load_strategy(f"{COMPASS}:CompassSearch")
    import yaml

    settings = yaml.safe_load(SETTINGS.read_text())
    optimize_problem(
        problem,
        [trade_off()],
        tmp_path / "c",
        trials=2,
        strategy=compass,
        strategy_settings=settings,
    )
    for study in (output, tmp_path / "c"):
        lines = events(study)
        assert lines[0]["states"] is False
        assert all(e["state"] is None for e in lines if "state" in e and e["event"] != "study")
        assert "state" not in [e["event"] for e in lines]
        assert not (study / DIRECTORY).exists()


@pytest.mark.parametrize(
    ("methods", "missing"),
    [
        ("def checkpoint(self):\n            return {}", "restore"),
        ("def restore(self, state):\n            pass", "checkpoint"),
        ("checkpoint = 3\n\n        def restore(self, state):\n            pass", "checkpoint"),
    ],
)
def test_a_strategy_with_one_of_checkpoint_and_restore_is_refused_as_it_is_loaded(
    tmp_path: Path, methods: str, missing: str
) -> None:
    source = f"""
    class Half:
        def propose(self, trial): ...

        def proposed(self, trial, proposal): ...

        def tell(self, trial, feedback): ...

        {methods}
    """
    path = strategy_file(tmp_path / "code", source, "half")
    with pytest.raises(OptimizationError, match=f"but no {missing}\\(\\) method: a strategy"):
        load_strategy(f"{path}:Half")


@pytest.mark.parametrize("bad", ["set", "nan", "object", "credential", "raise", "large", "digits"])
def test_a_state_that_cannot_be_kept_stops_the_study_before_the_decision_is_kept(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    stateful: Any,
    monkeypatch: pytest.MonkeyPatch,
    bad: str,
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    if bad == "large":
        monkeypatch.setattr(_checkpoint, "LIMIT", 100)
    else:
        stateful.CONTROL["state"] = bad
    message = {
        "set": "no plain JSON|is not JSON|set",
        "nan": "finite|NaN|nan",
        "object": "object",
        "credential": "looks like it holds",
        "raise": "could not checkpoint its state: RuntimeError: no state now",
        "large": "more than a study keeps of it \\(100\\)",
        "digits": "trade-.*: the strategy's state cannot be written as JSON",
    }[bad]
    with pytest.raises(OptimizationError, match=message):
        run(problem, output, stateful, 2)
    assert [e["event"] for e in events(output)] == ["study", "session"]  # nothing decided
    assert not (output / DIRECTORY).exists() or not any((output / DIRECTORY).iterdir())
    # what it decided was never kept: a resume makes it fresh, and it proposes trial 0 again
    stateful.CONTROL.clear()
    monkeypatch.setattr(_checkpoint, "LIMIT", 16 * 1024 * 1024)
    run(problem, output, stateful, 1, resume=True)
    assert [t.number for t in load_results(output).trials] == [0]


# --- a resume ---------------------------------------------------------------------------------


def test_a_resumed_strategy_goes_on_from_the_state_it_committed_and_is_told_nothing_again(
    tmp_path: Path, write_problem: Callable[..., Path], stateful: Any
) -> None:
    """Stopped between two trials, the durable history is that of the first three trials of an
    uninterrupted run: resumed, the study goes on as that run did."""
    problem = write_problem()
    run(problem, tmp_path / "clean", stateful, 6, seed=9)
    clean = [t.candidate[RADIUS] for t in load_results(tmp_path / "clean").trials]
    output = tmp_path / "s"
    run(problem, output, stateful, 3, seed=9)
    stateful.CALLS.clear()
    run(problem, output, stateful, 3, seed=9, resume=True)
    assert [t.candidate[RADIUS] for t in load_results(output).trials] == clean
    # restored as it committed, after it was told trial 2 ended: nothing is told again
    assert since_restore(stateful)[:2] == [("restore", None), ("propose", 3)]
    assert restored(stateful)["told"] == [0, 1, 2]


def test_a_callback_whose_commit_was_lost_is_called_again_and_only_that_one(
    tmp_path: Path, write_problem: Callable[..., Path], stateful: Any
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    run(problem, tmp_path / "clean", stateful, 3, seed=2)
    # killed as the state after proposed(1) is committed: the decision and its state are kept
    at = seq_of(tmp_path / "clean", "state", lambda e: e.get("trial") == 1)
    with killed(stateful, at):
        run(problem, output, stateful, 3, seed=2)
    assert [e.running for e in ledger(output).entries] == [False, True]
    run(problem, output, stateful, 1, seed=2, resume=True)
    # made from the state trial 1 was decided with, told it was kept (again: its commit was
    # lost); the trial, left without a result, is evaluated again under its number, and the
    # strategy told how it ended, once; then it goes on. It is never proposed again
    assert since_restore(stateful)[:4] == [
        ("restore", None),
        ("proposed", 1),
        ("tell", 1),
        ("propose", 2),
    ]
    assert restored(stateful)["proposals"] == 2 and restored(stateful)["open"] == []
    results = load_results(output)
    assert [(t.number, t.status) for t in results.trials] == [(n, "valid") for n in range(3)]
    assert results.trials[1].recovered and results.trials[1].record is not None


def test_a_trial_a_killed_session_left_is_evaluated_again_and_told_once_with_its_result(
    tmp_path: Path, write_problem: Callable[..., Path], stateful: Any
) -> None:
    """A study killed while trial 1 ran: resumed, the strategy is restored as it committed,
    trial 1 is evaluated again under its number with the values it proposed, and the strategy
    is told its result, a real one, once. Nothing is proposed or told twice, and the trial
    takes no place of another: the study has as many trials as it was asked for."""
    problem, output = write_problem(), tmp_path / "s"
    run(problem, tmp_path / "clean", stateful, 3, seed=5)
    # killed as the line that keeps trial 1's record is written: its proposal and the state
    # that made it are kept, its ending is not
    at = seq_of(tmp_path / "clean", "recorded", lambda e: e.get("trial") == 1)
    with killed(stateful, at):
        run(problem, output, stateful, 3, seed=5)
    proposed = dict(ledger(output).entries[1].values)
    assert [e.running for e in ledger(output).entries] == [False, True]
    (output / "trial-000001" / "summary.json").unlink()  # killed before its record was there
    stateful.CONTROL.clear()
    stateful.CALLS.clear()
    report = run(problem, output, stateful, 1, seed=5, resume=True)
    # three trials, as asked: the two it had and one more, each with a result
    assert [(t.number, t.status) for t in report.trials] == [(n, "valid") for n in range(3)]
    again = report.trials[1]
    assert again.recovered and {k: again.candidate[k] for k in proposed} == proposed
    calls = since_restore(stateful)
    assert ("propose", 1) not in calls and ("proposed", 1) not in calls  # its state had both
    assert calls.count(("tell", 1)) == 1 and calls.count(("tell", 0)) == 0
    assert [call for call in calls if call[0] == "propose"] == [("propose", 2)]
    assert restored(stateful)["open"] == [1] and restored(stateful)["told"] == [0]
    final = cursor_consistent(output)
    assert final["told"] == [0, 1, 2] and final["open"] == [] and final["proposals"] == 3
    assert [e["event"] for e in events(output)].count("proposed") == 3  # never proposed again


def test_a_tell_killed_before_its_commit_is_told_again_from_the_state_before_it(
    tmp_path: Path, write_problem: Callable[..., Path], stateful: Any
) -> None:
    """``tell`` makes up a value at random: told again, it makes another, and the study keeps
    that, derived from the state committed before it; never the one the kill lost."""
    problem, output = write_problem(), tmp_path / "s"
    stateful.CONTROL["die"] = ["tell", 2]
    with killed(stateful):
        run(problem, output, stateful, 3, noisy=True)
    before = committed(output)
    assert before["told"] == [0, 1] and len(before["noise"]) == 2
    run(problem, output, stateful, 1, noisy=True, resume=True)
    assert since_restore(stateful)[:3] == [("restore", None), ("tell", 2), ("propose", 3)]
    after = committed(output)
    assert after["told"] == [0, 1, 2, 3]
    assert after["noise"][:2] == before["noise"]  # what was committed is never made again


def test_what_a_strategy_does_as_it_waits_is_committed_before_anything_else_happens(
    tmp_path: Path, write_problem: Callable[..., Path], stateful: Any
) -> None:
    """With two slots and a batch of one, the strategy answers WAITING (and draws) while trial 0
    runs; trial 0's ending is kept, then the study is killed before the state after it is
    told is committed. Resumed, it has what it did as it waited."""
    problem, output = write_problem(), tmp_path / "s"
    run(problem, tmp_path / "clean", stateful, 2, workers=2)
    lines = events(tmp_path / "clean")
    waited = next(
        e for e in lines if e["event"] == "state" and lines[e["seq"] - 1]["event"] == "state"
    )
    assert lines[waited["seq"] - 2]["event"] == "proposed"  # decided, told, then waited
    at = seq_of(tmp_path / "clean", "state", lambda e: e["event"] == "recorded")
    with killed(stateful, at):
        run(problem, output, stateful, 2, workers=2)
    run(problem, output, stateful, 1, workers=2, resume=True)
    assert restored(stateful)["waits"] >= 1  # the WAITING was committed before trial 0 ended
    assert since_restore(stateful)[1] == ("tell", 0)
    # killed as that WAITING is committed: nothing after it was kept, so it is as if not asked
    output = tmp_path / "w"
    with killed(stateful, waited["seq"]):
        run(problem, output, stateful, 2, workers=2)
    run(problem, output, stateful, 1, workers=2, resume=True)
    assert restored(stateful)["waits"] == 0
    # what it was told of trial 0's proposal was committed: it is not told that again, only how
    # trial 0, evaluated again, ended (it may be asked, and wait, while that runs)
    again = [call for call in since_restore(stateful) if call[1] == 0]
    assert again == [("tell", 0)]


def test_a_study_killed_before_its_first_decision_resumes_with_the_strategy_made_fresh(
    tmp_path: Path, write_problem: Callable[..., Path], stateful: Any
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    with killed(stateful, 2):  # the first decision: header and session are on disk
        run(problem, output, stateful, 2, seed=4)
    held = ledger(output)
    assert held.states and held.committed is None and not held.entries
    stateful.CALLS.clear()
    run(problem, output, stateful, 2, seed=4, resume=True)
    assert not [call for call in stateful.CALLS if call[0] == "restore"]  # nothing to restore
    run(problem, tmp_path / "clean", stateful, 2, seed=4)
    clean = [t.candidate for t in load_results(tmp_path / "clean").trials]
    assert [t.candidate for t in load_results(output).trials] == clean


def test_a_strategy_that_keeps_a_state_or_not_otherwise_than_the_ledger_says_is_refused(
    tmp_path: Path, write_problem: Callable[..., Path], stateful: Any
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    with killed(stateful, 2):
        run(problem, output, stateful, 2)
    lines = events(output)
    lines[0]["states"] = False  # a ledger of a strategy that keeps none, in the same place
    (output / LEDGER_NAME).write_text("".join(json.dumps(e) + "\n" for e in lines))
    before = (output / LEDGER_NAME).read_bytes()
    with pytest.raises(OptimizationError, match="says its strategy keeps no state of its own"):
        run(problem, output, stateful, 1, resume=True)
    assert (output / LEDGER_NAME).read_bytes() == before


def test_after_its_search_ended_a_strategy_is_restored_and_told_what_was_under_way(
    tmp_path: Path, write_problem: Callable[..., Path], stateful: Any
) -> None:
    """Two trials at once, then EXHAUSTED while one of them runs: the decision names the state;
    the study is killed before the state after the last ending is committed."""
    problem, output = write_problem(), tmp_path / "s"
    run(problem, tmp_path / "clean", stateful, 5, workers=2, limit=2, batch=2)
    lines = events(tmp_path / "clean")
    (ended,) = [e for e in lines if e["event"] == "exhausted"]
    assert isinstance(ended["state"], str)
    # the first trial ended before it was asked again: the other was under way
    assert [e["event"] for e in lines[ended["seq"] + 1 :]] == ["recorded", "state"]
    with killed(stateful, lines[-1]["seq"]):
        run(problem, output, stateful, 5, workers=2, limit=2, batch=2)
    run(problem, output, stateful, 5, workers=2, limit=2, batch=2, resume=True)
    assert since_restore(stateful) == [("restore", None), ("tell", lines[-2]["trial"])]
    study = load_results(output)
    assert study.exhausted and len(study.trials) == 2
    # killed as it says it is exhausted: asked again on the resume, it says so again
    output = tmp_path / "e"
    with killed(stateful, ended["seq"]):
        run(problem, output, stateful, 5, workers=2, limit=2, batch=2)
    run(problem, output, stateful, 5, workers=2, limit=2, batch=2, resume=True)
    study = load_results(output)
    assert study.exhausted and len(study.trials) == 2


# --- what refuses a resume, and what it leaves ------------------------------------------------


@pytest.mark.parametrize("broken", ["missing", "changed", "schema", "raises"])
def test_a_state_that_cannot_be_restored_refuses_the_resume_and_leaves_the_ledger(
    tmp_path: Path, write_problem: Callable[..., Path], stateful: Any, broken: str
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    run(problem, output, stateful, 2)
    sha256 = ledger(output).committed[1]
    path = output / DIRECTORY / f"{sha256}.json"
    message = {
        "missing": "the state the study's strategy committed last is gone",
        "changed": "other bytes than its SHA-256",
        "schema": "not a k4opt.strategy-state/1",
        "raises": "could not restore the state it committed .*ValueError: cannot take it",
    }[broken]
    if broken == "missing":
        path.unlink()
    elif broken == "changed":
        path.write_bytes(path.read_bytes().replace(b'"told":[0,1]', b'"told":[1,0]'))
    elif broken == "schema":  # a file of another kind, which the ledger names
        data = json.dumps({"schema": "other/1", "state": {}}, separators=(",", ":")).encode()
        import hashlib

        other = hashlib.sha256(data).hexdigest()
        (output / DIRECTORY / f"{other}.json").write_bytes(data)
        text = (output / LEDGER_NAME).read_text()
        (output / LEDGER_NAME).write_text(text.replace(sha256, other))
    else:
        stateful.CONTROL["restore"] = "raise"
    with (output / LEDGER_NAME).open("ab") as cut:  # and a line a killed process cut short
        cut.write(b'{"seq":99,"ev')
    before = (output / LEDGER_NAME).read_bytes()
    with pytest.raises(OptimizationError, match=message):
        run(problem, output, stateful, 1, resume=True)
    # nothing of the ledger changed, not even the line that was never written: the study is
    # read and checked whole before its ledger is opened to write
    assert (output / LEDGER_NAME).read_bytes() == before


def test_a_strategy_that_fails_as_it_is_told_on_a_resume_leaves_what_the_session_kept(
    tmp_path: Path, write_problem: Callable[..., Path], stateful: Any
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    stateful.CONTROL["die"] = ["proposed", 1]
    with killed(stateful):  # trial 1 left running
        run(problem, output, stateful, 3)
    stateful.CONTROL["fail"] = ["tell", 1]  # as it is told how trial 1, evaluated again, ended
    with pytest.raises(OptimizationError, match="cannot take tell 1"):
        run(problem, output, stateful, 1, resume=True)
    assert since_restore(stateful)[:3] == [("restore", None), ("proposed", 1), ("tell", 1)]
    # the session, what the strategy took before it failed (proposed(1), committed) and the
    # record of the trial are kept, true whatever the strategy does: not tell(1)
    assert [e["event"] for e in events(output)][-3:] == ["session", "state", "recorded"]
    assert cursor_consistent(output)["open"] == [1]
    stateful.CONTROL.clear()
    run(problem, output, stateful, 1, resume=True)
    assert since_restore(stateful)[:3] == [("restore", None), ("tell", 1), ("propose", 2)]
    cursor_consistent(output)


def test_a_state_directory_that_cannot_be_made_stops_the_study_before_its_first_decision(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    stateful: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    mkdir = Path.mkdir

    def refused(self: Path, *args: Any, **kwargs: Any) -> None:
        if self.name == DIRECTORY:
            raise PermissionError(13, "Permission denied")
        mkdir(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "mkdir", refused)
        with pytest.raises(
            OptimizationError, match=r"cannot keep the strategy's state in .*denied"
        ):
            run(problem, output, stateful, 1)
    assert [e["event"] for e in events(output)] == ["study", "session"]
    run(problem, output, stateful, 1, resume=True)
    assert [t.number for t in load_results(output).trials] == [0]


def test_a_state_that_cannot_be_removed_is_said_once_and_removed_by_the_next_session(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    stateful: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    unlink, warnings = Path.unlink, []

    def refused(self: Path, *args: Any, **kwargs: Any) -> None:
        if self.parent.name == DIRECTORY and not self.name.startswith("."):  # a state, not staged
            raise PermissionError(13, "Permission denied")
        unlink(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", refused)
        run(problem, output, stateful, 3, warnings=warnings)
    said = [w for w in warnings if "a state the strategy no longer needs" in w]
    assert len(said) == 1
    assert len(list((output / DIRECTORY).iterdir())) > 1  # every state it committed stayed
    # never read: the resume restores the one committed last, and removes the others
    run(problem, output, stateful, 1, resume=True)
    assert restored(stateful)["told"] == [0, 1, 2]
    held = [path.name for path in (output / DIRECTORY).iterdir()]
    assert held == [f"{ledger(output).committed[1]}.json"]


def test_a_directory_sync_the_filesystem_refuses_is_no_error(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    stateful: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """On AFS and EOS, fsync of a directory may be refused (EINVAL): what a directory operation
    does reaches the server as it is made there."""
    import k4opt.jsonio

    fsync = os.fsync

    def refused(descriptor: int) -> None:
        if stat.S_ISDIR(os.fstat(descriptor).st_mode):
            raise OSError(22, "Invalid argument")
        fsync(descriptor)

    monkeypatch.setattr(k4opt.jsonio.os, "fsync", refused)
    problem, output = write_problem(), tmp_path / "s"
    run(problem, output, stateful, 2)
    assert committed(output)["told"] == [0, 1]


# --- reading a study back ------------------------------------------------------------------------


def test_a_study_reads_back_without_its_strategy_or_its_state(
    tmp_path: Path, write_problem: Callable[..., Path], stateful: Any
) -> None:
    from tests.unit.optimization.test_custom_strategy import cli

    problem, output = write_problem(), tmp_path / "s"
    marker = stateful.CONTROL["marker"] = f"private-{uuid.uuid4().hex}"
    run(problem, output, stateful, 2)
    assert marker in json.dumps(committed(output))
    before = load_results(output).to_dict()
    for path in (output / DIRECTORY).iterdir():
        path.unlink()
    (output / DIRECTORY).rmdir()
    study = load_results(output)
    assert study.to_dict() == before
    assert marker not in json.dumps(study.to_dict())
    for argv in (
        ("study", "show", str(output)),
        ("study", "export", str(output), "--format", "json"),
        ("study", "export", str(output), "--format", "csv"),
    ):
        code, shown, err = cli(*argv)
        assert code == 0, err
        assert marker not in shown


# --- a strategy that fails, or is interrupted, while trials run at once -------------------------


def _complete(output: Path) -> None:
    """Every trial the ledger holds ended was told, once, in the order they ended."""
    state = cursor_consistent(output)
    held = ledger(output)
    since = held.committed[0]
    assert all(entry.ending is not None for entry in held.entries)
    assert all(e.seq < since and e.ending.seq < since for e in held.entries)  # it took all
    assert state["open"] == [] and len(state["told"]) == len(held.entries)


@pytest.mark.parametrize("how", ["error", "sigterm"])
@pytest.mark.parametrize("kind", ["propose", "proposed", "tell"])
def test_a_strategy_stopped_halfway_through_a_call_commits_nothing_of_it(
    tmp_path: Path, write_problem: Callable[..., Path], stateful: Any, kind: str, how: str
) -> None:
    """Three trials at once; the strategy fails (or SIGTERM comes) halfway through a call, its
    state changed in part, while other trials run. The trials under way are kept, with their
    records or as interrupted, but the strategy is told nothing more, and nothing of its state
    is committed: no state may claim to have taken what it did not. Resumed, it is made from
    the state committed before and told everything after, once."""
    problem, output = write_problem(), tmp_path / "s"
    trial = {"propose": 2, "proposed": 1, "tell": None}[kind]  # the first trial to end
    stateful.CONTROL.update(halfway=[kind, trial], how=how)
    stops = KeyboardInterrupt if how == "sigterm" else OptimizationError
    with pytest.raises(stops):
        run(problem, output, stateful, 6, workers=3, batch=3)
    last = stateful.CALLS[-1]
    assert last[0] == kind  # told nothing after it
    state = cursor_consistent(output)
    if kind == "tell":
        assert last[1] not in state["told"] and last[1] in state["open"]
    if kind == "propose":
        assert state["proposals"] == 2
    stateful.CONTROL.clear()
    stateful.CALLS.clear()
    run(problem, output, stateful, 2, workers=3, batch=3, resume=True)
    restarted = since_restore(stateful)
    if kind != "propose":  # the call that failed is made again, from the state before it
        assert restarted[1] == last[:2]
    _complete(output)


@pytest.mark.parametrize("what", ["file", "directory"])
def test_a_state_that_cannot_be_made_durable_after_feedback_is_never_named(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    stateful: Any,
    monkeypatch: pytest.MonkeyPatch,
    what: str,
) -> None:
    """The state after a ``tell`` cannot be written, or its directory not synced (an I/O error,
    not a filesystem that cannot sync a directory): the study stops, no event names that state,
    and the state committed before stays, and is what a resume restores."""
    import errno

    import k4opt.jsonio

    problem, output = write_problem(), tmp_path / "s"
    fsync, replace = os.fsync, k4opt.jsonio.replace
    failed: list[str] = []

    def broken() -> bool:
        if failed or not stateful.CALLS or stateful.CALLS[-1][0] != "tell":
            return False
        failed.append(str(stateful.CALLS[-1]))
        return True

    def synced(descriptor: int) -> None:
        if stat.S_ISDIR(os.fstat(descriptor).st_mode) and broken():
            raise OSError(errno.EIO, "Input/output error")
        fsync(descriptor)

    def replaced(path: Path, text: Any, private: bool = False) -> None:
        if broken():
            raise OSError(errno.ENOSPC, "No space left on device")
        replace(path, text, private)

    with monkeypatch.context() as patch:
        if what == "directory":
            patch.setattr(k4opt.jsonio.os, "fsync", synced)
        else:
            patch.setattr(_checkpoint, "replace", replaced)
        with pytest.raises(OptimizationError, match="cannot keep the strategy's state"):
            run(problem, output, stateful, 6, workers=3, batch=3)
    assert failed
    before = ledger(output).committed
    state = cursor_consistent(output)
    assert (output / DIRECTORY / f"{before[1]}.json").is_file()  # never removed
    stateful.CONTROL.clear()
    run(problem, output, stateful, 1, workers=3, batch=3, resume=True)
    assert restored(stateful) == state
    _complete(output)


def test_a_resume_stopped_as_it_tells_what_came_after_goes_on_from_what_it_took(
    tmp_path: Path, write_problem: Callable[..., Path], stateful: Any
) -> None:
    """A resume tells the strategy what the ledger kept after its last state one event after
    another, committing each: stopped again and again as it does, each resume tells only what
    the one before did not take."""
    problem, output = write_problem(), tmp_path / "s"
    stateful.CONTROL.update(halfway=["tell", None], how="error")
    with pytest.raises(OptimizationError):
        run(problem, output, stateful, 3, workers=3, batch=3)
    held = ledger(output)
    since = held.committed[0]
    ended = sorted((e for e in held.entries if e.ending is not None), key=lambda e: e.ending.seq)  # type: ignore[union-attr]
    owed = [e.number for e in ended if e.ending.seq >= since]  # type: ignore[union-attr]
    # owed to it: the one it failed on, and any whose record was published as the study
    # stopped. The others, which the stop left without a result, are evaluated again, one after
    # another with one worker, each told as it ends
    left = [e.number for e in held.entries if e.ending is None]
    assert owed and len(owed) + len(left) >= 2
    after = owed[0]
    for failing in [*owed[1:], *left]:
        stateful.CONTROL["fail"] = ["tell", failing]
        with pytest.raises(OptimizationError, match=f"cannot take tell {failing}"):
            run(problem, output, stateful, 1, workers=1, batch=3, resume=True)
        assert cursor_consistent(output)["told"][-1] == after
        assert since_restore(stateful)[1] == ("tell", after)  # not what an earlier one took
        after = failing  # kept in the ledger, and owed to the strategy from now on
    stateful.CONTROL.clear()
    run(problem, output, stateful, 1, workers=1, batch=3, resume=True)
    assert since_restore(stateful)[1] == ("tell", after)  # told only what it had not taken
    told = [trial for kind, trial in since_restore(stateful) if kind == "tell"]
    assert len(told) == len(set(told))  # each ending once, however often it was stopped
    _complete(output)


def test_a_file_k4opt_did_not_write_in_the_state_directory_is_left_as_it_is(
    tmp_path: Path, write_problem: Callable[..., Path], stateful: Any
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    run(problem, output, stateful, 1)
    (output / DIRECTORY / "notes.txt").write_text("mine")
    (output / DIRECTORY / f"{'0' * 64}.json").write_text("{}")  # a state no line names
    run(problem, output, stateful, 1, resume=True)
    held = sorted(path.name for path in (output / DIRECTORY).iterdir())
    assert held == sorted([f"{ledger(output).committed[1]}.json", "notes.txt"])


def test_a_malformed_proposal_is_one_event_of_two_calls_told_again_together(
    tmp_path: Path, write_problem: Callable[..., Path], stateful: Any
) -> None:
    """A state is committed per event of the ledger: a malformed proposal is one event, which
    the strategy takes by two calls (``proposed``, then ``tell``) and commits after both. Stopped
    halfway through its ``tell``, a resume tells it both again, from the state the decision
    named, and nothing else."""
    problem, output = write_problem(), tmp_path / "s"
    stateful.CONTROL.update(malformed=1, halfway=["tell", 1], how="error")
    with pytest.raises(OptimizationError, match="halfway through tell 1"):
        run(problem, output, stateful, 3)
    (decision,) = [e for e in events(output) if e["event"] == "malformed"]
    assert ledger(output).committed == (decision["seq"], decision["state"])
    cursor_consistent(output)
    stateful.CONTROL.clear()
    run(problem, output, stateful, 1, resume=True)
    assert since_restore(stateful)[:4] == [
        ("restore", None),
        ("proposed", 1),
        ("tell", 1),
        ("propose", 2),
    ]
    _complete(output)
    assert [t.status for t in load_results(output).trials] == ["valid", "malformed", "valid"]
