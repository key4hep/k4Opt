"""What a person sees of a study while it runs: a line for each candidate as it ends, and on a
terminal a bar that says how far it is.

What comes from the study or its classes is printed with its control characters escaped, so that it
cannot move the cursor or break a line of a log.
"""

from __future__ import annotations

import math
import re
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from types import TracebackType
from typing import Any, TextIO

from k4opt.execution import Activity, StageCount
from k4opt.run.results import OUTCOMES, Line, named
from k4opt.terminal import Style, printable, shorten, step_done, width
from k4opt.workspace import as_given

BAR_WIDTH = 40
MIN_BAR_WIDTH = 20
BAR_PRIORITY = 5  # the parts above it are shown before the bar, the others where it leaves room
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
SHOWN = 4  # so many numbers of a candidate stand on its line

_TELLING = re.compile(r"\b\w*(?:error|exception|fatal)\b", re.IGNORECASE)


def _paint(style: Style, outcome: str, text: str) -> str:
    """``text`` in the color of an outcome."""
    if outcome == "complete":
        return style.green(text)
    return style.red(text) if outcome == "failed" else style.yellow(text)


def gist(message: str) -> str:
    """A ``message`` of several lines (what went wrong, then the end of a program's log) in one:
    its first line, and the last of the others that names an error, or the last."""
    first, *rest = [line.strip() for line in message.splitlines() if line.strip()] or [""]
    if rest:
        telling = [line for line in rest if _TELLING.search(line)] or rest
        first = f"{first} {shorten(telling[-1], 200)}"
    return printable(first)


def line_of(line: Line, *, color: bool = False) -> str:
    """One line for a candidate: its values, how it ended, and what was measured or why not."""
    style, outcome = Style(color), line["outcome"]
    parts = [f"candidate {named(line)}:", _paint(style, outcome, f"{outcome:<12}")]
    parts += [
        style.dim(f"{printable(name)}=") + style.cyan(printable(value))
        for name, value in line["values"].items()
    ]
    if "same_as" in line:
        same = named({**line, "candidate": line["same_as"]})
        parts.append(style.dim(f"the same as candidate {same}"))
    elif outcome == "complete":
        numbers = _numbers(line)
        parts += [
            style.dim(f"{printable(name)}=") + style.bold(text) for name, text in numbers[:SHOWN]
        ]
        if rest := len(numbers[SHOWN:]):
            parts.append(style.dim(f"{rest} more value{'s' * (rest > 1)}"))
    else:
        parts.append(gist(as_given(line["why"])))
        if outcome == "failed" and "directory" in line:
            parts.append(style.dim(printable(line["directory"])))
    return "  ".join(parts)


_AXIS = re.compile(r"(^|, )([\w.-]+): ")


def _bracketed(name: str) -> str:
    """The ``name`` of an objective or a constraint, ``m.a at energy: 1 GeV``, as a line names a
    value at a point: ``m.a[energy=1 GeV]``."""
    metric, at, place = name.partition(" at ")
    return f"{metric}[{_AXIS.sub(r'\1\2=', place)}]" if at else name


def told_of(line: Line) -> str:
    """The values and the objectives of a candidate of a search."""
    values = [f"{printable(name)}={printable(value)}" for name, value in line["values"].items()]
    goals = [
        f"{_bracketed(each['name'])}={with_unit(each, each['unit'])}" for each in line["objectives"]
    ]
    return "  ".join((f"candidate {line['candidate']}", *values, *goals))


def confirmed_of(line: Line) -> str:
    """What a candidate is on new events: its objectives and, for each constraint, how far it is
    from the limit in units of its uncertainty."""
    head = f"candidate {line['candidate']}"
    if line["outcome"] != "complete":
        return f"{head}  {line['outcome']}: {gist(as_given(line['why']))}"
    said = {each["name"]: with_unit(each, each["unit"]) for each in line["objectives"]}
    for each in line["limits"]:  # a metric that is an objective too is said once
        text = said.get(each["name"]) or with_unit(each, each["unit"])
        if (sigmas := each["sigmas"]) is not None:
            side = "beyond" if sigmas > 0 else "within"
            text += f", {abs(sigmas):.1f} σ {side} {each['goal']}"
        said[each["name"]] = text
    return "  ".join((head, *(f"{_bracketed(name)}={text}" for name, text in said.items())))


