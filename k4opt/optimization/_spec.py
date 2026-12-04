"""Internal: a study's definition: how a problem is optimized, apart from what the problem is.

A :class:`StudySpec` holds the problem (a :class:`~k4opt.problem.ProblemSpec`, unchanged by any
study) and the method: the parameters the study holds at one value (``fixed``) and its
optimization, a tree of :class:`Level`, each searching some of the problem's parameters with a
budget of trials, a level below the top judging its trials by an ``objective`` of its own; and the
:class:`StrategySpec` that proposes the candidates. A flat study is a tree of one level. It is made
by :func:`~k4opt.optimization.load_study` from a study file, by
:func:`~k4opt.optimization.study_of` from a problem and the direct-mode settings, or read back from
a study's ``study.json`` (then without what it would need to run: :attr:`StudySpec.runnable`).

Three forms of it exist, and only these: the runtime model here (with the absolute locations
it needs to run), what ``study.json`` records and a resume compares (:meth:`StudySpec.recorded`,
:meth:`StudySpec.compared`: the hierarchy, without the top level's budget, which a resume may
change, or any location; the strategy is recorded apart, location-free), and the portable form of
a study, which keeps that record whole.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from k4opt.evaluation import Scalar
from k4opt.frozen import FrozenMap, Json, thaw
from k4opt.problem import Criteria, Objective, ProblemSpec
from k4opt.problem.plan import Judging
from k4opt.yamlio import Source


@dataclass(frozen=True, slots=True)
class StrategySpec:
    """How the candidates of a study are proposed: a strategy k4opt has, by ``name``
    (``optuna``, ``grid``), or a class of one's own, by ``implementation`` (``FILE.py:Class``
    with an absolute path, or ``package.module:Class``: what loads it), made with ``settings``.
    ``optuna`` takes ``{seed}``, ``grid`` ``{values}``, a class of one's own its own keyword
    arguments.

    ``authored`` says the study states its strategy (a study file, which always does, a default
    included): a resume must then run the very strategy the study records, of which it takes only
    a seed that was drawn. A strategy that is not ``authored`` (``k4opt optimize PROBLEM`` with
    the flags left out) is the recorded one on a resume, but for the settings it gives, which must
    be the recorded ones. With neither ``name`` nor ``implementation``, a new study runs Optuna."""

    name: str | None = None
    implementation: str | None = None
    settings: Mapping[str, Json] = field(default_factory=lambda: FrozenMap({}))
    authored: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "settings", FrozenMap(self.settings))

    @property
    def custom(self) -> bool:
        """Whether it is a strategy of one's own."""
        return self.implementation is not None


@dataclass(frozen=True, slots=True)
class Level:
    """One level of a study's optimization: the ``parameters`` it searches, its budget of
    ``trials`` (at the top, the total a run goes to, which a resume may change; below, how many
    trials each study of the level runs for each candidate of the level above, before its best is
    chosen by ``objective``) and the level ``inner`` below it, if any."""

    parameters: tuple[str, ...]
    trials: int | None = None
    objective: Objective | None = None
    inner: Level | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "parameters", tuple(self.parameters))

    def recorded(self, top: bool = True) -> dict[str, object]:
        """What ``study.json`` records of the level and those below: no budget at the top."""
        data: dict[str, object] = {"parameters": list(self.parameters)}
        if self.trials is not None and not top:
            data["trials"] = self.trials
        if self.objective is not None:
            data["objective"] = self.objective.to_dict()
        if self.inner is not None:
            data["inner"] = self.inner.recorded(top=False)
        return data


def _untitled(level: Mapping[str, object]) -> dict[str, object]:
    """A recorded level without the title of its objective, and so each below."""
    found = dict(level)
    objective = found.get("objective")
    if isinstance(objective, Mapping):
        found["objective"] = {k: v for k, v in objective.items() if k != "title"}
    inner = found.get("inner")
    if isinstance(inner, Mapping):
        found["inner"] = _untitled(inner)
    return found


def compared_levels(recorded: object) -> object:
    """A recorded hierarchy as two are compared: without the titles of its objectives, which only
    name things for a reader."""
    return _untitled(recorded) if isinstance(recorded, Mapping) else recorded


