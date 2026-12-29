"""Internal: a study's definition: how a problem is optimized, apart from what the problem is.

A :class:`StudySpec` holds the problem (a :class:`~k4opt.problem.ProblemSpec`, unchanged by any
study) and what to optimize of it, and how: the objectives and constraints its candidates are
judged by, the parameters it holds at one value (``fixed``, defaults included) and its
optimization, a tree of :class:`Level`, each searching some of the problem's parameters, each in
a search domain (:class:`~k4opt.problem.Domain`), with a budget of trials, a level below the top
judging its trials by an ``objective`` of its own, and each proposing its candidates by a strategy
of its own (:class:`StrategySpec`). A flat study is a tree of one level: the hierarchy is one way
of optimizing the study supports, not what every strategy must follow. It is made by
:func:`~k4opt.optimization.load_study` from a study file, by
:func:`~k4opt.optimization.parse_study` from a document, or read back from a study's
``study.json`` (then without what it would need to run: :attr:`StudySpec.runnable`).

Three forms of it exist, and only these: the runtime model here (with the absolute locations
it needs to run), what ``study.json`` records and a resume compares (:meth:`StudySpec.recorded`,
:meth:`StudySpec.compared`: the hierarchy with the strategy of each level, without the top
level's budget, which a resume may change, or any location), and the portable form of a study,
which keeps that record whole.

The strategy of a level is stated in a study file, or left out: the top level's is then Optuna,
a level below takes the one of the level above it whole (``inherited``). What a study records of
it is its *resolved* form (:attr:`StrategySpec.record`), made when the study is created
(:func:`~k4opt.optimization._strategy.resolve`): its kind with what identifies its method (for
Optuna its version, sampler and seed, for a class of one's own its source, settings and files)
and how it came to be (a seed ``drawn``, a declaration ``inherited``), which is told apart from
the method when two are compared.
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
from k4opt.problem.statistics import Statistics, check_statistics
from k4opt.yamlio import Source

OPTUNA, GRID, CUSTOM = "optuna", "grid", "custom"
SEEDED = (OPTUNA, CUSTOM)
"""The kinds of strategy that draw random numbers, and so take a seed."""


@dataclass(frozen=True, slots=True)
class StrategySpec:
    """How the candidates of the studies of one level are proposed: a strategy k4opt has, by
    ``name`` (``optuna``, ``grid``), or a class of one's own, by ``implementation``
    (``FILE.py:Class`` with an absolute path, or ``package.module:Class``: what loads it), made
    with ``settings`` (a class of one's own's keyword arguments; k4opt's strategies take none).
    ``seed`` is the level's seed, of a strategy that draws random numbers (Optuna, a class of
    one's own: :attr:`seeded`), from which each study of the level derives its own
    (:func:`~k4opt.optimization._strategy.node_seed`); a grid takes none. ``inherited`` says the
    study file left it out at this level, which took the level above's whole.

    ``record`` is its resolved form, what ``study.json`` records of the level's strategy
    (:func:`~k4opt.optimization._strategy.resolve`): ``None`` until the study is resolved, as
    a study file is loaded; a study read back from its record has it, and then also
    ``name`` (its kind: ``custom`` for a class of one's own, whose ``implementation`` names no
    location)."""

    name: str | None = OPTUNA
    implementation: str | None = None
    settings: Mapping[str, Json] = field(default_factory=lambda: FrozenMap({}))
    seed: int | None = None
    inherited: bool = False
    record: Mapping[str, Json] | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "settings", FrozenMap(self.settings))
        if self.record is not None:
            object.__setattr__(self, "record", FrozenMap(self.record))

    @property
    def custom(self) -> bool:
        """Whether it is a strategy of one's own."""
        return self.implementation is not None or self.name == CUSTOM

    @property
    def kind(self) -> str:
        """``optuna``, ``grid`` or ``custom``."""
        return CUSTOM if self.custom else str(self.name)

    @property
    def seeded(self) -> bool:
        """Whether it draws random numbers, and so has a seed."""
        return self.kind in SEEDED


@dataclass(frozen=True, slots=True)
class Level:
    """One level of a study's optimization: the ``parameters`` it searches, each in its search
    domain, by name in problem order, its budget of ``trials`` (at the top, the total a run goes
    to, which a resume may change; below, how many trials each study of the level runs for each
    candidate of the level above, before its best is chosen by ``objective``; of a grid, every
    point without it), the ``strategy`` that proposes its candidates and the level ``inner``
    below it, if any."""

    parameters: Mapping[str, Domain]
    trials: int | None = None
    objective: Objective | None = None
    inner: Level | None = None
    strategy: StrategySpec = field(default_factory=StrategySpec)

    def __post_init__(self) -> None:
        object.__setattr__(self, "parameters", FrozenMap(self.parameters))

    def recorded(self, top: bool = True, strategies: bool = True) -> dict[str, object]:
        """What ``study.json`` records of the level and those below: no budget at the top; the
        resolved strategy of each (:attr:`StrategySpec.record`), unless not ``strategies``."""
        data: dict[str, object] = {
            "parameters": {name: domain.to_dict() for name, domain in self.parameters.items()}
        }
        if self.trials is not None and not top:
            data["trials"] = self.trials
        if self.objective is not None:
            data["objective"] = self.objective.to_dict()
        if strategies:
            assert self.strategy.record is not None  # resolved before it is recorded
            data["strategy"] = thaw(self.strategy.record)
        if self.inner is not None:
            data["inner"] = self.inner.recorded(top=False, strategies=strategies)
        return data


def _plain(item: object) -> object:
    return {k: v for k, v in item.items() if k != "title"} if isinstance(item, Mapping) else item


def _untitled(level: Mapping[str, object]) -> dict[str, object]:
    """A recorded level without the titles of its objectives and constraints and without its
    strategy (compared by :func:`~k4opt.optimization._strategy.level_differences`), and so each
    below."""
    found = {key: value for key, value in level.items() if key != "strategy"}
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
    name things for a reader, and without the strategy of each level, which is compared by its
    method (:func:`~k4opt.optimization._strategy.level_differences`), not by how it was stated."""
    return _untitled(recorded) if isinstance(recorded, Mapping) else recorded


def recorded_strategies(recorded: object) -> list[object]:
    """The strategy a recorded hierarchy records for each level, the top first (``None`` where
    a level records none)."""
    found: list[object] = []
    level = recorded
    while isinstance(level, Mapping):
        found.append(level.get("strategy"))
        level = level.get("inner")
    return found


def finite_size(kind: str, domain: Domain) -> int | None:
    """How many values a parameter of ``kind`` takes in ``domain``: each of its values, or each
    integer of an integer range; ``None`` for a continuous range, which holds no finite set."""
    if domain.values is not None:
        return len(domain.values)
    assert domain.range is not None
    if kind != "integer":
        return None
    low, high = (int(end) for end in domain.range)
    return high - low + 1


@dataclass(frozen=True, slots=True)
class About:
    """What the authors of a study say of it, for a person who looks for it or reads it: a
    ``title``, a ``description`` of a few sentences, the ``topics`` it belongs to and, if they
    name themselves, its ``authors`` (never guessed). None of it changes what the study is: two
    studies that differ only in these are one."""

    title: str
    description: str
    topics: tuple[str, ...]
    authors: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        """As ``study.json`` records it: the authors only if there are any."""
        data: dict[str, object] = {"title": self.title, "description": self.description}
        if self.authors:
            data["authors"] = list(self.authors)
        return data | {"topics": list(self.topics)}


@dataclass(frozen=True, slots=True)
class CheckSpec:
    """What a study that checks a trial of another one (``k4opt study check``) holds to: the
    ``replicate`` it is evaluated as, the first that study did not use; what that study measured
    by, with the trial's values, the replicate and the events below (``measured``:
    :func:`~k4opt.optimization._identity.measured`); the ``software`` and ``k4opt`` it ran on, by
    their ids, others of which are warned of; and, of the samples whose events are those of files,
    how many ``events`` that study used in each replicate, below which this one would read some of
    them again, and how many of its ``files`` each sample read there, which must be the same ones
    (a check reads on in later ones)."""

    replicate: int
    measured: str
    software: str
    k4opt: str
    events: Mapping[str, int] = field(default_factory=lambda: FrozenMap({}))
    files: Mapping[str, int] = field(default_factory=lambda: FrozenMap({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "events", FrozenMap(self.events))
        object.__setattr__(self, "files", FrozenMap(self.files))

    def to_dict(self) -> dict[str, object]:
        """As a study file states it."""
        data: dict[str, object] = {
            "replicate": self.replicate,
            "measured": self.measured,
            "software": self.software,
            "k4opt": self.k4opt,
        }
        used = {"events": dict(self.events), "files": dict(self.files)}
        return data | {key: counts for key, counts in used.items() if counts}


@dataclass(frozen=True, slots=True)
class StudySpec:
    """A study of ``problem``: its ``optimization`` (the top :class:`Level`), the ``objectives``
    and ``constraints`` its candidates are judged by, and the value of every
    parameter no level searches (``fixed``, in problem order: those the study fixes and the
    problem's defaults of the others); ``name`` its name, if it has one; and the ``statistics``
    every candidate is evaluated with, how many events of each sample and the seed of their
    random numbers (:class:`~k4opt.problem.Statistics`), which are the study's, never the
    problem's. Every parameter is searched by one level or in ``fixed``. ``about`` is what its
    authors say of it (:class:`About`), which every study file does.

    A study that searches nothing (no ``optimization:`` in its file, :attr:`optimizes` false)
    evaluates one candidate (``k4opt evaluate``): ``fixed`` holds then only what it fixes, and the
    problem's defaults are taken where the candidate is evaluated, as a caller's values are.

    What it needs to run, and is never recorded: where the problem file is (``problem_path``)
    and the root of its workspace (``problem_root``), against which the problem's references are
    read; the root of the study's own workspace (``root``), against which its strategies' are; and
    the files the study was composed of (``sources``). A study read back from its record has none
    of them, and is inspected, never run (:attr:`runnable`)."""

    problem: ProblemSpec
    optimization: Level
    objectives: tuple[Objective, ...] = ()
    constraints: tuple[Constraint, ...] = ()
    fixed: Mapping[str, Scalar] = field(default_factory=lambda: FrozenMap({}))
    name: str | None = None
    statistics: Statistics = field(default_factory=Statistics)
    about: About | None = None
    check: CheckSpec | None = None  # of a study that checks a trial of another one
    problem_path: Path | None = None
    problem_root: Path | None = None
    root: Path | None = None
    sources: tuple[Source, ...] = ()
    # held at the problem's default the geometry gives (default: geometry), not known before the
    # problem is loaded with its geometry; :meth:`settled` puts their values into ``fixed``
    pending: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "fixed", FrozenMap(self.fixed))

    def replicate_of(self, level: int) -> int:
        """The replicate the candidates of ``level`` are evaluated as, by the study itself: 0 at
        the deepest level and one more at each level above it, so that each has events of its own;
        that of its ``check`` for a study that checks a trial of another one."""
        return self.depth - level if self.check is None else self.check.replicate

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

    def check_statistics(self) -> None:
        """Raise :class:`~k4opt.optimization.StudyConfigError` unless the study's statistics fit
        its problem (:func:`~k4opt.problem.statistics.check_statistics`): what a study file is
        checked for when it is read, and a study made in Python before it creates anything."""
        try:
            check_statistics(self.problem, self.statistics)
        except ProblemConfigError as exc:
            raise StudyConfigError(f"the study's statistics: {exc}") from None

    @property
    def optimizes(self) -> bool:
        """Whether a level searches anything: a study that does not evaluates one candidate."""
        return bool(self.optimization.parameters)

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

    @property
    def strategies(self) -> tuple[StrategySpec, ...]:
        """The strategy of each level, the top's first."""
        return tuple(level.strategy for level in self.levels)

    def resolved(self, records: list[Mapping[str, Json]]) -> StudySpec:
        """The study with the resolved strategy of each level (``records``, the top's first:
        :func:`~k4opt.optimization._strategy.resolve`), and the seed each records."""

        def level(at: Level, index: int) -> Level:
            record = records[index]
            seed = record.get("seed")
            strategy = replace(
                at.strategy, record=record, seed=seed if isinstance(seed, int) else None
            )
            inner = None if at.inner is None else level(at.inner, index + 1)
            return replace(at, strategy=strategy, inner=inner)

        assert len(records) == len(self.levels)
        return replace(self, optimization=level(self.optimization, 0))

    def points(self, level: int = 0) -> int | None:
        """How many points the grid of a study of ``level`` has: the product of the sizes of its
        parameters' domains (:func:`finite_size`); ``None`` if one is a continuous range."""
        kinds = {p.name: p.kind for p in self.problem.parameters}
        total = 1
        for name, domain in self.domains(level).items():
            size = finite_size(kinds[name], domain)
            if size is None:
                return None
            total *= size
        return total

    def budget(self, level: int) -> int | None:
        """How many trials each study of ``level`` runs: its ``trials``, or a grid's every
        point without them; ``None`` where the study says neither (at the top, a run is given
        its total)."""
        at = self.levels[level]
        if at.trials is not None:
            return at.trials
        if at.strategy.kind == GRID:
            return self.points(level)
        return None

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

    def recorded(self, strategies: bool = True) -> dict[str, object]:
        """What ``study.json`` records of the optimization (``optimization``): the values it
        holds (``fixed``, defaults included), its objectives and constraints, each level's
        parameters with their search domains and the resolved strategy of each level
        (:meth:`resolved`), and below the top its budget and objective. No top budget, no
        location."""
        assert not self.pending  # settled, with the problem's geometry, before it is recorded
        return {
            "fixed": thaw(self.fixed),
            "objectives": [objective.to_dict() for objective in self.objectives],
            "constraints": [constraint.to_dict() for constraint in self.constraints],
            **self.optimization.recorded(strategies=strategies),
        }

    def compared(self) -> object:
        """:meth:`recorded`, as two are compared (:func:`compared_levels`): without the strategy
        of each level, which is compared by its method, so that a study is compared before its
        strategies are resolved too."""
        return compared_levels(self.recorded(strategies=False))
