"""Internal: the one candidate of a study that searches nothing, evaluated or only checked.

A study without ``optimization`` evaluates one candidate (``k4opt evaluate STUDY``): the values it
fixes, the values a caller gives to parameters it does not fix (``--param``; one it fixes is
refused, never overridden), and the problem's defaults for the rest, evaluated with the study's
statistics (the events of each sample, the seed) in an
:class:`~k4opt.execution.EvaluationSession` of its own. :func:`evaluate` evaluates it;
:func:`preview` checks it as an evaluation would before it creates anything (``--dry-run``), and
stops there. No criteria judge it: every evaluation is required, and none is assessed.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import signal
import threading
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import FrameType

from k4opt.evaluation import Scalar
from k4opt.event_files import EventFile
from k4opt.execution import (
    Activity,
    EvaluationSession,
    Implementations,
    Rejected,
    Resolved,
    RunOutcome,
    Workers,
)
from k4opt.execution.batch import Batch
from k4opt.geometry import Parameter as GeometryParameter
from k4opt.optimization._events import find_events
from k4opt.optimization._identity import OTHER_STACK, measured, other_software, ran_on
from k4opt.optimization._lock import Lock
from k4opt.optimization._spec import StudySpec
from k4opt.optimization.errors import OptimizationError
from k4opt.problem import ProblemSpec, Statistics
from k4opt.problem.candidate import (
    Configuration,
    check_replicate,
    validate_candidate,
    with_defaults,
)
from k4opt.program import Observation


@dataclass(frozen=True, slots=True)
class Preview:
    """A candidate checked as :func:`evaluate` checks it, with nothing created or run: the
    problem (``spec``), the candidate's ``values``, the ``statistics`` and ``replicate`` it is
    evaluated with, what it configures (``configuration``: each stage with its events and seed)
    and the attribute each geometry destination sets, with its value now (``targets``, in the
    order of :attr:`~k4opt.problem.ProblemSpec.geometry_destinations`), and each value in a file
    of a stage that a parameter sets, with its value now (``edits``, in problem order)."""

    spec: ProblemSpec
    values: Mapping[str, Scalar]
    statistics: Statistics
    replicate: int
    configuration: Configuration
    targets: tuple[GeometryParameter, ...]
    edits: tuple[Resolved, ...] = ()
    # the attribute each value of the problem's geometry.set is written to, with its value now
    set_targets: tuple[GeometryParameter, ...] = ()


def candidate_of(study: StudySpec, values: Mapping[str, Scalar] | None) -> dict[str, Scalar]:
    """The candidate a study that searches nothing evaluates: the values it fixes, with
    ``values`` for parameters it does not fix (the rest take the problem's defaults where it is
    evaluated). Raises :class:`OptimizationError` for a study that searches something, and for a
    value of a parameter the study fixes: a study's value is never overridden."""
    if study.optimizes:
        searched = ", ".join(study.all_domains)
        raise OptimizationError(
            f"the study searches {searched}: run it with k4opt optimize; a study without "
            "optimization evaluates one candidate"
        )
    given = dict(values or {})
    fixed = [name for name in given if name in study.fixed]
    if fixed:
        held = ", ".join(f"{name} = {study.fixed[name]!r}" for name in fixed)
        raise OptimizationError(
            f"the study fixes {held}: a value of its own is not overridden; evaluate another "
            "value with a study that fixes it, or leave it out of fixed"
        )
    # in the problem's order; a name that is no parameter stays, which the candidate's
    # validation refuses as a live evaluation refuses it
    names = [parameter.name for parameter in study.problem.parameters]
    merged = {**study.fixed, **given}
    return {name: merged[name] for name in [*names, *merged] if name in merged}


