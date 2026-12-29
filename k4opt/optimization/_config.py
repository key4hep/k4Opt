"""Internal: loading and validation of a study file (``k4opt.study/v1alpha1``).

A study file names its problem and says what to optimize of it, and how::

    schema_version: k4opt.study/v1alpha1
    title: ECAL cell size at its best threshold    # what people see; authors: is optional
    description: Are finer cells still worth their channels?
    topics: [calorimetry]
    problem: problems/cld-pi0.yaml        # relative to the workspace root, or absolute
    fixed: {physics_list: QGSP_BERT}      # optional; what no level searches takes its default
    seed: 42                              # every stage's seed derives from it
    events: {pi0_50gev: 200}              # of each sample that simulates its events
    optimization:
      parameters:                         # what the level searches, each in its domain
        ecal_cell_size: {range: [2.5, 10.0]}
      objectives:
        - {evaluator: pi0, metric: pi0.resolved, direction: maximize}
      constraints: []                     # optional, each with its scale where there are several
      strategy: {name: optuna, seed: 42}  # optional: Optuna, its seed drawn
      trials: 8                           # the total a run goes to (or --trials)
      inner:
        parameters:
          ecal_mip_threshold: {values: [0.1, 0.5, 1.0, 2.0, 4.0]}
        objective: pi0.resolved           # an objective of the top level, or any metric
        strategy: {name: grid}            # optional: the level above's, whole
        # trials: each study of the level runs so many; a grid without them, every point

``seed`` and ``events`` are what every candidate is evaluated with, the study's statistics
(:class:`~k4opt.problem.Statistics`): a problem holds none, so that studies of one problem with
other budgets or other events are studies of the same problem. A study without ``optimization``
searches nothing: it evaluates one candidate, its ``fixed`` values and the problem's defaults
(``k4opt evaluate``).

The strategy of each level is a strategy k4opt has (``name: optuna|grid``) or a class of one's
own (``implementation: FILE.py:Class``), with its ``settings`` (a class of one's own's keyword
arguments) and a ``seed`` (of a strategy that draws random numbers: the level's seed, from which
each of its studies derives its own). A level below the top that states none takes the one of
the level above it whole, its seed included; one it states replaces it, settings and all.

It is composed as a problem file is (``!include``, ``!join``) in its workspace
(:mod:`k4opt.workspace`). A problem it names by a relative path must be of the same workspace; one
named by an absolute path is of its own, and means what it means loaded alone. The problem is
read, not resolved (no geometry, no code): :func:`load_study` needs no Key4hep. Nothing here
imports a strategy or an evaluator. See https://key4hep.github.io/k4Opt/reference/study/.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from k4opt.errors import ConfigError
from k4opt.evaluation import Scalar
from k4opt.fields import Fields, join, show
from k4opt.frozen import Json, freeze, same_json
from k4opt.optimization._spec import GRID, OPTUNA, About, CheckSpec, Level, StrategySpec, StudySpec
from k4opt.optimization._strategy import STRATEGIES, check_level_record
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
from k4opt.problem.statistics import (
    Statistics,
    check_events,
    check_statistics,
    counted,
    fixed_events,
)
from k4opt.workspace import check_reference, find_root, same_root
from k4opt.yamlio import compose

SCHEMA_VERSION = "k4opt.study/v1alpha1"
_SCHEMA_FAMILY = "k4opt.study/"
_FIELDS = Fields(StudyConfigError)
_fail = _FIELDS.fail
_ABOUT = ("title", "description", "authors", "topics")
_TOP = (
    "schema_version",
    "name",
    *_ABOUT,
    "problem",
    "fixed",
    "seed",
    "events",
    "optimization",
    "check",
)
_TOP_LEVEL = ("parameters", "objectives", "constraints", "strategy", "trials", "inner")
_INNER = ("parameters", "objective", "trials", "inner", "strategy")
_STRATEGY = ("name", "implementation", "seed", "settings")
# in characters: what a list of studies can show, and a study can still say
_LONGEST = {"title": 200, "description": 1000, "authors": 100, "topics": 50}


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
    problem: ProblemSpec,
    recorded: object,
    name: str | None = None,
    statistics: Statistics | None = None,
) -> StudySpec:
    """The study ``study.json`` records of ``problem``: its ``optimization`` (:meth:`StudySpec.
    recorded`), with the resolved strategy of each level, checked to hold together without
    importing any strategy (:func:`~k4opt.optimization._strategy.check_level_record`). It says
    nothing a run needs (:attr:`StudySpec.runnable`): a recorded study is inspected, not run.
    Raises :class:`StudyConfigError`."""
    keys = ("fixed", "objectives", "constraints", "parameters", "strategy", "inner")
    m = _FIELDS.mapping(recorded, "optimization", keys, (*keys[:4], "strategy"))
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
        problem, level, objectives, constraints, held, name, statistics or Statistics()
    )
    _check(study, "optimization.fixed")
    if not same_json(study.recorded(), recorded):
        raise _fail("optimization", "it does not hold together as k4opt records a study")
    return study


def about_of(data: Mapping[str, Any]) -> About:
    """What a study file says of its study in the keys of ``data`` that are for it (its others are
    not looked at). Raises :class:`StudyConfigError`."""
    return _about({key: data[key] for key in _ABOUT if key in data}, "")


def recorded_about(recorded: object) -> About | None:
    """What ``study.json`` records that the authors of its study say of it (``about``), checked as
    a study file's is; ``None`` if it records nothing. Raises :class:`StudyConfigError`."""
    if recorded is None:
        return None
    about = _about(_FIELDS.mapping(recorded, "about", _ABOUT), "about")
    if not same_json(about.to_dict(), recorded):
        raise _fail("about", "it is not as k4opt records it")
    return about


