"""What a person sees of a study while it runs: a line for each candidate, and a bar."""

from __future__ import annotations

import io
import re
from typing import Any, cast

import pytest

from k4opt.execution import Activity, StageCount
from k4opt.run.progress import (
    BAR_WIDTH,
    Progress,
    confirmed_of,
    gist,
    line_of,
    told_of,
    told_table,
    values_table,
)
from k4opt.run.results import Line
from k4opt.terminal import STEP_WIDTH

ANSI = re.compile(r"\x1b\[[0-9;]*m")


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def screen(text: str) -> list[str]:
    """The lines a terminal shows for ``text``, without colors: a cleared line is gone."""
    rows, row = [""], 0
    for token in re.split(r"(\r|\n|\x1b\[2K|\x1b\[1A)", ANSI.sub("", text)):
        if token == "\n":
            row += 1
            if row == len(rows):
                rows.append("")
        elif token == "\x1b[2K":
            rows[row] = ""
        elif token == "\x1b[1A":
            row = max(row - 1, 0)
        elif token != "\r":
            rows[row] += token
    return rows


def ended(number: int, outcome: str = "complete", **more: Any) -> Line:
    value = {"value": 1 / 3, "uncertainty": 0.01234}
    run = {"measurement": "m", "metrics": {"a": {"unit": "mm", "values": [value]}}}
    line = {"candidate": number, "values": {"x": "5 mm"}, "outcome": outcome, "why": ""}
    return cast(Line, {**line, "measured": {"m": run} if outcome == "complete" else {}, **more})


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def progress(
    candidates: int, clock: Clock, out: io.StringIO | None = None, *, color: bool = False
) -> Progress:
    out = out if out is not None else Terminal()
    return Progress(candidates, out, out, bar=True, color=color, interval=3600, clock=clock)


def test_the_first_of_several_values_are_shown_after_the_single_ones() -> None:
    line = ended(1)
    found = line["measured"]["m"]["metrics"]["a"]
    found["values"] = [found["values"][0] | {"at": {"energy": f"{e} GeV"}} for e in range(1, 10)]
    shown = line_of(line)
    assert shown.startswith("candidate 1:  complete      x=5 mm  m.a[energy=1 GeV]=0.333 ± 0.012")
    assert shown.endswith("m.a[energy=4 GeV]=0.333 ± 0.012 mm  5 more values")
    line["measured"]["n"] = ended(1)["measured"]["m"] | {"measurement": "n"}
    assert "x=5 mm  n.a=0.333 ± 0.012 mm  m.a[energy=1 GeV]=" in line_of(line)


def test_a_table_has_a_row_for_each_candidate_and_a_column_for_few_points() -> None:
    lines = [ended(n, values={"x": f"{n} mm"}) for n in range(1, 4)] + [ended(4, "failed")]
    lines[1]["measured"]["m"]["metrics"]["b"] = {
        "unit": "GeV",
        "values": [
            {"value": 2.0, "at": {"energy": "10 GeV"}},
            {"why": "too few", "at": {"energy": "20 GeV"}},
        ],
    }
    lines[2]["measured"]["m"]["metrics"]["c"] = {"unit": "1", "values": [{"value": 1}] * 5}
    table = values_table(lines)
    assert table["columns"] == [
        "candidate",
        "x",
        "outcome",
        "m.a",
        "m.b[energy=10 GeV]",
        "m.b[energy=20 GeV]",
        "m.c",
    ]
    assert table["rows"][1][4:] == [
        {"value": 2.0, "unit": "GeV"},
        {"why": "too few", "unit": "GeV"},
        None,
    ]
    assert table["rows"][2][-1] == {"values": 5}
    told = told_table(table, "results.csv", most=3)
    assert told[0].startswith("candidate  x     outcome   m.a               m.b[energy=10 GeV]")
    assert " ".join(told[2].split()) == "2 2 mm complete 0.333 ± 0.012 mm 2 GeV -"
    assert told[3].endswith("5 values") and len(told) == 5
    assert told[-1] == "and 1 more; results.csv has all"


def test_a_candidate_measured_at_some_points_only_keeps_the_columns_of_the_points() -> None:
    lines = [ended(n, values={"k": n}) for n in range(1, 4)]
    for line in lines:
        found = line["measured"]["m"]["metrics"]["a"]
        found["values"] = [{"value": 1.0, "at": {"energy": f"{e} GeV"}} for e in (1, 2)]
    del lines[1]["measured"]["m"]["metrics"]["a"]["values"][1]  # failed at 2 GeV
    table = values_table(lines)
    assert table["columns"] == ["candidate", "k", "m.a[energy=1 GeV]", "m.a[energy=2 GeV]"]
    assert table["rows"][1][2:] == [{"value": 1.0, "unit": "mm"}, None]
    lines[0]["measured"]["m"]["metrics"]["a"]["values"] *= 2  # two values at each point
    assert told_table(values_table(lines), "results.csv")[2].endswith("  1 value")


