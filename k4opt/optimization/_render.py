"""Human-readable output of a study: a line per trial as it ends, and the study at the end.

On an interactive terminal the lines are colored and a progress bar of the trials stays on the
last line, redrawn while the study runs; piped or written to a file, each trial is one plain
line, fit for a log. A parameter value is shown to 6 significant digits; its record holds all of
them. A trial a resume recovered is marked ``(recovered)``. What comes from the study or its
evaluators (names, values, paths, messages and warnings) is printed with its control characters
escaped, so that it cannot move the cursor or break a line of the log.
"""

from __future__ import annotations

import re
import threading
import time
from collections import Counter
from collections.abc import Callable, Mapping
from types import TracebackType
from typing import Any, TextIO

from k4opt.execution import Activity, StageCount
from k4opt.optimization._results import OUTCOMES, StudyResults, TrialResult
from k4opt.optimization._scope import limit_names
from k4opt.optimization._study import trial_directory
from k4opt.record import SUMMARY_NAME
from k4opt.terminal import Style, printable, shorten, step_done, width
from k4opt.workspace import as_given

BAR_WIDTH = 40
MIN_BAR_WIDTH = 20
BAR_PRIORITY = 5  # the parts above it are shown before the bar, the others where it leaves room
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


def _paint(style: Style, outcome: str, text: str) -> str:
    """``text`` in the color of a trial's status or feasibility."""
    if outcome in ("valid", "feasible"):
        return style.green(text)
    if outcome in ("invalid", "infeasible"):
        return style.yellow(text)
    return style.red(text)


def _value(value: Any) -> str:
    return f"{value:.6g}" if isinstance(value, float) else printable(value)


_TELLING = re.compile(r"\b\w*(?:error|exception|fatal)\b", re.IGNORECASE)


def gist(message: str) -> str:
    """A ``message`` of several lines (what went wrong, then the end of a program's log) in one:
    its first line, and the last of the others that names an error, or the last."""
    first, *rest = [line.strip() for line in message.splitlines() if line.strip()] or [""]
    if rest:
        telling = [line for line in rest if _TELLING.search(line)] or rest
        first = f"{first} {shorten(telling[-1], 200)}"
    return printable(first)


def trial_line(trial: TrialResult, *, color: bool = False) -> str:
    """One line for a trial: its status, and its candidate and objectives or what went wrong."""
    style = Style(color)
    head = f"trial {trial.number}:".ljust(11) + _paint(style, trial.status, f"{trial.status:<8} ")
    if trial.objectives is not None:
        outcome = trial.outcome
        candidate = "  ".join(
            style.dim(f"{printable(name)}=") + style.cyan(_value(value))
            for name, value in trial.candidate.items()
        )
        values = "  ".join(
            style.dim(f"{printable(name)}=") + style.bold(f"{value:.6g}")
            for name, value in trial.objectives.items()
        )
        line = f"{head}{_paint(style, outcome, outcome.ljust(10))}  {candidate}  {values}"
    else:
        name = trial_directory(trial.number)
        where = f"{name}/{SUMMARY_NAME}" if trial.record else name
        line = f"{head}{gist(trial.message or '')}  {style.dim(printable(where))}"
    if diagnostics := len(trial.diagnostics):
        noun = "other evaluation" if diagnostics == 1 else "other evaluations"
        line = f"{line}  {style.dim(f'({diagnostics} {noun} did not succeed)')}"
    return f"{line}  {style.dim('(recovered)')}" if trial.recovered else line


def _counts(results: StudyResults, style: Style) -> str:
    outcomes = results.outcomes
    if not results.trials:
        return "none yet"
    valid = outcomes["feasible"] + outcomes["infeasible"]
    parts = [
        f"{style.green(str(valid))} valid ({_paint(style, 'feasible', str(outcomes['feasible']))} "
        f"feasible, {_paint(style, 'infeasible', str(outcomes['infeasible']))} infeasible)"
    ]
    parts += [
        _paint(style, outcome, f"{count} {outcome}")
        for outcome, count in outcomes.items()
        if outcome not in ("feasible", "infeasible") and count
    ]
    return f"{len(results.trials)}: {', '.join(parts)}"