def _about(m: Mapping[str, Any], path: str) -> About:
    """What the keys :data:`_ABOUT` of ``m`` say of the study; all but ``authors`` are required."""
    missing = [key for key in _ABOUT if key not in m and key != "authors"]
    if missing:
        raise _fail(
            path,
            f"missing {', '.join(missing)}: every study says what it is about, for those who look "
            "for it (title: one line; description: one to three sentences; topics: a list of "
            "keywords)",
        )
    title = _FIELDS.title(m, path)
    assert title is not None
    # one paragraph, however its lines are broken in the file
    where = join(path, "description")
    description = " ".join(_FIELDS.text(m["description"], where).split())
    topics, authors = (_names(m, key, join(path, key)) for key in ("topics", "authors"))
    if not topics:
        raise _fail(join(path, "topics"), "must name at least one topic")
    for index, author in enumerate(authors):
        if "@" in author:
            raise _fail(
                f"{join(path, 'authors')}[{index}]",
                f"is a name, without an e-mail address, which would be published: {show(author)}",
            )
    return About(
        _short(title.strip(), "title", join(path, "title")),
        _short(description, "description", where),
        topics,
        authors,
    )


def _names(m: Mapping[str, Any], key: str, path: str) -> tuple[str, ...]:
    """The list of names ``m`` holds as ``key``, each one line and there once."""
    if m.get(key) is None:  # an empty authors: is none
        return ()
    found: list[str] = []
    for index, item in enumerate(_FIELDS.sequence(m[key], path)):
        where = f"{path}[{index}]"
        name = _FIELDS.text(item, where).strip()
        if name.splitlines() != [name]:
            raise _fail(where, f"must be one line, got {show(name)}")
        if name.casefold() in (other.casefold() for other in found):
            raise _fail(where, f"{show(name)} is there twice")
        found.append(_short(name, key, where))
    return tuple(found)


def _short(text: str, key: str, path: str) -> str:
    if len(text) > _LONGEST[key]:
        raise _fail(path, f"is {len(text)} characters long; at most {_LONGEST[key]} are shown")
    return text


def _with(study: StudySpec, **changes: Any) -> StudySpec:
    return replace(study, **changes)


