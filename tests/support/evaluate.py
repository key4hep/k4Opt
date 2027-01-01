"""One candidate evaluated without a session, in this thread: the semantics of stages and
evaluators, tested on a problem document, without a problem file or a materialized geometry.

:func:`evaluate_candidate` binds the implementations to the problem, prepares the candidate and
runs its tasks through the scheduler and the inline backend, as a session with one worker-less
job does; the caller gives the geometry, or none.
"""

from __future__ import annotations

import contextlib
import os
import time
from collections.abc import Mapping
from pathlib import Path

from k4opt.errors import CandidateRejected
from k4opt.execution._backends import InlineBackend
from k4opt.execution._binding import _bind_problem, _context, implementations_of
from k4opt.execution._drive import _drive, _finish_plan, _Run
from k4opt.execution._preflight import Rejected, _preflight, _Prepared
from k4opt.execution._schedule import Scheduler
from k4opt.execution._tasks import GeometryWork, Workspace
from k4opt.execution.candidate import configure, validate_candidate
from k4opt.execution.results import CandidateKey, Scalar
from k4opt.execution.spec import ProblemSpec
from k4opt.execution.statistics import Statistics
from k4opt.execution.tasks import GEOMETRY, Judging
from k4opt.record.results import CandidateRecord
from tests.support.problems import statistics as default_statistics


def evaluate_candidate(
    spec: ProblemSpec,
    candidate: Mapping[str, Scalar],
    *,
    judging: Judging | None = None,
    inputs: Mapping[str, Path] | None = None,
    workdir: Path | None = None,
    directory: Path | None = None,
    statistics: Statistics | None = None,
) -> CandidateRecord:
    """Evaluate one complete ``candidate`` of ``spec``, whose file is in ``directory``, with an
    instance of each measurement class it names.

    The candidate maps each parameter's name to a scalar. ``judging`` is what the candidate is
    evaluated for (a standalone evaluation, every evaluation required, by default), with
    ``statistics`` (:func:`tests.support.problems.statistics` by default). Before any stage runs,
    raises :class:`~k4opt.execution.errors.CandidateError` for a value a parameter does not take,
    :class:`EvaluationContractError` for a measurement class that cannot be loaded or does not match
    the problem, or a stage that cannot run, and :class:`~k4opt.errors.CandidateRejected` if the
    ``check()`` of a required measurement rejects the candidate. ``inputs["geometry"]`` is the
    candidate's geometry, already prepared. The stages the measurements read then run once each, in
    ``workdir``. A measurement whose stage failed, or whose stage output lacks the requested events,
    is ``blocked`` and not called, as is one that reads results of another that did not succeed
    (failed, invalid or blocked); the others are still called. A measurement that raises
    :class:`~k4opt.measurement.InvalidError` is ``invalid``, and one that raises anything else is
    ``failed``; an :class:`EvaluationContractError` for a result that breaks the contract, or for a
    class that keeps values on itself, propagates.
    """
    started = time.perf_counter()
    values, key = validate_candidate(spec, candidate)
    given = dict(inputs or {})
    geometry = given.pop(GEOMETRY.name, None)
    if geometry is not None:  # an input from outside the workspace: named absolutely
        geometry = Path(os.path.abspath(geometry))
    assert not given, f"inputs other than the geometry: {sorted(given)}"
    classes = implementations_of(spec, directory or Path.cwd())
    judgings = () if judging is None else (judging,)
    binding = _bind_problem(spec, classes, root=directory, judgings=judgings)
    configuration = configure(spec, values, statistics or default_statistics(spec))
    prepared = _preflight(binding, configuration, judging=judging)
    if isinstance(prepared, Rejected):
        raise CandidateRejected(str(prepared))
    checked = time.perf_counter() - started
    return _execute_plan(
        spec,
        prepared,
        key,
        geometry=None if geometry is None else GeometryWork(given=geometry),
        workdir=workdir,
        checked_seconds=checked,
    )


def _execute_plan(
    spec: ProblemSpec,
    prepared: _Prepared,
    key: CandidateKey,
    *,
    geometry: GeometryWork | None,
    workdir: Path | None,
    checked_seconds: float,
) -> CandidateRecord:
    """Run the tasks of a prepared candidate, one after another in plan order, in this thread;
    evaluator checks and defaults are not repeated.

    ``geometry`` says how the candidate's geometry is made, and ``None`` gives none (to evaluators
    that need none). Each task writes below ``workdir``, in the directory the plan gives it.
    ``checked_seconds``, the time the candidate's validation and preflight took, counts towards
    ``elapsed_seconds``, which thus covers k4opt's checks too (not what the caller does between).
    """
    started = time.perf_counter() - checked_seconds
    binding = prepared.binding
    run = _Run(
        Workspace("candidate", workdir),
        prepared,
        key,
        geometry,
        started,
        judging=prepared.judging,  # what its preflight settled, as a session sets it
    )
    backend = InlineBackend(_context(spec, binding), dict(binding.evaluations))
    pulled = iter([run])
    driven = _drive(
        Scheduler(backend.capacity),
        backend,
        {},
        lambda: next(pulled, None),
    )
    with contextlib.closing(driven):
        for ended in driven:
            if ended.error is not None:
                raise ended.error
            return _finish_plan(ended)
    raise AssertionError("the candidate never ended")  # pragma: no cover
