"""Internal: a study run by :func:`k4opt.optimization.optimize`, whatever its strategy.

The study's strategy proposes each candidate (:mod:`._strategy`); k4opt checks it, evaluates it
with an :class:`~k4opt.execution.EvaluationSession` into the trial's directory, and keeps the
trial in the study's ledger as its ``summary.json`` says it, read back from disk and validated
against the study (:mod:`._trials`), before the strategy is told: what is kept, and what the
strategy learns, is always what the record holds. An invalid or failed candidate, one an
evaluator rejects and a proposal that is no candidate end their trial, and the study goes on; a
trial that breaks the evaluation contract, or whose record does not hold up, stops it, and the
trials still running stay running, without a result, for a resume to evaluate again; so does a
trial whose evaluation was lost (:class:`~k4opt.execution.errors.LostError`), at once, in this
session (:mod:`._tree`). With more than one worker the session runs
several trials at once: the strategy is asked for the next candidate only when a slot would be
idle, and told each trial as it ends (:mod:`._tree`).
"""

from __future__ import annotations

import contextlib
import json
import os
import shlex
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, TypeGuard, cast

from k4opt.errors import ConfigError, make_dirs
from k4opt.execution import Activity, EvaluationSession, Implementations, launched_with
from k4opt.execution.batch import LAUNCH_NAME, SCHEDULERS_NAME, Batch
from k4opt.frozen import Json, same_json, thaw
from k4opt.jsonio import replace
from k4opt.optimization._config import recorded_about
from k4opt.optimization._custom import Custom, load_strategy, resolved
from k4opt.optimization._custom import revision_warnings as custom_revision_warnings
from k4opt.optimization._evaluate import terminate_as_interrupt
from k4opt.optimization._events import find_events
from k4opt.optimization._identity import (
    differences,
    digest,
    dirty_checkouts,
    program_differences,
    revision_warnings,
    unhashed,
)
from k4opt.optimization._keep import Keeper
from k4opt.optimization._lock import Lock
from k4opt.optimization._proposal import Strategy
from k4opt.optimization._read import results_of
from k4opt.optimization._results import StudyResults, recorded_scope
from k4opt.optimization._scope import StudyScope, check_trials
from k4opt.optimization._spec import StudySpec, compared_levels, recorded_strategies
from k4opt.optimization._strategy import differences as strategy_differences
from k4opt.optimization._strategy import (
    level_differences,
    node_differences,
    node_record,
    open_strategy,
    resolve,
)
from k4opt.optimization._study import LOCK_NAME, STUDY_NAME, new_document, read_study, write_study
from k4opt.optimization._tree import Tree
from k4opt.optimization._trials import Progress, Warn
from k4opt.optimization.about import corrected
from k4opt.optimization.errors import OptimizationError
from k4opt.program import Observation
from k4opt.terminal import shorten
from k4opt.workspace import check_belongs

type Watch = Callable[[Activity], None]


def _run_trials(tree: Tree, session: EvaluationSession, activity: Watch | None = None) -> None:
    """Run the trials of ``tree``, as many at once as the session has slots, each ended as it ends.

    The strategy is asked for a candidate only when a slot would otherwise be idle, and after
    every trial that ended was kept and told. Whatever stops the study first stops the
    evaluations still running; the caller then closes the tree (:meth:`~._tree.Tree.close`),
    which keeps those that published their record and leaves the others running, for a resume to
    evaluate again.
    """
    with session.evaluate_each(tree.requests(), activity=activity) as evaluations:
        for request, result in evaluations:
            tree.ended(request, result)


_STUDY_PARTS = {
    "fixed": "values held",
    "objectives": "objectives",
    "constraints": "constraints",
    "parameters": "search domains",
    "inner": "levels below the top",
}
"""What each part of a recorded optimization is, as a refused resume names it."""


def _records(value: Json) -> TypeGuard[Sequence[Mapping[str, Json]]]:
    """Whether ``value`` is a list of mappings."""
    return isinstance(value, list | tuple) and all(isinstance(item, Mapping) for item in value)