def _parse(data: object, root: Path, source: Path | None) -> StudySpec:
    if isinstance(data, Mapping) and "schema_version" in data:
        _check_version(data["schema_version"])
    top = _FIELDS.mapping(data, "", _TOP, ("schema_version", "problem"))
    name = _FIELDS.optional_text(top, "name", "")
    if name is None and source is not None:
        name = source.stem
    about = _about(top, "")
    problem_path, problem_root, spec = _problem(top["problem"], root)
    # an empty fixed: is none; false, 0 or [] are no mapping, and refused as such
    fixed = _fixed(spec, {} if top.get("fixed") is None else top["fixed"], "fixed")
    statistics = _statistics(spec, top)
    check = _checks(top, statistics)
    if "optimization" in top:
        raw = _FIELDS.mapping(
            top["optimization"], "optimization", _TOP_LEVEL, ("parameters", "objectives")
        )
        level, objectives, constraints = _top(raw, spec, root=root)
        held, pending = _effective(spec, level, fixed)
    else:  # one candidate: what it fixes, the rest at the problem's defaults where it is evaluated
        level, objectives, constraints = Level({}), (), ()
        held, pending = dict(fixed), ()
    try:  # the problem's defaults the study holds, which only a study holds against its domains
        check_values(spec, {k: v for k, v in held.items() if k not in fixed}, "parameters")
    except ProblemConfigError as exc:
        raise _fail("problem", f"{exc} (its default, which the study holds)") from None
    study = StudySpec(
        spec,
        level,
        objectives,
        constraints,
        held,
        name,
        statistics,
        about,
        check,
        problem_path=problem_path,
        problem_root=problem_root,
        root=root,
        pending=pending,
    )
    _check(study, "fixed", only=fixed)
    return study


def _checks(top: Mapping[str, Any], statistics: Statistics) -> CheckSpec | None:
    """What a study that ``k4opt study check`` wrote checks; ``None`` for any other."""
    if "check" not in top:
        return None
    if "optimization" in top:
        raise _fail("check", "is of a study that evaluates one trial again, without optimization")
    ids = ("measured", "software", "k4opt")
    known = ("replicate", *ids, "events", "files")
    m = _FIELDS.mapping(top["check"], "check", known, ("replicate", *ids))
    replicate = _FIELDS.integer(m["replicate"], "check.replicate", minimum=1)
    for key in ids:
        if re.fullmatch("[0-9a-f]{64}", _FIELDS.text(m[key], f"check.{key}")) is None:
            raise _fail(f"check.{key}", "is not as k4opt study check writes it")
    used = _FIELDS.mapping(m.get("events", {}), "check.events", tuple(statistics.events))
    for name, raw in used.items():
        least = _FIELDS.integer(raw, f"check.events.{name}", minimum=1)
        if statistics.events[name] < least:
            raise _fail(
                f"events.{name}",
                f"must be at least {least}, as in the study this checks: with fewer, the check "
                "would read events of the file that the study used",
            )
    files = _FIELDS.mapping(m.get("files", {}), "check.files", tuple(statistics.events))
    for name, raw in files.items():
        _FIELDS.integer(raw, f"check.files.{name}", minimum=1)
    return CheckSpec(replicate, m["measured"], m["software"], m["k4opt"], used, files)


def _check_version(value: object) -> None:
    if not isinstance(value, str):
        raise _fail("schema_version", f"must be a string, got {type(value).__name__}")
    if value.startswith("k4opt.problem/"):
        raise _fail(
            "schema_version",
            "this is a problem, not a study; give a study that names it (problem: FILE)",
        )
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
            raise _fail("problem", f"{path}: no such file")
        try:
            problem_root = same_root(root, path, reference)
        except ConfigError as exc:
            raise _fail("problem", str(exc)) from None
    try:
        spec = read_problem(path, problem_root)
    except ProblemConfigError as exc:
        raise _fail("problem", f"{reference}: {exc}") from None
    return Path(os.path.abspath(path)), problem_root, spec


