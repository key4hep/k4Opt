"""A study while it runs: what is measured next, and what is written down as each candidate ends.

With a search inside each candidate, that search runs first, in ``inner/000003`` for candidate 3.
Then its best candidate is measured again on events of its own, and this is what candidate 3 is: a
winner looks better on the events that selected it than it is.
"""

from __future__ import annotations

import contextlib
import itertools
import json
import math
import os
import shlex
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from k4opt.execution import (
    WAIT,
    Activity,
    EvaluationSession,
    Rejected,
    RunError,
    RunOutcome,
    RunRequest,
    Wait,
)
from k4opt.execution.statistics import Statistics
from k4opt.measurement.values import NOWHERE
from k4opt.plan import Checked
from k4opt.plan.search import SEARCH, Use
from k4opt.record.write import SUMMARY_NAME, unused_local
from k4opt.run.candidates import (
    CANDIDATES,
    CONFIRM,
    INSIDE,
    Candidates,
    Confirmations,
    Row,
    line_of,
    row_of,
)
from k4opt.run.events import Events
from k4opt.run.keep import Keeper
from k4opt.run.keys import TOLD, Keys, changed
from k4opt.run.measured import Reader
from k4opt.run.results import Line, named
from k4opt.run.search import Search, to_confirm
from k4opt.run.spec import Problem
from k4opt.software.keep import DIRECTORY as KEPT
from k4opt.study import Document
from k4opt.study.values import value_of
from k4opt.terminal import homed
from k4opt.usercode import source_of
from k4opt.workspace import as_given

_CLASS = {"measurement", "results"}
"""The parts of a key that a class changes: its own, and those of what reads its results."""

RUNS = "runs"
"""The directory of a workspace that its studies go into without ``--output``, by their names."""

STOPS_AFTER = 5
"""So many candidates that fail in a row stop a study: what fails them is not the candidates."""


@dataclass(slots=True)
class Told:
    """Who is told what happens: ``warn`` of what a person should know, ``ended`` of each candidate
    as it ends, ``activity`` of what runs, and ``status`` of what is waited for. ``going_on`` is
    told, as a study goes on, how many of its candidates ended before and are not measured again,
    and how many trials inside the others and confirmations."""

    warn: Callable[[str], None] = field(default=lambda message: None)
    ended: Callable[[Line], None] = field(default=lambda line: None)
    activity: Callable[[Activity], None] | None = None
    status: Callable[[str], None] | None = None
    going_on: Callable[[int, int], None] = field(default=lambda candidates, others: None)


@dataclass(slots=True)
class _Inside:
    """The search inside the candidate ``row``, and the number of the ``best`` that it tried, once
    this is measured again."""

    row: Row
    tried: Candidates
    best: int | None = None


@dataclass(frozen=True, slots=True)
class _Asked:
    """What a session evaluates: ``row``, one of ``candidates``, on the events of ``use``; the best
    of what was tried ``inside`` a candidate if there is a search."""

    row: Row
    candidates: Candidates | Confirmations
    use: Use
    inside: _Inside | None = None


