"""Internal: a study's definition: how a problem is optimized, apart from what the problem is.

A :class:`StudySpec` holds the problem (a :class:`~k4opt.problem.ProblemSpec`, unchanged by any
study) and what to optimize of it, and how: the objectives and constraints its candidates are
judged by, the parameters it holds at one value (``fixed``, defaults included) and its
optimization, a tree of :class:`Level`, each searching some of the problem's parameters, each in
a search domain (:class:`~k4opt.problem.Domain`), with a budget of trials, a level below the top
judging its trials by an ``objective`` of its own; and the :class:`StrategySpec` that proposes the
candidates. A flat study is a tree of one level: the hierarchy is one way of optimizing the study
supports, not what every strategy must follow. It is made by
:func:`~k4opt.optimization.load_study` from a study file, by
:func:`~k4opt.optimization.parse_study` from a document, or read back from a study's
``study.json`` (then without what it would need to run: :attr:`StudySpec.runnable`).

Three forms of it exist, and only these: the runtime model here (with the absolute locations
it needs to run), what ``study.json`` records and a resume compares (:meth:`StudySpec.recorded`,
:meth:`StudySpec.compared`: the hierarchy, without the top level's budget, which a resume may
change, or any location; the strategy is recorded apart, location-free), and the portable form of
a study, which keeps that record whole.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from k4opt.evaluation import Scalar
from k4opt.frozen import FrozenMap, Json, thaw
from k4opt.optimization.errors import StudyConfigError
from k4opt.problem import (
    Constraint,
    Criteria,
    Domain,
    Objective,
    ProblemConfigError,
    ProblemSpec,
)
from k4opt.problem.domains import check_values
from k4opt.problem.plan import Judging
from k4opt.yamlio import Source


@dataclass(frozen=True, slots=True)
class StrategySpec:
    """How the candidates of a study are proposed: a strategy k4opt has, by ``name``
    (``optuna``, ``grid``), or a class of one's own, by ``implementation`` (``FILE.py:Class``
    with an absolute path, or ``package.module:Class``: what loads it), made with ``settings``.
    ``optuna`` takes ``{seed}``, ``grid`` nothing (it enumerates the finite search domains), a
    class of one's own its own keyword arguments.

    A resume must run the very strategy the study records, of which it takes only a seed that
    was drawn. With neither ``name`` nor ``implementation`` (a study read back from its record,
    whose strategy is none k4opt has), it names Optuna, the default of a study file."""

    name: str | None = None
    implementation: str | None = None
    settings: Mapping[str, Json] = field(default_factory=lambda: FrozenMap({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "settings", FrozenMap(self.settings))

    @property
    def custom(self) -> bool:
        """Whether it is a strategy of one's own."""
        return self.implementation is not None


@dataclass(frozen=True, slots=True)
class Level:
    """One level of a study's optimization: the ``parameters`` it searches, each in its search
    domain, by name in problem order, its budget of ``trials`` (at the top, the total a run goes
    to, which a resume may change; below, how many trials each study of the level runs for each
    candidate of the level above, before its best is chosen by ``objective``) and the level
    ``inner`` below it, if any."""

    parameters: Mapping[str, Domain]
    trials: int | None = None
    objective: Objective | None = None
    inner: Level | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "parameters", FrozenMap(self.parameters))

    def recorded(self, top: bool = True) -> dict[str, object]:
        """What ``study.json`` records of the level and those below: no budget at the top."""
        data: dict[str, object] = {
            "parameters": {name: domain.to_dict() for name, domain in self.parameters.items()}
        }
        if self.trials is not None and not top:
            data["trials"] = self.trials
        if self.objective is not None:
            data["objective"] = self.objective.to_dict()
        if self.inner is not None:
            data["inner"] = self.inner.recorded(top=False)
        return data


def _plain(item: object) -> object:
    return {k: v for k, v in item.items() if k != "title"} if isinstance(item, Mapping) else item


