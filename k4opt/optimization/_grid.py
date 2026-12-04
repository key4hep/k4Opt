"""Internal: the grid, a strategy that proposes the points of a Cartesian grid one after another.

The grid of a study is every combination of the values of the parameters it searches, in problem
order, the last parameter varying fastest; it learns nothing from the trials, so what it
proposes next depends on how many points it proposed already, never on how or in which order
trials ended. Its values are those of the search domains of its level (:func:`level_values`):
each value given, or every integer of an integer range; a continuous parameter needs its values
given. ``study.json`` records a study's grid (:func:`config`): its values and how many points it
has. A grid of more than :data:`LIMIT` points is refused before anything is made: each point is a
candidate to evaluate. A grid searches one level; the levels above and below it are searched as
their own strategies say.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from k4opt.evaluation import Scalar
from k4opt.frozen import same_json
from k4opt.optimization._proposal import EXHAUSTED, Answer, Feedback, Proposal
from k4opt.optimization._scope import StudyScope
from k4opt.optimization._spec import StudySpec, finite_size
from k4opt.optimization.errors import OptimizationError
from k4opt.problem import Domain

NAME = "grid"
LIMIT = 10_000
"""The most points the grid of one study may have."""


def points(study: StudySpec, level: int) -> int:
    """How many points the grid of a study of ``level`` has, from the sizes of its search
    domains, without making a value. Raises :class:`OptimizationError` for a continuous range,
    which holds no finite set, and a grid of more than :data:`LIMIT` points."""
    kinds = {p.name: p.kind for p in study.problem.parameters}
    sizes: dict[str, int] = {}
    for name, domain in study.domains(level).items():
        size = finite_size(kinds[name], domain)
        if size is None:
            raise OptimizationError(
                f"grid: {name} is searched in a continuous range; a grid takes each value "
                "of a finite domain (values: [...])"
            )
        sizes[name] = size
    total = math.prod(sizes.values())
    if total > LIMIT:
        shown = " by ".join(f"{name} {size}" for name, size in sizes.items())
        raise OptimizationError(
            f"grid: the grid has {total} points ({shown}), more than {LIMIT}; search fewer values"
        )
    return total


def _axis(domain: Domain) -> list[Scalar]:
    """The values the grid takes in ``domain``, in order: its values as the study gives them (a
    whole number stays the integer it is: no float rounds it into its neighbor), or each integer
    of its range."""
    if domain.range is not None:
        low, high = (int(end) for end in domain.range)
        return list(range(low, high + 1))
    assert domain.values is not None
    return list(domain.values)


def level_values(study: StudySpec, level: int) -> dict[str, list[Scalar]]:
    """The values the grid of a study of ``level`` takes for each parameter it searches, in
    problem order: each value of its finite search domain, its size checked first
    (:func:`points`). Raises :class:`OptimizationError`."""
    points(study, level)
    return {name: _axis(domain) for name, domain in study.domains(level).items()}


def config(scope: StudyScope) -> dict[str, Any]:
    """What ``study.json`` records of the grid of the study of ``scope``: the values of each
    parameter it searches, and how many points it has. Raises :class:`OptimizationError` for a
    domain the grid cannot search."""
    values = level_values(scope.study, scope.level)
    return {
        "name": NAME,
        "values": {name: values[name] for name in scope.searched},
        "points": math.prod(len(values[name]) for name in scope.searched),
    }


def recorded_values(recorded: Mapping[str, Any], scope: StudyScope) -> dict[str, list[Scalar]]:
    """The values a study's recorded grid gives, which must be those its level's search domains
    make (:func:`config`); :class:`OptimizationError` for a grid that is not one of ``scope``."""
    expected = config(scope)
    if not same_json(dict(recorded), expected):
        raise OptimizationError(
            f"the recorded grid {dict(recorded)!r} is not the one its level's search domains make"
        )
    values: dict[str, list[Scalar]] = expected["values"]
    return values


def differences(recorded: Mapping[str, Any], scope: StudyScope) -> list[str]:
    """Why the recorded grid cannot run the study of ``scope``; none for one it can."""
    try:
        recorded_values(recorded, scope)
    except OptimizationError as exc:
        return [str(exc)]
    return []


class Grid:
    """The grid of one study, made from its recorded ``config``: told the study's trials so far,
    which must be its first points, in order, it goes on from the next one."""

    def __init__(self, scope: StudyScope, recorded: Mapping[str, Any]) -> None:
        values = recorded_values(recorded, scope)
        self._names = scope.searched
        self._axes = [values[name] for name in self._names]
        self._points = math.prod(len(axis) for axis in self._axes)
        self._next = 0  # the point of the next trial

    def point(self, index: int) -> dict[str, Scalar]:
        """The values of point ``index`` (from 0), the last parameter varying fastest."""
        values: dict[str, Scalar] = {}
        for name, axis in reversed(list(zip(self._names, self._axes, strict=True))):
            index, position = divmod(index, len(axis))
            values[name] = axis[position]
        return {name: values[name] for name in self._names}

    @property
    def exhausted(self) -> bool:
        """Whether every point was proposed."""
        return self._next >= self._points

    def propose(self, number: int) -> Proposal | Answer:
        if self._next >= self._points:
            return EXHAUSTED
        return Proposal(self.point(self._next), {"point": self._next})

    def proposed(self, number: int, proposal: Proposal) -> None:
        """Trial ``number`` is the next point, whose trial a study proposed: the grid goes on
        from the one after it. Refused for any other, which the grid cannot go on from."""
        if proposal.note != {"point": self._next} or not _same(
            proposal.values, self.point(self._next) if self._next < self._points else {}
        ):
            raise OptimizationError(
                f"trial {number} of the study is not point {self._next} of its grid "
                f"({self.point(self._next) if self._next < self._points else 'none left'}), "
                "so the grid cannot go on from it"
            )
        self._next += 1

    def tell(self, number: int, feedback: Feedback) -> None:
        """The grid learns nothing from how a trial ended."""


def _same(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    """Equal values, type and value: 1, 1.0 and True are other points."""
    return [(k, type(v), v) for k, v in a.items()] == [(k, type(v), v) for k, v in b.items()]
