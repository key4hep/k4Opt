"""Terminal output, shared by the components' command lines.

Color, shortening to the terminal's width and redrawn lines are for an interactive terminal
only: piped or written to a file, output stays plain text. ``NO_COLOR`` turns color off.
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import shutil
import sys
import textwrap
import time
from collections.abc import Callable
from pathlib import Path
from typing import TextIO

from k4opt.workspace import as_given


class Style:
    """Tiny ANSI helper; every method returns the text unchanged when disabled."""

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def _wrap(self, code: str, text: str) -> str:
        return f"\x1b[{code}m{text}\x1b[0m" if self.enabled and text else text

    def bold(self, text: str) -> str:
        return self._wrap("1", text)

    def dim(self, text: str) -> str:
        return self._wrap("2", text)

    def red(self, text: str) -> str:
        return self._wrap("31", text)

    def green(self, text: str) -> str:
        return self._wrap("32", text)

    def yellow(self, text: str) -> str:
        return self._wrap("33", text)

    def cyan(self, text: str) -> str:
        return self._wrap("36", text)

    def gray(self, text: str) -> str:
        return self._wrap("90", text)


def size(count: int) -> str:
    """A number of bytes in binary units, to three significant digits: ``1.62 GiB``,
    ``312 MiB``."""
    value, unit = float(count), "B"
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            break
        value /= 1024
    return f"{count} B" if unit == "B" else f"{value:.3g} {unit}"


def shorten(text: str, width: int) -> str:
    """``text``, cut to ``width`` characters with an ellipsis if it is longer."""
    return text if len(text) <= width else f"{text[: width - 1]}…"


def printable(text: object) -> str:
    """``text`` with its control characters escaped (``\\x1b``, ``\\n``)."""
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode() for c in str(text))


def is_tty(stream: TextIO) -> bool:
    try:
        return bool(stream.isatty())
    except (AttributeError, ValueError):
        return False


def interactive(stream: TextIO) -> bool:
    """Whether ``stream`` is a terminal that can redraw a line."""
    return is_tty(stream) and os.environ.get("TERM") != "dumb"


def width(stream: TextIO) -> int | None:
    """Terminal width for an interactive stream; ``None`` (no shortening) when piped."""
    return shutil.get_terminal_size((100, 24)).columns if is_tty(stream) else None


def color(stream: TextIO) -> bool:
    return interactive(stream) and "NO_COLOR" not in os.environ


def elapsed(seconds: float) -> str:
    """A duration as a person reads it: ``41 s``, ``4:01``, ``1:02:03``."""
    whole = int(seconds)
    if whole < 60:
        return f"{whole} s"
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


TIME_UNITS = {"s": 1, "min": 60, "h": 3600, "d": 86400}
"""The units of a time limit, in seconds."""


def duration(seconds: float) -> str:
    """``seconds`` in the largest unit of :data:`TIME_UNITS` that holds them whole: ``2 h``."""
    unit = next(u for u in reversed(TIME_UNITS) if seconds % TIME_UNITS[u] == 0 or u == "s")
    return f"{seconds / TIME_UNITS[unit]:g} {unit}"


def homed(text: str) -> str:
    """``text`` with the home directory written ``~``."""
    home = str(Path.home())
    return text.replace(home + "/", "~/") if home not in ("/", "") else text


def _wrapped(text: str, most: int) -> list[str]:
    """``text`` in lines of at most ``most`` characters, broken between words only: a path is
    never cut at a hyphen or in the middle (one longer than a line has a line of its own)."""
    return textwrap.wrap(text, most, break_on_hyphens=False, break_long_words=False)


STEP_WIDTH = 48
"""The column at which how long a step took is said: the steps of a command line up."""


def step_done(label: str, took: float, style: Style, ok: bool = True) -> str:
    """The line of a step that ended: ``  ✔ opening the study            0:04``."""
    mark = style.green("✔") if ok else style.red("✘")
    return f"  {mark} {label:<{STEP_WIDTH}} {style.gray(elapsed(took))}"


class Steps:
    """What a command does before its work starts (opening a study, checking where its jobs
    run), as a person watches it: each step on a line of its own, redrawn while it lasts and
    marked done (``✔``, with how long it took) once the next one starts or the command ends, or
    failed (``✘``). A message names its step before its first ``": "``; what follows is how far
    it got. Piped or written to a file, each message is a plain line, ``k4opt: MESSAGE``."""

    def __init__(self, stream: TextIO, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.stream = stream
        self.live = interactive(stream)
        self.style = Style(color(stream))
        self.clock = clock
        self._step: str | None = None
        self._began = 0.0
        self._blank = False  # whether the last line written is a blank one

    def __call__(self, message: str) -> None:
        step, _, detail = printable(message).partition(": ")
        if not self.live:
            print(f"k4opt: {printable(message)}", file=self.stream, flush=True)
            return
        if step != self._step:
            self.done()
            self._step, self._began = step, self.clock()
        self._draw(step, detail)

    def warn(self, message: str) -> None:
        """Say ``message`` as a warning, above the step under way. One of three lines is a block
        of its own: what is the matter, in a few words, what to do about it, and the command that
        does it, to be copied."""
        first, *rest = [printable(line.strip()) for line in homed(as_given(message)).split("\n")]
        if not self.live:
            said = f"{first}. {' '.join(rest)}" if rest else first
            print(f"k4opt: warning: {said}", file=self.stream, flush=True)
            return
        self.stream.write("\r\x1b[2K")
        mark = f"  {self.style.bold(self.style.yellow('!'))} "
        most = max((width(self.stream) or 100) - 6, 40)
        if rest:
            *todo, command = rest
            self.apart()
            lines = [self.style.bold(part) for part in _wrapped(first, most)]
            lines += [self.style.gray(part) for line in todo for part in _wrapped(line, most)]
            lines += [f"  {self.style.cyan(command)}"]  # never wrapped: it is copied
        else:
            lines = _wrapped(first, most)
        print(mark + "\n    ".join(lines), file=self.stream)
        self._blank = False
        if rest:
            self.apart()
        if self._step is not None:
            self._draw(self._step, "")

    def warn_amid(self, message: str) -> None:
        """:meth:`warn` of what comes up while a study runs: a blank line after it, as the progress
        bar, drawn on the lines above the cursor, would be drawn over the warning."""
        self.warn(message)
        self.apart()

    def apart(self) -> None:
        """Leave one blank line before what is said next, however often this is asked for."""
        if self.live and not self._blank:
            print(file=self.stream)
            self._blank = True

    def done(self, ok: bool = True) -> None:
        """Mark the step under way done, or failed."""
        if self._step is None or not self.live:
            self._step = None
            return
        line = step_done(self._step, self.clock() - self._began, self.style, ok)
        self.stream.write(f"\r\x1b[2K{line}\n")
        self.stream.flush()
        self._step = None

    def _draw(self, step: str, detail: str) -> None:
        """Draw ``step`` and ``detail`` on the line under way: cut to the terminal as text, then
        colored (a cut inside a color would break every later redraw)."""
        most = width(self.stream)
        text = f"{step}  {detail}" if detail else step
        if most is not None and len(text) + 4 > most - 1:  # one line, or \r cannot redraw it
            text = text[: max(most - 6, 1)] + "…"
        step, _, detail = text.partition("  ")
        painted = f"  {self.style.cyan('…')} {step}"
        if detail:
            painted += f"  {self.style.gray(detail)}"
        self.stream.write(f"\r\x1b[2K{painted}")
        self._blank = False
        self.stream.flush()


def say_notes(stopped: BaseException, stream: TextIO) -> None:
    """Write to ``stream`` what else went wrong as ``stopped`` ended a command, its notes
    (:meth:`BaseException.add_note`): jobs of a batch system that could not be removed."""
    for note in getattr(stopped, "__notes__", ()):
        print(f"k4opt: warning: {printable(note)}", file=stream)


def error_text(message: str, stream: TextIO) -> str:
    """An error as a person reads it in the terminal ``stream``: ``✘`` and its first line, the
    rest of it indented below; a long line wrapped to the terminal. Piped or written to a file,
    ``k4opt: error: MESSAGE``, as it is."""
    message = as_given(message)
    if not interactive(stream):
        return f"k4opt: error: {message}"
    style = Style(color(stream))
    most = max((width(stream) or 100) - 6, 40)
    first, *rest = homed(message).split("\n")
    head = _wrapped(first, most) or [""]
    lines = [f"  {style.red('✘')} {style.bold(head[0])}", *(f"    {line}" for line in head[1:])]
    if rest:
        lines.append("")
    for line in rest:
        # what to type, to be copied: never wrapped
        if line.startswith("k4opt ") or line == "kinit":
            lines.append(f"      {style.cyan(line)}")
            continue
        indent = len(line) - len(line.lstrip())
        wrapped = _wrapped(line.strip(), max(most - indent, 20)) or [""]
        lines += [f"    {' ' * indent}{part}" for part in wrapped]
    return "\n" + "\n".join(lines) + "\n"


def flush_output() -> OSError | None:
    """Write out what Python and C (ROOT's ``printf``) still buffer for standard output: the
    first :class:`OSError` of doing so (a full disk, a quota), if any, returned, not raised."""
    failed: OSError | None = None
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except OSError as exc:
            failed = failed or exc
        except Exception:  # a stream replaced by one that cannot flush: nothing to write out
            pass
    with contextlib.suppress(Exception):
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.fflush(None) != 0:
            code = ctypes.get_errno()
            failed = failed or OSError(code, os.strerror(code))
    return failed
