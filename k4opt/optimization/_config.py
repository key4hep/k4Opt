"""Internal: loading and validation of a study file (``k4opt.study/v1alpha1``).

A study file names its problem and says how it is optimized::

    schema_version: k4opt.study/v1alpha1
    problem: problems/cld-pi0.yaml        # relative to the workspace root, or absolute
    fixed: {ecal_mip_threshold: 0.5}      # optional
    optimization:
      parameters: [ecal_cell_size]        # the deepest level may leave them out: the rest
      strategy: {name: optuna, settings: {seed: 42}}
      trials: 8                           # the total a run goes to
      inner:
        parameters: [ecal_mip_threshold]
        trials: 12
        objective: pi0.resolved

It is composed as a problem file is (``!include``, ``!join``) in its workspace
(:mod:`k4opt.workspace`). A problem it names by a relative path must be of the same workspace; one
named by an absolute path is of its own, and means what it means loaded alone. The problem is
read, not resolved (no geometry, no code): :func:`load_study` needs no Key4hep. Nothing here
imports a strategy or an evaluator. See ``docs/optimization.md``.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from k4opt.errors import ConfigError
from k4opt.evaluation import Scalar
from k4opt.fields import Fields
from k4opt.frozen import Json, freeze, same_json
from k4opt.optimization._spec import Level, StrategySpec, StudySpec
from k4opt.optimization._strategy import STRATEGIES
from k4opt.optimization.errors import StudyConfigError
from k4opt.problem import CandidateError, ProblemConfigError, ProblemSpec, read_problem
from k4opt.problem.candidate import check_fixed
from k4opt.problem.config import objective_of
from k4opt.problem.models import fixed_events
from k4opt.workspace import check_reference, find_root, same_root
from k4opt.yamlio import compose

SCHEMA_VERSION = "k4opt.study/v1alpha1"
_SCHEMA_FAMILY = "k4opt.study/"
_FIELDS = Fields(StudyConfigError)
_fail = _FIELDS.fail
_TOP = ("schema_version", "name", "problem", "fixed", "optimization")
_LEVEL = ("parameters", "strategy", "trials", "objective", "inner")
_SETTINGS = {"optuna": ("seed",), "grid": ("values",)}
_PER_LEVEL = (
    "a strategy of each level of its own is still to come (#95); the top level's strategy "
    "proposes the candidates of every level"
)


def is_study(path: str | os.PathLike[str]) -> bool:
    """Whether the file ``path`` is a study (its ``schema_version`` is a study schema), not a
    problem; read as it is composed, in its workspace."""
    file = Path(path).expanduser()
    if not file.is_file():
        return False
    try:
        data = compose(file, find_root(file)).data
    except ConfigError:
        return False  # read again as what it claims to be, which says what is wrong
    version = data.get("schema_version") if isinstance(data, Mapping) else None
    return isinstance(version, str) and version.startswith(_SCHEMA_FAMILY)


def load_study(path: str | os.PathLike[str]) -> StudySpec:
    """The study of the file ``path``, composed in its workspace and validated, with its problem
    read (not resolved: no geometry is read). Raises :class:`StudyConfigError` for an invalid
    study, :class:`~k4opt.problem.ProblemConfigError` for an invalid problem."""
    study_path = Path(path).expanduser()
    if not study_path.is_file():
        raise StudyConfigError(f"{study_path}: study file not found")
    root = find_root(study_path)
    try:
        composed = compose(study_path, root)
    except ConfigError as exc:
        raise StudyConfigError(str(exc)) from None
    try:
        study = _parse(composed.data, root, study_path)
    except StudyConfigError as exc:
        raise StudyConfigError(f"{study_path}: {exc}{composed.located(exc.path)}") from None
    return _with(study, sources=composed.sources)


def parse_study(data: object, *, root: str | os.PathLike[str]) -> StudySpec:
    """The study the decoded document ``data`` describes, whose references are relative to the
    workspace ``root`` (an in-memory document has no file to find one from), validated as
    :func:`load_study` validates a file."""
    return _parse(data, Path(root), None)


def study_of(
    problem: str | os.PathLike[str],
    *,
    strategy: str | None = None,
    settings: Mapping[str, Any] | None = None,
    fixed: Mapping[str, Scalar] | None = None,
    trials: int | None = None,
) -> StudySpec:
    """The flat study of the problem file ``problem`` that ``k4opt optimize PROBLEM`` runs: its
    every parameter but those ``fixed`` searched by ``strategy`` (``optuna``, ``grid``, or
    ``FILE.py:Class``, a path relative to the current directory, or ``package.module:Class``)
    with ``settings``, ``trials`` in all. A strategy left out is Optuna's for a new study and the
    recorded one for a resumed study; the settings given are compared with the recorded ones."""
    problem_path = Path(problem).expanduser()
    root = find_root(problem_path)
    spec = read_problem(problem_path, root)
    given = dict(settings or {})
    if strategy is None:
        chosen = StrategySpec(settings=given, authored=False)
    elif ":" in strategy:
        where, _, attribute = strategy.rpartition(":")
        if where.endswith(".py") or "/" in where:
            where = os.path.abspath(Path(where).expanduser())
        chosen = StrategySpec(None, f"{where}:{attribute}", given, authored=False)
    elif strategy in STRATEGIES:
        _settings(strategy, given, "--strategy-settings")
        chosen = StrategySpec(strategy, None, given, authored=False)
    else:
        raise StudyConfigError(
            f"--strategy {strategy!r} is none of {', '.join(STRATEGIES)}, nor FILE.py:Class"
        )
    held = _fixed(spec, dict(fixed or {}), "--fix")
    if trials is not None:
        _FIELDS.integer(trials, "trials", minimum=1)
    level = Level(tuple(p.name for p in spec.parameters if p.name not in held), trials)
    if not level.parameters:
        raise StudyConfigError(
            "--fix: every parameter is fixed, so there is nothing to search; evaluate the "
            "candidate with k4opt evaluate"
        )
    return StudySpec(
        spec,
        level,
        chosen,
        held,
        spec.name,
        problem_path=Path(os.path.abspath(problem_path)),
        problem_root=root,
        root=root,
    )


def recorded_study(
    problem: ProblemSpec, recorded: object, strategy: object, name: str | None = None
) -> StudySpec:
    """The study ``study.json`` records of ``problem``: its ``optimization`` (:meth:`StudySpec.
    recorded`) and the name of its ``strategy``, checked to hold together. It says nothing a run
    needs (:attr:`StudySpec.runnable`): a recorded study is inspected, not run. Raises
    :class:`StudyConfigError`."""
    m = _FIELDS.mapping(recorded, "optimization", ("fixed", *_LEVEL), ("fixed", "parameters"))
    fixed = _fixed(problem, m["fixed"], "optimization.fixed")
    level = _level({k: v for k, v in m.items() if k != "fixed"}, "optimization", problem, top=True)
    named = strategy.get("name") if isinstance(strategy, Mapping) else None
    study = StudySpec(
        problem,
        level,
        StrategySpec(named if named in STRATEGIES else None, None, {}, authored=False),
        fixed,
        name,
    )
    if not same_json(study.recorded(), recorded):
        raise _fail("optimization", "it does not hold together as k4opt records a study")
    return study


def _with(study: StudySpec, **changes: Any) -> StudySpec:
    return replace(study, **changes)


def _parse(data: object, root: Path, source: Path | None) -> StudySpec:
    if isinstance(data, Mapping) and "schema_version" in data:
        _check_version(data["schema_version"])
    top = _FIELDS.mapping(data, "", _TOP, ("schema_version", "problem"))
    name = _FIELDS.optional_text(top, "name", "")
    if name is None and source is not None:
        name = source.stem
    problem_path, problem_root, spec = _problem(top["problem"], root)
    fixed = _fixed(spec, top.get("fixed") or {}, "fixed") if "fixed" in top else {}
    raw = top.get("optimization", {})
    level, strategy = _optimization(raw, spec, set(fixed), root)
    return StudySpec(
        spec,
        level,
        strategy,
        fixed,
        name,
        problem_path=problem_path,
        problem_root=problem_root,
        root=root,
    )


def _check_version(value: object) -> None:
    if not isinstance(value, str):
        raise _fail("schema_version", f"must be a string, got {type(value).__name__}")
    if not value.startswith(_SCHEMA_FAMILY):
        raise _fail(
            "schema_version", f"{value!r} is not a k4opt study schema; use {SCHEMA_VERSION!r}"
        )
    if value != SCHEMA_VERSION:
        raise _fail(
            "schema_version", f"unsupported version {value!r}; this k4opt reads {SCHEMA_VERSION!r}"
        )


def _problem(raw: object, root: Path) -> tuple[Path, Path, ProblemSpec]:
    """The problem a study names: by a path relative to the study's workspace root, then of the
    same workspace, or by an absolute one, of its own workspace (:mod:`k4opt.workspace`)."""
    reference = _FIELDS.text(raw, "problem")
    if Path(reference).is_absolute():
        path = Path(reference)
        if not path.is_file():
            raise _fail("problem", f"{reference}: no such file")
        problem_root = find_root(path)
    else:
        problem = check_reference(reference, external=False)
        if problem is not None:
            raise _fail("problem", f"{reference!r} {problem}")
        path = root / reference
        if not path.is_file():
            raise _fail("problem", f"{reference}: no such file in the workspace {root}")
        try:
            problem_root = same_root(root, path, reference)
        except ConfigError as exc:
            raise _fail("problem", str(exc)) from None
    try:
        spec = read_problem(path, problem_root)
    except ProblemConfigError as exc:
        raise _fail("problem", f"{reference}: {exc}") from None
    return Path(os.path.abspath(path)), problem_root, spec


def _fixed(spec: ProblemSpec, raw: object, where: str) -> dict[str, Scalar]:
    """The values a study holds, in problem order, each in its parameter's domain."""
    given = _FIELDS.mapping(raw, where, tuple(raw) if isinstance(raw, Mapping) else ())
    try:
        check_fixed(spec, given)
    except CandidateError as exc:
        raise _fail(where, str(exc)) from None
    return {p.name: given[p.name] for p in spec.parameters if p.name in given}