def _untitled(level: Mapping[str, object]) -> dict[str, object]:
    """A recorded level without the titles of its objectives and constraints, and so each
    below."""
    found = dict(level)
    for key in ("objectives", "constraints"):
        items = found.get(key)
        if isinstance(items, (list, tuple)):  # plain, or frozen (a study read back)
            found[key] = [_plain(item) for item in items]
    if "objective" in found:
        found["objective"] = _plain(found["objective"])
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
    """A study of ``problem``: its ``optimization`` (the top :class:`Level`), the ``objectives``
    and ``constraints`` its candidates are judged by, its ``strategy``, and the value of every
    parameter no level searches (``fixed``, in problem order: those the study fixes and the
    problem's defaults of the others); ``name`` its name, if it has one. Every parameter is
    searched by one level or in ``fixed``.

    What it needs to run, and is never recorded: where the problem file is (``problem_path``)
    and the root of its workspace (``problem_root``), against which the problem's references are
    read; the root of the study's own workspace (``root``), against which its strategy's are; and
    the files the study was composed of (``sources``). A study read back from its record has none
    of them, and is inspected, never run (:attr:`runnable`)."""

    problem: ProblemSpec
    optimization: Level
    objectives: tuple[Objective, ...] = ()
    constraints: tuple[Constraint, ...] = ()
    strategy: StrategySpec = field(default_factory=StrategySpec)
    fixed: Mapping[str, Scalar] = field(default_factory=lambda: FrozenMap({}))
    name: str | None = None
    problem_path: Path | None = None
    problem_root: Path | None = None
    root: Path | None = None
    sources: tuple[Source, ...] = ()
    # held at the problem's default the geometry gives (default: geometry), not known before the
    # problem is loaded with its geometry; :meth:`settled` puts their values into ``fixed``
    pending: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "fixed", FrozenMap(self.fixed))

    @classmethod
    def flat(cls, problem: ProblemSpec) -> StudySpec:
        """The problem shown without a study: no level searches anything, no criteria judge it,
        and it says nothing a run needs."""
        return cls(problem, Level({}))

    def settled(
        self, defaults: Mapping[str, Scalar], unsettled: Mapping[str, str] | None = None
    ) -> StudySpec:
        """The study with the value of each ``pending`` parameter from ``defaults`` (those of the
        problem loaded with its geometry: :attr:`~k4opt.problem.models.ResolvedProblem.defaults`)
        in ``fixed``, in problem order: what it records and runs with. Raises
        :class:`~k4opt.optimization.StudyConfigError` for one the geometry gives no value
        (``unsettled`` says why: :attr:`~k4opt.problem.models.ResolvedProblem.unsettled`), and
        for one that cannot be written where its parameter sends it
        (:func:`k4opt.problem.domains.check_values`), before anything runs."""
        if not self.pending:
            return self
        missing = [name for name in self.pending if name not in defaults]
        if missing:
            why = [(unsettled or {}).get(name, f"{name}: no value") for name in missing]
            raise StudyConfigError(
                f"{'; '.join(why)}; or search {', '.join(missing)}, or fix it in the study"
            )
        settled = {name: defaults[name] for name in self.pending}
        try:
            check_values(self.problem, settled, "parameters")
        except ProblemConfigError as exc:
            raise StudyConfigError(
                f"{exc} (its default, read from the geometry, which the study holds)"
            ) from None
        held = {**self.fixed, **settled}
        ordered = {p.name: held[p.name] for p in self.problem.parameters if p.name in held}
        return replace(self, fixed=ordered, pending=())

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
        return tuple(self.levels[level].parameters)

    def domains(self, level: int = 0) -> Mapping[str, Domain]:
        """The search domain of each parameter a study at ``level`` searches, by name."""
        return self.levels[level].parameters

    @property
    def all_domains(self) -> dict[str, Domain]:
        """The search domain of each parameter any level searches, by name."""
        return {name: domain for level in self.levels for name, domain in level.parameters.items()}

    def check_level(self, level: object) -> int:
        """``level`` as a level of the study: an integer from 0 (the top) to :attr:`depth`.
        Raises :class:`ValueError` for anything else (``True`` is no level)."""
        if isinstance(level, bool) or not isinstance(level, int) or not 0 <= level <= self.depth:
            raise ValueError(f"level {level!r}: the study's levels are 0 to {self.depth}")
        return level

    def criteria(self, level: int = 0) -> Criteria | None:
        """How a candidate is judged at ``level``: by the study's objectives at the top (``0``),
        by the level's ``objective`` below; by the study's constraints at every level. ``None``
        for a study without objectives (a problem shown alone, :meth:`flat`). Raises
        :class:`ValueError` for a level the study does not have."""
        if self.check_level(level) == 0:
            return Criteria(self.objectives, self.constraints) if self.objectives else None
        objective = self.levels[level].objective
        assert objective is not None  # parse_study: every level below the top has one
        return Criteria((objective,), self.constraints)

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

    @property
    def all_objectives(self) -> tuple[Objective, ...]:
        """The objectives of every level, the top's first: what records and figures name."""
        return (*self.objectives, *self.inner_objectives)

    def recorded(self) -> dict[str, object]:
        """What ``study.json`` records of the optimization (``optimization``): the values it
        holds (``fixed``, defaults included), its objectives and constraints, each level's
        parameters with their search domains, and below the top its budget and objective. No
        strategy (recorded apart), no top budget, no location."""
        assert not self.pending  # settled, with the problem's geometry, before it is recorded
        return {
            "fixed": thaw(self.fixed),
            "objectives": [objective.to_dict() for objective in self.objectives],
            "constraints": [constraint.to_dict() for constraint in self.constraints],
            **self.optimization.recorded(),
        }

    def compared(self) -> object:
        """:meth:`recorded`, as two are compared (:func:`compared_levels`)."""
        return compared_levels(self.recorded())