@contextlib.contextmanager
def terminate_as_interrupt() -> Iterator[None]:
    """SIGTERM (a batch system ending the job) and SIGHUP (a terminal or a connection that closed)
    stop what runs as Ctrl-C does, so that what it holds is given back (a study's lock, the jobs
    it submitted); in the main thread only, where signals are handled. A SIGHUP that whoever
    started this process has it ignore (``nohup``) stays ignored."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def interrupt(signum: int, frame: FrameType | None) -> None:
        if signum == signal.SIGHUP:  # the shell and the kernel may each send one: stopped once
            signal.signal(signum, signal.SIG_IGN)
        raise KeyboardInterrupt(f"signal {signum}")

    previous = {
        signum: signal.signal(signum, interrupt)
        for signum in (signal.SIGTERM, signal.SIGHUP)
        if signal.getsignal(signum) is not signal.SIG_IGN
    }
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def _open(
    study: StudySpec,
    implementations: Implementations | None,
    inputs: Mapping[str, str | os.PathLike[str]] | None,
    workers: Workers,
    observe: Observation,
    event_files: Mapping[str, Sequence[EventFile]],
) -> EvaluationSession:
    study.check_statistics()  # a study made in Python too, before anything is created
    if not study.runnable:
        raise OptimizationError(
            "the study says neither where its problem is nor the roots of its workspaces: a study "
            "read back from its record is inspected, not run; give its study file"
        )
    assert study.problem_path is not None
    return EvaluationSession.open(
        study.problem_path,
        implementations,
        root=study.problem_root,
        expect=study.problem,  # the problem the study was read with: checked before its code runs
        inputs=inputs,
        event_files=event_files,
        workers=workers,
        observe=observe,
    )


def _replicate(study: StudySpec, given: int | None) -> int:
    """The replicate the candidate of ``study`` is evaluated as: the one ``given``, 0 by default,
    but that of a study that checks a trial, which nothing overrides."""
    if study.check is None:
        return 0 if given is None else given
    if given is not None and given != study.check.replicate:
        raise OptimizationError(
            f"the study checks a trial as replicate {study.check.replicate}, on events its study "
            f"never used, not as replicate {given}: leave --replicate out"
        )
    return study.check.replicate


def _check_measured(
    study: StudySpec,
    session: EvaluationSession,
    candidate: Mapping[str, Scalar],
    warn: Callable[[str], None] | None,
) -> None:
    """Raise :class:`OptimizationError` if ``study`` checks a trial with other values than
    ``candidate``, or of a study that measured by something else than ``session`` does; ``warn``
    is told if it ran on other software."""
    check = study.check
    if check is None:
        return
    identity = session.identity()
    held = measured(identity, candidate, check.replicate, check.events, check.files)
    if held != check.measured:
        raise OptimizationError(
            "this would not check the trial: the values in fixed:, what is in check:, the problem, "
            "its geometry, its files or its evaluators changed since k4opt study check wrote the "
            "file; write it again, or take check: out to evaluate something else"
            + (OTHER_STACK if ran_on(identity)[0] != check.software else "")
        )
    if warn is not None:
        for warning in other_software((check.software, check.k4opt), ran_on(identity)):
            warn(warning)


def _made_in(output: str | os.PathLike[str]) -> Path:
    """The directory the new ``output`` is made in: the nearest one above it that is there."""
    path = Path(os.path.abspath(Path(output).expanduser())).parent
    while not path.is_dir() and path != path.parent:
        path = path.parent
    return path


def _claimed(output: str | os.PathLike[str]) -> Lock:
    """The lock of the evaluation into ``output``, held: ``.NAME.evaluating`` beside it, which
    makes the directory it is in if needed."""
    path = Path(os.path.abspath(Path(output).expanduser()))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise OptimizationError(f"cannot create {path.parent}: {exc}") from exc
    lock = Lock(path.parent, f".{path.name}.evaluating", f"the evaluation into {path}")
    lock.acquire()
    return lock


def evaluation_owner(output: str | os.PathLike[str]) -> str:
    """Whose the batch jobs of the evaluation into ``output`` are: the output's, by its path."""
    path = os.path.abspath(Path(output).expanduser())
    return f"evaluate-{hashlib.sha256(os.fsencode(path)).hexdigest()[:16]}"


def _find_events(
    study: StudySpec, replicate: int, supplied: Collection[str]
) -> dict[str, list[EventFile]]:
    """The files the events of ``study`` are read from (:func:`find_events`). Raises what a wrong
    ``replicate``, wrong statistics or too few events raise, before the study is opened."""
    study.check_statistics()
    check_replicate(study.problem, replicate, supplied)
    return find_events(study, replicate, supplied, fixed=study.check is not None)