def _numbers(line: Line) -> list[tuple[str, str]]:
    """The objectives of ``line``, then its other metrics that have one value, then the values of
    those with several; a value at a point is named as in the table, ``m.a[energy=1 GeV]``."""
    cells = _cells(line)
    differ = {name: _differing(at for at, _ in entries) for name, entries in cells.items()}

    def shown(name: str, at: Mapping[str, Any]) -> str:
        place = _place(at, differ[name])
        return f"{name}[{place}]" if place else name

    objectives = line.get("objectives", ())
    numbers = [
        (
            shown(each["metric"], each.get("at", {}))
            if each.get("metric") in cells
            else _bracketed(each["name"]),
            with_unit(each, each["unit"]),
        )
        for each in objectives
    ]
    decided = [(each.get("metric"), each.get("at", {})) for each in objectives]
    single: list[tuple[str, str]] = []
    several: list[tuple[str, str]] = []
    for name, entries in cells.items():
        for at, cell in entries:
            if "value" in cell and (name, at) not in decided:
                (several if len(entries) > 1 else single).append(
                    (shown(name, at), with_unit(cell, cell["unit"]))
                )
    return numbers + single + several


type Cells = dict[str, list[tuple[Mapping[str, Any], dict[str, Any]]]]
"""Every entry of a candidate, by metric: where it was measured, and the entry with its unit."""


def _cells(line: Line) -> Cells:
    """Every entry that ``line`` measured, with the unit of its metric, by metric."""
    found: Cells = {}
    for run in line["measured"].values():
        for metric, given in run["metrics"].items():
            for entry in given["values"]:
                cell = {key: value for key, value in entry.items() if key != "at"}
                found.setdefault(f"{run['measurement']}.{metric}", []).append(
                    (entry.get("at", {}), cell | {"unit": given["unit"]})
                )
    return found


def _differing(ats: Iterable[Mapping[str, Any]]) -> list[str]:
    """The axes in which the points ``ats`` differ."""
    ats = list(ats)
    axes = dict.fromkeys(axis for at in ats for axis in at)
    return [axis for axis in axes if len({str(at.get(axis)) for at in ats}) > 1]


def _place(at: Mapping[str, Any], differ: Sequence[str]) -> str:
    """Where the point ``at`` is, by the axes ``differ``."""
    return ", ".join(f"{axis}={at[axis]}" for axis in differ if axis in at)


FEW_POINTS = 3
"""A metric with at most so many values has a column for each in :func:`values_table`."""

MOST_ROWS = 20
"""So many candidates :func:`told_table` lists."""


def tabled(lines: Sequence[Line]) -> bool:
    """Whether the candidates of ``lines``, of a study without a search, have a table of values:
    there are several, or they have values of parameters."""
    return len(lines) > 1 or any(line["values"] for line in lines)


def values_table(lines: Sequence[Line]) -> dict[str, Any]:
    """The ``columns`` and ``rows`` of a table of the candidates of ``lines``: the number of each,
    its values, how it ended unless all are complete, and each metric. A metric with few values
    has a column for each, its entry with ``unit``, or ``None``; one with more a column with
    ``{"values": count}``."""
    given = [_cells(line) for line in lines]
    parameters = dict.fromkeys(name for line in lines for name in line["values"])
    differ = {
        name: _differing(at for each in given for at, _ in each.get(name, ()))
        for name in dict.fromkeys(name for each in given for name in each)
    }
    measured: list[dict[str, list[tuple[str, dict[str, Any]]]]] = [
        {name: [(_place(at, differ[name]), cell) for at, cell in got] for name, got in each.items()}
        for each in given
    ]
    points: dict[str, dict[str, None]] = {name: {} for name in differ}
    repeated: set[str] = set()  # a metric with two values at one place of a candidate
    for found in measured:
        for name, entries in found.items():
            places = [at for at, _ in entries]
            points[name].update(dict.fromkeys(places))
            if len(set(places)) < len(places):
                repeated.add(name)
    metrics = [
        (name, at)
        for name, ats in points.items()
        for at in (ats if len(ats) <= FEW_POINTS and name not in repeated else [None])
    ]
    outcome = any(line["outcome"] != "complete" for line in lines)
    columns = [
        "candidate",
        *parameters,
        *(["outcome"] if outcome else []),
        *(name if not at else f"{name}[{at}]" for name, at in metrics),
    ]
    rows = []
    for line, found in zip(lines, measured, strict=True):
        cells: list[Any] = [line["candidate"], *(line["values"].get(n) for n in parameters)]
        cells += [line["outcome"]] if outcome else []
        for name, at in metrics:
            entries = found.get(name, [])
            if at is None:
                cells.append({"values": len(entries)} if entries else None)
            else:
                cells.append(next((cell for where, cell in entries if where == at), None))
        rows.append(cells)
    return {"columns": columns, "rows": rows}


def told_table(found: Mapping[str, Any], table: str, most: int = MOST_ROWS) -> list[str]:
    """The first ``most`` rows of the table of :func:`values_table` as aligned lines; ``table`` is
    the file with all."""
    rows = [found["columns"], *(list(map(_cell, row)) for row in found["rows"][:most])]
    widths = [max(len(printable(row[i])) for row in rows) for i in range(len(rows[0]))]
    lines = [
        "  ".join(printable(c).ljust(w) for c, w in zip(row, widths, strict=True)).rstrip()
        for row in rows
    ]
    if (more := len(found["rows"]) - most) > 0:
        lines.append(f"and {more} more; {table} has all")
    return lines


