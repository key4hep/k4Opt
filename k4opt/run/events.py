"""The files of events that a study made, deleted once nothing needs them any more."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path

from k4opt.execution.tasks import ATTEMPTS
from k4opt.plan import Checked
from k4opt.plan.cost import needed_again
from k4opt.plan.search import SEARCH, Use
from k4opt.run.candidates import CANDIDATES, CONFIRM, INSIDE, Row
from k4opt.run.keys import digest, first_event, number_of_events
from k4opt.run.problem import Problem
from k4opt.run.results import Line
from k4opt.study.samples import identity


class Events:
    """The events of the study in ``output``. A candidate that a search did not propose yet may
    share those of one that was measured, which are kept until the end; one of a search inside may
    share them with others within the same candidate, and they are kept until that ended."""

    def __init__(self, output: Path, checked: Checked, problem: Problem) -> None:
        self.output, self.checked, self.problem = output, checked, problem
        self._waiting: Counter[str] = Counter()
        self._wanted = set[tuple[int | None, int, Use]]()
        self._files: dict[str, set[str]] = {}
        self._held: dict[int, set[str]] = {}  # until the candidate of this number ended
        self._kept, self._shared = (
            {
                f"{name}/{stage}"
                for point, name in problem.samples.items()
                for stage in checked.plan.jobs[point]
                if (point.sample, stage) in again
            }
            for again in (*needed_again(checked.plan), set(), set())[:2]
        )

    def wanted(self, row: Row, use: Use = SEARCH, within: int | None = None) -> None:
        """``row`` is to be measured on the events of ``use``, ``within`` this candidate."""
        if (which := (within, row.number, use)) not in self._wanted:
            self._wanted.add(which)
            self._waiting.update(self._of(row, use).values())

    def made(
        self,
        row: Row,
        line: Line,
        use: Use = SEARCH,
        within: int | None = None,
    ) -> None:
        """``row`` has ended as ``line`` says."""
        waited = (which := (within, row.number, use)) in self._wanted
        self._wanted.discard(which)
        for name, what in self._of(row, use).items():
            if name in line.get("events", {}):
                self._files.setdefault(what, set()).add(line["events"][name])
            self._waiting[what] -= waited
            if name in self._kept:
                continue
            if within is not None and name in self._shared:
                self._held.setdefault(within, set()).add(what)
            else:
                self._delete(what)

    def ended(self, number: int) -> None:
        """The candidate ``number`` ended, with all that was measured within it."""
        for what in self._held.pop(number, ()):
            self._delete(what)

    def _delete(self, what: str) -> None:
        if self._waiting[what] <= 0:
            for path in self._files.pop(what, ()):
                file = (self.output / path).resolve()
                if file.is_relative_to(self.output.resolve()):  # never those of another study
                    file.unlink(missing_ok=True)

    def all_measured(self) -> None:
        """Delete what is left, such as the events of a simulation that was stopped."""
        for stage in ("simulation", "reconstruction"):
            there = f"{CANDIDATES}/*/samples/*/{stage}/{ATTEMPTS}/*/events.edm4hep.root"
            for where in (there, f"{INSIDE}/*/{there}", f"{CONFIRM}/{there}"):
                for path in self.output.glob(where):
                    path.unlink(missing_ok=True)

    def _of(self, row: Row, use: Use) -> dict[str, str]:
        """What the events of each stage of ``row`` are: the same text for the same events."""
        candidate, found = row.candidate, {}
        if candidate is None:  # it cannot be built
            return {}
        plan = self.checked.plan
        for point, name in self.problem.samples.items():
            sample = plan.samples[point.sample]
            which = [use.name, first_event(sample, use), identity(sample, point)]
            which.append(number_of_events(self.checked, sample) * use.factor)
            made: list[object] = [candidate.geometry, candidate.simulation[point.sample], which]
            for stage in plan.jobs[point]:
                if stage == "reconstruction":
                    made = [*made, candidate.reconstruction[point.sample]]
                    if edits := candidate.files[point.sample]:
                        made.append(sorted(map(list, edits.items())))
                found[f"{name}/{stage}"] = digest([stage, *map(_dicts, made)])
        return found


def _dicts(data: object) -> object:
    return dict(data) if isinstance(data, Mapping) else data


__all__: Sequence[str] = ("Events",)