class Running:
    """The study in ``output`` while it runs: the ``rows`` of a scan, or a search; ``command``,
    the one it runs with, says the profile that the commands it suggests keep."""

    def __init__(
        self,
        output: Path,
        study: str,
        checked: Checked,
        problem: Problem,
        rows: Sequence[Row],
        session: EvaluationSession,
        told: Told,
        *,
        delete_events: bool,
        reuse: Sequence[Path] = (),
        repeat_failed: bool,
        command: Sequence[str] = (),
    ) -> None:
        self.output, self.study, self.checked, self.problem = output, study, checked, problem
        self._command = command
        self.session, self.told, self._repeat = session, told, repeat_failed
        plan = checked.plan
        search = None if plan.search is None else Search(plan, plan.search, output)
        self.top = Candidates(
            checked, output, rows, search, repeat_failed=repeat_failed, ended=self._told
        )
        self._statistics: dict[Use, Statistics] = {}
        self.keys = Keys(problem, session.identity())
        self.reader = Reader(output, checked, problem, self.keys)
        self.events = Events(output, checked, problem) if delete_events else None
        self._others = reuse
        self.confirmations = None
        if search is not None and search.told.confirm is not None:
            self.confirmations = Confirmations(output / CONFIRM, search, ended=self.told.ended)
        self._confirming = 0  # confirmations under way
        self._running: dict[int, _Inside] = {}  # by the number of the candidate
        self._asked: dict[Path, _Asked] = {}
        self._unused = set[str]()
        self._failures = 0  # in a row

    @property
    def _last(self) -> Use:
        """What the events of a candidate were for whose result counts."""
        search = self.checked.plan.search
        return SEARCH if search is None else search.uses[-1]

    def check(self) -> None:
        """Raise if what is finished was not measured with what is there now. With
        ``repeat_failed``, what was measured with a class that changed since is measured again,
        and the candidates to confirm are chosen again if a candidate is."""
        stale = {
            row.number
            for row in self.top.rows
            if (line := self.top.lines.get(row.number))
            and self._stale(self._whole(row, line), line, self._last)
        }
        inner = self.checked.plan.search is not None and self.checked.plan.search.inner is not None
        tried = {
            row.number: self._tried(row)
            for row in (self.top.rows if inner else ())
            if self._inner(row).is_dir()
        }
        stale |= {number for number, each in tried.items() if each.again}  # then the candidate
        self.top.measure_again(stale)
        confirmations, search = self.confirmations, self.top.search
        if confirmations is not None and search is not None:
            for number, line in confirmations.lines.items():  # raises if more than a class changed
                row = self._whole(self.top.rows[number - 1], self.top.lines[number])
                self._stale(row, line, search.told.confirming(line["round"]))  # then so is number
        if stale and confirmations is not None:  # the best may be others now
            confirmations.forget()
        if again := len(stale & self.top.lines.keys()):  # of those that ended
            are, then = ("are", "they were") if again > 1 else ("is", "it was")
            self.told.warn(
                f"{again} candidate{'s' * (again > 1)} {are} measured again: a class changed "
                f"since {then} measured"
            )
        ended = [number for number in self.top.lines if number not in self.top.missing]
        others = sum(
            len(each.lines.keys() - each.missing.keys())
            for number, each in tried.items()
            if number in self.top.missing
        )
        if confirmations is not None:
            others += len(confirmations.lines.keys() - set(confirmations.missing(self._repeat)))
        self.told.going_on(len(ended), others)

    def _stale(self, row: Row, line: Line, use: Use) -> bool:
        """Whether the result ``line`` of ``row`` is to be measured again, as its class changed
        and ``repeat_failed`` asks for it. Raises if anything else changed."""
        if row.candidate is None or not line["measured"]:
            return False
        now, stale = self.keys.of(row.candidate, use), False
        for binding, run_ in line["measured"].items():
            parts = list(changed(run_["key"], now[binding]))
            if not parts:
                continue
            measurement, document = run_["measurement"], self.checked.plan.document
            given = (document, self.output, self._command)
            if set(parts) <= _CLASS and self._repeat:
                stale = True
                continue
            if set(parts) <= _CLASS:
                raise RunError(
                    f"the class of {measurement} changed since it was measured for candidate "
                    f"{named(line)}. Measure the results of it again: {again(*given)}; or start "
                    f"a new study that takes over what is still the same: {elsewhere(*given)}"
                )
            told = " and ".join(TOLD[part] for part in parts)
            head = f"{told} changed since {measurement} was measured for candidate {named(line)}"
            if "software" in parts:  # on other software, nothing is taken over
                summary = self.output / line.get("directory", "") / SUMMARY_NAME
                if how := "; ".join(self.keys.software_changes(summary, self.output / KEPT)):
                    head += f" ({how})"
                raise RunError(
                    f"{head}. Undo the change, or start a new study: "
                    f"{elsewhere(*given, reuse=False)}"
                )
            raise RunError(
                f"{head}. Undo the change, or start a new study that takes over what is still the "
                f"same: {elsewhere(*given)}"
            )
        return stale

    def _whole(self, row: Row, line: Line) -> Row:
        """``row`` with what a search inside chose, as its ``line`` says."""
        if not line.get("inner", {}).get("candidate"):
            return row
        level = self.checked.plan.parameters.levels[1]
        chosen = {name: value_of(line["values"][name], NOWHERE) for name in level}
        return row_of(self.checked, row.number, {**row.chosen, **chosen})

    def finish(self) -> list[Line]:
        """Measure what is missing, and return what is known of each candidate."""
        keeper = Keeper(self.output, self.told.warn)
        keeper.open(self.session.identity(), self._strategies())
        self._go_on()
        if self.events is not None:
            for row in self.top.waiting():
                self.events.wanted(row)
            for line in self.top.lines.values():
                if line["candidate"] not in self.top.missing:  # else its events serve again
                    row = self._whole(self.top.rows[line["candidate"] - 1], line)
                    self.events.made(row, line, self._last)
        try:
            with contextlib.ExitStack() as held:
                held.enter_context(self.top)
                if self.confirmations is not None:
                    held.enter_context(self.confirmations)
                evaluations = held.enter_context(
                    self.session.evaluate_each(self._requests(), activity=self.told.activity)
                )
                for request, outcome in evaluations:
                    self._evaluated(self._asked.pop(Path(request.output)), outcome, keeper)
            if self.events is not None:
                self.events.all_measured()
        except RunError as exc:  # what it names is the session's
            told = self.reader.told
            exc.args = tuple(told(x) if isinstance(x, str) else x for x in exc.args)
            raise
        finally:
            for inside in self._running.values():
                inside.tried.__exit__(None, None, None)
        return self.top.sorted()

    def _strategies(self) -> dict[int, dict[str, Any]]:
        """The strategies of one's own, whose code is kept with the study, by level."""
        return {
            level: {
                "name": search.strategy,
                "source": source_of(search.own.cls),
                "files": search.own.files,
            }
            for level, search in enumerate(self.checked.plan.searches, 1)
            if search.own is not None
        }

    def _go_on(self) -> None:
        """Let what was made before serve again."""
        there = [
            each
            for where in (CANDIDATES, f"{INSIDE}/*/{CANDIDATES}", f"{CONFIRM}/{CANDIDATES}")
            for each in sorted(self.output.glob(f"{where}/*"))
            if each.is_dir()
        ]
        said = len(self.session.warnings)
        for other in self._others:  # the stages of another study serve only where they are equal
            self.session.reuse([other])
        for warning in self.session.warnings[said:]:
            self.told.warn(warning)
        if not there:
            return
        whole = [each for each in there if (each / SUMMARY_NAME).is_file()]
        self.session.reuse(whole, resumed=True)
        stopped = {each: self._made_for(each) for each in there if each not in whole}
        self.session.recover(stopped)
        if (unknown := self.session.unknown_inputs()) is not None and self.top.lines:
            self.told.warn(unknown)

    # --- what is measured next --------------------------------------------------------------------

    def _requests(self) -> Iterator[RunRequest | Wait]:
        """What is measured next: first what candidates under way need, then other candidates."""
        while True:
            found = next(filter(None, map(self._inside, list(self._running.values()))), None)
            if found is not None:
                yield found
                continue
            row = self.top.next()
            if isinstance(row, Row):
                if (request := self._begun(row)) is not None:
                    yield request
            elif row is not None or self._running:
                yield WAIT
            elif self.confirmations is not None and self.top.missing:
                yield WAIT  # the best are chosen once all have ended
            else:
                yield from self._confirm()
                return

    def _confirm(self) -> Iterator[RunRequest | Wait]:
        """Measure the best candidates again, on new events, once the search ended."""
        confirmations, search = self.confirmations, self.top.search
        if confirmations is None or search is None:
            return
        told = search.told
        assert told.confirm is not None
        minimize = [each.minimize for each in told.objectives]
        confirmations.choose(to_confirm(minimize, self.top.lines.values(), told.confirm.candidates))
        for number in confirmations.missing(self._repeat):
            row = self._whole(self.top.rows[number - 1], self.top.lines[number])
            use = told.confirming(confirmations.rounds[number])
            if why := self._short(use):
                confirmations.end(self._confirmed(line_of(row, "failed", why), use))
                continue
            self._confirming += 1
            yield self._request(_Asked(row, confirmations, use))
        while self._confirming:
            yield WAIT

    def _short(self, use: Use) -> str:
        """Why the files of a sample hold too few events for ``use``, empty if they do not."""
        plan = self.checked.plan
        for name in dict.fromkeys(point.sample for point in plan.jobs):
            sample = plan.samples[name]
            counts = [each.events for each in self.checked.files.get(name, ())]
            if sample.source == "particle" or sample.events is None or None in counts:
                continue
            end = sample.skip + (use.after + use.factor) * sample.events
            if (there := sum(each or 0 for each in counts)) < end:
                return f"the files of {name} hold {there:,} events, and {use.name} reads {end:,}"
        return ""

    def _confirmed(self, line: Line, use: Use) -> Line:
        """``line``, the confirmation of a candidate on the events of ``use``. It gives no verdict:
        its ``limits`` say how far each value is from its limit, in units of its uncertainty."""
        line = {**line, "round": int(use.name.rpartition(" ")[2])}
        if line["outcome"] == "infeasible":
            line |= {"outcome": "complete", "why": ""}
        return line

    def _begun(self, row: Row) -> RunRequest | None:
        """The candidate ``row`` begins; ``None``: with the search inside it."""
        if row.candidate is not None:
            return self._request(_Asked(row, self.top, SEARCH))
        tried = self._tried(row)
        self._running[row.number] = _Inside(row, tried.__enter__())
        if self.events is not None:
            for each in tried.waiting():
                self.events.wanted(each, within=row.number)
            for line in tried.lines.values():
                if line["candidate"] not in tried.missing:
                    self.events.made(tried.rows[line["candidate"] - 1], line, within=row.number)
        return None

    def _inside(self, inside: _Inside) -> RunRequest | None:
        """What is measured next for a candidate with a search inside, if anything can be now."""
        if inside.best is not None:
            return None  # it is being measured
        tried = inside.tried
        row = tried.next()
        if isinstance(row, Row):
            return self._request(_Asked(row, tried, SEARCH))
        if row is not None or tried.missing:
            return None
        assert tried.search is not None
        inside.best = tried.search.winner(tried.lines.values())
        if inside.best is None:
            self._end(inside, self._none(inside))
            return None
        best = row_of(self.checked, inside.row.number, tried.rows[inside.best - 1].chosen)
        return self._request(_Asked(best, self.top, self._last, inside))

    def _request(self, asked: _Asked) -> RunRequest:
        row, candidates = asked.row, asked.candidates
        assert row.candidate is not None
        if self.events is not None:
            self.events.wanted(row, asked.use, candidates.within)
        first = candidates.directory / CANDIDATES / f"{row.number:06}"
        directory, again = first, 1
        while (directory / SUMMARY_NAME).exists():  # it was measured, and is measured again
            again += 1
            directory = first.with_name(f"{first.name}-{again}")
        self._asked[directory] = asked
        search = candidates.search
        return RunRequest(
            self.problem.chosen(row.candidate, asked.use),
            directory,
            self._statistics_of(asked.use),
            run=self._made_for(directory),
            judging=None if search is None else self.problem.judging(search.told),
            again=directory.exists(),
        )

    def _statistics_of(self, use: Use) -> Statistics:
        if use not in self._statistics:
            self._statistics[use] = self.problem.statistics(use)
        return self._statistics[use]

    def _made_for(self, directory: Path) -> dict[str, Any]:
        made: dict[str, Any] = {"study": self.study}
        made["candidate"] = int(directory.name.partition("-")[0])
        if (above := directory.parent.parent) == self.output / CONFIRM:
            made["confirm"] = True
        elif above != self.output:
            made["within"] = int(above.name)
        return made

    def _inner(self, row: Row) -> Path:
        return self.output / INSIDE / f"{row.number:06}"

    def _tried(self, row: Row) -> Candidates:
        """The candidates of the search inside ``row``."""
        plan, directory = self.checked.plan, self._inner(row)
        assert plan.search is not None
        assert plan.search.inner is not None
        search = Search(plan, plan.search.inner, directory)
        directory.mkdir(parents=True, exist_ok=True)
        repeat = self._repeat
        tried = Candidates(
            self.checked, directory, (), search, row, repeat_failed=repeat, ended=self._told
        )
        tried.measure_again(
            each.number
            for each in tried.rows
            if (line := tried.lines.get(each.number)) and self._stale(each, line, SEARCH)
        )
        return tried

    # --- what ended -------------------------------------------------------------------------------

    def _evaluated(
        self, asked: _Asked, outcome: RunOutcome | Rejected | Exception, keeper: Keeper
    ) -> None:
        if isinstance(outcome, Exception):
            raise outcome
        if isinstance(outcome, Rejected):
            line = self.reader.rejected(asked.row, outcome)
        else:
            line = self.reader.line(asked.row, outcome.run_dir, asked.candidates.search, asked.use)
            self._say_unused(outcome.run_dir)
            keeper.trial(outcome.run_dir)
        if isinstance(asked.candidates, Confirmations):
            self._confirming -= 1
            line = self._confirmed(line, asked.use)
        if asked.inside is not None:
            self._end(asked.inside, line)
        else:
            asked.candidates.end(line)
        if self.events is not None:
            within = asked.candidates.within
            self.events.made(asked.row, line, asked.use, within)
        if self._failures >= STOPS_AFTER:
            raise RunError(
                f"{STOPS_AFTER} candidates in a row failed, so the study stops; "
                f"the last: {line['why']}\nWhat failed is measured again with --repeat-failed"
            )

    def _end(self, inside: _Inside, line: Line) -> None:
        """The candidate with this search ``inside`` ended, as ``line`` says."""
        directory = inside.tried.directory.relative_to(self.output).as_posix()
        line["inner"] = {"candidate": inside.best, "directory": directory}
        inside.tried.__exit__(None, None, None)
        del self._running[inside.row.number]
        self.top.end(line)
        if self.events is not None:
            self.events.ended(inside.row.number)

    def _none(self, inside: _Inside) -> Line:
        """The line of a candidate for which the search inside found nothing that can be used."""
        lines = [line for line in inside.tried.lines.values() if "same_as" not in line]
        for outcome in ("failed", "inconclusive", "invalid"):
            if those := [line for line in lines if line["outcome"] == outcome]:
                last = those[-1]
                why = f"no candidate of inner can be used; {named(last)}: {last['why']}"
                found = line_of(inside.row, outcome, why)
                beyond = [each["violations"] for each in those if "violations" in each]
                known = [each for each in beyond if None not in each]
                if outcome == "invalid" and known:
                    found["violations"] = min(known, key=_missed)
                return found
        return line_of(inside.row, "invalid", "the strategy of inner proposed no candidate")

    def _told(self, line: Line) -> None:
        """A candidate ended. One without a candidate inside that can be used does not count again
        as failed, nor does a trial inside one or a candidate that was not measured again."""
        repeated, inside = "same_as" in line, "within" in line
        if not repeated and not inside and (line["measured"] or "inner" not in line):
            self._failures = self._failures + 1 if line["outcome"] == "failed" else 0
        self.told.ended(line)

    def _say_unused(self, directory: Path) -> None:
        """Warn, once, of a local build that no simulation or reconstruction read: the study
        measures the one of the software in its place."""
        summary = json.loads((directory / SUMMARY_NAME).read_text(encoding="utf-8"))
        for path in unused_local(summary):
            if path not in self._unused:
                self._unused.add(path)
                self.told.warn(f"nothing that ran used your local build {homed(path)}")