def _changes(then: Json, now: Json, at: str = "") -> Iterator[str]:
    """Each value of the JSON-like ``then`` that is another in ``now``, by where it is."""
    if isinstance(then, Mapping) and isinstance(now, Mapping):
        for key in dict.fromkeys([*then, *now]):
            if not same_json(then.get(key), now.get(key)):
                yield from _changes(then.get(key), now.get(key), f"{at}.{key}" if at else str(key))
        return
    if _records(then) and _records(now) and len(then) == len(now):  # objectives, constraints
        for index, (old, new) in enumerate(zip(then, now, strict=True)):
            if not same_json(old, new):
                yield from _changes(old, new, f"{at}[{index}]")
        return
    was, is_ = (
        "not given" if value is None else shorten(repr(thaw(value)), 80) for value in (then, now)
    )
    yield f"{at or 'it'}: {was} before, {is_} now"


def check_resume(
    document: Mapping[str, Any],
    identity: Mapping[str, Any],
    scope: StudyScope,
    warn: Warn,
    customs: Mapping[int, Custom] | None = None,
) -> None:
    """Refuse to resume a study with anything it compares otherwise than it was made with: its
    problem, files, code and stack (its identity), its optimization (the values it holds, its
    levels, their budgets below the top and their objectives), the method of each level's
    strategy (:func:`~._strategy.level_differences`: the study's, ``scope.study``, resolved
    against the record), its scope, and its own strategy: one this k4opt would not run it with,
    or for a strategy of one's own, not the one the session is given for its level
    (``customs``), or not the one its level gives it (:func:`~._strategy.node_differences`).
    What only says where a strategy of one's own came from (the revision of its checkout) is
    warned of, never refused."""
    customs = customs or {}
    found = differences(document, identity) + program_differences(document, identity)
    recorded, now = compared_levels(document.get("optimization")), scope.study.compared()
    if not same_json(recorded, now):
        changed: list[str] = []
        if isinstance(recorded, Mapping) and isinstance(now, Mapping):
            changed = [
                _STUDY_PARTS.get(key, key)
                for key in dict.fromkeys([*recorded, *now])
                if not same_json(recorded.get(key), now.get(key))
            ]
        found.append(
            f"the study's {', '.join(changed) or 'optimization'} changed "
            f"({'; '.join(_changes(cast(Json, recorded), cast(Json, now)))})"
        )
    found += level_differences(document.get("optimization"), scope.study)
    if not same_json(document.get("scope"), scope.to_dict()):
        found.append(f"it searches with {document.get('scope')!r}, not {scope.to_dict()!r}")
    custom = customs.get(scope.level)
    found += strategy_differences(document.get("strategy"), scope, custom)
    levels = recorded_strategies(document.get("optimization"))
    if scope.level < len(levels) and not found:
        found += node_differences(levels[scope.level], document.get("strategy"), scope)
    if digest(document) != document.get("identity"):
        found.append("its study.json does not hold together (its identity digest differs)")
    if found:
        raise OptimizationError(
            f"cannot resume {document.get('name', document['id'])}: {'; '.join(found)}. Start a "
            "new study for this, in another --output; with --reuse and the directory of this one, "
            "it takes over each simulation that is still the same"
        )
    for warning in revision_warnings(document["implementations"], identity["implementations"]):
        warn(warning)
    warned: set[str] = set()
    for level, each in sorted(customs.items()):
        record = levels[level] if level < len(levels) else None
        if not isinstance(record, Mapping):
            continue
        for warning in custom_revision_warnings(record, each):
            if warning not in warned:
                warned.add(warning)
                warn(warning)


