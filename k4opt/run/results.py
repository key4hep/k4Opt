"""What a study measured: one line of ``results.jsonl`` for each candidate as it ends, and
``results.csv``, the same as a table.

A line says all that is known of its candidate, so that a study can be read without the directories
of its candidates. If a candidate was measured again, its last line counts.
"""

from __future__ import annotations

import contextlib
import csv
import io
import json
import math
import os
from collections import Counter
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from k4opt.errors import K4OptError
from k4opt.jsonio import compact, replace
from k4opt.measurement.values import NOWHERE, raw_of
from k4opt.study.errors import StudyError
from k4opt.study.values import NUMBER, Interval, Quantity, Value, value_of

RESULTS = "results.jsonl"
TABLE = "results.csv"
OUTCOMES = ("complete", "infeasible", "inconclusive", "invalid", "failed")
"""How a candidate can end: everything was measured; so it was, and a constraint is not met;
something could not be told; the detector is wrong, or cannot be built; something went wrong."""

type Line = dict[str, Any]
"""What is known of one candidate: ``candidate`` (its number), ``values``, ``outcome``, ``why``, and
``measured``, each run of a measurement with its ``key`` and ``metrics``."""


def named(line: Line) -> str:
    """The number of a candidate: ``3``, ``3.2`` for the second one of the search inside it, or
    ``3, confirm 1`` where it is measured again."""
    number = str(line["candidate"])
    if "round" in line:
        return f"{number}, confirm {line['round']}"
    return f"{line['within']}.{number}" if "within" in line else number


class ResultsError(K4OptError):
    """The results of a study cannot be read or written."""


def read_results(directory: Path) -> dict[int, Line]:
    """The last line of each candidate of the study in ``directory``, by its number, in the order in
    which they were written."""
    path = directory / RESULTS
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise ResultsError(f"{path} cannot be read: {exc}") from None
    found: dict[int, Line] = {}
    *lines, _ = text.split("\n")  # what is after the last end of line was never written in full
    for number, line in enumerate(lines, 1):
        try:
            data = json.loads(line)
            if not data.keys() >= {"values", "outcome", "why", "measured"}:
                raise ValueError
            found.pop(int(data["candidate"]), None)
            found[int(data["candidate"])] = data
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ResultsError(
                f"{path}:{number} is damaged: it is no result of a candidate"
            ) from None
    return found


class ResultsFile:
    """``results.jsonl`` in ``directory``, open to add lines at its end."""

    def __init__(self, directory: Path) -> None:
        self.path = directory / RESULTS
        try:
            self._file = open(self.path, "ab+")  # noqa: SIM115  (closed by close)
            self._file.seek(0)
            whole = self._file.read()
            self._file.truncate(whole.rfind(b"\n") + 1)  # a line that was never written in full
        except OSError as exc:
            raise ResultsError(f"{self.path} cannot be written: {exc.strerror or exc}") from None

    def add(self, line: Line) -> None:
        """Write ``line``, so that it is there whatever happens next."""
        try:
            self._file.write(compact(line).encode() + b"\n")
            self._file.flush()
            os.fsync(self._file.fileno())
        except OSError as exc:
            raise ResultsError(f"{self.path} cannot be written: {exc.strerror or exc}") from None

    def close(self) -> None:
        with contextlib.suppress(OSError):  # it tries to write again what add could not
            self._file.close()


def write_table(
    directory: Path,
    lines: Iterable[Line],
    best: Collection[int] | None = None,
    *,
    constrained: bool = False,
) -> Path:
    """Write ``results.csv``: a row for each value that was measured, with the values of the
    parameters and the coordinates of its point. A candidate that failed, or is
    invalid, has a row that says why. ``best`` are the numbers of the best candidates of a
    search, which adds whether each is one of them and, if the search is ``constrained``, whether
    it meets the constraints."""
    path = directory / TABLE
    text = io.StringIO()
    csv.writer(text, lineterminator="\n").writerows(table(lines, best, constrained=constrained))
    try:
        replace(path, text.getvalue())
    except OSError as exc:
        raise ResultsError(f"{path} cannot be written: {exc.strerror or exc}") from None
    return path