def _cell(value: object) -> str:
    if isinstance(value, dict):
        if "values" in value:
            return f"{value['values']} value{'s' * (value['values'] != 1)}"
        return with_unit(value, value["unit"]) if "value" in value else "-"
    if value is None:
        return ""
    return str(value).lower() if isinstance(value, bool) else str(value)


def with_unit(entry: Mapping[str, Any], unit: str) -> str:
    """The value of ``entry`` with its uncertainty, to the digits that supports, and ``unit``."""
    text = _rounded(entry["value"], entry.get("uncertainty"))
    return text if unit == "1" else f"{text} {unit}"


def _rounded(value: float, uncertainty: float | None) -> str:
    """``value`` with as many digits as its ``uncertainty`` supports: two of that."""
    if not uncertainty:
        return f"{value:.6g}"
    places = max(1 - math.floor(math.log10(uncertainty)), 0)
    if places > 6:
        return f"{value:.6g} ± {uncertainty:.2g}"
    return f"{value:.{places}f} ± {uncertainty:.{places}f}"


def _duration(seconds: float) -> str:
    """``M:SS``, or ``H:MM:SS`` from an hour on."""
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


class Progress:
    """Prints the candidates of a study as they end and, when ``bar``, a progress bar under them.

    The bar shows how many of ``candidates`` ended, the time since the start, the time left, how
    often one ends, and how they ended; with workers (:meth:`activity`), also what is running. It is
    redrawn every ``interval`` seconds and after each line printed above it. When the study ends it
    is left in place, marked ``✔``, or ``✘`` when it was stopped; one that was stopped before
    anything ran leaves none.

    The time left is that of the candidates still to run, less the time since the last one ended, so
    it counts down between them.
    """

    def __init__(
        self,
        candidates: int,
        out: TextIO,
        err: TextIO,
        *,
        bar: bool,
        color: bool,
        interval: float = 0.1,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.candidates = candidates
        self.out = out
        self.err = err
        self.bar = bar
        self.color = color
        self.interval = interval
        self.clock = clock
        self.outcomes: Counter[str] = Counter()
        self.ended = 0  # new candidates that ended
        self.running = 0  # candidates under way, as the last activity said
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
        self._ended: bool | None = None  # whether the study ran all its candidates, once it ended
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

    def candidate(self, line: Line) -> None:
        """Print the line of a candidate that ended."""
        with self._lock:
            self.outcomes[line["outcome"]] += 1
            self.ended += 1
            self._last = self.clock()
            self._print(line_of(line, color=self.color), self.out)

    def going_on(self, ended: int) -> None:
        """A study goes on, in which ``ended`` of the ``candidates`` ended before: they are not
        counted."""
        with self._lock:
            self.candidates = max(self.candidates - ended, 0)

    def activity(self, activity: Activity) -> None:
        """Take what runs now: the candidates under way and the busy slots."""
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
    def each_takes(self) -> float | None:
        """How often a candidate ends, once one has."""
        return (self._last - self._start) / self.ended if self.ended else None

    @property
    def left(self) -> float | None:
        """The time until the last candidate ends, once one has ended."""
        remaining = self.candidates - self.ended
        if self.each_takes is None or remaining <= 0:
            return None if self.each_takes is None else 0.0
        return max(remaining * self.each_takes - (self.clock() - self._last), 0.0)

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
        fraction = min(done / max(self.candidates, 1), 1.0)
        elapsed = self.clock() - self._start
        if self._ended is None:
            mark = style.cyan(SPINNER[int(elapsed / 0.1) % len(SPINNER)])
        else:
            mark = style.green("✔") if self._ended else style.red("✘")
        # the parts after the bar in the order shown, each with a priority: the lowest goes first
        count = f"{done}/{self.candidates} candidate{'' if self.candidates == 1 else 's'}"
        percent = f"{int(fraction * 100):3}%"
        parts = [(8, percent, style.bold(percent)), (9, count, count)]
        parts.append((6, f"{_duration(elapsed)} elapsed", f"{_duration(elapsed)} elapsed"))
        if self._ended is None:
            left = "--:-- left" if self.left is None else f"~{_duration(self.left)} left"
            parts.append((7, left, style.bold(left)))
        if self.jobs is not None:  # on a batch system: its jobs, by what the system says of them
            running = f"{self.running} candidate{'' if self.running == 1 else 's'} running"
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
        if self.each_takes is not None and self.each_takes >= 1:
            each = f"{_duration(self.each_takes)}/candidate"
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
