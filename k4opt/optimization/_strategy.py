"""Internal: the strategies a study can be run with, by name, and what ``study.json`` records of
each under ``strategy``.

``optuna`` (the default) is Optuna's TPE sampler (:mod:`._optuna`), imported only when a study
runs with it; ``grid`` (:mod:`._grid`) needs nothing besides k4opt; ``custom`` is a strategy of
one's own (:mod:`._custom`), a class of the user's code, which a session is given and k4opt never
loads by itself. The recorded strategy is the study's: a resume runs with it, and refuses one
this k4opt would not run alike (:func:`differences`); each study of the level below gets its own
from it (:func:`child`), which a strategy of one's own does not run yet. Reading a study back
needs no strategy.
"""

from __future__ import annotations

import contextlib
import hashlib
import secrets
from collections.abc import Iterator, Mapping
from typing import Any

from k4opt.frozen import same_json, thaw
from k4opt.optimization import _custom, _grid
from k4opt.optimization._custom import Custom
from k4opt.optimization._proposal import Strategy, StudyContext
from k4opt.optimization._scope import StudyScope
from k4opt.optimization._spec import StrategySpec
from k4opt.optimization.errors import OptimizationError

STRATEGIES = ("optuna", "grid")
"""The names of the strategies a study can be run with, the default first."""


def session_seed(study_seed: int, trials: int) -> int:
    """The seed of Optuna's sampler for a session that starts when the study has ``trials``
    trials, and of the study of the level below that trial ``trials`` stands for.

    Derived, so that a resumed session does not replay the proposals the first session started
    with; the same history and seed give the same proposals again.
    """
    digest = hashlib.sha256(f"{study_seed}:{trials}".encode()).digest()
    return int.from_bytes(digest[:4], "big")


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


def new_strategy(
    name: str,
    scope: StudyScope,
    *,
    seed: int | None = None,
) -> dict[str, Any]:
    """What ``study.json`` records of the strategy ``name`` of a new study of ``scope``: Optuna's
    sampler with ``seed`` (drawn without it), or the grid of the study's finite search
    domains. The search domains of every level below are checked too (:func:`_optuna.search_space`,
    :func:`_grid.grid_values`), so that a domain the strategy cannot search is refused before
    the study starts, not when its first inner study does."""
    if name not in STRATEGIES:
        raise OptimizationError(f"strategy {name!r} is none of {', '.join(STRATEGIES)}")
    if name == _grid.NAME:
        if seed is not None:
            raise OptimizationError("the grid draws nothing at random: it takes no seed")
        return _grid.config(scope, _grid.grid_values(scope))
    with needs_optuna("the strategy optuna"):
        from k4opt.optimization import _optuna
    study = scope.study
    for level in range(scope.level + 1, study.depth + 1):
        _optuna.search_space(scope.spec, study.domains(level))
    return _optuna.config(scope, secrets.randbelow(2**32) if seed is None else seed)


def _name(recorded: object) -> str:
    name = recorded.get("name") if isinstance(recorded, Mapping) else None
    if name not in (*STRATEGIES, _custom.NAME):
        raise OptimizationError(f"study.json records no strategy k4opt runs: {recorded!r}")
    assert isinstance(name, str)
    return name


def differences(recorded: object, scope: StudyScope, custom: Custom | None = None) -> list[str]:
    """Why the recorded strategy cannot go on with the study of ``scope``: it is not the one this
    k4opt would run it with, or for a strategy of one's own, not ``custom``, the one the session
    is given (none for another strategy). Each said for a person; none if it can."""
    try:
        name = _name(recorded)
    except OptimizationError as exc:
        return [str(exc)]
    assert isinstance(recorded, Mapping)
    if name == _custom.NAME:
        if custom is None:
            return [
                f"it was made with a strategy of its own, {recorded.get('class')}: the study must "
                "state it again, with its settings (optimization.strategy.implementation)"
            ]
        return _custom.differences(recorded, custom)
    if custom is not None:
        return [
            f"it was made with the strategy {name}, not one of its own: the study must state "
            f"{name} (optimization.strategy.name)"
        ]
    if name == _grid.NAME:
        return _grid.differences(recorded, scope)
    with needs_optuna("resuming a study of the strategy optuna"):
        from k4opt.optimization import _optuna
    return _optuna.differences(recorded, scope)


def requested(recorded: object, asked: StrategySpec, scope: StudyScope) -> list[str]:
    """Why the strategy ``asked`` for is not the recorded one a resume goes on with. The study
    must name the recorded one, the default (Optuna) included, and a setting it gives must be
    the recorded one: a seed (one the study leaves out is the one drawn).
    The grid's values are the study's domains, compared with them. A strategy of one's own is
    compared as it is given
    (:func:`differences`). Each said for a person; none if it is."""
    try:
        name = _name(recorded)
    except OptimizationError as exc:
        return [str(exc)]
    assert isinstance(recorded, Mapping)
    stated = _custom.NAME if asked.custom else (asked.name or STRATEGIES[0])
    if stated != name:
        said = recorded.get("class") if name == _custom.NAME else name
        return [
            f"it was made with the strategy {said}, not {asked.implementation or stated} (a "
            "resume runs the strategy a study was made with)"
        ]
    settings = asked.settings
    if name == _grid.NAME:
        return ["the grid draws nothing at random: it takes no seed"] if "seed" in settings else []
    if name == _custom.NAME:
        return []  # compared as the session is given it
    found: list[str] = []
    sampler = recorded.get("sampler")
    seed = sampler.get("seed") if isinstance(sampler, Mapping) else None
    if "seed" in settings and settings["seed"] != seed:
        found.append(f"its sampler's seed is {seed!r}, not {settings['seed']!r}")
    return found


