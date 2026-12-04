"""Internal: the strategies the levels of a study are searched with, and what ``study.json``
records of each.

``optuna`` (the default) is Optuna's TPE sampler (:mod:`._optuna`), imported only when a study
runs with it; ``grid`` (:mod:`._grid`) needs nothing besides k4opt; ``custom`` is a strategy of
one's own (:mod:`._custom`), a class of the user's code, which a session is given and k4opt never
loads by itself.

Each level of a study has a strategy of its own, recorded twice:

- the *level record*, in the study's ``optimization`` (:func:`resolve`), the same in every study
  of the tree: its kind and what identifies its method (Optuna's version, sampler and the level's
  seed; for a class of one's own its source, settings, files and seed), and how it came to be
  (``drawn``: its seed was drawn, the study file gave none; ``inherited``: the study file left
  the level's strategy to the level above), which never decides whether two are the same method
  (:func:`method`, :func:`level_differences`);
- the *node record*, a study's own ``strategy``, to which its ledger commits (:func:`node_record`):
  what this study runs, with the seed of this study (:func:`node_seed`) and, of a grid, its points.

Each study of a level derives its seed from the level's and the trial numbers that lead to it from
the top (its scope's ``path``), so that no two studies of a run share their random numbers, and
the same study file, seeds and history give the same seeds again. Every check of a recorded
strategy here (:func:`check_level_record`, :func:`level_differences`, :func:`node_differences`)
needs neither Optuna nor the user's code: a study is read back without them. What needs them, the
checks of a strategy a session runs, is :func:`resolve` and :func:`differences`.
"""

from __future__ import annotations

import contextlib
import hashlib
import secrets
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from k4opt.frozen import FrozenMap, Json, freeze, same_json, thaw
from k4opt.optimization import _custom, _grid
from k4opt.optimization._custom import Custom
from k4opt.optimization._proposal import Strategy, StudyContext
from k4opt.optimization._scope import StudyScope
from k4opt.optimization._spec import (
    CUSTOM,
    GRID,
    OPTUNA,
    StudySpec,
    recorded_strategies,
)
from k4opt.optimization.errors import OptimizationError

STRATEGIES = (OPTUNA, GRID)
"""The names of the strategies k4opt has, the default first."""

SEED_LIMIT = 2**32
"""Seeds are in [0, SEED_LIMIT)."""

_PROVENANCE = ("drawn", "inherited")
"""What a level record says of how it came to be, which is no part of its method."""

_KEYS: dict[str, tuple[str, ...]] = {
    OPTUNA: ("name", "version", "sampler", "seed", "drawn", "inherited"),
    GRID: ("name", "inherited"),
    CUSTOM: ("name", "class", "source", "settings", "files", "seed", "drawn", "inherited"),
}
"""The keys of a level record of each kind."""

_IDENTITY = ("sha256", "helpers")
"""What of a class of one's own's source is its method; the rest (bytes, revision, how it was
executed) only says where it came from."""


def session_seed(study_seed: int, trials: int) -> int:
    """The seed of Optuna's sampler for a session that starts when the study has ``trials``
    trials, and the seed of the study of the level below that trial ``trials`` stands for
    (:func:`node_seed`).

    Derived, so that a resumed session does not replay the proposals the first session started
    with; the same history and seed give the same proposals again.
    """
    digest = hashlib.sha256(f"{study_seed}:{trials}".encode()).digest()
    return int.from_bytes(digest[:4], "big")


def node_seed(level_seed: int, path: Sequence[int]) -> int:
    """The seed of the study of a level whose seed is ``level_seed``, reached from the top by the
    trial numbers ``path`` (:attr:`~._scope.StudyScope.path`): the level's seed at the top, and
    below, each number in turn derived into it (:func:`session_seed`). A level that inherits its
    strategy from the one above has its seed, so each of its studies is seeded from the parent's
    seed and its trial's number, as the parent's study would seed it."""
    seed = level_seed
    for number in path:
        seed = session_seed(seed, number)
    return seed


