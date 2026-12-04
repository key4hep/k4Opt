"""Internal: loading and validation of a study file (``k4opt.study/v1alpha1``).

A study file names its problem and says what to optimize of it, and how::

    schema_version: k4opt.study/v1alpha1
    problem: problems/cld-pi0.yaml        # relative to the workspace root, or absolute
    fixed: {physics_list: QGSP_BERT}      # optional; what no level searches takes its default
    optimization:
      parameters:                         # what the level searches, each in its domain
        ecal_cell_size: {bounds: [2.5, 10.0]}
      objectives:
        - {evaluator: pi0, stage: reconstruction, metric: pi0.resolved, direction: maximize}
      constraints: []                     # optional, each with its scale where there are several
      strategy: {name: optuna, settings: {seed: 42}}
      trials: 8                           # the total a run goes to
      inner:
        parameters:
          ecal_mip_threshold: {bounds: [0.1, 4.0]}
        objective: pi0.resolved           # an objective of the top level, or any metric
        trials: 12

It is composed as a problem file is (``!include``, ``!join``) in its workspace
(:mod:`k4opt.workspace`). A problem it names by a relative path must be of the same workspace; one
named by an absolute path is of its own, and means what it means loaded alone. The problem is
read, not resolved (no geometry, no code): :func:`load_study` needs no Key4hep. Nothing here
imports a strategy or an evaluator. See ``docs/optimization.md``.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from k4opt.errors import ConfigError
from k4opt.evaluation import Scalar
from k4opt.fields import Fields
from k4opt.frozen import Json, freeze, same_json
from k4opt.optimization._custom import NAME as CUSTOM
from k4opt.optimization._spec import Level, StrategySpec, StudySpec
from k4opt.optimization._strategy import STRATEGIES
from k4opt.optimization.errors import StudyConfigError
from k4opt.problem import (
    CandidateError,
    Constraint,
    Domain,
    Objective,
    ProblemConfigError,
    ProblemSpec,
    read_problem,
)
from k4opt.problem.candidate import check_fixed
from k4opt.problem.config import constraints_of, objective_of, objectives_of
from k4opt.problem.domains import check_domains, check_values, domain_of
from k4opt.problem.models import fixed_events
from k4opt.workspace import check_reference, find_root, same_root
from k4opt.yamlio import compose

SCHEMA_VERSION = "k4opt.study/v1alpha1"
_SCHEMA_FAMILY = "k4opt.study/"
_FIELDS = Fields(StudyConfigError)
_fail = _FIELDS.fail
_TOP = ("schema_version", "name", "problem", "fixed", "optimization")
_TOP_LEVEL = ("parameters", "objectives", "constraints", "strategy", "trials", "inner")
_INNER = ("parameters", "objective", "trials", "inner", "strategy")
_SETTINGS: dict[str, tuple[str, ...]] = {"optuna": ("seed",), "grid": ()}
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
    :func:`load_study` validates a file. A relative ``root`` is taken from the working directory
    once, here: nothing of the study depends on it afterwards."""
    return _parse(data, Path(os.path.abspath(Path(root).expanduser())), None)


def recorded_study(
    problem: ProblemSpec, recorded: object, strategy: object, name: str | None = None
) -> StudySpec:
    """The study ``study.json`` records of ``problem``: its ``optimization`` (:meth:`StudySpec.
    recorded`) and the name of its ``strategy``, checked to hold together. It says nothing a run
    needs (:attr:`StudySpec.runnable`): a recorded study is inspected, not run. Raises
    :class:`StudyConfigError`."""
    keys = ("fixed", "objectives", "constraints", "parameters", "inner")
    m = _FIELDS.mapping(recorded, "optimization", keys, keys[:4])
    named = strategy.get("name") if isinstance(strategy, Mapping) else None
    if named not in (*STRATEGIES, CUSTOM):  # its kind, checked as an authored study's is
        raise _fail("strategy", f"{named!r} is no strategy k4opt runs, nor one of one's own")
    level, objectives, constraints = _top(
        {k: v for k, v in m.items() if k != "fixed"}, problem, recorded=True
    )
    held = _fixed(problem, m["fixed"], "optimization.fixed")
    claimed = _claims(level, held, "optimization")
    unclaimed = [p.name for p in problem.parameters if p.name not in claimed]
    if unclaimed:  # recorded: the defaults are held too
        raise _fail(
            "optimization.fixed",
            f"{', '.join(unclaimed)} is neither searched by a level nor held by the study",
        )
    study = StudySpec(
        problem,
        level,
        objectives,
        constraints,
        StrategySpec(named if named in STRATEGIES else None, None, {}),
        held,
        name,
    )
    _check(study, "optimization.fixed", custom=named == CUSTOM)
    if not same_json(study.recorded(), recorded):
        raise _fail("optimization", "it does not hold together as k4opt records a study")
    return study