def _missed(violations: Sequence[float]) -> float:
    return math.fsum(max(each, 0) for each in violations)


def again(document: Document, output: Path, command: Sequence[str] = ()) -> str:
    """The command that goes on with the study of ``document`` in ``output``, measuring again what
    failed and what a class that changed measured, as a person types it here; on the profile of
    ``command``, the one the study runs with now."""
    return _typed([*_run(document, output, command), "--repeat-failed"])


def elsewhere(
    document: Document, output: Path, command: Sequence[str] = (), *, reuse: bool = True
) -> str:
    """The command that starts the study of ``document`` in ``output`` again as a new study, which
    with ``reuse`` takes over what is still the same, as a person types it here; on the profile of
    ``command``, the one the study runs with now."""
    new = next(
        path
        for number in itertools.count(2)
        if not (path := output.with_name(f"{output.name}-{number}")).exists()
    )
    words = _run(document, new, command)
    return _typed([*words, *(("--reuse", shown_path(output)) if reuse else ())])


def _run(document: Document, output: Path, command: Sequence[str]) -> list[str]:
    """``k4opt run`` of ``document`` into ``output`` (named unless it is the one of no
    ``--output``), with the ``--on``, ``--max-events`` and ``--delete-events`` of ``command``."""
    words = ["k4opt", "run", shown_path(document.root / document.name)]
    default = as_given(str(document.root / RUNS / Path(document.name).stem))
    if os.path.realpath(as_given(str(output))) != os.path.realpath(default):
        words += ["--output", shown_path(output)]
    if command:
        from k4opt.cli import build_parser

        given = build_parser().parse_args(command)
        if on := getattr(given, "on", None):
            words += ["--on", on]
        if (most := getattr(given, "max_events", None)) is not None:
            words += ["--max-events", str(most)]
        words += ["--delete-events"] if getattr(given, "delete_events", False) else []
    return words


def _typed(words: Sequence[str]) -> str:
    """``words`` as a shell reads them: a path in the home directory as ``~/...``, which it
    expands."""
    return " ".join(
        f"~/{shlex.quote(word[2:])}" if word.startswith("~/") else shlex.quote(word)
        for word in words
    )


def shown_path(path: Path) -> str:
    """``path`` as a person has it: relative to here if it is below, else with ``~``."""
    given, here = as_given(str(path)), as_given(os.getcwd())
    return os.path.relpath(given, here) if given.startswith(f"{here}/") else homed(given)


__all__: Sequence[str] = ("RUNS", "Running", "Told", "again", "elsewhere", "shown_path")
