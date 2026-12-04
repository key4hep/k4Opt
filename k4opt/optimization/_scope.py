"""Internal: what one study searches and how its trials are judged, its *scope*; nothing of Optuna.

A study searches some of the problem's parameters (``searched``) and gives others one value for
every trial (``fixed``): it searches those of its level of the study's optimization
(:class:`~k4opt.optimization._spec.StudySpec`), and holds those the study fixes; a study of a
level below the top is started for a candidate of the levels above, whose values it fixes too.
Its trials are judged by the criteria of its ``level`` (:meth:`StudySpec.criteria`) and
evaluated as its ``replicate`` (:func:`~k4opt.problem.candidate.configure`), and a study started
for a trial of another names it (``parent``) and the trial numbers that lead to it from the top
(``path``), from which its strategy's seed is derived. ``study.json`` records the scope under
``scope``; the optimizer knows only the searched parameters, while every record holds the
complete candidate (:meth:`StudyScope.candidate`).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from k4opt.evaluation import Scalar
from k4opt.frozen import FrozenMap, Json, freeze, same_json, thaw
from k4opt.optimization._spec import StudySpec
from k4opt.optimization.errors import OptimizationError
from k4opt.problem import CandidateError, Criteria, Domain, ProblemSpec
from k4opt.problem.candidate import check_fixed, in_domain
from k4opt.problem.plan import Judging


@dataclass(frozen=True, slots=True)
class StudyScope:
    """One study of the study definition ``study``: at ``level`` (0 for the top), its parameters
    searched, those ``fixed`` held, started for the trial ``parent`` (``{"study": id, "trial":
    n}``) of a study of the level above, if any, reached from the top by the trial numbers
    ``path`` (one for each level above it: ``()`` at the top). Made by :meth:`of`, which checks
    it."""

    study: StudySpec
    level: int = 0
    fixed: Mapping[str, Scalar] = field(default_factory=lambda: FrozenMap({}))
    parent: Mapping[str, Json] | None = None
    path: tuple[int, ...] = ()

    @classmethod
    def of(
        cls,
        study: StudySpec,
        fixed: Mapping[str, Any] | None = None,
        *,
        level: int = 0,
        parent: Mapping[str, Any] | None = None,
        path: tuple[int, ...] = (),
    ) -> StudyScope:
        """The scope of a study of ``study`` at ``level`` that gives the parameters ``fixed``
        their value: those the study fixes (with their values), and every parameter of the levels
        above (the candidate of the level above it was started for: inherited, so required);
        the study's fixed values when ``fixed`` is not given. Raises :class:`OptimizationError`
        for a level the study lacks, a value of the levels above missing, a value the study
        fixes otherwise or not at all, a parameter of this level or a level below, a value its
        parameter does not take, and a value inherited from a level above outside that level's
        search domain, and a ``path`` that is not one trial number for each level above (the last
        the ``parent``'s trial)."""
        try:
            study.check_level(level)
        except ValueError as exc:
            raise OptimizationError(str(exc)) from None

        given = dict(study.fixed if fixed is None else fixed)
        above = [name for each in study.levels[:level] for name in each.parameters]
        missing = [name for name in above if name not in given]
        if missing:
            raise OptimizationError(
                f"fixed: a study of level {level} is started for a candidate of the levels "
                f"above, so it needs the value of {', '.join(missing)}"
            )
        for name, value in study.fixed.items():
            if name not in given or not same_json(given[name], value):
                raise OptimizationError(
                    f"fixed: the study holds {name} = {value!r}, not {given.get(name)!r}"
                )
        own = [name for each in study.levels[level:] for name in each.parameters]
        searched = [name for name in given if name in own]
        if searched:
            raise OptimizationError(
                f"fixed: {', '.join(searched)} are searched by this level or one below it, so "
                "this study does not give them a value"
            )
        spec = study.problem
        parameters = {p.name: p for p in spec.parameters}
        try:
            check_fixed(spec, given)  # its message names fixed
            for each in study.levels[:level]:  # inherited: searched above, in that level's domain
                for name, domain in each.parameters.items():
                    try:
                        in_domain(parameters[name], domain, given[name])
                    except CandidateError as exc:
                        raise CandidateError(f"fixed: {exc}, the domain of a level above") from None
        except CandidateError as exc:
            raise OptimizationError(str(exc)) from None
        if (
            not isinstance(path, (tuple, list))
            or len(path) != level
            or not all(isinstance(n, int) and not isinstance(n, bool) and n >= 0 for n in path)
            or (parent is not None and level > 0 and parent.get("trial") != path[-1])
        ):
            raise OptimizationError(
                f"path: a study of level {level} is reached by {level} trial number(s), one of "
                f"each level above, the last its parent's trial; not {path!r}"
            )
        ordered = {p.name: given[p.name] for p in spec.parameters if p.name in given}
        plain = freeze(ordered, "fixed", OptimizationError)
        parent_json = None if parent is None else freeze(parent, "parent", OptimizationError)
        assert isinstance(plain, Mapping)
        assert parent_json is None or isinstance(parent_json, Mapping)
        return cls(study, level, plain, parent_json, tuple(path))  # type: ignore[arg-type]

    @property
    def spec(self) -> ProblemSpec:
        """The problem the study optimizes."""
        return self.study.problem

    @property
    def searched(self) -> tuple[str, ...]:
        """The parameters the optimizer proposes, in problem order."""
        own = self.study.parameters_of(self.level)
        return tuple(
            p.name for p in self.spec.parameters if p.name in own and p.name not in self.fixed
        )

    @property
    def nested(self) -> bool:
        """Whether each trial of the study stands for a study of the level below."""
        return self.level < self.study.depth

    @property
    def child_trials(self) -> int:
        """How many trials each study of the level below runs (only of a :attr:`nested` scope):
        its ``trials``, or its grid's every point (:meth:`StudySpec.budget`)."""
        trials = self.study.budget(self.level + 1)
        assert trials is not None  # parse_study: every level below the top has them, or a grid
        return trials

    @property
    def criteria(self) -> Criteria:
        """What the study's trials are judged by and the optimizer is told."""
        return self.study.criteria(self.level) or Criteria(())

    @property
    def domains(self) -> Mapping[str, Domain]:
        """The search domain of each parameter the study searches, by name, in problem order."""
        own = self.study.domains(self.level)
        return {name: own[name] for name in self.searched}

    @property
    def judging(self) -> Judging:
        """What the study's trials are evaluated for (:meth:`StudySpec.judging`)."""
        return self.study.judging(self.level)

    @property
    def replicate(self) -> int:
        """The replicate of its trials' records: 0 for a study whose trials are evaluated as
        they are, the levels below for one whose trials stand for a study of the next level."""
        return self.study.depth - self.level

    @property
    def directions(self) -> list[str]:
        """The direction of each objective the optimizer is told, in order."""
        return [objective.direction for objective in self.criteria.objectives]

    @property
    def limit_names(self) -> list[str]:
        """The name of each limit, as the optimizer knows its constraint value."""
        return limit_names(self.criteria)

    def candidate(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """The candidate of a trial whose proposed values are ``params``: with the values the
        study fixes, in problem order. It is complete for a study of the last level (or an
        ordinary one); a study whose trials stand for studies of the level below lacks the
        values those choose. Of a trial interrupted before it was proposed everything, what it
        has."""
        values = {**self.fixed, **params}
        return {p.name: values[p.name] for p in self.spec.parameters if p.name in values}

    def to_dict(self) -> dict[str, object]:
        """What ``study.json`` records under ``scope``."""
        return {
            "level": self.level,
            "searched": list(self.searched),
            "fixed": thaw(self.fixed),
            "replicate": self.replicate,
            "parent": None if self.parent is None else thaw(self.parent),
            "path": list(self.path),
        }

    @classmethod
    def recorded(cls, study: StudySpec, document: Mapping[str, Any]) -> StudyScope:
        """The scope ``study.json`` (``document``) records for a study of ``study``, checked: it
        must be the one :meth:`of` makes of its ``level``, ``fixed`` and ``parent``."""
        recorded = document.get("scope")
        if not isinstance(recorded, Mapping):
            raise OptimizationError("study.json records no scope of the study")
        fixed, parent = recorded.get("fixed"), recorded.get("parent")
        path = recorded.get("path")
        if (
            not isinstance(fixed, Mapping)
            or not (parent is None or isinstance(parent, Mapping))
            or not isinstance(path, (list, tuple))
        ):
            raise OptimizationError(f"study.json records no scope k4opt reads: {recorded!r}")
        scope = cls.of(
            study,
            fixed,
            level=recorded.get("level"),  # type: ignore[arg-type]
            parent=parent,
            path=tuple(path),
        )
        if not same_json(recorded, scope.to_dict()):
            raise OptimizationError(
                f"study.json records the scope {thaw(recorded)!r}, but its problem makes it "
                f"{scope.to_dict()!r}"
            )
        return scope


def check_trials(trials: object) -> None:
    """Raise :class:`OptimizationError` unless ``trials`` is a run's budget: the total of trials
    it goes to, at least one."""
    if isinstance(trials, bool) or not isinstance(trials, int) or trials < 1:
        raise OptimizationError(f"trials must be a positive integer, got {trials!r}")


def limit_names(criteria: Criteria) -> list[str]:
    """The name of each limit of ``criteria``, as the optimizer knows its constraint value."""
    names = [
        f"{c.label}:{bound}"
        for c in criteria.constraints
        for bound in ("min", "max")
        if getattr(c, bound) is not None
    ]
    assert len(set(names)) == len(names)  # constraints are unique by metric reference
    return names