def _optimization(
    raw: object, spec: ProblemSpec, fixed: set[str], root: Path
) -> tuple[Level, StrategySpec]:
    """The levels of the optimization and its strategy. Every parameter is fixed or searched by
    exactly one level; the deepest level may leave its parameters out, and then searches the
    rest. Below the top, the best trial of each study is evaluated again on new events, so the
    samples must make theirs from seeds."""
    m = _FIELDS.mapping(raw, "optimization", _LEVEL)
    strategy = _strategy(m.get("strategy"), root) if "strategy" in m else StrategySpec("optuna")
    level = _level(m, "optimization", spec, top=True)
    claimed: dict[str, str] = dict.fromkeys(fixed, "fixed")
    found: list[tuple[Level, str]] = []
    at: Level | None = level
    where = "optimization"
    while at is not None:
        found.append((at, where))
        at, where = at.inner, f"{where}.inner"
    for each, path in found:
        for name in each.parameters:
            if name in claimed:
                raise _fail(
                    f"{path}.parameters",
                    f"{name!r} is in {claimed[name]} already; each parameter is fixed or searched "
                    "by one level",
                )
            claimed[name] = f"{path}.parameters"
    rest = tuple(p.name for p in spec.parameters if p.name not in claimed)
    deepest, path = found[-1]
    if rest:
        if deepest.parameters:
            raise _fail(
                "optimization",
                f"the parameter(s) {', '.join(rest)} are neither fixed nor searched by a level; "
                "fix them or list each in the parameters of the level that searches it (the "
                "deepest level may leave its parameters out to search the rest)",
            )
        level = _replaced(level, len(found) - 1, rest)
    elif not deepest.parameters:
        raise _fail(f"{path}", "every parameter is fixed or searched above: this level has none")
    if level.inner is not None:
        reason = fixed_events(spec.samples)
        if reason is not None:
            raise _fail(
                "optimization.inner",
                f"the best trial of each inner study is evaluated again on new events, but "
                f"{reason}",
            )
        if strategy.custom:
            raise _fail(
                "optimization.strategy",
                f"a strategy of one's own runs a study without inner levels, for now: {_PER_LEVEL}",
            )
    return level, strategy