def table(
    lines: Iterable[Line], best: Collection[int] | None = None, *, constrained: bool = False
) -> Iterator[Sequence[object]]:
    """The rows of :func:`write_table`, the first with the names of the columns."""
    rows = [(line, *each) for line in lines for each in _entries(line)]
    parameters = dict.fromkeys(name for line, *_ in rows for name in line["values"])
    axes = dict.fromkeys(name for *_, entry in rows for name in entry.get("at", {}))
    values = [_Column(name, [line["values"].get(name) for line, *_ in rows]) for name in parameters]
    places = [
        _Column(
            f"at {name}" if name in parameters else name,
            [entry.get("at", {}).get(name) for *_, entry in rows],
        )
        for name in axes
    ]
    yield [
        "candidate",
        *(title for column in values for title in column.titles),
        "outcome",
        *(("meets constraints",) if best is not None and constrained else ()),
        *(("best",) if best is not None else ()),
        "seconds",
        "measurement",
        *(title for column in places for title in column.titles),
        "metric",
        "value",
        "uncertainty",
        "unit",
        "entries",
        "why",
    ]
    for i, (line, name, metric, unit, entry) in enumerate(rows):
        yield [
            line["candidate"],
            *(cell for column in values for cell in column.cells(i)),
            line["outcome"],
            *(() if best is None else _judged(line, best, constrained)),
            line.get("seconds"),
            name,
            *(cell for column in places for cell in column.cells(i)),
            metric,
            entry.get("value"),
            entry.get("uncertainty"),
            unit,
            entry.get("entries"),
            entry.get("why") or (None if metric else line.get("why")),
        ]


def _judged(line: Line, best: Collection[int], constrained: bool) -> tuple[bool | None, ...]:
    """If ``constrained``, whether the candidate of ``line`` meets the constraints of its search,
    unknown where not all was measured; then whether it is one of the best."""
    meets = {"complete": True, "infeasible": False}.get(line["outcome"])
    chosen = line["candidate"] in best and "same_as" not in line
    return (meets, chosen) if constrained else (chosen,)


def _entries(line: Line) -> Iterator[tuple[str | None, str | None, str | None, dict[str, Any]]]:
    """Every value of ``line``: its measurement, its metric, its unit and the value itself; then,
    for a candidate that did not end well, an entry without a value, which says why."""
    for run in line["measured"].values():
        for metric, found in run["metrics"].items():
            for entry in found["values"]:
                yield run["measurement"], metric, found["unit"], entry
    if line["outcome"] in ("failed", "invalid"):
        yield None, None, None, {}


class _Column:
    """What one parameter or axis is in each row: numbers in one unit if all are, which its title
    then names, two columns for ranges, and texts otherwise."""

    def __init__(self, name: str, given: Sequence[object]) -> None:
        found = [None if each is None else _value(each) for each in given]
        there = [each for each in found if each is not None]
        ends = [end for each in there for end in _ends(each)]
        numbers = [end for end in ends if isinstance(end, Quantity)]
        self._ranges = any(isinstance(each, Interval) for each in there)
        self.titles: tuple[str, ...]
        if len(numbers) == len(ends) and len({each.unit for each in numbers}) == 1:
            unit = _readable(numbers)
            named = "" if unit == NUMBER else f" [{unit}]"
            names = (f"{name} min", f"{name} max") if self._ranges else (name,)
            self.titles = tuple(f"{each}{named}" for each in names)
            self._cells: list[tuple[object, ...]] = [
                (None,) * len(names)
                if each is None
                else tuple(_in(end, unit) for end in _ends(each))[: len(names)]
                for each in found
            ]
        else:
            self.titles = (name,)
            self._cells = [(None if each is None else _text(each),) for each in given]

    def cells(self, row: int) -> tuple[object, ...]:
        return self._cells[row]


def _readable(numbers: Sequence[Quantity]) -> str:
    """Of the units that ``numbers``, all of one kind, were written in, the one in which they read
    best: the one that keeps most of them nearest to 1 to 1000."""
    written = Counter(each.written for each in numbers)

    def apart(unit: str) -> float:  # how far, in powers of ten, they are outside 1 to 1000
        found = (abs(each.to(unit)) for each in numbers if each.value)
        return math.fsum(max(-math.log10(x), math.log10(x) - 3, 0) for x in found)

    return min(written, key=lambda unit: (round(apart(unit), 9), -written[unit]))


def _value(given: object) -> Value | str:
    try:
        return value_of(raw_of(given), NOWHERE)
    except (StudyError, TypeError):
        return str(given)


def _ends(value: Value | str) -> tuple[Value | str, Value | str]:
    return (value.min, value.max) if isinstance(value, Interval) else (value, value)


def _in(value: Value | str, unit: str) -> object:
    assert isinstance(value, Quantity)
    number = value.to(unit)
    return int(number) if number.is_integer() and abs(number) < 1e15 else number


def _text(given: object) -> str:
    if isinstance(given, bool):
        return str(given).lower()
    if isinstance(given, Mapping):
        return f"{given['min']} to {given['max']}"
    return ", ".join(map(str, given)) if isinstance(given, list | tuple) else str(given)
