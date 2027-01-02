"""The candidates of a scan or of a search: what each is, what is still to be measured, and how it
ended, which is written down in the directory of the scan or search as it ends.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType

from k4opt.execution import RunError, Wait
from k4opt.plan import Candidate, Checked, candidate_of, candidates_of
from k4opt.plan.candidate import refused
from k4opt.plan.settings import written
from k4opt.run.lock import now
from k4opt.run.results import RESULTS, Line, ResultsFile, read_results, write_table
from k4opt.run.search import PROPOSALS, Search, best_of
from k4opt.study.reading import Raw
from k4opt.study.samples import MAX_POINTS
from k4opt.study.values import Quantity, Value

CANDIDATES, INSIDE, CONFIRM = "candidates", "inner", "confirm"
"""The directories beside the results: what was made for each candidate, and the search inside each,
which has its own results and candidates."""
SELECTED = "selected.jsonl"
"""The candidates chosen to be measured again, each with its round, in this order."""


@dataclass(frozen=True, slots=True)
class Row:
    """One candidate: its ``number``, from 1, what is ``chosen`` for the parameters that are
    varied, the ``values`` of these and of the formulas, as a study writes them, and the
    ``candidate`` they make. That is ``None`` for one that cannot be built or measured, which
    ``why`` says (``beyond``: a formula is beyond its limits), and for one for which a search inside
    still has to choose something."""

    number: int
    chosen: Mapping[str, Value]
    values: Mapping[str, Raw]
    candidate: Candidate | None
    why: str = ""
    beyond: bool = False


def rows_of(checked: Checked, most: int = MAX_POINTS) -> list[Row]:
    """The candidates of a scan, in the order in which they are measured."""
    every = candidates_of(checked.plan, most)
    return [row_of(checked, number, chosen) for number, chosen in enumerate(every, 1)]


def row_of(checked: Checked, number: int, chosen: Mapping[str, Value]) -> Row:
    """The candidate ``number`` of which so much is ``chosen``."""
    plan = checked.plan
    values, broken = plan.parameters.values(chosen)
    shown = {name: _shown(value) for name, value in chosen.items()}
    shown |= {
        name: _computed(values[name])
        for name, parameter in plan.parameters.each.items()
        if parameter.formula is not None and parameter.moves and name in values
    }
    why, candidate = next(iter(broken.values()), ""), None
    if not why and all(name in chosen for level in plan.parameters.levels for name in level):
        candidate = candidate_of(plan, values)
        why = refused(plan, candidate, checked.catalog)
    return Row(number, chosen, shown, None if why else candidate, why, bool(broken))


def _shown(value: Value | None) -> Raw:
    return None if value is None else written(value)


def _computed(value: Value | None) -> Raw:
    """The value of a formula."""
    return _shown(value.rounded() if isinstance(value, Quantity) else value)


def line_of(row: Row, outcome: str, why: str) -> Line:
    return {
        "candidate": row.number,
        "values": dict(row.values),
        "outcome": outcome,
        "why": why,
        "measured": {},
        "ended": now(),
    }


class Candidates:
    """The candidates in ``directory``: the ``rows`` of a scan, or what ``search`` proposes, there
    ``within`` a candidate of another search if there is one. ``lines`` holds how each ended, in
    this order, and ``missing`` the numbers of the others, which are to be measured or are being
    measured; with ``repeat_failed`` also those that failed. ``ended`` is told of each line. While
    the object is entered it writes the results."""

    def __init__(
        self,
        checked: Checked,
        directory: Path,
        rows: Sequence[Row] = (),
        search: Search | None = None,
        within: Row | None = None,
        *,
        repeat_failed: bool = False,
        ended: Callable[[Line], None] = lambda line: None,
    ) -> None:
        self.directory, self.rows, self.search = directory, list(rows), search
        self._checked, self._above, self._told = checked, within, ended
        if search is not None:
            self.rows = [self._row(n, each) for n, each in enumerate(search.proposed, 1)]
        self.lines = read_results(directory)
        if self.lines and max(self.lines) > len(self.rows):  # of a search
            raise RunError(
                f"{directory / PROPOSALS} does not hold all candidates of {RESULTS}, so the "
                "search cannot go on: start again with another --output"
            )
        self.missing = {
            row.number: None
            for row in self.rows
            if (line := self.lines.get(row.number)) is None
            or (repeat_failed and line["outcome"] == "failed")
        }
        self._left = iter([self.rows[number - 1] for number in self.missing])
        self._results: ResultsFile | None = None
        self.again: set[int] = set()

    def measure_again(self, numbers: Iterable[int]) -> None:
        """Measure the candidates ``numbers`` again, though they ended, and those that are the
        same; ``again`` holds them all."""
        numbers = set(numbers)
        self.again |= {row.number for row in self.rows if self._first(row.number) in numbers}
        self.missing = dict.fromkeys(sorted({*self.missing, *self.again}))
        self._left = iter([self.rows[number - 1] for number in self.missing])

    def __enter__(self) -> Candidates:
        self._results = ResultsFile(self.directory)
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        assert self._results is not None
        self._results.close()
        lines, search = self.sorted(), self.search
        minimize = [] if search is None else [each.minimize for each in search.told.objectives]
        best = best_of(minimize, lines) if search else None
        constrained = search is not None and bool(search.told.limits)
        write_table(self.directory, lines, best, constrained=constrained)

    @property
    def within(self) -> int | None:
        """The number of the candidate that these are tried for."""
        return None if self._above is None else self._above.number

    def sorted(self) -> list[Line]:
        """The lines by the number of their candidate."""
        return [line for _, line in sorted(self.lines.items())]

    def _row(self, number: int, chosen: Mapping[str, Value]) -> Row:
        before = {} if self._above is None else self._above.chosen
        return row_of(self._checked, number, {**before, **chosen})

    def _first(self, number: int) -> int:
        return number if self.search is None else self.search.first(number)

    def waiting(self) -> Iterator[Row]:
        """The candidates that are ``missing`` now, but for those that are others again."""
        return (self.rows[n - 1] for n in self.missing if self._first(n) == n)

    def next(self) -> Row | Wait | None:
        """What is measured next: a candidate that is missing, then what the search proposes.
        ``None`` if there is nothing any more, ``WAIT`` if it depends on what is being measured. A
        candidate that cannot be built ends here, as does one that was proposed before."""
        while True:
            row = next(self._left, None) or self._proposed()
            if row is None or isinstance(row, Wait):
                return row
            if (first := self._first(row.number)) != row.number:
                if first not in self.missing:
                    self._again(row, self.lines[first])
                continue  # else it ends with the first
            if not row.why:
                return row
            line = line_of(row, "invalid", row.why)
            if self.search is not None and row.beyond:
                line["violations"] = self.search.beyond(row.chosen)
            self.end(line)

    def _proposed(self) -> Row | Wait | None:
        if self.search is None:
            return None
        ended = [line for number, line in self.lines.items() if number not in self.missing]
        chosen = self.search.propose(ended, self.missing)
        if chosen is None or isinstance(chosen, Wait):
            return chosen
        row = self._row(len(self.rows) + 1, chosen)
        self.rows.append(row)
        self.missing[row.number] = None
        return row

    def end(self, line: Line) -> None:
        """The candidate of ``line`` ended, and with it those that are the same."""
        assert self._results is not None
        number = line["candidate"]
        if self.within is not None:
            line = {"within": self.within, **line}
        self._results.add(line)
        self.lines.pop(number, None)  # they are in the order in which they ended
        self.lines[number] = line
        del self.missing[number]
        self._told(line)
        for other in sorted(self.missing):
            if self._first(other) == number:
                self._again(self.rows[other - 1], line)

    def _again(self, row: Row, first: Line) -> None:
        """``row`` is what the candidate of the line ``first`` was, and ends as that did."""
        line = line_of(row, first["outcome"], first["why"])
        line |= {key: first[key] for key in ("objectives", "violations") if key in first}
        line["same_as"] = first["candidate"]
        self.end(line)


class Confirmations:
    """The best candidates of ``search``, measured again in ``directory``: each in the round it was
    chosen in, on new events. ``lines`` holds how each ended, by number, and ``ended`` is told of
    each line. While the object is entered it writes the results."""

    def __init__(
        self, directory: Path, search: Search, *, ended: Callable[[Line], None] = lambda line: None
    ) -> None:
        self.directory, self.search, self.within = directory, search, None
        self._told = ended
        self.lines = read_results(directory)
        self.rounds: dict[int, int] = {}
        path = directory / SELECTED
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            text = ""
        except OSError as exc:
            raise RunError(f"{path} cannot be read: {exc.strerror or exc}") from None
        try:
            for line in text.splitlines():
                found = json.loads(line)
                self.rounds[int(found["candidate"])] = int(found["round"])
        except (ValueError, KeyError, TypeError):
            raise RunError(f"{path} is damaged: start again with another --output") from None
        self._results: ResultsFile | None = None

    def __enter__(self) -> Confirmations:
        self.directory.mkdir(exist_ok=True)
        self._results = ResultsFile(self.directory)
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        assert self._results is not None
        self._results.close()
        write_table(self.directory, [line for _, line in sorted(self.lines.items())])

    def choose(self, numbers: Sequence[int]) -> int | None:
        """``numbers`` are the best now. Those not chosen before are in a new round, which is
        written down before anything is measured: its number, ``None`` if there is none."""
        new = [number for number in numbers if number not in self.rounds]
        if not new:
            return None
        round_ = max(self.rounds.values(), default=0) + 1
        path = self.directory / SELECTED
        try:
            with path.open("ab") as file:
                for number in new:
                    file.write(json.dumps({"candidate": number, "round": round_}).encode() + b"\n")
                file.flush()
                os.fsync(file.fileno())
        except OSError as exc:
            raise RunError(f"{path} cannot be written: {exc.strerror or exc}") from None
        self.rounds |= dict.fromkeys(new, round_)
        return round_

    def forget(self) -> None:
        """Drop the candidates chosen and their confirmations: results measured again may make
        others the best, which are chosen once the search ended, as in a new study."""
        for name in (SELECTED, RESULTS):
            path = self.directory / name
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                raise RunError(f"{path} cannot be removed: {exc.strerror or exc}") from None
        self.rounds, self.lines = {}, {}

    def missing(self, repeat_failed: bool) -> list[int]:
        """The candidates chosen whose confirmation did not end, or failed if ``repeat_failed``."""
        return [
            number
            for number in self.rounds
            if (line := self.lines.get(number)) is None
            or (repeat_failed and line["outcome"] == "failed")
        ]

    def end(self, line: Line) -> None:
        assert self._results is not None
        self._results.add(line)
        self.lines.pop(line["candidate"], None)
        self.lines[line["candidate"]] = line
        self._told(line)


__all__: Sequence[str] = (
    "CANDIDATES",
    "CONFIRM",
    "Candidates",
    "Confirmations",
    "Row",
    "line_of",
    "row_of",
    "rows_of",
)
