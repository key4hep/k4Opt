"""Internal: the study that checks one trial of a study on events the study never used.

The best of several trials was partly selected for its fluctuations, so its values are optimistic.
``k4opt study check`` writes the study file (``k4opt.study/v1alpha1``, without ``optimization``)
that evaluates the candidate of one trial, and says how to run it. The file states the first
replicate (:func:`~k4opt.problem.statistics.stage_seed`) no trial of the study was evaluated as, and
what the study measured by, which is compared again when the candidate is evaluated.
"""

from __future__ import annotations

import os
import shlex
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from k4opt.errors import ConfigError
from k4opt.evaluation import load_evaluator
from k4opt.event_files import EventFile
from k4opt.execution.batch import LAUNCH_NAME
from k4opt.frozen import same_json
from k4opt.jsonio import publish
from k4opt.optimization._config import SCHEMA_VERSION, parse_study
from k4opt.optimization._evaluate import _open
from k4opt.optimization._events import find_events
from k4opt.optimization._export import check_output
from k4opt.optimization._identity import (
    OTHER_STACK,
    differences,
    files_read,
    measured,
    other_software,
    ran_on,
    with_files,
)
from k4opt.optimization._results import StudyResults, TrialResult
from k4opt.optimization._spec import CheckSpec, StudySpec
from k4opt.optimization.errors import OptimizationError
from k4opt.problem.models import essential
from k4opt.problem.statistics import block, fixed_events
from k4opt.workspace import find_root
from k4opt.yamlio import dump

_LONGEST_TITLE = 200  # of a study file
_SHOWN = 3  # of what differs from the study


def new_replicate(results: StudyResults) -> int:
    """The first replicate no trial of the study was evaluated as, at any of its levels: its
    trials are replicates 0 to the number of levels below the top."""
    return results.study.depth + 1


def _document(results: StudyResults, trial: TrialResult, path: Path) -> dict[str, Any]:
    """The study file at ``path`` that evaluates the candidate of ``trial``."""
    recorded = results.document["problem"]
    assert isinstance(recorded, Mapping)  # checked when it was read
    where = recorded.get("path")
    if not isinstance(where, str):
        raise OptimizationError("the study does not record where its problem file is")
    problem, root = Path(where), find_root(path)
    if not problem.is_file():
        raise OptimizationError(f"the study's problem {problem} is not there any more")
    if find_root(problem) == root:  # of one workspace: it can move as a whole
        where = os.path.relpath(os.path.realpath(problem), root)
    about = results.about
    title = f"Check of trial {trial.number}: {about.title if about else results.name}"
    statistics = results.statistics
    document: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "title": title[:_LONGEST_TITLE],
        "description": f"Trial {trial.number} of {results.name}, on events the study never used.",
        "topics": list(about.topics) if about else ["check"],
        "problem": where,
        "fixed": dict(trial.candidate),
    }
    if statistics.seed is not None:
        document["seed"] = statistics.seed
    if statistics.events:
        document["events"] = dict(statistics.events)
    return document


@dataclass(frozen=True)
class Check:
    """A study file that checks a trial: where it is (``path``), and the evaluator classes its
    problem names none for (``classes``), by binding, each as what loads it again."""

    path: Path
    classes: Mapping[str, str]


def _classes(results: StudyResults, checked: StudySpec) -> dict[str, str]:
    """The classes the study ran for the evaluators whose class the problem does not name now, by
    binding, each as what loads it again."""
    implementations = results.document["implementations"]
    assert isinstance(implementations, Mapping)  # checked when it was read
    found = {}
    for entry in checked.problem.evaluators:
        if entry.implementation is None and entry.binding in implementations:
            recorded = implementations[entry.binding]
            source = recorded.get("source") if isinstance(recorded, Mapping) else None
            reference = source.get("reference") if isinstance(source, Mapping) else None
            if not isinstance(reference, str):
                raise OptimizationError(
                    f"the study does not record where the class of evaluator {entry.binding!r} is"
                )
            found[entry.binding] = reference
    return found


