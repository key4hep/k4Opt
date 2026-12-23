"""What ``k4opt optimize`` prints: a line per trial, the study, and a progress bar on a terminal."""

from __future__ import annotations

import io
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from k4opt.cli import main
from k4opt.execution import Activity
from k4opt.frozen import FrozenMap, freeze
from k4opt.optimization import StudyResults, TrialResult
from k4opt.optimization._render import BAR_WIDTH, Progress, gist, trial_line
from k4opt.optimization._show import _summary, render_results, render_trial
from k4opt.problem.plan import Kind, TaskId
from k4opt.record import Assessment, Limit, ObjectiveValue, RecordedTask
from k4opt.software.readiness import Check, Requirement
from k4opt.terminal import STEP_WIDTH, Steps, Style
from tests.support.evaluators import TRADE_OFF
from tests.support.studies import after_outline, recorded_parts, write_study
from tests.unit.optimization.conftest import RADIUS, problem_document

ANSI = re.compile(r"\x1b\[[0-9;]*m")


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def screen(text: str) -> list[str]:
    """The lines a terminal shows for ``text``: a cleared line is gone (also one the cursor went
    up to), colors are left out."""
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


def assessed(feasible: bool | None, **values: float) -> Assessment:
    """The assessment of a valid trial with ``values`` by metric of ``test.trade_off``."""
    objectives = tuple(
        ObjectiveValue("test.trade_off", "analysis", metric, "minimize", value)
        for metric, value in values.items()
    )
    return Assessment(objectives, (), feasible)


def trial(
    number: int, status: str = "valid", *, feasible: bool | None = True, **fields: Any
) -> TrialResult:
    if status == "valid":
        fields = {"assessment": assessed(feasible, a=1 / 3), **fields}
    return TrialResult(number, status, {"x": 498.78582224598927}, **fields)


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def progress(
    trials: int, clock: Clock, out: io.StringIO | None = None, *, color: bool = False
) -> Progress:
    out = out if out is not None else Terminal()
    return Progress(trials, out, out, bar=True, color=color, interval=3600, clock=clock)


@pytest.mark.parametrize("more", ["", "\nTo go on, run:\nk4opt auth setup"], ids=["line", "block"])
def test_a_warning_while_a_study_runs_is_not_drawn_over_by_the_bar(more: str) -> None:
    """It is said by a thread that knows of no bar, whose second line the cursor is on."""
    out = Terminal()
    shown = Progress(2, out, out, bar=True, color=False, interval=3600, clock=Clock())
    shown.status("opening the study: its problem")  # a second line below the bar
    assert shown._drawn == 2
    Steps(out).warn_amid(f"The study stops when your Kerberos ticket ends{more}")
    shown._draw()
    said = "\n".join(screen(out.getvalue()))
    assert "! The study stops when your Kerberos ticket ends" in said
    assert "k4opt auth setup" in said or not more


def test_a_trial_is_one_line_and_its_values_are_shown_to_6_significant_digits() -> None:
    assert trial_line(trial(0)) == (
        "trial 0:   valid    feasible    x=498.786  test.trade_off/analysis/a=0.333333"
    )
    failed = trial(12, "failed", record="r", message="ddsim exited with status 1")
    assert trial_line(failed) == (
        "trial 12:  failed   ddsim exited with status 1  trial-000012/summary.json"
    )
    recovered = trial(4, "rejected", recovered=True)
    assert trial_line(recovered) == "trial 4:   rejected   trial-000004  (recovered)"
    assert trial_line(trial(5, recovered=True)).endswith(
        "test.trade_off/analysis/a=0.333333  (recovered)"
    )
    for line in (trial(0), trial(1, feasible=False), failed, trial(3, "rejected"), recovered):
        colored = trial_line(line, color=True)
        assert colored != trial_line(line) and ANSI.sub("", colored) == trial_line(line)


def test_without_the_bar_only_the_lines_are_printed() -> None:
    out, err = io.StringIO(), io.StringIO()
    with Progress(2, out, err, bar=False, color=False) as shown:
        shown.warning("careful")
        shown.trial(trial(0))
    assert (out.getvalue(), err.getvalue()) == (
        trial_line(trial(0)) + "\n",
        "k4opt: warning: careful\n",
    )