def _with(study: StudySpec, **changes: Any) -> StudySpec:
    return replace(study, **changes)


def _parse(data: object, root: Path, source: Path | None) -> StudySpec:
    if isinstance(data, Mapping) and "schema_version" in data:
        _check_version(data["schema_version"])
    top = _FIELDS.mapping(data, "", _TOP, ("schema_version", "problem", "optimization"))
    name = _FIELDS.optional_text(top, "name", "")
    if name is None and source is not None:
        name = source.stem
    problem_path, problem_root, spec = _problem(top["problem"], root)
    # an empty fixed: is none; false, 0 or [] are no mapping, and refused as such
    fixed = _fixed(spec, {} if top.get("fixed") is None else top["fixed"], "fixed")
    raw = _FIELDS.mapping(
        top["optimization"], "optimization", _TOP_LEVEL, ("parameters", "objectives")
    )
    strategy = _strategy(raw.get("strategy"), root) if "strategy" in raw else StrategySpec("optuna")
    level, objectives, constraints = _top({k: v for k, v in raw.items() if k != "strategy"}, spec)
    held, pending = _effective(spec, level, fixed)
    try:  # the problem's defaults the study holds, which only a study holds against its domains
        check_values(spec, {k: v for k, v in held.items() if k not in fixed}, "parameters")
    except ProblemConfigError as exc:
        raise _fail("problem", f"{exc} (its default, which the study holds)") from None
    study = StudySpec(
        spec,
        level,
        objectives,
        constraints,
        strategy,
        held,
        name,
        problem_path=problem_path,
        problem_root=problem_root,
        root=root,
        pending=pending,
    )
    _check(study, "fixed", only=fixed)
    return study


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
    except CandidateError as exc:  # said of the study's values, at where they are
        raise _fail(where, str(exc).removeprefix("fixed: ")) from None
    return {p.name: given[p.name] for p in spec.parameters if p.name in given}


def _top(
    m: Mapping[str, Any], spec: ProblemSpec, *, recorded: bool = False
) -> tuple[Level, tuple[Objective, ...], tuple[Constraint, ...]]:
    """The top level of ``optimization`` (and those below it), with the study's objectives and
    constraints, which an inner level's ``objective`` may name."""
    try:
        objectives = objectives_of(spec, m["objectives"], "optimization.objectives")
        # omitted, empty (constraints:) or [] is none; false, 0 or {} is no list, and refused
        given = m.get("constraints")
        constraints = (
            ()
            if given is None or (isinstance(given, (list, tuple)) and not given)
            else constraints_of(spec, given, "optimization.constraints")
        )
    except ProblemConfigError as exc:
        raise StudyConfigError(str(exc)) from None
    level = _level(m, "optimization", spec, objectives)
    return level, objectives, constraints


def _level(
    m: Mapping[str, Any], path: str, spec: ProblemSpec, objectives: tuple[Objective, ...]
) -> Level:
    """One level at ``path`` (``optimization``, ``optimization.inner``, ...), and those below."""
    top = path == "optimization"
    if not top:
        if "strategy" in m:
            raise _fail(f"{path}.strategy", _PER_LEVEL)
        if "trials" not in m:
            raise _fail(
                path,
                "missing trials: how many trials each study of this level runs before its best "
                "is chosen",
            )
    by_name = {parameter.name: parameter for parameter in spec.parameters}
    given = _FIELDS.mapping(
        m.get("parameters"),
        f"{path}.parameters",
        tuple(m["parameters"]) if isinstance(m.get("parameters"), Mapping) else (),
    )
    if not given:
        raise _fail(f"{path}.parameters", "must name at least one parameter to search")
    domains: dict[str, Domain] = {}
    for name, raw in given.items():
        where = f"{path}.parameters.{name}"
        if name not in by_name:
            raise _fail(
                where,
                f"{name!r} is no parameter of the problem; its parameters are {', '.join(by_name)}",
            )
        try:
            domains[name] = domain_of(by_name[name], raw, where)
        except ProblemConfigError as exc:
            raise StudyConfigError(str(exc)) from None
    ordered = {p.name: domains[p.name] for p in spec.parameters if p.name in domains}
    trials = _FIELDS.integer(m["trials"], f"{path}.trials", minimum=1) if "trials" in m else None
    objective = None
    if not top:
        try:
            objective = objective_of(spec, m.get("objective"), path, objectives)
        except ProblemConfigError as exc:
            raise StudyConfigError(str(exc)) from None
    inner = None
    if "inner" in m:
        below = _FIELDS.mapping(m["inner"], f"{path}.inner", _INNER, ("parameters",))
        inner = _level(below, f"{path}.inner", spec, objectives)
    return Level(ordered, trials, objective, inner)