def _check_same(
    results: StudyResults,
    checked: StudySpec,
    classes: Mapping[str, str],
    warn: Callable[[str], None],
    found: Mapping[str, Sequence[EventFile]],
) -> None:
    """Raise :class:`OptimizationError` unless ``checked`` measures what the study measured: the
    same problem, geometry, files and evaluators. Other software or k4opt code is only warned
    of: the trial can be checked on a later stack too."""
    then = results.document
    problem = then["problem"]
    assert isinstance(problem, Mapping)  # checked when it was read
    definition = problem["definition"]
    assert isinstance(definition, Mapping)
    if not same_json(essential(checked.problem.to_dict()), essential(definition)):
        # before its code runs
        raise OptimizationError(
            f"{checked.problem_path} changed since the study ran: it would check another problem"
        )
    given = {name: load_evaluator(reference) for name, reference in classes.items()}
    with _open(checked, given, None, "inline", "none", found) as session:  # nothing runs
        session.check_events(checked.statistics, new_replicate(results))
        now = {**session.identity(), "statistics": checked.statistics.to_dict()}
    here, there = ran_on(then), ran_on(now)
    if _from_copies(results):  # where this shell's packages are copied too, once it is evaluated:
        there = here[0], there[1]  # which says then if its software is other
    now = with_files(now, files_read(then))
    alike = {**now, "software": then["software"], "k4opt": then["k4opt"]}
    if changed := differences(then, alike):
        more = f"; and {len(changed) - _SHOWN} more" if len(changed) > _SHOWN else ""
        raise OptimizationError(
            "it would not check what the study measured: "
            + "; ".join(changed[:_SHOWN])
            + more
            + (OTHER_STACK if here[0] != there[0] else "")
        )
    for warning in other_software(here, there):
        warn(warning)


def _from_copies(results: StudyResults) -> bool:
    """Whether the study ran from copies of its software, as one started from the command line."""
    if results.directory is None:
        return False
    top = Path(os.path.abspath(results.directory))
    for _ in range(results.scope.level):  # a study of a level below: DIR/inner/trial-NNNNNN
        top = top.parent.parent
    return (top / LAUNCH_NAME).is_file()


def write_check(
    results: StudyResults,
    number: int,
    output: str | os.PathLike[str],
    *,
    warn: Callable[[str], None] = lambda message: None,
) -> Check:
    """Write the study file that evaluates the candidate of trial ``number`` to the new file
    ``output``, outside the study directory. Raises :class:`OptimizationError` for a trial without
    a complete candidate, a study whose events cannot be made anew, and a problem that is gone, or
    whose definition, geometry, files or evaluators are no longer those the study ran with.
    ``warn`` is told of software that is not the study's."""
    trial = results.trial(number)
    missing = [p.name for p in results.problem.parameters if p.name not in trial.candidate]
    if missing:
        raise OptimizationError(f"trial {number} has no value of {', '.join(missing)} to check")
    if (reason := fixed_events(results.problem)) is not None:
        raise OptimizationError(f"trial {number} cannot be checked on new events: {reason}")
    path = check_output(results, output)
    document = _document(results, trial, path)
    try:
        checked = parse_study(document, root=find_root(path))
    except ConfigError as exc:
        raise OptimizationError(f"the study's problem cannot be evaluated as it is: {exc}") from exc
    found = find_events(checked, new_replicate(results), fixed=True)
    classes = _classes(results, checked)
    statistics = results.statistics
    used = {n: c for n, c in statistics.events.items() if block(results.problem, n, statistics)}
    _check_same(results, checked, classes, warn, found)
    then = results.document
    files = files_read(then)
    replicate = new_replicate(results)
    check = CheckSpec(
        replicate,
        measured(then, trial.candidate, replicate, used, files),
        *ran_on(then),
        used,
        files,
    )
    document["check"] = check.to_dict()
    try:
        publish(path, dump(document))
    except FileExistsError:
        raise OptimizationError(f"{path} already exists; choose a new --output") from None
    except OSError as exc:
        raise OptimizationError(f"cannot write {path}: {exc}") from exc
    return Check(path, classes)


def check_command(results: StudyResults, number: int, check: Check, study: str, output: str) -> str:
    """The command that evaluates the study file ``output`` of trial ``number`` on new events, for
    a shell: into a directory beside the study directory ``study``, with the evaluators the
    problem leaves to the command line as the study was given them."""
    argv = ["k4opt", "evaluate", output]
    for binding, reference in check.classes.items():
        argv += ["--evaluator", f"{binding}={reference}"]
    directory = Path(os.path.abspath(study))
    top = directory
    within: list[str] = []
    for _ in range(results.scope.level):  # a study of a level below: DIR/inner/trial-NNNNNN
        within.insert(0, top.name)
        top = top.parent.parent
    name = "-".join([top.name, *within, "check-trial", str(number)])
    beside = str(top.parent / name)
    return shlex.join(
        [*argv, "--output", beside if os.path.isabs(study) else os.path.relpath(beside)]
    )