def optimize(
    study: StudySpec,
    output: str | os.PathLike[str],
    *,
    trials: int | None,
    resume: bool,
    workers: int | Literal["auto", "inline"] | Batch,
    warn: Warn,
    progress: Progress,
    activity: Watch | None = None,
    status: Callable[[str], None] | None = None,
    reuse: Sequence[str | os.PathLike[str]] = (),
    observe: Observation = "files",
    implementations: Implementations | None = None,
) -> StudyResults:
    directory = Path(os.path.abspath(Path(output).expanduser()))
    with _opened(
        study, trials, implementations, workers=workers, observe=observe, reuse=reuse, status=status
    ) as opened:
        return _run_study(
            opened,
            directory,
            resume=resume,
            warn=warn,
            progress=progress,
            activity=activity,
            status=status,
            launch=launched_with(),
        )


def check(
    study: StudySpec,
    *,
    trials: int | None = None,
    implementations: Implementations | None = None,
    reuse: Sequence[str | os.PathLike[str]] = (),
    observe: Observation = "files",
    warn: Warn,
) -> None:
    """Check ``study`` as :func:`optimize` does before a new study creates anything, and stop
    there: ``k4opt optimize --dry-run``."""
    with _opened(
        study, trials, implementations, workers="inline", observe=observe, reuse=reuse
    ) as opened:
        _new(opened, _identified(opened, warn), warn)


@dataclass(frozen=True, slots=True)
class _Opened:
    """A study with the values its geometry gives, the session that evaluates its candidates, the
    ``trials`` asked for in all and its strategies of one's own, by level."""

    session: EvaluationSession
    study: StudySpec
    trials: int | None
    customs: Mapping[int, Custom]


@contextlib.contextmanager
def _opened(
    study: StudySpec,
    trials: int | None,
    implementations: Implementations | None,
    *,
    workers: int | Literal["auto", "inline"] | Batch,
    observe: Observation,
    reuse: Sequence[str | os.PathLike[str]],
    status: Callable[[str], None] | None = None,
) -> Iterator[_Opened]:
    if not study.runnable:
        raise OptimizationError(
            "the study says neither where its problem is nor the roots of its workspaces: a study "
            "read back from its record is inspected, not run; give its study file"
        )
    if not study.optimizes:
        raise OptimizationError(
            "the study searches nothing (it has no optimization): it evaluates one candidate; "
            "run it with k4opt evaluate"
        )
    study.check_statistics()  # a study made in Python too, before anything is created
    assert study.problem_path is not None
    assert study.problem_root is not None
    total = study.trials if trials is None else trials
    if total is not None:
        check_trials(total)
    customs = _customs(study)

    found = find_events(study, study.depth)  # the top level's trials are the last replicate
    if status is not None:  # minutes, on a shared filesystem: said, so that nothing looks stuck
        status("opening the study: its problem, its geometry, the software it runs on")
    # its workers stop with the study however it ends
    with EvaluationSession.open(
        study.problem_path,
        implementations,
        root=study.problem_root,
        # the problem the study was read with, or none: checked before its code is imported
        expect=study.problem,
        judgings=study.judgings,
        domains=study.all_domains,
        fixed=study.fixed,
        event_files=found,
        workers=workers,
        observe=observe,
    ) as session:
        session.check_events(study.statistics, study.depth)
        study = study.settled(session.defaults, session.unsettled)  # the geometry's values
        session.reuse(reuse)
        yield _Opened(session, study, total, customs)


def _said_otherwise(directory: Path, document: Mapping[str, Any], study: StudySpec) -> str | None:
    """What to tell the author who resumes the study in ``directory`` with a file that says
    something else of it: that is published only when asked for; ``None`` if it says the same."""
    now, before = study.about, corrected(directory) or recorded_about(document.get("about"))
    if now is None or now == before:
        return None
    keys = ("title", "description", "topics", "authors")
    changed = [key for key in keys if getattr(now, key) != getattr(before, key, ())]
    file = study.sources[0].path if study.sources else "FILE"
    return (
        f"the {', '.join(changed)} in the study file changed; to use what it says now, publish "
        f"the study with --about {shlex.quote(str(file))}"
    )


