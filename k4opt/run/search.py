"""A search while it runs: what its strategy learns from the results, and what it proposes.

Each proposal is written down before anything is measured for it, and the strategy sees the trials
in the order in which they ended. So a search that was stopped goes on as if it had not been.
"""

from __future__ import annotations

import json
import math
import os
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, cast

from k4opt.errors import ConfigError
from k4opt.execution import WAIT, Wait
from k4opt.jsonio import compact
from k4opt.measurement.values import NOWHERE
from k4opt.plan import Plan
from k4opt.plan.proposals import number_of, proposed, ranges_of
from k4opt.plan.search import Formulas, named
from k4opt.plan.search import Search as Told
from k4opt.plan.settings import written
from k4opt.run.keys import digest
from k4opt.run.results import Line, ResultsError
from k4opt.strategy import Grid, State, Stop, Strategy, Trial
from k4opt.study.samples import Point
from k4opt.study.values import Value, value_of

PROPOSALS = "proposals.jsonl"
"""The candidates that the strategy proposed, in their order: a line for each."""


def strategy_of(search: Told) -> type[Strategy]:
    """The strategy of ``search``. Raises :class:`ConfigError` if what it needs is not
    installed."""
    if search.own is not None:
        return search.own.cls
    if search.strategy == "grid":
        return Grid
    install = "python -m pip install 'optuna>=4.4,<6'"
    try:
        import optuna  # installed only where it is used
    except ModuleNotFoundError:
        raise ConfigError(
            f"strategy: optuna needs Optuna, which is not installed here: {install}"
        ) from None
    if tuple(map(int, re.findall(r"\d+", optuna.__version__)[:2])) < (4, 4):
        raise ConfigError(
            f"strategy: optuna needs Optuna 4.4 or newer, this is {optuna.__version__}: {install}"
        )
    from k4opt.strategy.tpe import TPE

    return TPE


def _rng(seed: int) -> Any:
    """The random numbers of a strategy; NumPy is imported only where a search runs."""
    import numpy as np

    return np.random.default_rng(seed)


def proposals_in(text: str, path: Path) -> tuple[list[dict[str, Any]], bool]:
    """The values of each proposal in ``text``, the ``proposals.jsonl`` at ``path``, and whether
    its last line says the strategy has nothing more. A line not written in full is left out."""
    found: list[dict[str, Any]] = []
    *lines, _ = text.split("\n")
    for number, line in enumerate(lines, 1):
        try:
            data = json.loads(line)
        except ValueError:
            data = None
        if isinstance(data, dict) and data.get("stopped") is True and number == len(lines):
            return found, True
        if not isinstance(data, dict) or not isinstance(data.get("values"), dict):
            raise ResultsError(f"{path}:{number} is damaged")
        found.append(data["values"])
    return found, False


class Search:
    """The search ``told`` of ``plan``, whose proposals are in ``directory``."""

    def __init__(self, plan: Plan, told: Told, directory: Path) -> None:
        self.told = told
        level = plan.searches.index(told)
        seed = plan.document.data.get("seed") if told.seed is None else told.seed
        self._seed = [seed, *["inner"] * level, "strategy"]
        self._strategy = strategy_of(told)
        self._path = directory / PROPOSALS
        self._level = plan.parameters.levels[level]
        self._ranges = ranges_of(self._level)
        self._formulas = Formulas(plan.parameters)
        self._sizes = [each.size for each in self.told.limits] + self._formulas.sizes
        self.stopped = False  # the strategy has nothing more: the last line says so
        self.proposed = self._read()

    def _read(self) -> list[dict[str, Value]]:
        """What was proposed so far."""
        try:
            text = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as exc:
            raise ResultsError(f"{self._path} cannot be read: {exc}") from None
        found = []
        lines, self.stopped = proposals_in(text, self._path)
        for number, values in enumerate(lines, 1):
            try:
                found.append({name: value_of(values[name], NOWHERE) for name in self._level})
            except (ValueError, KeyError, TypeError):
                raise ResultsError(f"{self._path}:{number} is damaged") from None
        rest = text.rsplit("\n", 1)[-1]
        if rest:  # a line that was never written in full: nothing was measured for it
            os.truncate(self._path, len(text.encode()) - len(rest.encode()))
        return found

    def first(self, number: int) -> int:
        """The first candidate with the values of the candidate ``number``: itself, unless the
        strategy proposed them again."""
        return self.proposed.index(self.proposed[number - 1]) + 1

    def propose(
        self, ended: Iterable[Line], running: Collection[int]
    ) -> dict[str, Value] | Wait | None:
        """The next candidate, which is written down. ``None`` if there is none any more: the
        strategy has nothing left, or as many as were asked for were proposed; ``WAIT`` if it
        decides once another candidate ended. ``ended`` are the results in the order in which they
        came, and ``running`` the numbers of those that are measured now."""
        number = len(self.proposed) + 1
        if self.stopped or (self.told.trials is not None and number > self.told.trials):
            return None
        try:
            chosen = proposed(
                self.told,
                self._strategy,
                self._level,
                [self._trial(line) for line in ended],
                [Trial(self._numbers(each), "running") for each in sorted(running)],
                self._sizes,
                _rng(int(digest([*self._seed, number]), 16)),
            )
        except Stop:
            self._write({"stopped": True})
            self.stopped = True
            return None
        if chosen is None:
            return WAIT
        if chosen in self.proposed and self.proposed.index(chosen) + 1 in running:
            return WAIT  # it is the same as one still measured: what that gives may change it
        self._write({"candidate": number, "values": {n: written(v) for n, v in chosen.items()}})
        self.proposed.append(chosen)
        return chosen

    def _write(self, line: Mapping[str, object]) -> None:
        try:
            with self._path.open("ab") as file:
                file.write(compact(line).encode() + b"\n")
                file.flush()
                os.fsync(file.fileno())
        except OSError as exc:
            message = f"{self._path} cannot be written: {exc.strerror or exc}"
            raise ResultsError(message) from None

    def _numbers(self, number: int) -> dict[str, str | bool | float]:
        """The candidate ``number`` as a strategy sees it."""
        return {
            name: number_of(value, self._ranges[name])
            for name, value in self.proposed[number - 1].items()
        }

    def _trial(self, line: Line) -> Trial:
        found = line.get("objectives") or []
        signs = [1 if each.minimize else -1 for each in self.told.objectives]
        beyond = line.get("violations") or []
        return Trial(
            self._numbers(line["candidate"]),
            cast(State, line["outcome"]),
            tuple(sign * each["value"] for sign, each in zip(signs, found, strict=False)),
            tuple(each.get("uncertainty") for each in found),
            tuple(math.inf if each is None else each for each in beyond),
        )

    def winner(self, lines: Iterable[Line]) -> int | None:
        """The best candidate of ``lines``, by number: if none is within all limits, the one that
        misses them least, each limit measured by its size. ``None`` if no candidate was measured
        in full."""
        lines = list(lines)
        if best := best_of([each.minimize for each in self.told.objectives], lines):
            return best[0]
        missed = {
            line["candidate"]: sum(
                max(each, 0) / (size or 1)
                for each, size in zip(line["violations"], self._sizes, strict=True)
            )
            for line in lines
            if line["outcome"] == "infeasible" and "same_as" not in line
        }
        return min(sorted(missed), key=lambda number: missed[number]) if missed else None

    def beyond(self, chosen: Mapping[str, Value]) -> list[float | None]:
        """How far a candidate is beyond the limit of each formula; ``None`` where one has no
        value."""
        return [None if math.isinf(d) else d for d in self._formulas.distances(chosen)]

    def decided(
        self, value: Mapping[Point, Mapping[str, Any]]
    ) -> tuple[list[dict[str, Any]], list[float], list[str]]:
        """What the objectives are, how far each limit is missed and, for those that are, what a
        person is told, for a candidate with the entry ``value`` of each point."""
        objectives = [
            {"name": named(each.point), "unit": each.unit, "metric": each.point.sample}
            | {k: v for k, v in value[each.point].items() if k in ("at", "value", "uncertainty")}
            for each in self.told.objectives
        ]
        distances, missed = [], []
        for limit in self.told.limits:
            is_ = value[limit.point]["value"]
            distances.append(limit.distance(is_))
            if distances[-1] > 0:
                unit = "" if limit.unit == "1" else f" {limit.unit}"
                missed.append(f"{named(limit.point)} is {is_:.6g}{unit}, {limit.goal}")
        return objectives, distances, missed

    @property
    def points(self) -> list[Point]:
        """The values that decide."""
        return [each.point for each in self.told.objectives] + [
            each.point for each in self.told.limits
        ]