def _statistics(spec: ProblemSpec, top: Mapping[str, Any]) -> Statistics:
    """What the study evaluates every candidate with: its ``seed`` and the ``events`` of each
    sample: one number for every sample that simulates its events, or a number by sample, where
    the name of a sample with ``values`` stands for each of its points that is not named itself.
    Checked against the problem (:func:`~k4opt.problem.statistics.check_statistics`)."""
    seed = top.get("seed")
    if seed is not None:
        seed = _FIELDS.integer(seed, "seed", minimum=0)
    raw = top.get("events")
    events: Mapping[str, Any] = {}
    try:
        if isinstance(raw, int):
            check_events(raw, "events")
            events = {name: raw for name, sample in spec.samples.items() if counted(sample)}
            if not events:
                raise ProblemConfigError(
                    "events: no sample of the problem simulates its events; leave it out"
                )
        elif raw is not None:  # an empty events: is none
            if not isinstance(raw, Mapping):
                raise ProblemConfigError(
                    f"events: must be a whole number, or one for each sample, got {raw!r}"
                )
            given = _FIELDS.mapping(raw, "events", tuple(raw))
            events = {
                point: check_events(given[name], f"events.{name}")
                for name, points in spec.scans.items()
                if name in given
                for point in points
            } | {name: count for name, count in given.items() if name not in spec.scans}
        statistics = Statistics(seed, events)
        check_statistics(spec, statistics)
    except ProblemConfigError as exc:  # said at the key it names: events.gamma, seed
        where, _, message = str(exc).partition(": ")
        raise _fail(where, message) from None
    order = list(spec.samples)  # in the problem's order, as records and reports follow it
    return Statistics(seed, dict(sorted(events.items(), key=lambda item: order.index(item[0]))))


def _fixed(spec: ProblemSpec, raw: object, where: str) -> dict[str, Scalar]:
    """The values a study holds, in problem order, each in its parameter's domain."""
    given = _FIELDS.mapping(raw, where, tuple(raw) if isinstance(raw, Mapping) else ())
    try:
        check_fixed(spec, given)
    except CandidateError as exc:  # said of the study's values, at where they are
        raise _fail(where, str(exc).removeprefix("fixed: ")) from None
    return {p.name: given[p.name] for p in spec.parameters if p.name in given}


def _top(
    m: Mapping[str, Any],
    spec: ProblemSpec,
    *,
    root: Path | None = None,
    recorded: bool = False,
) -> tuple[Level, tuple[Objective, ...], tuple[Constraint, ...]]:
    """The top level of ``optimization`` (and those below it), with the study's objectives and
    constraints, which an inner level's ``objective`` may name; a strategy of one's own named
    relative to ``root`` (an authored study's), or each level's strategy as ``study.json``
    records it (``recorded``)."""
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
    level = _level(m, "optimization", spec, objectives, root, None, recorded)
    return level, objectives, constraints


def _level(
    m: Mapping[str, Any],
    path: str,
    spec: ProblemSpec,
    objectives: tuple[Objective, ...],
    root: Path | None,
    above: StrategySpec | None,
    recorded: bool,
) -> Level:
    """One level at ``path`` (``optimization``, ``optimization.inner``, ...), and those below;
    ``above`` is the strategy of the level above it, which it takes whole if it states none."""
    top = path == "optimization"
    if recorded:
        strategy = _recorded_strategy(m.get("strategy"), f"{path}.strategy")
    elif "strategy" in m:
        assert root is not None
        strategy = _strategy(m["strategy"], root, f"{path}.strategy")
    elif above is None:
        strategy = StrategySpec(OPTUNA)
    else:
        strategy = replace(above, inherited=True, record=None)
    if not top and "trials" not in m and strategy.kind != GRID:
        raise _fail(
            path,
            "missing trials: how many trials each study of this level runs before its best is "
            f"chosen (a grid without them runs every point; its strategy is {strategy.kind})",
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
        inner = _level(below, f"{path}.inner", spec, objectives, root, strategy, recorded)
    return Level(ordered, trials, objective, inner, strategy)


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
) -> None:
    """What holds of a study as a whole, from its definition alone (no geometry, no code, no
    strategy imported): every search domain, and every value it holds (``only`` those, if given,
    at ``where``), can be written where its parameter sends it
    (:func:`k4opt.problem.domains.check_domains`, :func:`~k4opt.problem.domains.check_values`);
    a study with levels below its top makes its events from seeds; a level searched by a grid
    searches finite domains."""
    try:
        check_values(study.problem, study.fixed if only is None else only, where)
    except ProblemConfigError as exc:
        raise StudyConfigError(str(exc)) from None
    kinds = {p.name: p.kind for p in study.problem.parameters}
    for index, level in enumerate(study.levels):
        path = "optimization" + ".inner" * index
        try:
            check_domains(study.problem, level.parameters)
        except ProblemConfigError as exc:
            raise StudyConfigError(f"{path}.{exc}") from None
        if level.strategy.kind == GRID:
            for name, domain in level.parameters.items():
                if domain.range is not None and kinds[name] == "continuous":
                    raise _fail(
                        f"{path}.parameters.{name}",
                        "this level is searched by a grid, which takes each value of a finite "
                        "domain: give the continuous parameter values: [...] to search it on a "
                        "grid, or search the level with another strategy",
                    )
    if study.depth:
        reason = fixed_events(study.problem)
        if reason is not None:
            raise _fail(
                "optimization.inner",
                f"the best trial of each inner study is evaluated again on new events, but "
                f"{reason}",
            )