def _customs(study: StudySpec) -> dict[int, Custom]:
    """The strategy of one's own of each level that states one (or inherits it), by level:
    loaded once for each class the study names, and made with the level's settings, a file
    setting relative to the root of the study's workspace."""
    loaded: dict[str, type] = {}
    found: dict[int, Custom] = {}
    for level, strategy in enumerate(study.strategies):
        if not strategy.custom:
            continue
        if strategy.inherited:
            found[level] = found[level - 1]
            continue
        assert study.root is not None
        reference = strategy.implementation
        assert reference is not None
        where = reference.rpartition(":")[0]
        if where.endswith(".py") or "/" in where:
            try:
                check_belongs(study.root, Path(where), f"strategy {reference}")
            except ConfigError as exc:
                raise OptimizationError(str(exc)) from None
        if reference not in loaded:
            loaded[reference] = load_strategy(reference)
        cls = loaded[reference]
        found[level] = Custom.of(cls, resolved(cls, strategy.settings, study.root))
    return found


def _identified(opened: _Opened, warn: Warn) -> dict[str, Any]:
    """What the session runs with, and what the study evaluates every candidate with; ``warn`` is
    called with what the session has to say."""
    session = opened.session
    identity = {**session.identity(), "statistics": opened.study.statistics.to_dict()}
    reasons = unhashed(identity)
    if reasons:
        raise OptimizationError(f"the study could not identify what it runs: {'; '.join(reasons)}")
    for warning in session.warnings:
        warn(warning)
    if (notice := session.notice()) is not None:
        warn(notice)
    return identity


def _new(
    opened: _Opened, identity: Mapping[str, Any], warn: Warn
) -> tuple[StudySpec, dict[str, Any], Strategy | None, int]:
    """A new study, nothing of it created yet: with each level's seed drawn where it gives none,
    its document, its top strategy, made if it is one's own (a bad setting creates nothing), and
    its trials."""
    for warning in dirty_checkouts(identity["implementations"]):
        warn(warning)
    customs, made = opened.customs, None
    study = resolve(opened.study, customs)
    scope = StudyScope.of(study)
    for warning in dict.fromkeys(w for each in customs.values() for w in each.dirty()):
        warn(warning)
    level = study.strategies[0].record
    assert level is not None
    chosen = node_record(level, scope, customs.get(0))
    document = new_document(scope, identity, chosen)
    total = _total(opened.trials, study)
    if (custom := customs.get(0)) is not None:
        made = open_strategy(chosen, scope, study=document["id"], custom=custom)
    return study, document, made, total