def preview(
    study: StudySpec,
    values: Mapping[str, Scalar] | None = None,
    *,
    replicate: int | None = None,
    implementations: Implementations | None = None,
    inputs: Mapping[str, str | os.PathLike[str]] | None = None,
    warn: Callable[[str], None] | None = None,
) -> Preview:
    """Check the candidate of ``study`` (:func:`candidate_of`) as :func:`evaluate` does before
    it creates anything (:meth:`~k4opt.execution.EvaluationSession.check`), and stop there:
    ``k4opt evaluate --dry-run``. ``warn`` is called with each of the session's warnings. Raises
    :class:`~k4opt.evaluation.CandidateRejected` if an evaluator's ``check`` rejects it."""
    candidate = candidate_of(study, values)
    replicate = _replicate(study, replicate)
    found = _find_events(study, replicate, inputs or ())
    # nothing runs: nothing to observe
    with _open(study, implementations, inputs, "inline", "none", found) as session:
        complete = with_defaults(session.spec, candidate, session.defaults, session.unsettled)
        checked, _ = validate_candidate(session.spec, complete)
        _check_measured(study, session, checked, warn)
        if warn is not None:
            for warning in session.warnings:
                warn(warning)
        configuration = session.check(checked, study.statistics, replicate)
        return Preview(
            session.spec,
            checked,
            study.statistics,
            replicate,
            configuration,
            session.targets,
            session.edits,
            session.set_targets,
        )


def evaluate(
    study: StudySpec,
    output: str | os.PathLike[str],
    *,
    values: Mapping[str, Scalar] | None = None,
    replicate: int | None = None,
    implementations: Implementations | None = None,
    inputs: Mapping[str, str | os.PathLike[str]] | None = None,
    workers: Workers = "inline",
    reuse: Sequence[str | os.PathLike[str]] = (),
    observe: Observation = "files",
    warn: Callable[[str], None] | None = None,
    status: Callable[[str], None] | None = None,
    activity: Callable[[Activity], None] | None = None,
) -> RunOutcome | Rejected:
    """Evaluate the one candidate of ``study`` (:func:`candidate_of`) into ``output``, which
    must not exist, with the study's statistics (as ``replicate``: by default 0, or the one
    a study that checks a trial states); an evaluator's ``check`` may reject it instead
    (:class:`~k4opt.execution.Rejected`), with nothing created. ``warn`` is called with each of
    the session's warnings once the candidate is known to be valid, before anything is created,
    and with its notice of diagnostics; the warnings are also kept in the summary.

    On a batch system (``workers`` a :class:`~k4opt.execution.batch.Batch`), its jobs are those
    of the output: tagged with it, and removed when the evaluation ends, however it ends (Ctrl-C
    and SIGTERM included). One short job first checks where the jobs run (``status`` is told
    what is waited for), once the candidate and the output were found to be right."""
    candidate = candidate_of(study, values)
    replicate = _replicate(study, replicate)
    if status is not None:  # minutes, on a shared filesystem: said, so nothing looks stuck
        status("opening the study: its problem, its geometry, the software it runs on")
    found = _find_events(study, replicate, inputs or ())
    with contextlib.ExitStack() as stack:
        # first: SIGTERM stops it as Ctrl-C does, whatever it runs on, so that what it took is
        # given back (the claim of its output, its jobs, the worker processes of this machine)
        stack.enter_context(terminate_as_interrupt())
        session = stack.enter_context(
            _open(study, implementations, inputs, workers, observe, found)
        )
        session.reuse(reuse)
        # a wrong candidate is reported before the warnings
        complete = with_defaults(session.spec, candidate, session.defaults, session.unsettled)
        checked, _ = validate_candidate(session.spec, complete)
        _check_measured(study, session, checked, warn)
        if warn is not None:
            for warning in session.warnings:
                warn(warning)
            if (notice := session.notice()) is not None:
                warn(notice)
        if isinstance(workers, Batch):  # nothing is submitted for a candidate that is none
            # nor for an output that cannot be the candidate's: said before anything is made
            session.check_output(output)
            # one evaluation into an output at a time, until its jobs are removed: another
            # would own the same jobs (evaluation_owner), and remove them
            stack.callback(_claimed(output).release)
            session.check_output(output)  # again, now that no other evaluation can make it
            roots = [root for root in (study.problem_root, study.root) if root is not None]
            stack.enter_context(
                session.owned(
                    None,
                    evaluation_owner(output),
                    read=roots,
                    write=_made_in(output),
                    status=status,
                )
            )
        return session.evaluate(
            checked, output, study.statistics, replicate=replicate, activity=activity
        )
