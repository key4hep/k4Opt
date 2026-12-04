"""Internal: the grid, a strategy that proposes the points of a Cartesian grid one after another.

The grid of a study is every combination of the values of the parameters it searches, in problem
order, the last parameter varying fastest; it learns nothing from the trials, so what it
proposes next depends on how many points it proposed already, never on how or in which order
trials ended. Its values are given for every parameter the studies of an optimization search,
at every level (:func:`grid_values`): those given, or every choice of a categorical parameter
and every integer of an integer one; a continuous parameter needs them given. ``study.json``
records them (:func:`config`), so that every study of a nested optimization takes the grid of
its own parameters from them. A grid of more than :data:`LIMIT` points is refused before
anything is made: each point is a candidate to evaluate.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from k4opt.evaluation import Scalar
from k4opt.frozen import same_json
from k4opt.optimization._proposal import EXHAUSTED, Answer, Feedback, Proposal
from k4opt.optimization._scope import StudyScope
from k4opt.optimization._spec import StudySpec
from k4opt.optimization.errors import OptimizationError
from k4opt.problem import Domain, Parameter

NAME = "grid"
LIMIT = 10_000
"""The most points the grid of one study may have."""


def _searched(scope: StudyScope) -> list[Parameter]:
    """The parameters the studies of ``scope`` search, at its level and every level below, in
    problem order."""
    study = scope.study
    names = {
        name for level in range(scope.level, study.depth + 1) for name in study.parameters_of(level)
    }
    return [p for p in scope.spec.parameters if p.name in names and p.name not in scope.fixed]


def _length(parameter: Parameter, domain: Domain) -> int:
    """How many values the grid takes of ``parameter`` in ``domain``, without making them: each
    of its choices, or each integer of integer bounds. Raises :class:`OptimizationError` for
    continuous bounds, which hold no finite set."""
    if domain.choices is not None:
        return len(domain.choices)
    assert domain.bounds is not None
    if parameter.kind != "integer":
        raise OptimizationError(
            f"grid: {parameter.name} is searched in continuous bounds; a grid takes each value "
            "of a finite domain (choices: [...])"
        )
    low, high = (int(bound) for bound in domain.bounds)
    return high - low + 1


def _axis(parameter: Parameter, domain: Domain) -> list[Scalar]:
    """The values the grid takes of ``parameter`` in ``domain``, in order: its choices (a
    continuous parameter's integers as the floats they are), or each integer of its bounds."""
    if domain.bounds is not None:
        low, high = (int(bound) for bound in domain.bounds)
        return list(range(low, high + 1))
    assert domain.choices is not None
    values: list[Scalar] = []
    for item in domain.choices:
        if parameter.kind == "continuous" and isinstance(item, int) and not isinstance(item, bool):
            item = float(item)
        values.append(item)
    return values


def grid_values(scope: StudyScope) -> dict[str, list[Scalar]]:
    """The values the grid takes for each parameter the studies of ``scope`` search (its level's
    and those below), in problem order: each value of its finite search domain. The number of
    points of each level's grid is checked against :data:`LIMIT` from the domains' sizes before
    any value is made, so a huge integer range is refused without being made. Raises
    :class:`OptimizationError`."""
    study = scope.study
    domains: dict[str, Domain] = {}
    for level in range(scope.level, study.depth + 1):
        domains |= dict(study.domains(level))
    searched = _searched(scope)
    lengths = {p.name: _length(p, domains[p.name]) for p in searched}
    for level in range(scope.level, study.depth + 1):
        own = [p.name for p in searched if p.name in study.parameters_of(level)]
        size = math.prod(lengths[name] for name in own)
        if size > LIMIT:
            sizes = " by ".join(f"{name} {lengths[name]}" for name in own)
            where = "" if study.depth == 0 else f" of level {level}"
            raise OptimizationError(
                f"grid: the grid{where} has {size} points ({sizes}), more than {LIMIT}; search "
                "fewer values"
            )
    return {p.name: _axis(p, domains[p.name]) for p in searched}


def config(scope: StudyScope, values: Mapping[str, Sequence[Scalar]]) -> dict[str, Any]:
    """What ``study.json`` records of the grid of the study of ``scope``: the values of every
    parameter it and the studies below it search, and how many points its own grid has."""
    names = [p.name for p in _searched(scope)]
    return {
        "name": NAME,
        "values": {name: list(values[name]) for name in names},
        "points": math.prod(len(values[name]) for name in scope.searched),
    }


def recorded_values(recorded: Mapping[str, Any], scope: StudyScope) -> dict[str, list[Scalar]]:
    """The values a study's recorded grid gives, which must be those the study's search domains
    make (:func:`grid_values`); :class:`OptimizationError` for a grid that is not one of
    ``scope``."""
    values = recorded.get("values")
    if not isinstance(values, Mapping):
        raise OptimizationError(f"the recorded grid has no values: {recorded!r}")
    checked = grid_values(scope)
    if not same_json(dict(recorded), config(scope, checked)):
        raise OptimizationError(
            f"the recorded grid {dict(recorded)!r} is not the one its values make for the study"
        )
    return checked


def differences(recorded: Mapping[str, Any], scope: StudyScope) -> list[str]:
    """Why the recorded grid cannot run the study of ``scope``; none for one it can."""
    try:
        recorded_values(recorded, scope)
    except OptimizationError as exc:
        return [str(exc)]
    return []


def child(recorded: Mapping[str, Any], scope: StudyScope) -> dict[str, Any]:
    """The grid of the study ``scope`` of the level below, started for a trial of the study
    whose grid is ``recorded``: the values of the parameters it and the levels below search."""
    return config(scope, recorded["values"])


def size(study: StudySpec, values: Mapping[str, Sequence[Scalar]], level: int) -> int:
    """How many points the grid of a study of ``level`` has, of the parameters of its level
    that ``values`` gives (those it does not give are fixed)."""
    return math.prod(len(values[n]) for n in study.parameters_of(level) if n in values)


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