def _claims(level: Level, fixed: Mapping[str, Scalar], where: str) -> dict[str, str]:
    """Where each parameter the study holds (``fixed``) or a level searches is said to be, by
    name; a parameter searched twice, or searched and held, is refused: of an authored study and
    of a recorded one alike."""
    claimed: dict[str, str] = dict.fromkeys(fixed, "fixed")
    at: Level | None = level
    while at is not None:
        for name in at.parameters:
            if name in claimed:
                raise _fail(
                    f"{where}.parameters.{name}",
                    f"is in {claimed[name]} already; a parameter is fixed or searched by one level",
                )
            claimed[name] = f"{where}.parameters"
        at, where = at.inner, f"{where}.inner"
    return claimed


def _effective(
    spec: ProblemSpec, level: Level, fixed: Mapping[str, Scalar]
) -> tuple[dict[str, Scalar], tuple[str, ...]]:
    """The value of every parameter no level searches, in problem order: the one the study fixes,
    else the problem's default; and those whose default is the geometry's, which is known once
    the problem is loaded with it. A parameter searched twice, searched and fixed, or neither
    searched, fixed nor given a default by the problem is refused."""
    claimed = _claims(level, fixed, "optimization")
    held: dict[str, Scalar] = {}
    pending: list[str] = []
    for parameter in spec.parameters:
        if parameter.name in fixed:
            held[parameter.name] = fixed[parameter.name]
        elif parameter.name not in claimed and parameter.geometry_default:
            pending.append(parameter.name)
        elif parameter.name not in claimed:
            if parameter.default is None:
                raise _fail(
                    "fixed",
                    f"{parameter.name} is neither searched by a level, fixed by the study nor "
                    "given a default by the problem: fix it, or search it",
                )
            held[parameter.name] = parameter.default
    return held, tuple(pending)


def _check(
    study: StudySpec,
    where: str,
    only: Mapping[str, Scalar] | None = None,
    *,
    custom: bool | None = None,
) -> None:
    """What holds of a study as a whole, from its definition alone (no geometry, no code): every
    search domain, and every value it holds (``only`` those, if given, at ``where``), can be
    written where its parameter sends it (:func:`k4opt.problem.domains.check_domains`,
    :func:`~k4opt.problem.domains.check_values`); a study with levels below its top makes its
    events from seeds, and runs a strategy k4opt has (``custom`` says whether it is one's own,
    for a recorded study, whose strategy names no class to load); a grid searches finite
    domains."""
    custom = study.strategy.custom if custom is None else custom
    try:
        check_values(study.problem, study.fixed if only is None else only, where)
    except ProblemConfigError as exc:
        raise StudyConfigError(str(exc)) from None
    for index, level in enumerate(study.levels):
        path = "optimization" + ".inner" * index
        try:
            check_domains(study.problem, level.parameters)
        except ProblemConfigError as exc:
            raise StudyConfigError(f"{path}.{exc}") from None
        if study.strategy.name == "grid":
            for name, domain in level.parameters.items():
                parameter = next(p for p in study.problem.parameters if p.name == name)
                if domain.bounds is not None and parameter.kind == "continuous":
                    raise _fail(
                        f"{path}.parameters.{name}",
                        "a grid takes each value of a finite domain: give the continuous "
                        "parameter choices: [...] to search it on a grid",
                    )
    if study.depth:
        reason = fixed_events(study.problem.samples)
        if reason is not None:
            raise _fail(
                "optimization.inner",
                f"the best trial of each inner study is evaluated again on new events, but "
                f"{reason}",
            )
        if custom:
            raise _fail(
                "optimization.strategy",
                f"a strategy of one's own runs a study without inner levels, for now: {_PER_LEVEL}",
            )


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
    """The settings of the strategy ``name`` k4opt has: Optuna's ``seed``, in [0, 2**32); the
    grid takes none (it enumerates the study's finite search domains)."""
    unknown = [key for key in settings if key not in _SETTINGS[name]]
    if unknown:
        takes = ", ".join(_SETTINGS[name]) or "no settings"
        raise _fail(where, f"unknown setting(s) {unknown} of the strategy {name}; it takes {takes}")
    if "seed" in settings:
        seed = _FIELDS.integer(settings["seed"], f"{where}.seed", minimum=0)
        if seed >= 2**32:
            raise _fail(f"{where}.seed", f"must be in [0, 2**32), got {seed}")