def test_the_bar_shows_the_share_of_trials_that_ended_and_the_time() -> None:
    clock = Clock()
    shown = progress(30, clock)
    assert shown.line(140).split()[2:] == [
        "0%",
        "0/30",
        "trials",
        "0:00",
        "elapsed",
        "--:--",
        "left",
    ]
    clock.now = 312.0  # 12 s of setup and a trial of 300 s
    shown.trial(trial(0))
    line = shown.line(140)
    assert "  3%  1/30 trials  5:12 elapsed  ~2:30:48 left  5:12/trial  1 feasible" in line
    clock.now = 3600 + 312.0
    assert "1:05:12 elapsed" in shown.line(140)


def test_a_trial_takes_the_time_so_far_per_trial_ended_and_the_time_left_counts_down() -> None:
    clock = Clock()
    shown = progress(10, clock)
    for clock.now in (100.0, 160.0, 240.0):
        shown.trial(trial(0))
    assert shown.per_trial == 80.0
    assert shown.left == 7 * 80.0
    clock.now = 260.0  # 20 s since the last trial ended
    assert shown.left == 7 * 80.0 - 20 and "~9:00 left" in shown.line(140)
    clock.now = 900.0  # longer than all the rest should take: nothing left to count
    assert shown.left == 0.0
    for clock.now in (910.0, 980.0, 1050.0, 1120.0, 1190.0, 1260.0, 1330.0):
        shown.trial(trial(0))
    assert shown.left == 0.0 and " 100%  10/10 trials" in shown.line(140)


def test_trials_that_end_together_count_as_often_as_they_end() -> None:
    clock = Clock()
    shown = progress(20, clock)
    shown.activity(Activity(candidates=4, busy=8, capacity=8))
    for clock.now in (600.0, 601.0, 602.0, 603.0):  # four jobs, each trial 10 min
        shown.trial(trial(0))
    assert shown.per_trial == pytest.approx(150.75)
    assert shown.left == pytest.approx(16 * 150.75)  # 40 min, not 16 s apart each
    line = shown.line(160)
    assert "4 running  8/8 slots  2:30/trial" in line


def test_what_jobs_wait_for_is_said_once_each_also_in_a_log() -> None:
    out = io.StringIO()
    shown = Progress(5, out, out, bar=False, color=False, interval=3600, clock=Clock())
    licenses, limit = "jobs wait in the queue (Licenses)", "Slurm takes no more jobs for now"
    for waits in ((licenses,), (), (licenses, limit), (licenses,)):
        shown.activity(Activity(1, 2, 4, waits=waits))
    assert out.getvalue().splitlines() == [
        f"k4opt: warning: {licenses}",
        f"k4opt: warning: {limit}",
    ]


def test_with_one_job_the_bar_shows_no_running_trials_nor_slots() -> None:
    shown = progress(5, Clock())
    shown.activity(Activity(candidates=1, busy=1, capacity=1))
    assert "running" not in shown.line(200) and "slots" not in shown.line(200)


def test_running_trials_and_slots_give_way_to_the_times_but_not_to_the_rest() -> None:
    clock = Clock()
    shown = progress(30, clock)
    shown.activity(Activity(candidates=3, busy=4, capacity=4))
    clock.now = 100.0
    shown.trial(trial(0))
    assert ANSI.sub("", shown.line(120)).endswith("~48:20 left  3 running  4/4 slots")
    assert ANSI.sub("", shown.line(60)).endswith("~48:20 left  3 running")  # and no bar


def test_the_percentage_reaches_100_only_with_the_last_trial() -> None:
    clock = Clock()
    shown = progress(200, clock)
    for _ in range(199):
        shown.trial(trial(0))
    assert "  99%  199/200 trials" in shown.line(140)


def test_recovered_trials_are_printed_but_do_not_advance_the_bar() -> None:
    clock, out = Clock(), Terminal()
    with progress(3, clock, out) as shown:
        clock.now = 5.0
        shown.trial(trial(7, "rejected", recovered=True))
        clock.now = 65.0
        shown.trial(trial(8))
    assert shown.ended == 1 and shown.per_trial == 65.0 and "1/3 trials" in shown.line(140)
    assert screen(out.getvalue())[0] == "trial 7:   rejected   trial-000007  (recovered)"