def _replaced(level: Level, depth: int, parameters: tuple[str, ...]) -> Level:
    """``level`` with the parameters of the level ``depth`` below it ``parameters``."""
    if depth == 0:
        return replace(level, parameters=parameters)
    assert level.inner is not None
    return replace(level, inner=_replaced(level.inner, depth - 1, parameters))


def _level(m: Mapping[str, Any], path: str, spec: ProblemSpec, *, top: bool) -> Level:
    """One level of ``optimization`` at ``path``, and those below it; its parameters may be
    empty, for :func:`_optimization` to fill in."""
    if not top and "strategy" in m:
        raise _fail(f"{path}.strategy", _PER_LEVEL)
    if top and "objective" in m:
        raise _fail(
            f"{path}.objective",
            "the problem's objectives judge the top level; objective: says how a level below "
            "picks the best trial of each of its studies",
        )
    if not top and "trials" not in m:
        raise _fail(
            path,
            "missing trials: how many trials each study of this level runs before its best is "
            "chosen",
        )
    names = [parameter.name for parameter in spec.parameters]
    listed: list[str] = []
    if "parameters" in m:
        listed = _FIELDS.sequence(m["parameters"], f"{path}.parameters")
        if not listed:
            raise _fail(f"{path}.parameters", "must list at least one parameter")
        for index, name in enumerate(listed):
            where = f"{path}.parameters[{index}]"
            if _FIELDS.text(name, where) not in names:
                raise _fail(
                    where,
                    f"{name!r} is no parameter of the problem; its parameters are "
                    f"{', '.join(names)}",
                )
            if name in listed[:index]:
                raise _fail(where, f"{name!r} is listed twice")
    elif "inner" in m:
        raise _fail(
            f"{path}.parameters",
            "missing: only the deepest level may leave its parameters out, to search the rest",
        )
    trials = _FIELDS.integer(m["trials"], f"{path}.trials", minimum=1) if "trials" in m else None
    objective = None
    if not top:
        try:
            objective = objective_of(spec, m.get("objective"), path)
        except ProblemConfigError as exc:
            raise _fail(f"{path}.objective", str(exc)) from None
    inner = None
    if "inner" in m:
        below = _FIELDS.mapping(m["inner"], f"{path}.inner", _LEVEL)
        inner = _level(below, f"{path}.inner", spec, top=False)
    return Level(tuple(listed), trials, objective, inner)


