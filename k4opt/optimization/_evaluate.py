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

import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from k4opt.evaluation import Scalar
from k4opt.execution import EvaluationSession, Implementations, Rejected, Resolved, RunOutcome
from k4opt.geometry import Parameter as GeometryParameter
from k4opt.optimization._spec import StudySpec
from k4opt.optimization.errors import OptimizationError
from k4opt.problem import ProblemSpec, Statistics
from k4opt.problem.candidate import Configuration, validate_candidate, with_defaults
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


def _open(
    study: StudySpec,
    implementations: Implementations,
    inputs: Mapping[str, str | os.PathLike[str]] | None,
    workers: int | Literal["auto", "inline"],
    observe: Observation,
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
        workers=workers,
        observe=observe,
    )


def preview(
    study: StudySpec,
    values: Mapping[str, Scalar] | None = None,
    *,
    replicate: int = 0,
    implementations: Implementations = (),
    inputs: Mapping[str, str | os.PathLike[str]] | None = None,
    warn: Callable[[str], None] | None = None,
) -> Preview:
    """Check the candidate of ``study`` (:func:`candidate_of`) as :func:`evaluate` does before
    it creates anything (:meth:`~k4opt.execution.EvaluationSession.check`), and stop there:
    ``k4opt evaluate --dry-run``. ``warn`` is called with each of the session's warnings. Raises
    :class:`~k4opt.evaluation.CandidateRejected` if an evaluator's ``check`` rejects it."""
    candidate = candidate_of(study, values)
    # nothing runs: nothing to observe
    with _open(study, implementations, inputs, "inline", "none") as session:
        complete = with_defaults(session.spec, candidate, session.defaults, session.unsettled)
        checked, _ = validate_candidate(session.spec, complete)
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
    replicate: int = 0,
    implementations: Implementations = (),
    inputs: Mapping[str, str | os.PathLike[str]] | None = None,
    workers: int | Literal["auto", "inline"] = "inline",
    reuse: Sequence[str | os.PathLike[str]] = (),
    observe: Observation = "files",
    warn: Callable[[str], None] | None = None,
) -> RunOutcome | Rejected:
    """Evaluate the one candidate of ``study`` (:func:`candidate_of`) into ``output``, which
    must not exist, with the study's statistics; an evaluator's ``check`` may reject it instead
    (:class:`~k4opt.execution.Rejected`), with nothing created. ``warn`` is called with each of
    the session's warnings once the candidate is known to be valid, before anything is created,
    and with its notice of diagnostics; the warnings are also kept in the summary."""
    candidate = candidate_of(study, values)
    with _open(study, implementations, inputs, workers, observe) as session:
        session.reuse(reuse)
        # a wrong candidate is reported before the warnings
        complete = with_defaults(session.spec, candidate, session.defaults, session.unsettled)
        checked, _ = validate_candidate(session.spec, complete)
        if warn is not None:
            for warning in session.warnings:
                warn(warning)
            if (notice := session.notice()) is not None:
                warn(notice)
        return session.evaluate(checked, output, study.statistics, replicate=replicate)