@dataclass(frozen=True, slots=True)
class StudySpec:
    """A study of ``problem``: the parameters it holds at one value (``fixed``, in problem
    order), its ``optimization`` (the top :class:`Level`, complete: each parameter is fixed or
    searched by exactly one level) and its ``strategy``; ``name`` its name, if it has one.

    What it needs to run, and is never recorded: where the problem file is (``problem_path``)
    and the root of its workspace (``problem_root``), against which the problem's references are
    read; the root of the study's own workspace (``root``), against which its strategy's are; and
    the files the study was composed of (``sources``). A study read back from its record has none
    of them, and is inspected, never run (:attr:`runnable`)."""

    problem: ProblemSpec
    optimization: Level
    strategy: StrategySpec = field(default_factory=StrategySpec)
    fixed: Mapping[str, Scalar] = field(default_factory=lambda: FrozenMap({}))
    name: str | None = None
    problem_path: Path | None = None
    problem_root: Path | None = None
    root: Path | None = None
    sources: tuple[Source, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "fixed", FrozenMap(self.fixed))

    @classmethod
    def flat(cls, problem: ProblemSpec) -> StudySpec:
        """The flat study of ``problem`` that searches all its parameters, as a problem is shown
        without a study (it says nothing a run needs)."""
        return cls(problem, Level(tuple(parameter.name for parameter in problem.parameters)))

    @property
    def runnable(self) -> bool:
        """Whether the study says everything a run needs: where its problem is, and the roots."""
        return None not in (self.problem_path, self.problem_root, self.root)

    @property
    def trials(self) -> int | None:
        """The total of trials a run of the top level goes to, if the study says."""
        return self.optimization.trials

    @property
    def levels(self) -> tuple[Level, ...]:
        """The levels of the optimization, the top one first."""
        found: list[Level] = []
        level: Level | None = self.optimization
        while level is not None:
            found.append(level)
            level = level.inner
        return tuple(found)

    @property
    def depth(self) -> int:
        """How many levels lie below the top one: 0 for a flat study."""
        return len(self.levels) - 1

    def parameters_of(self, level: int = 0) -> tuple[str, ...]:
        """The parameters a study at ``level`` searches."""
        return self.levels[level].parameters

    def check_level(self, level: object) -> int:
        """``level`` as a level of the study: an integer from 0 (the top) to :attr:`depth`.
        Raises :class:`ValueError` for anything else (``True`` is no level)."""
        if isinstance(level, bool) or not isinstance(level, int) or not 0 <= level <= self.depth:
            raise ValueError(f"level {level!r}: the study's levels are 0 to {self.depth}")
        return level

    def criteria(self, level: int = 0) -> Criteria:
        """How a candidate is judged at ``level``: by the problem's objectives at the top (``0``),
        by the level's ``objective`` below; by the problem's constraints at every level. Raises
        :class:`ValueError` for a level the study does not have."""
        if self.check_level(level) == 0:
            return self.problem.criteria
        objective = self.levels[level].objective
        assert objective is not None  # parse_study: every level below the top has one
        return Criteria((objective,), self.problem.constraints)

    def judging(self, level: int = 0) -> Judging:
        """What a candidate of ``level`` is evaluated for: its criteria, with the problem's other
        evaluations as diagnostics at the top only (a level below runs many trials, and nothing
        reads their diagnostics)."""
        return Judging(self.criteria(level), level == 0)

    @property
    def judgings(self) -> tuple[Judging, ...]:
        """What the candidates of each level are evaluated for, the top first."""
        return tuple(self.judging(level) for level in range(self.depth + 1))

    @property
    def inner_objectives(self) -> tuple[Objective, ...]:
        """The objectives the levels below the top judge by, top down."""
        return tuple(level.objective for level in self.levels[1:] if level.objective is not None)

    def recorded(self) -> dict[str, object]:
        """What ``study.json`` records of the optimization (``optimization``): the values it
        holds (``fixed``), each level's parameters, and below the top its budget and objective.
        No strategy (recorded apart), no top budget, no location."""
        return {"fixed": thaw(self.fixed), **self.optimization.recorded()}

    def compared(self) -> object:
        """:meth:`recorded`, as two are compared (:func:`compared_levels`)."""
        return compared_levels(self.recorded())