def best_of(minimize: Sequence[bool], lines: Iterable[Line]) -> list[int]:
    """The candidates, by number, that are the best of ``lines``, whose objectives are to be small
    or, where ``minimize`` is false, large: one for one objective, else all those that no other
    candidate beats. None if no candidate is complete."""
    signs = [1 if each else -1 for each in minimize]
    found = {
        line["candidate"]: [s * o["value"] for s, o in zip(signs, line["objectives"], strict=True)]
        for line in lines
        if line["outcome"] == "complete" and "same_as" not in line
    }
    if len(signs) == 1:
        return [min(sorted(found), key=lambda number: found[number])] if found else []
    return [number for number in sorted(found) if not _beaten(found[number], found.values())]


def to_confirm(minimize: Sequence[bool], lines: Iterable[Line], most: int) -> list[int]:
    """The candidates of ``lines``, by number, to measure again: at most ``most`` of those that are
    complete. For one objective the best, in their order. For several, candidates spread over the
    front: the best in each objective first, then always the one farthest from those chosen, each
    objective measured by its range on the front. One that is the same for all does not count."""
    signs = [1 if each else -1 for each in minimize]
    found = {
        line["candidate"]: [s * o["value"] for s, o in zip(signs, line["objectives"], strict=True)]
        for line in lines
        if line["outcome"] == "complete" and "same_as" not in line
    }
    if len(signs) == 1:
        return sorted(found, key=lambda number: (found[number], number))[:most]
    front = [number for number in sorted(found) if not _beaten(found[number], found.values())]
    ends = [
        (min(each), max(each)) for each in zip(*(found[number] for number in front), strict=True)
    ]
    scaled = {
        number: [
            (x - low) / (high - low)
            for x, (low, high) in zip(found[number], ends, strict=True)
            if high > low
        ]
        for number in front
    }
    counted = range(len(next(iter(scaled.values()), [])))  # the objectives that differ on it
    chosen = sorted({min(front, key=lambda n: (scaled[n][i], n)) for i in counted}) or front[:1]
    while len(chosen) < min(most, len(front)):
        far = {
            number: min(_apart(scaled[number], scaled[other]) for other in chosen)
            for number in front
            if number not in chosen
        }
        chosen.append(max(far, key=lambda number: (far[number], -number)))
    return chosen[:most]


def _apart(one: Sequence[float], other: Sequence[float]) -> float:
    """How far two candidates are apart, the same in whatever order the objectives are."""
    return math.sqrt(math.fsum((a - b) ** 2 for a, b in zip(one, other, strict=True)))


def _beaten(one: Sequence[float], others: Iterable[Sequence[float]]) -> bool:
    """Whether one of ``others`` is as good in everything, and better in something."""
    return any(
        all(a <= b for a, b in zip(other, one, strict=True)) and list(other) != list(one)
        for other in others
    )