def _run_study(
    opened: _Opened,
    directory: Path,
    *,
    resume: bool,
    warn: Warn,
    progress: Progress,
    activity: Watch | None,
    status: Callable[[str], None] | None = None,
    launch: Mapping[str, Any] | None = None,
) -> StudyResults:
    session, study, customs = opened.session, opened.study, opened.customs
    # everything that can be checked before a file is created
    session.check_limits()  # the problem's time limits can be kept where the trials run
    # the evaluators' settings were checked when the session opened
    identity = _identified(opened, warn)
    made: Strategy | None = None
    if resume:
        document = read_study(directory)
        if (document.get("scope") or {}).get("parent") is not None:
            raise OptimizationError(
                f"{directory} is a study of a level below the top, which runs with the study it "
                "belongs to; resume that study"
            )
        # the study file's strategies, with the seeds the record holds where it states none
        study = resolve(study, customs, recorded=document.get("optimization"))
        total = _total(opened.trials, study)
    else:
        study, document, made, total = _new(opened, identity, warn)
        _refuse_used(directory, SCHEDULERS_NAME, LAUNCH_NAME)
        try:
            make_dirs(directory)
        except OSError as exc:
            raise OptimizationError(f"cannot create {directory}: {exc}") from exc
    scope = StudyScope.of(study)

    def unchanged(
        document: Mapping[str, Any], identity: Mapping[str, Any], scope: StudyScope
    ) -> None:
        check_resume(document, identity, scope, _silent, customs)  # warned of at the top

    # the lock first: the session owns the study's run directories and batch jobs under it
    with contextlib.ExitStack() as held:
        held.enter_context(terminate_as_interrupt())
        lock = held.enter_context(Lock(directory))
        # what refuses the study, before the session owns it: a batch system is asked nothing
        # for a study that does not start
        if resume:
            check_resume(document, identity, scope, warn, customs)
            recorded_scope(document)  # it holds together, and names its study and strategy
            if (notice := _said_otherwise(directory, document, study)) is not None:
                warn(notice)
        else:
            # again, now that no one else can start here; what a start that came to nothing
            # left of where its jobs were is no study
            _refuse_used(directory, LOCK_NAME, SCHEDULERS_NAME, LAUNCH_NAME)
        roots = [root for root in (study.problem_root, study.root) if root is not None]
        held.enter_context(
            session.owned(lock, document["id"], read=roots, write=directory, status=status)
        )
        if not resume:
            # what a resume runs on first: a study it found without it could not be resumed
            # as it was started (a start killed between the two leaves a launch alone, which a
            # new start takes over)
            try:
                if launch is not None:  # one a killed start left is taken over
                    text = json.dumps(dict(launch), indent=2, allow_nan=False) + "\n"
                    replace(directory / LAUNCH_NAME, text)
                else:  # started by a program: no other start's launch may stay to be resumed
                    (directory / LAUNCH_NAME).unlink(missing_ok=True)
            except OSError as exc:
                raise OptimizationError(f"cannot write {directory / LAUNCH_NAME}: {exc}") from exc
            write_study(directory, document)
        if status is not None:
            status("keeping a copy of the local code and files it runs in the study")
        keeper = Keeper(directory, warn)
        tree = Tree(
            session,
            directory,
            document,
            scope,
            total,
            identity,
            unchanged,
            progress,
            warn,
            resume,
            keeper=keeper,
            customs=customs,
            strategy=made,
        )
        try:
            if status is not None and tree.recovered:
                stages = "stage" if tree.recovered == 1 else "stages"
                status(f"Found {tree.recovered} completed {stages} from interrupted trials")
            had = len(tree.ledger.ledger.entries)
            if resume and had >= total:
                warn(
                    f"the study has {had} trials, as many as the {total} asked for or more: only "
                    "the trials a stopped session left without a result are evaluated"
                )
            _run_trials(tree, session, activity)
            # read back as load_results reads it: with the problem study.json records, whose
            # titles a resume with other titles leaves as they were
            return results_of(directory, document, recorded_scope(document), tree.ledger.ledger)
        finally:  # whatever ends the run once its tree is open: nothing runs any more
            tree.close()
            tree.ledger.close()


def _silent(warning: str) -> None:
    """What a study below the top would warn of, the top's resume warned of already."""


def _total(trials: int | None, study: StudySpec) -> int:
    """The total of trials a run goes to: ``trials``, or for a grid without, its every point
    (:meth:`~._spec.StudySpec.budget`)."""
    if trials is not None:
        return trials
    budget = study.budget(0)
    if budget is not None:
        return max(budget, 1)
    raise OptimizationError(
        "say how many trials the study runs in all: trials: in its optimization, or --trials"
    )


def _refuse_used(directory: Path, *ours: str) -> None:
    """A new study starts in a directory that does not exist or holds nothing (but ``ours``),
    also through a symlink; a symlink to nothing, or to no directory, is in use."""
    held = sorted(p.name for p in directory.iterdir()) if directory.is_dir() else []
    if [name for name in held if name not in ours] or (
        (directory.exists() or directory.is_symlink()) and not directory.is_dir()
    ):
        if (directory / STUDY_NAME).exists():
            raise OptimizationError(
                f"{directory} holds a study; go on with it with --resume, or choose another "
                "directory"
            )
        raise OptimizationError(
            f"{directory} is in use, and holds no study; choose another directory"
        )