def _strategy(raw: object, root: Path) -> StrategySpec:
    """The strategy a study states: ``name`` (one k4opt has) or ``implementation`` (a class of
    one's own: ``FILE.py:Class`` relative to the workspace root, or ``package.module:Class``),
    with its ``settings``."""
    m = _FIELDS.mapping(raw, "optimization.strategy", ("name", "implementation", "settings"))
    if ("name" in m) == ("implementation" in m):
        raise _fail(
            "optimization.strategy",
            f"needs exactly one of name: ({', '.join(STRATEGIES)}) and implementation: "
            "(FILE.py:Class or package.module:Class, a strategy of one's own)",
        )
    settings: dict[str, Json] = {}
    if "settings" in m:
        given = m["settings"]
        if not isinstance(given, Mapping) or not all(isinstance(key, str) for key in given):
            raise _fail("optimization.strategy.settings", "must be a mapping by name")
        frozen = freeze(dict(given), "optimization.strategy.settings", StudyConfigError)
        assert isinstance(frozen, Mapping)
        settings = dict(frozen)
    if "name" in m:
        name = _FIELDS.choice(m["name"], "optimization.strategy.name", STRATEGIES)
        _settings(name, settings, "optimization.strategy.settings")
        return StrategySpec(name, None, settings)
    reference = _FIELDS.text(m["implementation"], "optimization.strategy.implementation")
    where, colon, attribute = reference.rpartition(":")
    if not colon or not where or not attribute.isidentifier():
        raise _fail(
            "optimization.strategy.implementation",
            f"{reference!r}: expected FILE.py:Class or package.module:Class",
        )
    if where.endswith(".py") or "/" in where:
        problem = check_reference(where, external=False)
        if problem is not None:
            raise _fail("optimization.strategy.implementation", f"{where!r} {problem}")
        where = str(root / where)
    return StrategySpec(None, f"{where}:{attribute}", settings)


def _settings(name: str, settings: Mapping[str, Any], where: str) -> None:
    """The settings of the strategy ``name`` k4opt has: Optuna's ``seed``, in [0, 2**32), and the
    grid's ``values``, a list of values by parameter (checked against the study when it starts)."""
    unknown = [key for key in settings if key not in _SETTINGS[name]]
    if unknown:
        raise _fail(
            where,
            f"unknown setting(s) {unknown} of the strategy {name}; it takes "
            f"{', '.join(_SETTINGS[name])}",
        )
    if "seed" in settings:
        seed = _FIELDS.integer(settings["seed"], f"{where}.seed", minimum=0)
        if seed >= 2**32:
            raise _fail(f"{where}.seed", f"must be in [0, 2**32), got {seed}")
    if "values" in settings:
        values = _FIELDS.mapping(
            settings["values"],
            f"{where}.values",
            tuple(settings["values"]) if isinstance(settings["values"], Mapping) else (),
        )
        for key, items in values.items():
            if not isinstance(items, Sequence) or isinstance(items, str) or not items:
                raise _fail(f"{where}.values.{key}", "must be a non-empty list of values")
