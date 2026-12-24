"""The small plot of a study's results in the catalog, so that a list of studies shows what each
found without opening any.

:func:`preview` decides all of it here, from what the study holds: which trials are feasible, which
are on the Pareto front (of one objective: the best, every one of them if several are equally good)
and what is plotted. A reader only draws it. What is plotted follows from the study:

* ``front``, two objectives: one against the other;
* ``parameter``, one objective and one parameter: the objective against the parameter, unless it has
  too many choices to name each (:data:`MOST_CHOICES`);
* ``progress``, one objective and several parameters searched by Optuna: the objective against the
  number of the trial, and as ``line`` the best so far;
* ``dots``, one objective and any other parameters (several of a grid or a strategy of one's own,
  whose order says nothing k4opt knows of): the values of the objective alone;
* ``strips``, more objectives, or too many dots to tell apart: the values of each by itself, of the
  first :data:`STRIPS` of them.

An axis ranges over the feasible trials, or over all that were measured if none is feasible. An
infeasible trial beyond it is not drawn but counted (``outside``); a feasible one never is, however
far off. Trials without a value (failed, still running) are in the counts of the entry only.

Positions are written in steps of 1/4095 of an axis, two characters each (:func:`_written`), and
those of the marks take at most :data:`LARGEST` however many trials there are; the names of the axes
and choices come on top, as the study writes them. Where marks would lie on one another, one is
kept: the most important (front, then feasible, then infeasible), and the first of equals.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from fractions import Fraction
from typing import Any

from k4opt.optimization import StudyResults, TrialResult

STRIPS = 5
"""How many objectives are drawn by themselves: more strips are too thin to read."""
MOST_DOTS = 250
"""How many trials are drawn as dots that are stacked where they are equal."""
MOST_CHOICES = 8
"""How many choices of a parameter have a column each: the names of more cannot be read."""
LARGEST = 5000
"""How many characters the positions of its marks take at most."""
_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
_STEPS = 4095
CLASSES = ("front", "feasible", "infeasible")
"""What a mark stands for, the most important first."""
OUTSIDE = -1.0
"""Where a value beyond the ends of an axis lies."""

type _Point = tuple[float, ...]
type _Marks = dict[str, list[_Point]]


def preview(results: StudyResults) -> dict[str, object] | None:
    """The small plot of ``results`` (see the module): its ``kind``, its ``axes`` (``title``,
    ``unit``, ``direction`` of an objective, ``ends`` in the unit, or the ``choices`` of a
    parameter that takes no numbers), its ``points`` by what they stand for (one set for a plot,
    one for each axis of strips), the ``line`` of the best so far, how many trials are on the
    ``front`` and how many lie ``outside``. ``None`` if nothing was measured."""
    measured = [t for t in results.trials if t.assessment is not None and t.assessment.objectives]
    if not measured:
        return None
    front = set(results.pareto)
    shown = [t for t in measured if t.outcome == "feasible"] or measured
    study = results.study
    objectives = [_objective(results, shown, i) for i in range(len(study.objectives))]
    searched = study.parameters_of(0)
    if len(objectives) == 2:
        kind, axes = "front", objectives
    elif len(objectives) > 2:
        kind, axes = "strips", objectives[:STRIPS]
    elif len(searched) == 1 and _choices(results, searched[0]) <= MOST_CHOICES:
        kind, axes = "parameter", [_parameter(results, shown, searched[0]), *objectives]
    elif len(searched) > 1 and study.optimization.strategy.kind == "optuna":
        kind, axes = "progress", [_number(results.trials), *objectives]
    else:
        kind, axes = "dots" if len(measured) <= MOST_DOTS else "strips", objectives

    marks: _Marks = {of: [] for of in CLASSES}
    line: list[_Point] = []
    best: int | float | None = None
    outside = 0
    for trial in measured:  # by number: of equals, the first is kept
        at = tuple(axis.place(trial) for axis in axes)
        if OUTSIDE in at:
            outside += 1
            continue
        of = "front" if trial.number in front else trial.outcome
        marks[of].append(at)
        if kind == "progress" and of != "infeasible":
            value = axes[1].value(trial)  # not where it lies, which may be the same for two
            if best is None or (value > best if axes[1].direction == "maximize" else value < best):
                best = value
                line.append(at)
    if kind == "strips":
        drawn = [
            _thinned({of: [(at[i],) for at in found] for of, found in marks.items()}, len(axes))
            for i in range(len(axes))
        ]
    else:
        drawn = [marks if kind == "dots" else _thinned(marks, 1)]
    return {
        "kind": kind,
        "axes": [axis.to_dict() for axis in axes],
        "points": [{of: _written(found) for of, found in each.items()} for each in drawn],
        # from its end, so that it reaches the best trial, and has no place twice
        "line": _written(_kept(_kept(line[::-1], 128, {}), _STEPS, {})[::-1])
        if kind == "progress"
        else None,
        "front": len(front),
        "outside": outside,
    }


class _Axis:
    """An axis: what it shows of a trial (``value``), and where that lies on it, 0 to 1."""

    def __init__(
        self,
        title: str,
        value: Any,
        shown: Sequence[TrialResult],
        *,
        unit: str | None = None,
        direction: str | None = None,
        choices: Sequence[object] | None = None,
    ) -> None:
        self.title, self.unit, self.direction = title, unit, direction
        self.value, self.choices = value, choices
        self.ends = None if choices is not None else _ends([value(trial) for trial in shown])

    def place(self, trial: TrialResult) -> float:
        value = self.value(trial)
        if self.choices is not None:  # in the middle of a column of its own
            return (self.choices.index(value) + 0.5) / len(self.choices)
        assert self.ends is not None
        low, high = self.ends
        if not low <= value <= high:
            return OUTSIDE
        if low == high:
            return 0.5
        # exact: the difference of two of the largest floats is no float
        start = Fraction(low)
        return float((Fraction(value) - start) / (Fraction(high) - start))

    def to_dict(self) -> dict[str, object]:
        return {
            "title": self.title,
            "unit": self.unit,
            "direction": self.direction,
            "ends": None if self.ends is None else list(self.ends),
            "choices": None if self.choices is None else list(self.choices),
        }


def _ends(values: Sequence[int | float]) -> tuple[int | float, int | float]:
    return min(values), max(values)


def _objective(results: StudyResults, shown: Sequence[TrialResult], index: int) -> _Axis:
    objective = results.study.objectives[index]
    first = shown[0].assessment
    assert first is not None
    assert first.objectives is not None

    def value(trial: TrialResult) -> int | float:
        assert trial.assessment is not None
        assert trial.assessment.objectives is not None
        return trial.assessment.objectives[index].value

    return _Axis(
        results.names.objective(objective.label),
        value,
        shown,
        unit=first.objectives[index].unit,
        direction=objective.direction,
    )


def _choices(results: StudyResults, name: str) -> int:
    """How many choices the parameter ``name`` has; 0 for one that takes numbers."""
    parameter = next(p for p in results.problem.parameters if p.name == name)
    if parameter.kind != "categorical":
        return 0
    return len(results.study.domains()[name].values or ())


def _parameter(results: StudyResults, shown: Sequence[TrialResult], name: str) -> _Axis:
    parameter = next(p for p in results.problem.parameters if p.name == name)
    domain = results.study.domains()[name]
    return _Axis(
        results.names.parameter(name),
        lambda trial: trial.candidate[name],
        shown,
        unit=parameter.unit,
        choices=domain.values if parameter.kind == "categorical" else None,
    )


def _number(trials: Sequence[TrialResult]) -> _Axis:
    """The number of a trial, over all of them: those without a value leave a gap."""
    return _Axis("Trial", lambda trial: trial.number, trials)


def _thinned(marks: _Marks, share: int) -> _Marks:
    """``marks`` with one for each place, and on so coarse a grid that they take at most their
    share, one of ``share``, of :data:`LARGEST`. What is on the front keeps its places as long as it
    takes half of that: a study of many trials shows it as finely as one of a few."""
    room = LARGEST // share
    front, steps = marks["front"], _STEPS
    while _size(found := _kept(front, steps, {})) > room // 2:
        steps //= 2
    front, steps = found, _STEPS
    while True:
        taken: dict[tuple[int, ...], None] = {}
        _kept(front, steps, taken)
        others = {of: _kept(marks[of], steps, taken) for of in CLASSES if of != "front"}
        if _size(front) + sum(map(_size, others.values())) <= room:
            return {"front": front, **others}
        steps //= 2


def _size(points: Sequence[_Point]) -> int:
    """How many characters :func:`_written` takes for ``points``."""
    return sum(len(at) * 2 for at in points)


def _kept(points: Sequence[_Point], steps: int, taken: dict[tuple[int, ...], None]) -> list[_Point]:
    """The first of the ``points`` at each place of a grid of ``steps`` that is not ``taken``."""
    found = []
    for at in points:
        place = tuple(round(value * steps) for value in at)
        if place not in taken:
            taken[place] = None
            found.append(at)
    return found


def _written(points: Sequence[_Point]) -> str:
    """The positions of ``points``, axis by axis, each as two digits to the base 64
    (:data:`_ALPHABET`)."""
    steps = [round(value * _STEPS) for at in points for value in at]
    return "".join(_ALPHABET[step >> 6] + _ALPHABET[step & 63] for step in steps)


FORM: Mapping[str, Any] = {
    "kind": str,
    "axes": [
        {
            "title": str,
            "unit": (str, None),
            "direction": (str, None),
            "ends": ([float], None),
            "choices": ([object], None),
        }
    ],
    "points": [dict.fromkeys(CLASSES, str)],
    "line": (str, None),
    "front": int,
    "outside": int,
}
"""The form of a preview, as :data:`k4opt.publication.catalog.FORM` says one."""