def test_objectives_come_first_and_a_value_that_is_missing_is_left_out() -> None:
    objective = {"name": "n.b at energy: 1 GeV", "unit": "1", "value": 7.0}
    line = ended(1, objectives=[objective])
    found = line["measured"]["m"]["metrics"]
    found["c"] = {"unit": "1", "values": [{"why": "too few"}]}
    assert line_of(line).endswith("x=5 mm  n.b[energy=1 GeV]=7  m.a=0.333 ± 0.012 mm")


def test_an_objective_at_one_point_of_a_metric_is_shown_once_and_named_as_the_others() -> None:
    at = {"energy": "1 GeV"}
    objective = {"name": "m.a at energy: 1 GeV", "unit": "1", "value": 1.0, "metric": "m.a"}
    line = ended(1, objectives=[objective | {"at": at}])
    found = line["measured"]["m"]["metrics"]["a"]
    found["values"] = [{"value": 1.0, "at": {"energy": f"{e} GeV"}} for e in (1, 2)]
    assert line_of(line).endswith("m.a[energy=1 GeV]=1  m.a[energy=2 GeV]=1 mm")
    found["values"] = [{"value": 1.0, "at": {"energy": f"{e} GeV"}} for e in range(1, 6)]
    assert line_of(line).endswith("m.a[energy=4 GeV]=1 mm  1 more value")


def test_a_candidate_is_one_line() -> None:
    failed = ended(12, "failed", why="ddsim exited with status 1", directory="candidates/000012")
    assert line_of(ended(1)) == "candidate 1:  complete      x=5 mm  m.a=0.333 ± 0.012 mm"
    assert line_of(failed) == (
        "candidate 12:  failed        x=5 mm  ddsim exited with status 1  candidates/000012"
    )
    for line in (ended(1), failed, ended(2, "invalid", why="no")):
        colored = line_of(line, color=True)
        assert colored != line_of(line) and ANSI.sub("", colored) == line_of(line)


def test_a_metric_that_is_objective_and_constraint_is_said_once_again_at_its_point() -> None:
    value = {"name": "hits.count at energy: 1 GeV, theta: 90 deg", "unit": "1", "value": 1.0}
    limit = value | {"sigmas": -0.5, "goal": "max 2"}
    line = {
        "candidate": 3,
        "values": {},
        "outcome": "complete",
        "objectives": [value],
        "limits": [limit, value | {"name": "hits.mean", "sigmas": None, "goal": "min 0"}],
    }
    # named as a progress line names a value at a point
    count = "hits.count[energy=1 GeV, theta=90 deg]=1"
    assert confirmed_of(cast(Line, line)) == (
        f"candidate 3  {count}, 0.5 σ within max 2  hits.mean=1"
    )
    assert told_of(cast(Line, line)) == f"candidate 3  {count}"


@pytest.mark.parametrize(
    ("value", "uncertainty", "shown"),
    [
        (369.5628, 0.78908, "369.56 ± 0.79"),
        (1234.5, 123.0, "1234 ± 123"),
        (0.25, None, "0.25"),
        (498.78582, 0, "498.786"),
        (2.5e-9, 1.2e-10, "2.5e-09 ± 1.2e-10"),
    ],
)
def test_a_number_has_the_digits_its_uncertainty_supports(
    value: float, uncertainty: float | None, shown: str
) -> None:
    found = {"unit": "1", "values": [{"value": value, "uncertainty": uncertainty}]}
    run = {"measurement": "m", "metrics": {"a": found}}
    assert line_of(ended(1, measured={"m": run})).endswith(f"  m.a={shown}")


@pytest.mark.parametrize(
    ("message", "line"),
    [
        ("", ""),
        (
            "ddsim exited with status 1:\n"
            "Info: reading\nError in <TGeoBBox>: Invalid dimensions dX=-0.31\nCompact INFO +++ x\n",
            "ddsim exited with status 1: Error in <TGeoBBox>: Invalid dimensions dX=-0.31",
        ),
        ("k4run failed:\n  File x\nKeyError: 'a'\n\n", "k4run failed: KeyError: 'a'"),
        ("it failed:\none\ntwo\n", "it failed: two"),
        ("it failed:\nerror " + "x" * 400, "it failed: error " + "x" * 193 + "…"),
    ],
)
def test_a_message_of_several_lines_is_one_line_with_its_error(message: str, line: str) -> None:
    assert gist(message) == line