def test_the_bar_fits_the_terminal_and_keeps_its_width_as_parts_come_and_go() -> None:
    clock = Clock()
    shown = progress(30, clock, color=True)
    widths = set()
    for status in ("valid", "valid", "invalid", "failed", "rejected", "error"):
        clock.now += 299.0
        shown.trial(trial(0, status, feasible=status == "valid" and clock.now < 500))
        for columns in range(10, 200):
            assert len(ANSI.sub("", shown.line(columns))) <= columns - 1
        line = ANSI.sub("", shown.line(120))
        widths.add(len(line.split()[1]))
    assert widths == {BAR_WIDTH}
    narrow = ANSI.sub("", shown.line(40)).split()
    assert narrow[1:] == ["20%", "6/30", "trials", "~1:59:36", "left"]  # no room for a bar


def test_what_is_waited_for_is_one_line_under_the_bar_then_done_above_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # each step said where it is, how far it got and for how long, redrawn in place; done once
    # the next starts or the work does; the jobs, by state, once they run
    from k4opt.execution import Activity, StageCount

    monkeypatch.setenv("COLUMNS", "200")
    clock, out = Clock(), Terminal()
    with Progress(
        1, out, out, bar=True, color=False, interval=3600, clock=clock,
        noun=("candidate", "candidates"),
    ) as shown:  # fmt: skip
        shown.status("opening the study: its problem, its geometry")
        clock.now = 4.0
        shown.status("checking where jobs run: job 1.0, queued 0:00")
        clock.now = 30.0
        shown.status("checking where jobs run: job 1.0, running 3:30")
        assert screen(out.getvalue())[-1] == (
            "  … checking where jobs run  job 1.0, running 3:30  0:26"
        )
        clock.now = 250.0
        jobs = {"queued": 1, "running": 8, "held": 0}
        stage = StageCount("simulation", 0, 9, running=8, queued=1)
        shown.activity(Activity(1, 9, 100, jobs, (stage,)))
        drawn = screen(out.getvalue())
        assert drawn[:2] == [
            "  ✔ " + "opening the study".ljust(STEP_WIDTH) + " 4 s",
            "  ✔ " + "checking where jobs run".ljust(STEP_WIDTH) + " 4:06",
        ]
        assert "0/1 candidate" in drawn[2] and "jobs: 1 queued, 8 running" in drawn[2]
        assert drawn[3] == "  simulation 0/9 (8 running, 1 queued)"
        shown.finished()
    assert "100%  1/1 candidate" in screen(out.getvalue())[2]


def test_the_bar_is_left_marked_when_the_study_ends_and_lines_go_above_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("COLUMNS", "150")
    clock, out = Clock(), Terminal()
    with progress(2, clock, out, color=True) as shown:
        shown.warning("careful")
        shown.trial(trial(0))
        shown.trial(trial(1, "failed", message="no"))
    lines = screen(out.getvalue())
    assert lines[0] == "  ! careful"
    assert lines[1].startswith("trial 0:") and lines[2].startswith("trial 1:")
    assert lines[3].startswith("✔ ━━━") and "100%  2/2 trials" in lines[3]
    assert "left" not in lines[3] and "1 feasible  1 failed" in lines[3] and lines[4] == ""

    out = Terminal()

    def interrupted() -> None:
        with progress(2, clock, out) as shown:
            shown.trial(trial(0))
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        interrupted()
    last = screen(out.getvalue())[-2]
    assert last.startswith("✘ ━━━━━━━━━━━━━━━━━━━━─") and "50%  1/2 trials" in last


def test_a_study_that_stops_before_a_trial_ended_leaves_no_bar() -> None:
    clock, out = Clock(), Terminal()

    def stopped(recovered: bool) -> None:
        with progress(30, clock, out) as shown:
            if recovered:
                shown.trial(trial(3, "rejected", recovered=True))
            raise KeyboardInterrupt

    for recovered in (False, True):
        with pytest.raises(KeyboardInterrupt):
            stopped(recovered)
    assert "0/30 trials" in out.getvalue()  # drawn while it ran
    assert screen(out.getvalue()) == ["trial 3:   rejected   trial-000003  (recovered)", ""]