def _strategy(raw: object, root: Path, path: str) -> StrategySpec:
    """The strategy a level states at ``path``: ``name`` (one k4opt has) or ``implementation``
    (a class of one's own: ``FILE.py:Class`` relative to the workspace root, or
    ``package.module:Class``), with its ``settings`` and ``seed``."""
    m = _FIELDS.mapping(raw, path, _STRATEGY)
    if ("name" in m) == ("implementation" in m):
        raise _fail(
            path,
            f"needs exactly one of name: ({', '.join(STRATEGIES)}) and implementation: "
            "(FILE.py:Class or package.module:Class, a strategy of one's own)",
        )
    settings: dict[str, Json] = {}
    if "settings" in m and m["settings"] is not None:
        given = m["settings"]
        if not isinstance(given, Mapping) or not all(isinstance(key, str) for key in given):
            raise _fail(f"{path}.settings", "must be a mapping by name")
        frozen = freeze(dict(given), f"{path}.settings", StudyConfigError)
        assert isinstance(frozen, Mapping)
        settings = dict(frozen)
    seed = _seed(m["seed"], f"{path}.seed") if "seed" in m else None
    if "name" in m:
        name = _FIELDS.choice(m["name"], f"{path}.name", STRATEGIES)
        if settings:
            raise _fail(
                f"{path}.settings",
                f"the strategy {name} takes no settings, got {sorted(settings)}"
                + (
                    " (its seed is the strategy's seed:, beside its name)"
                    if "seed" in settings
                    else ""
                ),
            )
        if name == GRID and seed is not None:
            raise _fail(f"{path}.seed", "a grid draws nothing at random: it takes no seed")
        return StrategySpec(name, None, settings, seed)
    reference = _FIELDS.text(m["implementation"], f"{path}.implementation")
    where, colon, attribute = reference.rpartition(":")
    if not colon or not where or not attribute.isidentifier():
        raise _fail(
            f"{path}.implementation",
            f"{reference!r}: expected FILE.py:Class or package.module:Class",
        )
    if where.endswith(".py") or "/" in where:
        problem = check_reference(where, external=False)
        if problem is not None:
            raise _fail(f"{path}.implementation", f"{where!r} {problem}")
        where = str(root / where)
    return StrategySpec(None, f"{where}:{attribute}", settings, seed)


def _seed(raw: object, path: str) -> int:
    """A strategy's seed: an integer in [0, 2**32)."""
    seed = _FIELDS.integer(raw, path, minimum=0)
    if seed >= 2**32:
        raise _fail(path, f"must be in [0, 2**32), got {seed}")
    return seed


def _recorded_strategy(raw: object, path: str) -> StrategySpec:
    """The strategy ``study.json`` records of a level (:func:`~k4opt.optimization._strategy.
    check_level_record`): its kind, seed and whether the study file left it to the level above,
    with the record itself."""
    try:
        record = check_level_record(raw)
    except ValueError as exc:
        raise _fail(path, str(exc)) from None
    seed = record.get("seed")
    return StrategySpec(
        str(record["name"]),
        None,
        {},
        seed if isinstance(seed, int) else None,
        bool(record.get("inherited")),
        record,
    )
