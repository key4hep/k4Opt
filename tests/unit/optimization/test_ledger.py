"""The ledger of a study, ``trials.jsonl``: one event per line, appended and synced by the one
process that holds the study's lock, read back strictly and without writing; a line a killed
process cut short is never read, and the next writer removes it."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from k4opt.optimization import OptimizationError
from k4opt.optimization._ledger import (
    LEDGER_NAME,
    LedgerWriter,
    NotSetUpError,
    read_ledger,
)

STUDY = "2b9a6f0e-7c55-4d3e-9a0f-0d6b1f1e2c3a"
STRATEGY = "5" * 64  # the digest of the strategy the study was made with
RECORD = {"id": "r0", "sha256": "a" * 64}


def written(directory: Path) -> LedgerWriter:
    """A ledger with a session, two trials (one recorded, one running) and a third rejected."""
    writer = LedgerWriter.create(directory, STUDY, STRATEGY, states=False)
    writer.session("2026-11-19T10:00:00+00:00")
    writer.proposed(0, {"radius": 300.0}, {"point": 0})
    writer.recorded(0, "valid", RECORD)
    writer.proposed(1, {"radius": 400.0}, {"point": 1})
    writer.proposed(2, {"radius": 500.0}, {"point": 2})
    writer.rejected(2, "test.candidate_check", "cannot measure 500")
    return writer


def events(directory: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (directory / LEDGER_NAME).read_text().splitlines()]


def rewrite(directory: Path, lines: list[dict[str, Any]]) -> None:
    (directory / LEDGER_NAME).write_text("".join(json.dumps(e) + "\n" for e in lines))


def test_a_ledger_reads_back_as_it_was_written(tmp_path: Path) -> None:
    writer = written(tmp_path)
    writer.close()
    ledger = read_ledger(tmp_path, STUDY, STRATEGY)
    assert ledger == writer.ledger
    assert ledger.study == STUDY and ledger.sessions == ("2026-11-19T10:00:00+00:00",)
    first, second, third = ledger.entries
    assert (first.ending.kind, first.ending.status, dict(first.ending.record)) == (
        "recorded",
        "valid",
        RECORD,
    )
    assert second.running and dict(second.values) == {"radius": 400.0}
    assert (third.ending.kind, third.ending.by) == ("rejected", "test.candidate_check")
    assert not ledger.exhausted and not any(e.recovered for e in ledger.entries)
    # one line per event, numbered, compact: what a person reads with any tool
    assert [e["seq"] for e in events(tmp_path)] == list(range(7))
    head = {"seq": 0, "event": "study", "study": STUDY, "strategy": STRATEGY, "states": False}
    assert events(tmp_path)[0] == head  # the study, and the strategy it was made with
    # a strategy that keeps no state of its own commits none
    assert ledger.committed is None and not ledger.states
    assert all(e["state"] is None for e in events(tmp_path) if "state" in e)


def test_a_ledger_says_in_which_order_trials_were_proposed_and_ended(tmp_path: Path) -> None:
    # two at once, the second ending first, then a proposal that is no candidate
    writer = LedgerWriter.create(tmp_path, STUDY, STRATEGY, states=False)
    writer.session("2026-11-19T10:00:00+00:00")
    writer.proposed(0, {"radius": 300.0}, {})
    writer.proposed(1, {"radius": 400.0}, {})
    writer.recorded(1, "valid", RECORD)
    writer.recorded(0, "valid", RECORD)
    writer.malformed(2, {"radius": 700.0, "depth": [1]}, {"why": "far"}, "outside the range")
    writer.close()
    first, second, third = read_ledger(tmp_path, STUDY, STRATEGY).entries
    assert [(e.seq, e.ending.seq) for e in (first, second, third)] == [(2, 5), (3, 4), (6, 6)]
    # what a proposal that is no candidate gave is kept as given, plain JSON
    assert dict(third.values) == {"radius": 700.0, "depth": (1,)}
    assert (third.ending.kind, third.ending.message) == ("malformed", "outside the range")
    assert events(tmp_path)[6] == {
        "seq": 6,
        "event": "malformed",
        "trial": 2,
        "values": {"radius": 700.0, "depth": [1]},
        "proposal": {"why": "far"},
        "message": "outside the range",
        "state": None,
    }


def test_a_trial_a_later_session_ends_is_recovered(tmp_path: Path) -> None:
    written(tmp_path).close()
    writer, cut = LedgerWriter.open(tmp_path, STUDY, STRATEGY)
    assert not cut
    writer.session("2026-11-19T11:00:00+00:00")
    writer.error(1, "stopped the study")
    writer.close()
    entries = read_ledger(tmp_path, STUDY, STRATEGY).entries
    assert [e.recovered for e in entries] == [False, True, False]


def test_a_lost_evaluation_is_kept_and_its_trial_runs_on(tmp_path: Path) -> None:
    # no ending: why the trial took more than one evaluation, in the session that lost it
    writer = written(tmp_path)
    writer.lost(1, "infrastructure", "its job was evicted")
    writer.lost(1, "unexplained", "killed by SIGKILL")
    writer.close()
    entry = read_ledger(tmp_path, STUDY, STRATEGY).entries[1]
    assert entry.running and [each["cause"] for each in entry.lost] == [
        "infrastructure",
        "unexplained",
    ]
    assert entry.lost[0]["message"] == "its job was evicted"
    reopened, _ = LedgerWriter.open(tmp_path, STUDY, STRATEGY)
    reopened.session("2026-11-20T10:00:00+00:00")
    with pytest.raises(OptimizationError, match="trial 0 has ended already"):
        reopened.lost(0, "infrastructure", "an ended trial loses nothing")
    reopened.close()


def test_a_trial_never_ends_as_interrupted(tmp_path: Path) -> None:
    # a trial ends with a result or the error that stopped the study: there is no other ending
    writer = written(tmp_path)
    assert not hasattr(writer, "interrupted")
    writer.close()
    lines = events(tmp_path)
    lines.append({"seq": len(lines), "event": "interrupted", "trial": 1})
    (tmp_path / LEDGER_NAME).write_text("".join(json.dumps(line) + "\n" for line in lines))
    with pytest.raises(OptimizationError, match="is no event of a study's ledger"):
        read_ledger(tmp_path, STUDY, STRATEGY)


def test_a_line_cut_short_is_not_read_and_the_next_writer_removes_it(tmp_path: Path) -> None:
    written(tmp_path).close()
    path = tmp_path / LEDGER_NAME
    whole = path.read_bytes()
    path.write_bytes(whole + b'{"seq":7,"event":"recor')  # a process killed as it wrote it
    assert read_ledger(tmp_path, STUDY, STRATEGY).entries[1].running  # as if never written
    assert path.read_bytes().endswith(b'"event":"recor')  # reading changes nothing
    writer, cut = LedgerWriter.open(tmp_path, STUDY, STRATEGY)
    assert cut and path.read_bytes() == whole
    writer.session("2026-11-19T11:00:00+00:00")
    writer.close()
    assert len(read_ledger(tmp_path, STUDY, STRATEGY).sessions) == 2


def test_a_ledger_without_its_first_line_is_a_study_never_set_up(tmp_path: Path) -> None:
    with pytest.raises(NotSetUpError, match="does not exist"):
        read_ledger(tmp_path, STUDY, STRATEGY)
    (tmp_path / LEDGER_NAME).write_bytes(b'{"seq":0,"ev')
    with pytest.raises(NotSetUpError, match="holds no event"):
        read_ledger(tmp_path, STUDY, STRATEGY)


def _edit(index: int, **changes: Any) -> Any:
    def edit(lines: list[dict[str, Any]]) -> None:
        lines[index].update(changes)

    return edit


BROKEN = {
    "another study": (_edit(0, study="other"), "is the ledger of the study 'other'"),
    "another strategy": (
        _edit(0, strategy="6" * 64),
        "study.json records another strategy than the one the study was made with",
    ),
    "no study first": (lambda lines: lines.pop(0), "line 1 is not event 0 of the ledger"),
    "a gap": (lambda lines: lines.pop(3), "line 4 is not event 3"),
    "an unknown event": (_edit(4, event="told"), "is no event of a study's ledger"),
    "a key more": (_edit(3, values={"radius": 1.0}), "is no event of a study's ledger"),
    "out of order": (_edit(4, trial=5), "proposes trial 5, but the next trial is 1"),
    "ended twice": (
        lambda lines: lines.append({"seq": 7, "event": "error", "trial": 0, "message": "x"}),
        "trial 0 has ended already",
    ),
    "no such trial": (
        lambda lines: lines.append({"seq": 7, "event": "error", "trial": 7, "message": "x"}),
        "there is no trial 7",
    ),
    "a status of no record": (_edit(3, status="feasible"), "is not the status of a record"),
    "no record": (_edit(3, record={"id": "r0", "sha256": "short"}), "names no record"),
    "a message no text": (_edit(6, message=3), "3 is not text"),
    "values no scalars": (_edit(2, values={"radius": [1.0]}), "have no scalar values"),
    "before a session": (lambda lines: lines.pop(1), "before any session opened the study"),
    "a trial number no number": (_edit(4, trial=True), "True is no trial number"),
    "not JSON": (None, "line 3 is not JSON"),
}


@pytest.mark.parametrize("case", sorted(BROKEN))
def test_a_ledger_that_does_not_hold_up_is_refused_and_left_as_it_is(
    tmp_path: Path, case: str
) -> None:
    written(tmp_path).close()
    change, message = BROKEN[case]
    if change is None:
        path = tmp_path / LEDGER_NAME
        lines = path.read_bytes().split(b"\n")
        lines[2] = lines[2][:-1]  # a complete line, but not JSON
        path.write_bytes(b"\n".join(lines))
    else:
        lines = events(tmp_path)
        change(lines)
        for index, line in enumerate(lines):  # numbered again, where a case does not mean that
            if case not in ("a gap", "no study first"):
                line["seq"] = index
        rewrite(tmp_path, lines)
    before = (tmp_path / LEDGER_NAME).read_bytes()
    with pytest.raises(OptimizationError, match=message):
        read_ledger(tmp_path, STUDY, STRATEGY)
    with pytest.raises(OptimizationError, match=message):  # a writer opens none such either
        LedgerWriter.open(tmp_path, STUDY, STRATEGY)
    assert (tmp_path / LEDGER_NAME).read_bytes() == before


def test_a_writer_never_writes_what_a_reader_would_refuse(tmp_path: Path) -> None:
    writer = written(tmp_path)
    before = (tmp_path / LEDGER_NAME).read_bytes()
    for write in (
        lambda: writer.recorded(0, "valid", RECORD),  # ended already
        lambda: writer.proposed(7, {"radius": 1.0}, {}),  # not the next trial
        lambda: writer.selected(9, {"study": "s", "trial": 0, "values": {}}),
        lambda: writer.recorded(1, "feasible", RECORD),
        lambda: writer.proposed(3, {"radius": float("nan")}, {}),  # no JSON
    ):
        with pytest.raises((OptimizationError, ValueError)):
            write()
        assert writer.writable  # refused before anything was written
    assert (tmp_path / LEDGER_NAME).read_bytes() == before
    writer.exhaust()
    with pytest.raises(OptimizationError, match="after the strategy was exhausted"):
        writer.proposed(3, {"radius": 1.0}, {})
    writer.close()
    assert read_ledger(tmp_path, STUDY, STRATEGY).exhausted


def test_after_a_write_fails_nothing_more_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    from k4opt.optimization import _ledger

    writer = written(tmp_path)
    write = os.write

    def full(descriptor: int, data: Any) -> int:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(_ledger.os, "write", full)
    with pytest.raises(OptimizationError, match="No space left on device"):
        writer.error(1, "stopped the study")
    monkeypatch.setattr(_ledger.os, "write", write)
    assert not writer.writable
    with pytest.raises(OptimizationError, match="after a write that did not complete \\(No space"):
        writer.error(1, "stopped the study")
    writer.close()
    assert read_ledger(tmp_path, STUDY, STRATEGY).entries[1].running  # settled by the next session


@pytest.mark.parametrize("where", ["synced", "half written"])
def test_after_an_interrupted_write_nothing_more_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    """Ctrl-C or SIGTERM as a line is written: as it is synced (the line is on disk), or after
    half of it was written. Whether it reached the disk is not known, so the writer writes
    nothing more, not even the endings of the trials still running; what is on disk reads back,
    and the next session goes on from it."""
    import os

    from k4opt.optimization import _ledger

    writer = written(tmp_path)  # trial 1 runs
    writer.proposed(3, {"radius": 600.0}, {"point": 3})  # and trial 3
    write, sync = os.write, os.fsync

    def synced(descriptor: int) -> None:
        sync(descriptor)
        raise KeyboardInterrupt("signal 15")  # as the handler raises once the sync returns

    def half(descriptor: int, data: Any) -> int:
        write(descriptor, bytes(data)[: len(data) // 2])
        raise KeyboardInterrupt("signal 15")

    with monkeypatch.context() as patch:
        if where == "synced":
            patch.setattr(_ledger.os, "fsync", synced)
        else:
            patch.setattr(_ledger.os, "write", half)
        with pytest.raises(KeyboardInterrupt):
            writer.recorded(1, "valid", RECORD)
    assert not writer.writable
    with pytest.raises(OptimizationError, match="after a write that did not complete"):
        writer.error(3, "stopped the study")  # an ending of a trial still running
    writer.close()
    on_disk = where == "synced"
    ledger = read_ledger(tmp_path, STUDY, STRATEGY)
    assert ledger.entries[1].running is not on_disk and ledger.entries[3].running
    reopened, cut = LedgerWriter.open(tmp_path, STUDY, STRATEGY)
    assert cut is not on_disk  # the half line removed
    reopened.session("2026-11-20T10:00:00+00:00")
    reopened.error(3, "stopped the study")
    reopened.close()
    assert [event["seq"] for event in events(tmp_path)] == list(range(len(events(tmp_path))))
    assert not read_ledger(tmp_path, STUDY, STRATEGY).entries[3].running


def test_a_new_ledger_is_never_made_over_another(tmp_path: Path) -> None:
    written(tmp_path).close()
    before = (tmp_path / LEDGER_NAME).read_bytes()
    with pytest.raises(OptimizationError, match="cannot create"):
        LedgerWriter.create(tmp_path, STUDY, STRATEGY, states=False)
    assert (tmp_path / LEDGER_NAME).read_bytes() == before


# --- the ledger of a strategy that keeps a state of its own ------------------------------------

STATE_A, STATE_B = "b" * 64, "c" * 64  # the SHA-256 of two states the strategy committed


def stateful(directory: Path) -> LedgerWriter:
    """The ledger of a strategy that keeps a state: two decisions, each with the state that made
    it, the state it had once told of the first, and its search ended."""
    writer = LedgerWriter.create(directory, STUDY, STRATEGY, states=True)
    writer.session("2026-12-03T10:00:00+00:00")
    writer.proposed(0, {"radius": 300.0}, {}, STATE_A)
    writer.state(STATE_B)  # told it was kept
    writer.malformed(1, {"radius": 900.0}, {}, "outside the range", STATE_B)
    writer.recorded(0, "valid", RECORD)
    writer.exhaust(STATE_A)
    return writer


def test_a_ledger_commits_the_state_of_a_strategy_that_keeps_one(tmp_path: Path) -> None:
    writer = stateful(tmp_path)
    assert writer.committed == (6, STATE_A)
    writer.state(STATE_B)
    writer.close()
    ledger = read_ledger(tmp_path, STUDY, STRATEGY)
    assert ledger == writer.ledger
    assert ledger.states and ledger.exhausted and ledger.committed == (7, STATE_B)
    assert events(tmp_path)[0]["states"] is True
    assert [e["observed"] for e in events(tmp_path) if e["event"] == "state"] == [3, 7]
    assert [(e["event"], e.get("state")) for e in events(tmp_path)[2:]] == [
        ("proposed", STATE_A),
        ("state", STATE_B),
        ("malformed", STATE_B),
        ("recorded", None),  # an ending is no decision: the strategy commits after it is told
        ("exhausted", STATE_A),
        ("state", STATE_B),
    ]


def test_a_stateful_ledger_before_its_first_decision_has_nothing_committed(
    tmp_path: Path,
) -> None:
    """Interrupted before its strategy decided anything: a ledger that says its strategy keeps a
    state, but committed none yet, which is not the ledger of a strategy that keeps none."""
    writer = LedgerWriter.create(tmp_path, STUDY, STRATEGY, states=True)
    writer.session("2026-12-03T10:00:00+00:00")
    writer.close()
    ledger = read_ledger(tmp_path, STUDY, STRATEGY)
    assert ledger.states and ledger.committed is None and not ledger.entries


STATES_BROKEN = {
    "no states in the head": (_edit(0, states=None), "does not say whether the strategy keeps"),
    "a decision without its state": (_edit(2, state=None), "None names no state"),
    "a state that is no SHA-256": (_edit(3, state="short"), "'short' names no state"),
    "a state of a strategy that keeps none": (
        _edit(0, states=False),
        "names a state, but the study's strategy keeps none",
    ),
    "a state that took less than the one before": (
        _edit(3, observed=1),
        "took the events before 1, but the state before it took those before 2",
    ),
    "a state that took events still to come": (_edit(3, observed=9), "and this is event 3"),
    "a decision without the key": (
        lambda lines: lines[2].pop("state"),
        "is no event of a study's ledger",
    ),
}


@pytest.mark.parametrize("case", sorted(STATES_BROKEN))
def test_a_stateful_ledger_that_does_not_hold_up_is_refused(tmp_path: Path, case: str) -> None:
    stateful(tmp_path).close()
    change, message = STATES_BROKEN[case]
    lines = events(tmp_path)
    change(lines)
    rewrite(tmp_path, lines)
    with pytest.raises(OptimizationError, match=message):
        read_ledger(tmp_path, STUDY, STRATEGY)


def test_a_state_event_is_refused_in_the_ledger_of_a_strategy_that_keeps_none(
    tmp_path: Path,
) -> None:
    writer = written(tmp_path)
    before = (tmp_path / LEDGER_NAME).read_bytes()
    for write in (
        lambda: writer.state(STATE_A),
        lambda: writer.proposed(3, {"radius": 1.0}, {}, STATE_A),
        lambda: writer.exhaust(STATE_A),
    ):
        with pytest.raises(OptimizationError, match="keeps none"):
            write()
        assert writer.writable
    assert (tmp_path / LEDGER_NAME).read_bytes() == before
    (tmp_path / "s").mkdir()
    stated = LedgerWriter.create(tmp_path / "s", STUDY, STRATEGY, states=True)
    stated.session("2026-12-03T10:00:00+00:00")
    with pytest.raises(OptimizationError, match="names no state"):
        stated.proposed(0, {"radius": 1.0}, {})  # a decision of a stateful strategy names one
    stated.close()


def test_a_state_committed_as_a_resume_tells_the_strategy_took_the_events_before_its_own(
    tmp_path: Path,
) -> None:
    """A resume tells the strategy the events after its last state one at a time, and commits
    each: such a state took the events before ``observed``, not every event before its line."""
    writer = stateful(tmp_path)  # committed: (6, STATE_A), at the decision that it is exhausted
    writer.session("2026-12-04T10:00:00+00:00")
    writer.state(STATE_B, observed=6)  # took nothing new: as before
    writer.state(STATE_A, observed=8)  # took the session too: it is no observation
    writer.close()
    assert read_ledger(tmp_path, STUDY, STRATEGY).committed == (8, STATE_A)


def test_a_ledger_whose_entry_may_not_be_durable_is_synced_before_it_is_appended_to(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The session that made the ledger stopped as its entry in the study directory was synced
    (an I/O error): a later session syncs that entry before it appends anything, and appends
    nothing while it cannot."""
    import errno

    from k4opt.optimization import _ledger

    synced: list[Path] = []

    def broken(directory: Path) -> None:
        raise OSError(errno.EIO, "Input/output error")

    with monkeypatch.context() as patch:
        patch.setattr(_ledger, "sync_directory", broken)
        with pytest.raises(OptimizationError, match=r"cannot make .* durable: Input/output"):
            LedgerWriter.create(tmp_path, STUDY, STRATEGY, states=False)
        assert (tmp_path / LEDGER_NAME).is_file()  # its header was written
        before = (tmp_path / LEDGER_NAME).read_bytes()
        with pytest.raises(OptimizationError, match=r"cannot open .*: Input/output error"):
            LedgerWriter.open(tmp_path, STUDY, STRATEGY)
        assert (tmp_path / LEDGER_NAME).read_bytes() == before
    monkeypatch.setattr(_ledger, "sync_directory", synced.append)
    writer, _ = LedgerWriter.open(tmp_path, STUDY, STRATEGY)
    assert synced == [tmp_path]  # before anything is appended
    writer.session("2026-12-04T10:00:00+00:00")
    writer.close()
    assert read_ledger(tmp_path, STUDY, STRATEGY).sessions == ("2026-12-04T10:00:00+00:00",)