def test_on_a_terminal_the_command_draws_the_bar_and_colors_the_output(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("optuna")
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setenv("COLUMNS", "150")
    monkeypatch.delenv("NO_COLOR", raising=False)
    problem = write_problem()

    def optimize(output: str) -> tuple[int, str]:
        out = Terminal()
        study = write_study(problem, seed=1)
        argv = [
            "optimize",
            str(study),
            "--evaluator",
            f"test.trade_off={TRADE_OFF}",
            "--trials",
            "2",
        ]
        code = main([*argv, "--output", str(tmp_path / output)], stdout=out, stderr=io.StringIO())
        return code, out.getvalue()

    code, text = optimize("color")
    assert code == 0 and "\x1b[32mvalid" in text
    lines = after_outline(screen(text))
    assert [line.split()[:2] for line in lines[:2]] == [["trial", "0:"], ["trial", "1:"]]
    assert lines[2].startswith("✔ ") and "100%  2/2 trials" in lines[2]
    assert lines[3].startswith("  geometry 2/2 · ")  # how far each kind of task got
    assert lines[4].startswith("study:    trade-")

    out, err = Terminal(), io.StringIO()  # a study that cannot start: its error, and no bar
    study = write_study(problem, seed=1)
    argv = ["optimize", str(study), "--evaluator", f"test.trade_off={TRADE_OFF}", "--trials", "2"]
    argv += ["--resume"]
    code = main([*argv, "--output", str(tmp_path / "none")], stdout=out, stderr=err)
    assert code == 1 and "no study to resume" in err.getvalue()
    assert not any(screen(out.getvalue()))  # nothing left of the bar

    monkeypatch.setenv("NO_COLOR", "1")
    code, text = optimize("plain")
    assert code == 0 and not ANSI.search(text) and "\r\x1b[2K" in text

    monkeypatch.setenv("TERM", "dumb")
    code, text = optimize("dumb")
    assert code == 0 and "\x1b" not in text and "\r" not in text
    assert len(after_outline(text.splitlines())) == 5  # two trials, then the study in three


@pytest.mark.parametrize(
    ("message", "line"),
    [
        ("stopped", "stopped"),
        ("", ""),
        # what went wrong, then the end of a log: the line of it that names the error
        (
            "ddsim exited with status 1 (logs in a/b):\n"
            "Info: reading\nError in <TGeoBBox>: Invalid dimensions dX=-0.31\nCompact INFO +++ x\n",
            "ddsim exited with status 1 (logs in a/b): "
            "Error in <TGeoBBox>: Invalid dimensions dX=-0.31",
        ),
        ("k4run failed:\n  File x\nKeyError: 'a'\n\n", "k4run failed: KeyError: 'a'"),
        ("it failed:\none\ntwo\n", "it failed: two"),
        ("it failed:\nerror " + "x" * 400, "it failed: error " + "x" * 193 + "…"),
    ],
)
def test_a_message_of_several_lines_is_one_line_with_its_error(message: str, line: str) -> None:
    assert gist(message) == line


def test_a_running_study_cannot_send_the_terminal_a_control_sequence() -> None:
    esc = "\x1b[2J\nfake"  # clears the screen and starts a line, were it printed as it is
    out, err = io.StringIO(), io.StringIO()
    with Progress(3, out, err, bar=False, color=False) as shown:
        candidate = {f"x{esc}": f"c{esc}"}
        shown.trial(
            TrialResult(0, "valid", candidate, assessment=assessed(True, **{f"a{esc}": 1.0}))
        )
        shown.trial(trial(1, "failed", record="r", message=f"ddsim{esc}"))
        shown.trial(TrialResult(2, "rejected", {}, message=f"stopped{esc}"))
        shown.warning(f"trial 1: careful{esc}")
    lines = out.getvalue().splitlines()
    assert "\x1b" not in out.getvalue() + err.getvalue() and len(lines) == 3
    assert "".join(lines).count("\\x1b[2J\\nfake") == 3
    assert "".join(lines).count("\\x1b[2J fake") == 2  # a message of several lines, in one
    assert err.getvalue() == "k4opt: warning: trial 1: careful\\x1b[2J\\nfake\n"


def test_a_study_read_back_cannot_send_the_terminal_a_control_sequence() -> None:
    esc = "\x1b[2J"  # clears the screen, were it printed as it is
    evaluator = "test.trade_off"  # an evaluator name holds no control character
    spec, parts = recorded_parts(
        problem_document(
            objectives=[("analysis", f"a{esc}", "minimize")],
            constraints=[{"stage": "analysis", "metric": f"a{esc}", "max": 1, "unit": f"mm{esc}"}],
            parameter={
                "targets": {"geometry": "Study_radius"},
                "type": "categorical",
                "choices": [f"x{esc}"],
            },
        )
    )
    measured = (ObjectiveValue(evaluator, "analysis", f"a{esc}", "minimize", 1.0, f"mm{esc}"),)
    limit = Limit(evaluator, "analysis", f"a{esc}", "max", 1, f"mm{esc}", 1.0, None, 0.0, True)
    stage = RecordedTask(TaskId(Kind.STAGE, f"simulation{esc}"), "done", True, elapsed_seconds=1.0)
    trial = TrialResult(
        0,
        "valid",
        {RADIUS: f"x{esc}"},
        Assessment(measured, (limit,), True),
        record=f"id{esc}",
        sha256="0" * 64,
        message=f"note{esc}",
        elapsed_seconds=1.0,
        tasks={stage.label: stage},
    )
    metric = FrozenMap({"stage": "analysis", "metric": f"a{esc}", "unit": f"mm{esc}"})
    document = FrozenMap(
        {
            **{key: freeze(value, key, ValueError) for key, value in parts.items()},
            # a strategy is one k4opt runs, so its name holds none (study.json is refused)
            "strategy": FrozenMap({"name": "optuna"}),
            "implementations": FrozenMap({evaluator: FrozenMap({"metrics": (metric,)})}),
        }
    )
    study = StudyResults(
        f"name{esc}", f"id{esc}", f"now{esc}", spec, document, (trial,), (0,), Path(f"dir{esc}")
    )
    out = io.StringIO()
    render_results(study, out)
    render_trial(study, trial, out)
    shown = out.getvalue()
    assert "\x1b" not in shown
    assert shown.count("\\x1b[2J") >= 12  # each shown escaped instead


def test_what_a_rerun_needs_is_counted_by_kind_and_what_is_lost_listed() -> None:
    def need(kind: Any, label: str, state: Any) -> Requirement:
        return Requirement(
            f"{kind}:{label}", kind, label, "sha256 0", checks=(Check("now", state, "a stat"),)
        )

    lost = need("input", "libgone.so", "gone")
    needs = (need("base", "Key4hep", "available"), need("input", "libGL.so.1", "available"), lost)
    lines = _summary(needs, Style(False))
    assert lines[0] == "3: 1 base, 2 input (each listed with --needs)"
    assert lines[1].startswith("input       libgone.so: sha256 0; gone: a stat")
    assert not any("libGL" in line for line in lines)


def test_under_the_bar_each_kind_of_task_says_how_far_it_got() -> None:
    # 0/6 trials for hours, while geometries and simulations ran and waited, looked stuck
    from k4opt.execution import StageCount

    out = Terminal()
    shown = progress(6, Clock(), out)
    assert shown.stage_line(200) == ""  # nothing taken yet: no second line
    stages = (
        StageCount("geometry", 6, 6),
        StageCount("simulation", 12, 48, running=18, queued=18),
        StageCount("calo.layer_energies", 4, 48, running=2),
        StageCount("calo.energy_resolution", 0, 6),
    )
    shown.activity(Activity(6, 20, 100, {"queued": 18, "running": 20, "held": 0}, stages))
    assert shown.stage_line(200) == (
        "  geometry 6/6 · simulation 12/48 (18 running, 18 queued) · "
        "calo.layer_energies 4/48 (2 running) · calo.energy_resolution 0/6"
    )
    assert "jobs: 18 queued, 20 running" in shown.line(200)
    assert shown.stage_line(80) == "  geometry 6/6 · simulation 12/48 (18 running, 18 queued) · …"
    # drawn as two lines, both cleared before a line is printed above them
    with shown:
        shown.trial(trial(0))
    drawn = out.getvalue()
    assert "\n  geometry 6/6" in drawn and "\x1b[1A\x1b[2K" in drawn
    *_, bar, under, last = screen(drawn)
    assert bar.startswith("✔ ") and under.startswith("  geometry 6/6 · ") and last == ""
    assert ANSI.sub("", shown.stage_line(200)) == shown.stage_line(200)  # plain without color
    colored = progress(6, Clock(), color=True)
    colored.activity(Activity(6, 0, 100, None, stages))
    assert ANSI.sub("", colored.stage_line(200)) == shown.stage_line(200)