@contextlib.contextmanager
def needs_optuna(what: str) -> Iterator[None]:
    """Optuna missing, while its strategy is imported, becomes an error that says how to install
    it; any other missing module is not dressed up."""
    try:
        yield
    except ModuleNotFoundError as exc:
        if exc.name != "optuna" and not (exc.name or "").startswith("optuna."):
            raise
        raise OptimizationError(
            f"{what} needs Optuna, which is not installed: pip install 'optuna>=5.0,<6' "
            "(or k4opt[optimize]); a grid (strategy: {name: grid}) needs no Optuna"
        ) from exc


def where(level: int) -> str:
    """Where the strategy of ``level`` is stated in a study file."""
    return "optimization" + ".inner" * level + ".strategy"


def _seed_of(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < SEED_LIMIT:
        return None
    return value


def check_level_record(raw: object) -> Mapping[str, Json]:
    """A level record (:func:`resolve`) as ``study.json`` holds it, checked to be one: its kind,
    exactly the keys of that kind, a seed in [0, 2**32) where it has one, flags that are flags.
    Raises :class:`ValueError`. Needs no strategy."""
    if not isinstance(raw, Mapping):
        raise ValueError(f"records no strategy of the level: {raw!r}")
    kind = raw.get("name")
    if kind not in _KEYS:
        raise ValueError(f"{kind!r} is no strategy k4opt runs, nor one of one's own")
    keys = _KEYS[str(kind)]
    if sorted(raw) != sorted(keys):
        raise ValueError(
            f"the {kind} strategy of a level records {sorted(keys)}, not {sorted(raw)}"
        )
    for flag in _PROVENANCE:
        if flag in raw and not isinstance(raw[flag], bool):
            raise ValueError(f"{flag} is {raw[flag]!r}, not true or false")
    if "seed" in raw and _seed_of(raw["seed"]) is None:
        raise ValueError(f"its seed {raw['seed']!r} is no seed in [0, 2**32)")
    if kind == OPTUNA and not (
        isinstance(raw["version"], str) and isinstance(raw["sampler"], Mapping)
    ):
        raise ValueError(f"records no Optuna version and sampler: {raw!r}")
    if kind == CUSTOM and (
        not isinstance(raw["class"], str)
        or not all(isinstance(raw[key], Mapping) for key in ("source", "settings", "files"))
    ):
        raise ValueError(f"records no class with its source, settings and files: {raw!r}")
    frozen = freeze(dict(raw), "strategy", ValueError)
    assert isinstance(frozen, Mapping)
    return frozen


def method(record: object) -> object:
    """What of a level or node record is the method the study searches with, as two are
    compared: without how it came to be (``drawn``, ``inherited``) and, of a class of one's own,
    without what only says where its source came from (its revision, its size, how it was
    executed)."""
    if not isinstance(record, Mapping):
        return record
    found = {key: thaw(value) for key, value in record.items() if key not in _PROVENANCE}
    source = found.get("source")
    if record.get("name") == CUSTOM and isinstance(source, Mapping):
        found["source"] = {key: source.get(key) for key in _IDENTITY}
    return found


def _optuna_record(seed: int, drawn: bool) -> dict[str, Json]:
    with needs_optuna("the strategy optuna"):
        from k4opt.optimization import _optuna
    return {
        "name": OPTUNA,
        "version": _optuna.version(),
        "sampler": _optuna.sampler(),
        "seed": seed,
        "drawn": drawn,
        "inherited": False,
    }


def resolve(
    study: StudySpec,
    customs: Mapping[int, Custom] | None = None,
    recorded: object = None,
) -> StudySpec:
    """The study with the resolved strategy of each level (:attr:`~._spec.StrategySpec.record`),
    made for a session that runs it: Optuna's version and sampler, a class of one's own as it is
    given (``customs``, by level: what :func:`~._custom.Custom.of` made of the level's
    implementation and settings), and the level's seed: the one the study file gives, or of a
    new study one drawn (``drawn``), or of a resumed one the one its record holds (``recorded``,
    its ``optimization``: a seed left out is the one recorded). A level that inherits its
    strategy takes the level above's record whole. Each level's search domains are checked
    against its strategy, so that a domain it cannot search is refused before the study starts:
    Optuna's distributions (:func:`_optuna.search_space`), a grid's size (:func:`_grid.points`).
    Raises :class:`OptimizationError`."""
    given = dict(customs or {})
    before = recorded_strategies(recorded) if recorded is not None else []
    records: list[Mapping[str, Json]] = []
    for level, strategy in enumerate(study.strategies):
        if strategy.inherited:
            assert records  # the top level states one, or takes Optuna
            records.append(FrozenMap({**records[-1], "inherited": True}))
            if strategy.custom:
                given.setdefault(level, given[level - 1])
            continue
        then = before[level] if level < len(before) else None
        seed, drawn = strategy.seed, False
        if strategy.seeded and seed is None:
            kept = then if isinstance(then, Mapping) and then.get("name") == strategy.kind else {}
            earlier = _seed_of(kept.get("seed"))
            if earlier is not None:
                seed, drawn = earlier, bool(kept.get("drawn"))
            else:
                seed, drawn = secrets.randbelow(SEED_LIMIT), True
        if strategy.kind == OPTUNA:
            assert seed is not None
            record: dict[str, Json] = _optuna_record(seed, drawn)
        elif strategy.kind == GRID:
            record = {"name": GRID, "inherited": False}
        else:
            custom = given.get(level)
            if custom is None:
                raise OptimizationError(
                    f"{where(level)}: the strategy of one's own {strategy.implementation} was not "
                    "given"
                )
            record = {**custom.record(), "seed": seed, "drawn": drawn, "inherited": False}
        records.append(FrozenMap(record))
    resolved = study.resolved(list(records))
    for level, strategy in enumerate(resolved.strategies):
        try:
            if strategy.kind == OPTUNA:
                from k4opt.optimization import _optuna  # resolved above: Optuna is there

                _optuna.search_space(study.problem, study.domains(level))
            elif strategy.kind == GRID:
                _grid.points(study, level)
        except OptimizationError as exc:
            raise OptimizationError(f"{where(level)}: {exc}") from None
    return resolved


def level_differences(recorded: object, study: StudySpec) -> list[str]:
    """Why the strategies a study records (``recorded``, its ``optimization``) are not the
    methods of the levels of ``study``, resolved (:func:`resolve`): another kind, Optuna's
    version, sampler or seed, a class of one's own's class, source, modules, settings or files,
    each by level, said for a person; none if each is the same method. How each came to be (a
    seed drawn or given, a strategy inherited or stated) is no part of it."""
    then = recorded_strategies(recorded)
    found: list[str] = []
    for level, strategy in enumerate(study.strategies):
        before = then[level] if level < len(then) else None
        now = strategy.record
        if not isinstance(before, Mapping) or not isinstance(now, Mapping):
            found.append(f"{where(level)}: it records none")
            continue
        if before.get("name") != now.get("name"):
            found.append(
                f"{where(level)}: it was made with the strategy {_kind(before)}, not "
                f"{_kind(now)} (a resume runs the strategy a study was made with)"
            )
            continue
        if now.get("name") == CUSTOM:
            changed = _custom.record_differences(before, now) + _seeds(before, now)
        else:
            changed = _differs(before, now)
        found += [f"{where(level)}: {change}" for change in changed]
    return found


def _kind(record: Mapping[str, Any]) -> str:
    return str(record.get("class") if record.get("name") == CUSTOM else record.get("name"))


def _seeds(before: Mapping[str, Any], now: Mapping[str, Any]) -> list[str]:
    """Why two records of a level's strategy that draws random numbers seed it otherwise: its
    effective seed, given or drawn, is the method's, from which each of its studies derives its
    own."""
    if before.get("seed") == now.get("seed"):
        return []
    return [f"its seed is {before.get('seed')!r}, not {now.get('seed')!r}"]


def _differs(before: Mapping[str, Any], now: Mapping[str, Any]) -> list[str]:
    """Why two records of a strategy k4opt has are other methods: Optuna's version (said with
    what to install), its seed, anything else."""
    found: list[str] = []
    if before.get("version") != now.get("version"):
        found.append(
            f"the study was made with Optuna {before.get('version')}, this is Optuna "
            f"{now.get('version')}: install optuna=={before.get('version')} to resume it"
        )
    found += _seeds(before, now)
    rest = [key for key in dict.fromkeys([*before, *now]) if key not in ("version", "seed")]
    a, b = method({k: before.get(k) for k in rest}), method({k: now.get(k) for k in rest})
    if not same_json(a, b):
        found.append(f"its strategy is {a!r}, not {b!r}")
    return found


def node_record(
    level: Mapping[str, Any], scope: StudyScope, custom: Custom | None = None
) -> dict[str, Any]:
    """The strategy of the study of ``scope`` whose level's record is ``level``: Optuna's sampler
    with the study's seed (:func:`node_seed`) and its distributions; the grid of the study's
    parameters, with its points; a class of one's own as the session runs it (``custom``, whose
    record says the revision its source is at now) with the study's seed."""
    kind = level["name"]
    seed = None if level.get("seed") is None else node_seed(int(level["seed"]), scope.path)
    if kind == GRID:
        return _grid.config(scope)
    if kind == CUSTOM:
        if custom is None:
            raise OptimizationError(f"the strategy {level.get('class')} was not given")
        return {**custom.record(), "seed": seed}
    assert seed is not None
    with needs_optuna("the strategy optuna"):
        from k4opt.optimization import _optuna
    return _optuna.config(scope, seed)


def node_differences(level: object, node: object, scope: StudyScope) -> list[str]:
    """Why the strategy a study records (``node``, of ``scope``) is not the one its level's record
    (``level``) gives it: another kind, or for Optuna another version, sampler or seed, or
    distributions other than the study's search domains make (:func:`distributions`); for the
    grid other values or points; for a class of one's own another method or seed. Each said for
    a person; none if it is. Needs no strategy: a study read back is checked as a resume checks
    it."""
    try:
        level = check_level_record(level)
    except ValueError as exc:
        return [f"its level's strategy: {exc}"]
    if not isinstance(node, Mapping):
        return [f"it records no strategy: {node!r}"]
    if node.get("name") != level["name"]:
        return [f"its strategy {node.get('name')!r} is not its level's ({level['name']!r})"]
    kind = level["name"]
    if kind == GRID:
        try:
            expected: Any = _grid.config(scope)
        except OptimizationError as exc:
            return [f"its level's grid gives it none: {exc}"]
        if not same_json(node, expected):
            return [f"its grid {thaw(node)!r} is not its level's ({expected!r})"]
        return []
    assert isinstance(level["seed"], int)
    seed = node_seed(level["seed"], scope.path)
    if kind == CUSTOM:
        found = _custom.record_differences(level, {k: v for k, v in node.items() if k != "seed"})
        if node.get("seed") != seed:
            found.append(f"its seed is {node.get('seed')!r}, not {seed} (its level's, derived)")
        return found
    sampler = level["sampler"]
    assert isinstance(sampler, Mapping)
    expected = {"version": level["version"], "sampler": {**thaw(sampler), "seed": seed}}  # type: ignore[dict-item]
    found_ = {"version": node.get("version"), "sampler": node.get("sampler")}
    if not same_json(found_, expected):
        return [f"its sampler {thaw(found_)!r} is not its level's ({expected!r})"]
    expected = distributions(scope)
    if not same_json(node.get("distributions"), expected):
        return [
            f"its sampler searches {thaw(node.get('distributions'))!r}, not the study's search "
            f"domains ({expected!r})"
        ]
    return []


def distributions(scope: StudyScope) -> dict[str, Any]:
    """The distribution Optuna's sampler draws each parameter the study of ``scope`` searches
    from, as ``study.json`` records it (Optuna's JSON of it: :func:`_optuna.search_space`), made
    without Optuna, so that a study read back is checked against its search domains: a range
    uniformly (an integer one every integer in it), values one of them, as the study gives
    them."""
    kinds = {p.name: p.kind for p in scope.spec.parameters}
    found: dict[str, Any] = {}
    for name, domain in scope.domains.items():
        if domain.values is not None:
            found[name] = {
                "name": "CategoricalDistribution",
                "attributes": {"choices": list(domain.values)},
            }
            continue
        assert domain.range is not None
        low, high = domain.range
        if kinds[name] == "integer":
            attributes: dict[str, Any] = {
                "log": False,
                "step": 1,
                "low": int(low),
                "high": int(high),
            }
            found[name] = {"name": "IntDistribution", "attributes": attributes}
        else:
            attributes = {"step": None, "low": float(low), "high": float(high), "log": False}
            found[name] = {"name": "FloatDistribution", "attributes": attributes}
    return found


def _name(recorded: object) -> str:
    name = recorded.get("name") if isinstance(recorded, Mapping) else None
    if name not in (*STRATEGIES, CUSTOM):
        raise OptimizationError(f"study.json records no strategy k4opt runs: {recorded!r}")
    assert isinstance(name, str)
    return name


def differences(recorded: object, scope: StudyScope, custom: Custom | None = None) -> list[str]:
    """Why the strategy a study records (its node record) cannot go on with the study of
    ``scope`` in this session: it is not the one this k4opt would run it with, or for a strategy
    of one's own, not ``custom``, the one the session is given for its level (none for another
    strategy). Each said for a person; none if it can."""
    try:
        name = _name(recorded)
    except OptimizationError as exc:
        return [str(exc)]
    assert isinstance(recorded, Mapping)
    if name == CUSTOM:
        if custom is None:
            return [
                f"it was made with a strategy of its own, {recorded.get('class')}: the study must "
                f"state it again, with its settings ({where(scope.level)}.implementation)"
            ]
        return _custom.differences(recorded, custom)
    if custom is not None:
        return [
            f"it was made with the strategy {name}, not one of its own: the study must state "
            f"{name} ({where(scope.level)}.name)"
        ]
    if name == GRID:
        return _grid.differences(recorded, scope)
    with needs_optuna("resuming a study of the strategy optuna"):
        from k4opt.optimization import _optuna
    return _optuna.differences(recorded, scope)


def open_strategy(
    recorded: Mapping[str, Any],
    scope: StudyScope,
    *,
    study: str = "",
    custom: Custom | None = None,
) -> Strategy:
    """The recorded strategy of the study ``study`` of ``scope`` (its node record), made anew, to
    be told the study's trials so far (:func:`~k4opt.optimization._trials.replay`); a strategy of
    one's own is ``custom``, which the session is given for the study's level."""
    name = _name(recorded)
    if name == CUSTOM:
        if custom is None:
            raise OptimizationError(f"the study's strategy {recorded.get('class')} was not given")
        seed = recorded.get("seed")
        assert isinstance(seed, int)
        return custom.make(StudyContext.of(scope, study, seed))
    if name == GRID:
        return _grid.Grid(scope, recorded)
    with needs_optuna("the strategy optuna"):
        from k4opt.optimization import _optuna
    return _optuna.TPE(scope, recorded)


def describe(recorded: object) -> str:
    """A level or node record, for a person: ``optuna 5.0.0, TPESampler, seed 42``, ``grid of
    12 points`` (``grid`` of a level), ``Class, a strategy of its own (source 0123456789ab),
    seed 7``."""
    if not isinstance(recorded, Mapping):
        return "not recorded"
    seed = recorded.get("seed")
    sampler = recorded.get("sampler")
    sampler = sampler if isinstance(sampler, Mapping) else {}
    seed = sampler.get("seed", seed)
    drawn = " (drawn)" if recorded.get("drawn") is True else ""
    if recorded.get("name") == GRID:
        points = recorded.get("points")
        return GRID if points is None else f"grid of {points} points"
    if recorded.get("name") == CUSTOM:
        source = recorded.get("source")
        sha256 = source.get("sha256") if isinstance(source, Mapping) else None
        return (
            f"{recorded.get('class')}, a strategy of its own (source {str(sha256)[:12]}), "
            f"seed {seed}{drawn}"
        )
    return (
        f"{recorded.get('name')} {recorded.get('version')}, {sampler.get('name', 'TPESampler')}, "
        f"seed {seed}{drawn}"
    )