def test_without_a_terminal_only_lines_are_printed() -> None:
    out, err = io.StringIO(), io.StringIO()
    with Progress(2, out, err, bar=False, color=False) as shown:
        shown.warning("careful")
        shown.status("opening the study")
        shown.candidate(ended(1))
    assert out.getvalue() == line_of(ended(1)) + "\n"
    assert err.getvalue() == "k4opt: warning: careful\n"


def test_nothing_of_a_study_moves_the_cursor() -> None:
    esc = "\x1b[2J\nfake"  # clears the screen and starts a line, were it printed as it is
    out = io.StringIO()
    with Progress(2, out, out, bar=False, color=False) as shown:
        shown.candidate(ended(1, values={f"x{esc}": f"c{esc}"}))
        shown.candidate(ended(2, "failed", why=f"ddsim{esc}"))
        shown.warning(f"careful{esc}")
    assert "\x1b" not in out.getvalue() and len(out.getvalue().splitlines()) == 3


def test_the_time_left_follows_the_candidates_that_ended() -> None:
    clock = Clock()
    shown = progress(10, clock)
    assert "0%  0/10 candidates  0:00 elapsed  --:-- left" in shown.line(140)
    for clock.now in (100.0, 160.0, 240.0):
        shown.candidate(ended(1))
    assert "30%  3/10 candidates  4:00 elapsed  ~9:20 left  1:20/candidate" in shown.line(140)
    clock.now = 260.0  # it counts down between them
    assert "~9:00 left" in shown.line(140)
    clock.now = 900.0
    for _ in range(7):
        assert "100%" not in shown.line(140)
        shown.candidate(ended(1))
    assert "100%  10/10 candidates" in shown.line(140)


def test_the_bar_fits_the_terminal() -> None:
    clock = Clock()
    shown = progress(30, clock, color=True)
    for outcome in ("complete", "complete", "invalid", "failed", "inconclusive"):
        clock.now += 299.0
        shown.candidate(ended(1, outcome))
        for columns in range(10, 200):
            assert len(ANSI.sub("", shown.line(columns))) <= columns - 1
        assert len(ANSI.sub("", shown.line(150)).split()[1]) == BAR_WIDTH


def test_what_jobs_wait_for_is_said_once() -> None:
    out = io.StringIO()
    shown = Progress(5, out, out, bar=False, color=False)
    for waits in (("licenses",), (), ("licenses", "limit"), ("licenses",)):
        shown.activity(Activity(1, 2, 4, waits=waits))
    assert out.getvalue().splitlines() == ["k4opt: warning: licenses", "k4opt: warning: limit"]


def test_what_is_waited_for_and_what_runs_stand_under_the_bar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("COLUMNS", "200")
    clock, out = Clock(), Terminal()
    with progress(1, clock, out) as shown:
        shown.status("opening the study: its problem, its geometry")
        clock.now = 4.0
        shown.status("checking where jobs run: job 1.0, queued 0:00")
        clock.now = 30.0
        shown.status("checking where jobs run: job 1.0, running 3:30")
        assert screen(out.getvalue())[-1] == (
            "  … checking where jobs run  job 1.0, running 3:30  0:26"
        )
        clock.now = 250.0
        stages = (
            StageCount("geometry", 1, 1),
            StageCount("simulation", 0, 9, running=8, queued=1),
        )
        shown.activity(Activity(1, 9, 100, {"queued": 1, "running": 8, "held": 0}, stages))
        drawn = screen(out.getvalue())
        assert drawn[:2] == [
            "  ✔ " + "opening the study".ljust(STEP_WIDTH) + " 4 s",
            "  ✔ " + "checking where jobs run".ljust(STEP_WIDTH) + " 4:06",
        ]
        assert "0/1 candidate" in drawn[2] and "jobs: 1 queued, 8 running" in drawn[2]
        assert drawn[3] == "  geometry 1/1 · simulation 0/9 (8 running, 1 queued)"


def test_the_bar_is_left_marked_when_the_study_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COLUMNS", "150")
    out = Terminal()
    with progress(2, Clock(), out, color=True) as shown:
        shown.warning("careful")
        shown.candidate(ended(1))
        shown.candidate(ended(2, "failed", why="no"))
    lines = screen(out.getvalue())
    assert lines[0] == "  ! careful"
    assert lines[1].startswith("candidate 1:") and lines[2].startswith("candidate 2:")
    assert lines[3].startswith("✔ ━━━") and "100%  2/2 candidates" in lines[3]
    assert "1 complete  1 failed" in lines[3] and lines[4] == ""
    out = Terminal()
    shown = progress(2, Clock(), out).__enter__()
    shown.candidate(ended(1))
    shown.__exit__(KeyboardInterrupt, KeyboardInterrupt(), None)
    assert screen(out.getvalue())[-2].startswith("✘ ━━━")