UNMOVED = (
    "every valid trial has the same objective values: what was varied had no effect on them, or "
    "the evaluators cannot see one"
)


def render_study(results: StudyResults, out: TextIO, *, color: bool = False) -> None:
    """Print the study: its name, how many trials ended how, and its Pareto front."""
    style = Style(color)
    criteria = results.scope.criteria
    print(
        f"{style.dim('study:')}    {style.bold(printable(results.name))}, "
        f"{len(criteria.objectives)} objective(s), {len(limit_names(criteria))} limit(s), "
        f"{printable(results.study_path)}",
        file=out,
    )
    print(f"{style.dim('trials:')}   {_counts(results, style)}", file=out)
    if results.unmoved:
        print(f"{style.dim('note:')}     {style.yellow(UNMOVED)}", file=out)
    pareto = ", ".join(map(str, results.pareto)) if results.pareto else "none feasible yet"
    print(f"{style.dim('pareto:')}   {style.green(pareto) if results.pareto else pareto}", file=out)
    if results.exhausted:
        print(f"{style.dim('strategy:')} exhausted: it has nothing more to propose", file=out)


def _duration(seconds: float) -> str:
    """``M:SS``, or ``H:MM:SS`` from an hour on."""
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


class Progress:
    """Prints the trials of a study as they end and, when ``bar``, a progress bar under them.

    The bar shows the new trials that ended against ``trials``, as a bar and a percentage, the
    time since the study began, the time left, the time a trial takes and how the trials ended;
    with workers (:meth:`activity`), also the trials running and the busy slots.
    It is redrawn every ``interval`` seconds and after each line printed above it, and left in
    place when the study ends, marked ``✔``, or ``✘`` when it was stopped; a study stopped
    before any of its new trials ended (one that could not start) leaves none. Trials a resume
    recovers are printed but do not advance it.

    A trial takes the time from the start of the study to the end of the last trial, divided by
    the trials that ended: with several workers, trials end together, and this is how often one
    ends. The time left is that of the trials still to run, less the time since the last one
    ended, so it counts down between the ends of trials.
    """

    def __init__(
        self,
        trials: int,
        out: TextIO,
        err: TextIO,
        *,
        bar: bool,
        color: bool,
        interval: float = 0.1,
        clock: Callable[[], float] = time.monotonic,
        noun: tuple[str, str] = ("trial", "trials"),
    ) -> None:
        self.trials = trials
        self.noun = noun  # what is counted, one and several
        self.out = out
        self.err = err
        self.bar = bar
        self.color = color
        self.interval = interval
        self.clock = clock
        self.outcomes: Counter[str] = Counter()
        self.ended = 0  # new trials that ended
        self.running = 0  # trials under way, as the last activity said
        self.busy, self.capacity = 0, 1  # slots
        self.jobs: Mapping[str, int] | None = None  # a batch system's jobs, by state
        self.stages: tuple[StageCount, ...] = ()  # how far each kind of task got
        self._waits: set[str] = set()  # what jobs were said to wait for
        self._drawn = 0  # lines the bar takes now
        self._style = Style(color)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._ticker = threading.Thread(target=self._tick, daemon=True)
        self._start = self._last = clock()
        self._ended: bool | None = None  # whether the study ran all its trials, once it ended
        # what is waited for before anything runs (status), and since when, said under the bar
        self._step: str | None = None
        self._detail = ""
        self._step_began = 0.0

    def __enter__(self) -> Progress:
        self._start = self._last = self.clock()
        if self.bar:
            self._draw()
            self._ticker.start()
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self.bar:
            self._stop.set()
            self._ticker.join()
            with self._lock:
                self._ended = kind is None
                self._step_done(kind is None)
                if kind is None or self.ended or self.stages:
                    self._draw()
                    self.out.write("\n")
                else:  # nothing ran that the bar could tell of: the error alone says why
                    self._clear()
                self.out.flush()

    def trial(self, trial: TrialResult) -> None:
        """Print the line of a trial that ended."""
        with self._lock:
            now = self.clock()
            if not trial.recovered:
                self.outcomes[trial.outcome] += 1
                self.ended += 1
                self._last = now
            self._print(trial_line(trial, color=self.color), self.out)

    def activity(self, activity: Activity) -> None:
        """Take what runs now: the trials under way and the busy slots."""
        with self._lock:
            self.running, self.busy = activity.candidates, activity.busy
            self.capacity = activity.capacity
            self.jobs = activity.jobs
            self.stages = activity.stages
            if activity.stages:  # the work began: what was waited for is done
                self._step_done(True)
            said, self._waits = self._waits, self._waits | set(activity.waits)
        for reason in activity.waits:  # each said once: the bar counts what is queued
            if reason not in said:
                self.warning(reason)

    def warning(self, message: str) -> None:
        message = as_given(message)
        with self._lock:
            if self.bar:
                self._print(f"  {self._style.yellow('!')} {printable(message)}", self.err)
            else:
                self._print(f"k4opt: warning: {printable(message)}", self.err)

    def finished(self, count: int = 1) -> None:
        """Count ``count`` more as ended, without a line of their own (a candidate evaluated
        alone, whose outcome is said in full once the bar is done)."""
        with self._lock:
            self.ended += count
            self._last = self.clock()

    def status(self, message: str) -> None:
        """Show what the command waits for before its work starts, where a person watches (a
        terminal): a message names its step before its first ``": "``, and what follows is how
        far it got. The step under way is said under the bar, as it changes, with how long it
        took so far; once the next one starts, or the work does, it is printed above it, done,
        with how long it took. A log holds what was done, not what was being waited for."""
        if not self.bar:
            return
        step, _, detail = printable(message).partition(": ")
        with self._lock:
            if step != self._step:
                self._step_done(True)
                self._step, self._step_began = step, self.clock()
            self._detail = detail
            self._draw()

    def _step_done(self, ok: bool) -> None:
        """Print the step under way above the bar, done (``✔``) or failed (``✘``)."""
        if self._step is None:
            return
        step, self._step = self._step, None
        self._print(step_done(step, self.clock() - self._step_began, self._style, ok), self.err)

    def step_line(self, columns: int | None) -> str:
        """The step under way, under the bar: ``… checking where jobs run  job 1.0, running
        3:30``, cut to ``columns``; empty when none is."""
        if self._step is None:
            return ""
        took = _duration(self.clock() - self._step_began)
        plain = f"  … {self._step}  {self._detail}"
        room = (columns or 120) - len(took) - 4
        if len(plain) > room:  # cut as text, before it is painted: never inside a color
            plain = plain[: max(room - 1, 0)] + "…"
        step, _, detail = plain[4:].partition("  ")
        style = self._style
        return f"  {style.cyan('…')} {step}  {style.gray(detail)}  {style.dim(took)}"

    @property
    def per_trial(self) -> float | None:
        """How often a trial ends, once one has."""
        return (self._last - self._start) / self.ended if self.ended else None

    @property
    def left(self) -> float | None:
        """The time until the last trial ends, once one has ended."""
        remaining = self.trials - self.ended
        if self.per_trial is None or remaining <= 0:
            return None if self.per_trial is None else 0.0
        return max(remaining * self.per_trial - (self.clock() - self._last), 0.0)

    def _clear(self) -> None:
        """Remove the bar's lines, the cursor at the start of the first."""
        self.out.write("\r\x1b[2K" + "\x1b[1A\x1b[2K" * max(self._drawn - 1, 0))
        self._drawn = 0

    def _print(self, text: str, stream: TextIO) -> None:
        if self.bar:
            self._clear()
            self.out.flush()
        print(text, file=stream, flush=True)
        if self.bar:
            self._draw()

    def _tick(self) -> None:
        while not self._stop.wait(self.interval):
            with self._lock:
                self._draw()

    def _draw(self) -> None:
        columns = width(self.out)
        lines = [self.line(columns)]
        below = self.stage_line(columns) or self.step_line(columns)
        if below:
            lines.append(below)
        self._clear()
        self.out.write("\n".join(lines))
        self._drawn = len(lines)
        self.out.flush()

    def stage_line(self, columns: int | None) -> str:
        """How far each kind of task got, under the bar: ``geometry 6/6 · simulation 12/48 (18
        running, 18 queued)``; empty before any candidate was taken. Cut to ``columns``."""
        style = self._style
        parts = []
        for stage in self.stages:
            count = f"{stage.done}/{stage.total}"
            text = f"{stage.name} {count}"
            painted = f"{stage.name} " + (
                style.green(count) if stage.done == stage.total else style.bold(count)
            )
            busy = [
                f"{number} {word}"
                for number, word in ((stage.running, "running"), (stage.queued, "queued"))
                if number
            ]
            if busy:
                text += f" ({', '.join(busy)})"
                painted += style.dim(f" ({', '.join(busy)})")
            parts.append((text, painted))
        if not parts:
            return ""
        room = (columns or 120) - 3
        shown: list[str] = []
        used = 0
        for text, painted in parts:
            if used + len(text) + 3 > room and shown:
                shown.append(style.dim("…"))
                break
            shown.append(painted)
            used += len(text) + 3
        return "  " + style.dim(" · ").join(shown)

    def _cells(self, cells: int, fraction: float) -> str:
        """The bar in ``cells`` characters, to half a cell."""
        style = self._style
        halves = round(fraction * cells * 2)
        done = "━" * (halves // 2) + "╸" * (halves % 2)
        rest = ("━" if self.color else "─") * (cells - len(done))
        paint = {None: style.cyan, True: style.green, False: style.red}[self._ended]
        return paint(done) + style.gray(rest)

    def line(self, columns: int | None) -> str:
        """The bar, fit to ``columns``: the least telling parts are left out first."""
        style = self._style
        done = self.ended
        fraction = min(done / max(self.trials, 1), 1.0)
        elapsed = self.clock() - self._start
        if self._ended is None:
            mark = style.cyan(SPINNER[int(elapsed / 0.1) % len(SPINNER)])
        else:
            mark = style.green("✔") if self._ended else style.red("✘")
        # the parts after the bar in the order shown, each with a priority: the lowest goes first
        one, several = self.noun
        count = f"{done}/{self.trials} {one if self.trials == 1 else several}"
        percent = f"{int(fraction * 100):3}%"
        parts = [(8, percent, style.bold(percent)), (9, count, count)]
        parts.append((6, f"{_duration(elapsed)} elapsed", f"{_duration(elapsed)} elapsed"))
        if self._ended is None:
            left = "--:-- left" if self.left is None else f"~{_duration(self.left)} left"
            parts.append((7, left, style.bold(left)))
        if self.jobs is not None:  # on a batch system: its jobs, by what the system says of them
            running = f"{self.running} {one if self.running == 1 else several} running"
            parts.append((5, running, style.cyan(running)))
            states = ", ".join(
                f"{count} {state}" for state, count in self.jobs.items() if count or state != "held"
            )
            parts.append((4, f"jobs: {states}", style.dim(f"jobs: {states}")))
        elif self.capacity > 1:
            running = f"{self.running} running"
            parts.append((5, running, style.cyan(running)))
            slots = f"{self.busy}/{self.capacity} slots"
            parts.append((4, slots, style.dim(slots)))
        if self.per_trial is not None and self.per_trial >= 1:
            each = f"{_duration(self.per_trial)}/{one}"
            parts.append((3, each, style.dim(each)))
        counts = [(o, f"{self.outcomes[o]} {o}") for o in OUTCOMES if self.outcomes[o]]
        if counts:  # all of them or none
            plain = "  ".join(text for _, text in counts)
            parts.append((2, plain, "  ".join(_paint(style, o, text) for o, text in counts)))

        # the parts above BAR_PRIORITY take their room first, then the bar, then the others in
        # what is left, so the bar keeps its width as they come and go
        space = (columns or 80) - 3  # the mark and a space; writing the last column can wrap
        cells = min(BAR_WIDTH, space - sum(len(p[1]) + 2 for p in parts if p[0] > BAR_PRIORITY))
        room = space - cells if cells >= MIN_BAR_WIDTH else space + 2
        kept = set()
        for index in sorted(range(len(parts)), key=lambda index: -parts[index][0]):
            if len(parts[index][1]) + 2 <= room:
                kept.add(index)
                room -= len(parts[index][1]) + 2
        shown = [styled for index, (_, _, styled) in enumerate(parts) if index in kept]
        if cells >= MIN_BAR_WIDTH:
            shown.insert(0, self._cells(cells, fraction))
        return f"{mark} {'  '.join(shown)}".rstrip()