def child(recorded: Mapping[str, Any], scope: StudyScope, number: int) -> dict[str, Any]:
    """The strategy of the study of ``scope`` of the level below, started for trial ``number`` of
    the study whose strategy is ``recorded``."""
    name = _name(recorded)
    if name == _custom.NAME:
        raise OptimizationError("a strategy of one's own runs no study of a level below")
    if name == _grid.NAME:
        return _grid.child(recorded, scope)
    from k4opt.optimization import _optuna  # imported to run the study the child belongs to

    return _optuna.child(recorded, scope, number)


def derived(parent: object, child: object, scope: StudyScope, number: int) -> list[str]:
    """Why the strategy a study of the level below records (``child``, of ``scope``) is not the
    one the strategy of the study above (``parent``) gives the study that trial ``number``
    stands for: the parent's grid values of its parameters, or the parent's sampler, version
    and settings with the seed derived from the parent's and the trial's number. Each said for a
    person; none if it is. Needs no strategy, so that reading a study back checks it too; the
    distributions of Optuna's sampler are checked as a resume checks them."""
    try:
        name, theirs = _name(parent), _name(child)
    except OptimizationError as exc:
        return [str(exc)]
    assert isinstance(parent, Mapping)
    assert isinstance(child, Mapping)
    given: dict[str, Any] = {key: thaw(value) for key, value in child.items()}
    if theirs != name:
        return [f"its strategy {theirs!r} is not the strategy its parent's gives it ({name!r})"]
    if name == _custom.NAME:
        return ["a strategy of one's own runs no study of a level below"]
    if name == _grid.NAME:
        try:
            expected: Any = _grid.child(parent, scope)
        except (KeyError, TypeError, OptimizationError) as exc:
            return [f"the grid of the study above gives it none: {exc}"]
        if not same_json(given, expected):
            return [f"its grid {given!r} is not the strategy its parent's gives it ({expected!r})"]
        return []
    sampler = parent.get("sampler")
    seed = sampler.get("seed") if isinstance(sampler, Mapping) else None
    if not isinstance(sampler, Mapping) or isinstance(seed, bool) or not isinstance(seed, int):
        return [f"the sampler of the study above has no seed: {sampler!r}"]
    settings = {key: thaw(value) for key, value in sampler.items()}
    expected = {
        "version": parent.get("version"),
        "sampler": settings | {"seed": session_seed(seed, number)},
    }
    found = {"version": given.get("version"), "sampler": given.get("sampler")}
    if not same_json(found, expected):
        return [f"its sampler {found!r} is not the strategy its parent's gives it ({expected!r})"]
    searched = sorted(given.get("distributions") or {})
    if searched != sorted(scope.searched):
        return [f"its sampler searches {searched}, not {list(scope.searched)}"]
    return []


def open_strategy(
    recorded: Mapping[str, Any],
    scope: StudyScope,
    *,
    study: str = "",
    custom: Custom | None = None,
) -> Strategy:
    """The recorded strategy of the study ``study`` of ``scope``, made anew, to be told the
    study's trials so far (:func:`~k4opt.optimization._trials.replay`); a strategy of one's own
    is ``custom``, which the session is given."""
    name = _name(recorded)
    if name == _custom.NAME:
        if custom is None:
            raise OptimizationError(f"the study's strategy {recorded.get('class')} was not given")
        return custom.make(StudyContext.of(scope, study))
    if name == _grid.NAME:
        return _grid.Grid(scope, recorded)
    with needs_optuna("the strategy optuna"):
        from k4opt.optimization import _optuna
    return _optuna.TPE(scope, recorded)


def describe(recorded: object) -> str:
    """The recorded strategy, for a person: ``optuna 5.0.0, TPESampler, seed 42``, ``grid of 12
    points``."""
    if not isinstance(recorded, Mapping):
        return "not recorded"
    if recorded.get("name") == _grid.NAME:
        return f"grid of {recorded.get('points')} points"
    if recorded.get("name") == _custom.NAME:
        source = recorded.get("source")
        sha256 = source.get("sha256") if isinstance(source, Mapping) else None
        return f"{recorded.get('class')}, a strategy of its own (source {str(sha256)[:12]})"
    sampler = recorded.get("sampler")
    sampler = sampler if isinstance(sampler, Mapping) else {}
    return (
        f"{recorded.get('name')} {recorded.get('version')}, {sampler.get('name')}, seed "
        f"{sampler.get('seed')}"
    )
