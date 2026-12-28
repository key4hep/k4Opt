"""Real studies for the tests of what reads studies back (publication, visualization).

Each runs ``k4opt optimize`` with the test evaluator ``test.trade_off`` (``a = x`` in mm,
``b = 1/x`` in 1/mm) on the mini geometry, in a fraction of a second, and is clearly test data:
its problem is called ``trade``. Each is a grid study, so that nothing here needs Optuna; it needs
the environment :func:`mini_environment` sets.
"""

from __future__ import annotations

import contextlib
import copy
import json
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.problem import ProblemConfigError
from tests.support.geometry import MINI_GEO
from tests.support.problems import ABOUT, SEED, statistics, study_statistics
from tests.support.software import VIEW


def split(
    document: Mapping[str, Any],
    *,
    strategy: str | None = None,
    settings: Mapping[str, Any] | None = None,
    grid: Mapping[str, Sequence[Any]] | None = None,
    fixed: Mapping[str, Any] | None = None,
    seed: int | None = None,
    events: int | Mapping[str, int] | None = None,
    evaluation_seed: int = SEED,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The problem and the study a test's one-document notation stands for: a problem document
    that also holds what a study says (each parameter's ``range``, the ``objectives`` and
    ``constraints``, an ``optimization`` block of levels that list their parameters, evaluators
    as a list with ``name``/``as``, ``version`` kept as the version expected), split as a user
    writes them. ``strategy`` (a name or a reference), its ``settings`` and ``seed``, ``grid``
    values (finite domains of those parameters) and ``fixed`` values are the study's; without
    levels, the study searches every parameter not fixed; what its authors say of it (``title``,
    ``authors``, ...) is in ``about``. The study evaluates every candidate
    on ``events`` of each sample that simulates them (one number for all, or by sample), from
    ``evaluation_seed``. Returns ``(problem, study)`` documents; the study's ``problem`` is left
    to the caller."""
    problem = copy.deepcopy(dict(document))
    domains: dict[str, dict[str, Any]] = {}
    for name, parameter in problem.get("parameters", {}).items():
        if "range" in parameter:
            domains[name] = {"range": parameter.pop("range")}
        else:
            domains[name] = {}
    for name, values in (grid or {}).items():
        domains[name] = {"values": list(values)}
    evaluators = problem.get("evaluators")
    if isinstance(evaluators, list):
        mapping: dict[str, Any] = {}
        for entry in evaluators:
            entry = dict(entry)
            binding = entry.pop("as", None) or entry["name"]
            entry.pop("name", None)
            if binding in mapping:  # one binding on other samples: samples with their own
                first = mapping[binding]
                listed = first.pop("samples", [])
                own = first.pop("own", None) or {
                    sample: {k: first[k] for k in ("settings", "collections") if k in first}
                    for sample in listed
                }
                for key in ("settings", "collections"):
                    first.pop(key, None)
                own |= {
                    sample: {k: entry[k] for k in ("settings", "collections") if k in entry}
                    for sample in entry.get("samples", [])
                }
                first["own"] = own
                continue
            mapping[binding] = entry
        for entry in mapping.values():
            if "own" in entry:
                entry["samples"] = entry.pop("own")
        problem["evaluators"] = mapping
    held = dict(fixed or {})
    levels = problem.pop("optimization", None)

    def level(raw: Mapping[str, Any]) -> dict[str, Any]:
        found = {k: v for k, v in raw.items() if k not in ("parameters", "inner")}
        found["parameters"] = {n: domains[n] for n in raw["parameters"] if n not in held}
        if "inner" in raw:
            found["inner"] = level(raw["inner"])
        return found

    if levels is None:
        top: dict[str, Any] = {"parameters": {n: d for n, d in domains.items() if n not in held}}
    else:
        top = level(levels)
    top["objectives"] = problem.pop("objectives", [])
    constraints = problem.pop("constraints", None)
    if constraints:
        top["constraints"] = constraints
    if strategy is not None or settings or grid or seed is not None:
        stated: dict[str, Any] = {}
        if strategy is not None and ":" in strategy:
            stated["implementation"] = strategy
        else:
            stated["name"] = strategy or ("grid" if grid else "optuna")
        if seed is not None:
            stated["seed"] = seed
        if settings:
            stated["settings"] = dict(settings)
        top["strategy"] = stated
    study: dict[str, Any] = {
        "schema_version": "k4opt.study/v1alpha1",
        "name": problem.get("name", "study"),
        **ABOUT,
    }
    # a problem a test means to be refused is refused for itself, when the study is read
    with contextlib.suppress(ProblemConfigError):
        study |= study_statistics(problem, events, evaluation_seed)
    study["optimization"] = top
    study |= problem.pop("about", {})
    if held:
        study["fixed"] = held
    return problem, study


def write_study(
    path: Path,
    *,
    strategy: str | None = None,
    settings: Mapping[str, Any] | None = None,
    grid: Mapping[str, Sequence[Any]] | None = None,
    fixed: Mapping[str, Any] | None = None,
    seed: int | None = None,
    events: int | Mapping[str, int] | None = None,
    evaluation_seed: int = SEED,
) -> Path:
    """The study file of the one-document study in the file ``path`` (:func:`split`): the
    problem written beside it as ``<stem>.problem.yaml``, the study as ``<stem>.study.yaml``, in
    the same directory, so that the problem's relative paths read the same files. A strategy
    file of one's own is named by its absolute path, made relative to that directory when it is
    in it, and copied into it when it is not (a study's code is of its workspace)."""
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    problem, study = split(
        document,
        strategy=strategy,
        settings=settings,
        grid=grid,
        fixed=fixed,
        seed=seed,
        events=events,
        evaluation_seed=evaluation_seed,
    )
    problem_path = path.with_name(f"{path.stem}.problem.yaml")
    problem_path.write_text(yaml.safe_dump(problem, sort_keys=False), encoding="utf-8")
    study["problem"] = problem_path.name
    stated = study["optimization"].get("strategy", {})
    if "implementation" in stated:
        where, _, attribute = stated["implementation"].rpartition(":")
        if where.endswith(".py") and Path(where).is_absolute():
            relative = os.path.relpath(where, path.parent)
            if relative.startswith(".."):  # a file of no workspace of the study's: a copy in it
                relative = Path(where).name
                copy_of = path.parent / relative
                if not copy_of.exists():
                    copy_of.write_bytes(Path(where).read_bytes())
            stated["implementation"] = f"{relative}:{attribute}"
    study_path = path.with_name(f"{path.stem}.study.yaml")
    study_path.write_text(yaml.safe_dump(study, sort_keys=False), encoding="utf-8")
    return study_path


def evaluation_study(
    problem: str | os.PathLike[str],
    events: int | Mapping[str, int] | None = None,
    seed: int = SEED,
    **keys: Any,
) -> Path:
    """A study that evaluates one candidate of the problem file ``problem``, written beside it as
    ``<stem>.study.yaml`` (in the same workspace, naming the problem as it names it): ``events``
    of each sample that simulates them, from ``seed``, with the other study ``keys`` (``fixed``) a
    test gives. A problem a test means to be refused gets no statistics: it is refused for itself
    when the study is read."""
    from k4opt.workspace import find_root

    path = Path(problem).expanduser()
    # named as its workspace names it: relative to the root, which a marker may set above it
    reference = path.resolve().relative_to(find_root(path)).as_posix()
    document: dict[str, Any] = {
        "schema_version": "k4opt.study/v1alpha1",
        **ABOUT,
        "problem": reference,
    }
    with contextlib.suppress(ProblemConfigError, OSError, yaml.YAMLError):
        document |= study_statistics(yaml.safe_load(path.read_text(encoding="utf-8")), events, seed)
    document |= keys
    study = path.with_name(f"{path.stem}.study.yaml")
    study.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    return study


def after_outline(lines: Sequence[str]) -> list[str]:
    """The ``lines`` ``k4opt optimize`` prints after what a new study will do (its outline, as
    ``k4opt explain`` prints it: up to the line under ``At most``, then any warning about it);
    all of them if it printed none."""
    starts = [at for at, line in enumerate(lines) if line.startswith("At most · ")]
    if not starts:
        return list(lines)
    rest = list(lines[starts[-1] + 2 :])
    while rest and rest[0].startswith("warning: "):
        rest.pop(0)
    return rest


def proposed(output: str | os.PathLike[str]) -> int:
    """How many trials the ledger in ``output`` proposed, counted from its lines alone (a line
    cut short is none), so that a study whose records a test spoiled is still resumed, and
    refused by what ``optimize`` checks."""
    path = Path(output) / "trials.jsonl"
    if not path.is_file():
        return 0
    count = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        count += isinstance(event, dict) and event.get("event") in ("proposed", "malformed")
    return count


def bindings_of(document: Mapping[str, Any], implementations: Any) -> Any:
    """``implementations`` (classes) by the binding of the one-document study ``document`` that
    each implements: every binding (``as``) of an entry whose ``name`` is the class's, but those
    that name their own implementation. A class no entry names is given for its own name (which
    the problem refuses); a mapping is the caller's already."""
    if isinstance(implementations, Mapping):
        return implementations
    evaluators = document.get("evaluators")
    if not isinstance(evaluators, list):
        return list(implementations)
    found: dict[str, Any] = {}
    for cls in implementations:
        named = [
            entry.get("as") or entry["name"]
            for entry in evaluators
            if entry.get("name") == cls.name and "implementation" not in entry
        ]
        for binding in named or [cls.name]:
            found.setdefault(binding, cls)
    return found


def optimize_problem(
    problem: str | os.PathLike[str],
    implementations: Sequence[Any],
    output: str | os.PathLike[str],
    *,
    trials: int | None = None,
    strategy: str | type | None = None,
    strategy_settings: Mapping[str, Any] | None = None,
    grid: Mapping[str, Sequence[Any]] | None = None,
    seed: int | None = None,
    fixed: Mapping[str, Any] | None = None,
    more: int | None = None,
    events: int | Mapping[str, int] | None = None,
    evaluation_seed: int = SEED,
    **rest: Any,
) -> Any:
    """A study of the one-document study in the file ``problem`` (:func:`write_study`), run
    with ``implementations`` for the bindings whose entries name none, to ``trials`` in all;
    ``more`` (a resume's) is a total of as many more trials as the study has in its ledger now.
    A strategy class loaded by :func:`~k4opt.optimization.load_strategy` is named by its
    reference."""
    from k4opt.optimization import load_study, optimize
    from k4opt.usercode import source_of

    if more is not None:
        trials = proposed(output) + more
    settings: dict[str, Any] = dict(strategy_settings or {})
    named = strategy
    if isinstance(strategy, type):
        named = str(source_of(strategy).get("reference"))
    path = Path(problem)
    study_file = path.with_name(f"{path.stem}.study.yaml")
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    given = (
        named is not None or settings or grid is not None or fixed is not None or seed is not None
    )
    if rest.get("resume") and not given and study_file.is_file():
        # the study as the test writes it now, with the strategy it was made with, the values it
        # held and the grid values it was given (values of a parameter the test gives a range)
        made = yaml.safe_load(study_file.read_text(encoding="utf-8"))
        kept = made["optimization"]
        grids: dict[str, Any] = {}
        level = kept
        while level:
            for name, domain in level.get("parameters", {}).items():
                declared = document.get("parameters", {}).get(name, {})
                if "values" in domain and "range" in declared:
                    grids[name] = domain["values"]
            level = level.get("inner")
        write_study(
            path,
            grid=grids or None,
            fixed=made.get("fixed"),
            events=events,
            evaluation_seed=evaluation_seed,
        )
        now = yaml.safe_load(study_file.read_text(encoding="utf-8"))
        if "strategy" in kept:
            now["optimization"]["strategy"] = kept["strategy"]
        study_file.write_text(yaml.safe_dump(now, sort_keys=False), encoding="utf-8")
    else:
        study_file = write_study(
            path,
            strategy=named,
            settings=settings,
            grid=grid,
            fixed=fixed,
            seed=seed,
            events=events,
            evaluation_seed=evaluation_seed,
        )
    bound = bindings_of(document, implementations)
    return optimize(load_study(study_file), output, trials=trials, implementations=bound, **rest)


# what each radius gives with invalid_below 200, failed_below 150 and the limit a <= 400
MIXED = {
    300: "feasible",
    500: "infeasible",
    170: "invalid",
    120: "failed",
    350: "feasible",
    450: "infeasible",
    250: "feasible",
    400: "feasible",
}
TRADE = {"name": "test.trade_off", "version": "1"}


def mini_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """The k4geo tree and Key4hep stack a study of the mini geometry is made in."""
    monkeypatch.setenv("K4GEO", str(MINI_GEO))
    monkeypatch.setenv("KEY4HEP_STACK", str(VIEW))


def grid_of(document: dict[str, Any], trials: int) -> dict[str, list[float]]:
    """Grid values of each continuous parameter of the problem ``document``: ``trials`` points
    spread evenly over its range, both included (one point: the middle)."""
    grid = {}
    for name, parameter in document["parameters"].items():
        if parameter["type"] == "continuous":
            low, high = parameter["range"]
            step = (high - low) / max(trials - 1, 1)
            points = [low + step * n for n in range(trials)] if trials > 1 else [(low + high) / 2]
            grid[name] = points
    return grid


def study(
    directory: Path, trials: int, *, implementations: list[Any] | None = None, **changes: Any
) -> Path:
    """A grid study of ``trials`` trials in ``directory`` (fewer if the grid has fewer points),
    its problem written beside it, measured by ``implementations`` (``test.trade_off`` by
    default); ``changes`` are those of :func:`tests.unit.optimization.conftest.problem_document`."""
    from tests.support.evaluators import trade_off
    from tests.unit.optimization.conftest import problem_document

    document = problem_document(**changes)
    problem = directory.with_name(f"{directory.name}.yaml")
    problem.write_text(yaml.safe_dump(document), encoding="utf-8")
    grid = grid_of(document, trials)
    optimize_problem(
        problem,
        implementations or [trade_off()],
        directory,
        trials=trials,
        strategy="grid",
        grid=grid,
    )
    return directory


def mixed_study(directory: Path, trials: int = 8) -> Path:
    """Two objectives (``a`` and ``b``, both minimized) and the limit ``a <= 400 mm``, whose
    trials end every way a record can, the first four in this order: feasible, infeasible,
    invalid and failed (a grid of the eight choices of :data:`MIXED`, of which ``trials`` are
    run)."""
    return study(
        directory,
        trials,
        parameter={
            "targets": {"geometry": "Study_radius"},
            "type": "categorical",
            "choices": list(MIXED),
        },
        evaluators=[TRADE | {"settings": {"invalid_below": 200, "failed_below": 150}}],
        constraints=[{"metric": "a", "max": 400, "unit": "mm"}],
    )


def nested_study(directory: Path, monkeypatch: pytest.MonkeyPatch, trials: int = 2) -> Path:
    """A nested grid study of ``trials`` trials in ``directory``: the radius of the geometry at
    the top, compared by the cells of a simulation (fake ddsim, in this process); for each radius,
    a study of 3 trials of the setting ``x`` of ``test.candidate_check`` (1.5, 1.0 and 2.0), tuned
    by its metric ``seen`` (minimized), which no objective of the problem names."""
    from tests.support import simulation
    from tests.support.evaluators import candidate_check, cell_count
    from tests.unit.optimization.conftest import GUN, RADIUS, problem_document

    cells = {"metric": "ecal_barrel.mean_hit_cells", "direction": "minimize"}
    document = problem_document(
        evaluators=[
            {
                "name": "test.cell_count",
                "version": "1",
                "stage": "simulation",
                "collections": {"hits": "ECalBarrelCollection"},
            },
            {"name": "test.candidate_check", "version": "1"},
        ],
        objectives=[("test.cell_count", *cells.values())],
    )
    document["parameters"][RADIUS]["targets"] = {"geometry": "Study_radius"}
    document["parameters"]["x"] = {
        "type": "continuous",
        "range": [1.0, 2.0],
        "targets": {"evaluators": {"test.candidate_check": "x"}},
    }
    document["samples"] = {
        "gamma": {
            "generation": GUN | {"particle": "gamma"},
            "simulation": {"executor": "ddsim"},
        }
    }
    seen = {"evaluator": "test.candidate_check", "metric": "seen"}
    document["optimization"] = {
        "parameters": [RADIUS],
        "inner": {"parameters": ["x"], "trials": 3, "objective": seen | {"direction": "minimize"}},
    }
    problem = directory.with_name(f"{directory.name}.yaml")
    problem.write_text(yaml.safe_dump(document), encoding="utf-8")
    simulation.install(monkeypatch)
    grid = grid_of(document, trials) | {"x": [1.5, 1.0, 2.0]}
    implementations = [cell_count(), candidate_check()]
    optimize_problem(
        problem, implementations, directory, trials=trials, strategy="grid", grid=grid, events=2
    )
    return directory


def study_beside(
    directory: Path,
    problem: Mapping[str, Any],
    optimization: Mapping[str, Any] | None = None,
    **study: Any,
) -> Any:
    """The study file of the problem document ``problem`` with ``optimization`` (and the other
    keys ``study`` gives; the statistics :func:`~tests.support.problems.study_statistics` gives
    unless it gives ``seed`` or ``events``), both written in ``directory`` (``problem.yaml``,
    ``study.yaml``), loaded as :func:`k4opt.optimization.load_study` loads it."""
    from k4opt.optimization import load_study

    directory.mkdir(parents=True, exist_ok=True)
    evaluators = {  # their files are not beside it, to say which stage they read
        name: entry if "inputs" in entry else {"stage": None} | entry
        for name, entry in problem["evaluators"].items()
    }
    text = yaml.safe_dump({**problem, "evaluators": evaluators})
    (directory / "problem.yaml").write_text(text, encoding="utf-8")
    document: dict[str, Any] = {
        "schema_version": "k4opt.study/v1alpha1",
        **ABOUT,
        "problem": "problem.yaml",
    }
    if "seed" not in study and "events" not in study:
        with contextlib.suppress(ProblemConfigError):
            document |= study_statistics(problem)
    if optimization is not None:
        document["optimization"] = dict(optimization)
    document |= study
    (directory / "study.yaml").write_text(yaml.safe_dump(document, sort_keys=False), "utf-8")
    return load_study(directory / "study.yaml")


def flat_study(
    problem: Any,
    fixed: Mapping[str, Any] | None = None,
    domains: Mapping[str, Mapping[str, Any]] | None = None,
) -> Any:
    """The flat study of the problem ``problem`` (a :class:`~k4opt.problem.ProblemSpec`) that
    holds ``fixed`` and searches every other parameter, each in its domain of ``domains`` (as a
    study writes one: ``{range: [...]}``, ``{values: [...]}``), a categorical one in all its
    choices by default."""
    from k4opt.optimization import Level, StudySpec
    from k4opt.problem.domains import domain_of

    held = dict(fixed or {})
    given = dict(domains or {})
    searched = {
        p.name: domain_of(p, given.get(p.name), f"optimization.parameters.{p.name}")
        for p in problem.parameters
        if p.name not in held
    }
    return StudySpec(problem, Level(searched), fixed=held, statistics=statistics(problem))


def study_of(
    problem: Any,
    optimization: Mapping[str, Any],
    fixed: Mapping[str, Any] | None = None,
    root: Path | None = None,
) -> Any:
    """The study of the problem ``problem`` (a :class:`~k4opt.problem.ProblemSpec`, in memory)
    whose ``optimization`` and ``fixed`` are as a study file writes them, checked as
    :func:`~k4opt.optimization.load_study` checks them; it names no file, so it is inspected, not
    run. A strategy file of one's own is read against ``root``."""
    from k4opt.optimization import StudySpec
    from k4opt.optimization._config import _check, _effective, _fixed, _top

    level, objectives, constraints = _top(dict(optimization), problem, root=root or Path("/"))
    held, pending = _effective(problem, level, _fixed(problem, dict(fixed or {}), "fixed"))
    study = StudySpec(
        problem,
        level,
        objectives,
        constraints,
        held,
        statistics=statistics(problem),
        pending=pending,
    )
    _check(study, "fixed")
    return study


def recorded_parts(document: Mapping[str, Any]) -> tuple[Any, dict[str, Any]]:
    """The problem of the one-document study ``document`` and what ``study.json`` records of its
    study (``optimization``, ``scope`` and its strategy, Optuna seeded with 1), for a
    :class:`~k4opt.optimization.StudyResults` a test makes by hand."""
    from k4opt.optimization._scope import StudyScope
    from k4opt.optimization._strategy import node_record, resolve
    from k4opt.problem import parse_problem

    problem, study = split(document, seed=1)
    spec = parse_problem(problem)
    searched = resolve(study_of(spec, study["optimization"]))
    scope = StudyScope.of(searched)
    level = searched.strategies[0].record
    return spec, {
        "statistics": statistics(spec).to_dict(),
        "optimization": searched.recorded(),
        "scope": scope.to_dict(),
        "strategy": node_record(level, scope),
    }


def budget(trials: int, resume: bool) -> dict[str, int]:
    """What :func:`optimize_problem` is given for ``trials`` new trials: the total for a new
    study, as many more than the study has for a resume."""
    return {"more": trials} if resume else {"trials": trials}


SAMPLER = {
    "name": "TPESampler",
    "n_startup_trials": 10,
    "constant_liar": True,
    "seeding": "per session, from the seed and the number of trials",
}
"""What a study records of Optuna's sampler, but its seed (``_optuna.sampler``), for the tests
that run where Optuna is not installed (CI's ``visualization`` job)."""


def offline(study: Any, version: str = "5.1.0", seed: int = 1) -> Any:
    """``study`` with each level's strategy resolved as :func:`~k4opt.optimization._strategy.
    resolve` would, without importing Optuna (Optuna ``version``; a seed the study leaves out
    is ``seed``): what a test that records a study by hand, where Optuna may be missing, needs."""
    records: list[dict[str, Any]] = []
    for strategy in study.strategies:
        if strategy.inherited:
            records.append(records[-1] | {"inherited": True})
        elif strategy.kind == "grid":
            records.append({"name": "grid", "inherited": False})
        else:
            assert strategy.kind == "optuna", strategy
            drawn = strategy.seed is None
            records.append(
                {
                    "name": "optuna",
                    "version": version,
                    "sampler": dict(SAMPLER),
                    "seed": seed if drawn else strategy.seed,
                    "drawn": drawn,
                    "inherited": False,
                }
            )
    return study.resolved(records)
