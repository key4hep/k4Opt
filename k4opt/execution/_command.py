"""Internal: one candidate evaluated, or only checked, from the command line's strings.

:func:`run_candidate` is ``k4opt evaluate``: the candidate given as ``NAME=VALUE`` strings and the
stages supplied as ``SAMPLE/STAGE=FILE`` strings, evaluated in an
:class:`~k4opt.execution.EvaluationSession` of its own. :func:`preview_candidate` is
``k4opt evaluate --dry-run``: the same candidate checked as an evaluation would before it creates
anything, and nothing more.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from k4opt.evaluation import Scalar
from k4opt.execution._binding import Implementations
from k4opt.execution._preflight import Rejected
from k4opt.execution._publish import RunOutcome
from k4opt.execution._session import EvaluationSession
from k4opt.execution._stages import Resolved
from k4opt.execution.errors import RunError
from k4opt.geometry import Parameter as GeometryParameter
from k4opt.problem.candidate import (
    Configuration,
    parse_candidate,
    validate_candidate,
    with_defaults,
)
from k4opt.problem.models import ProblemSpec
from k4opt.program import Observation


def _parse_inputs(assignments: Sequence[str]) -> dict[str, str]:
    """``SAMPLE/STAGE=FILE`` strings as files by stage label; the session checks the samples,
    stages and files."""
    inputs: dict[str, str] = {}
    for assignment in assignments:
        label, separator, text = assignment.partition("=")
        if not separator or not label or not text:
            raise RunError(f"--input {assignment!r}: expected SAMPLE/STAGE=FILE")
        if label in inputs:
            raise RunError(f"--input {label} is given more than once")
        inputs[label] = text
    return inputs


@dataclass(frozen=True, slots=True)
class Preview:
    """A candidate checked as :func:`run_candidate` checks it, with nothing created or run: the
    problem (``spec``), the candidate's ``values``, what it configures (``configuration``) and the
    attribute each geometry destination sets, with its value now (``targets``, in the order of
    :attr:`~k4opt.problem.ProblemSpec.geometry_destinations`), and each value in a file of a
    stage that a parameter sets, with its value now (``edits``, in problem order)."""

    spec: ProblemSpec
    values: Mapping[str, Scalar]
    configuration: Configuration
    targets: tuple[GeometryParameter, ...]
    edits: tuple[Resolved, ...] = ()


def preview_candidate(
    problem_path: str | os.PathLike[str],
    assignments: Sequence[str],
    *,
    implementations: Implementations = (),
    inputs: Sequence[str] = (),
    warn: Callable[[str], None] | None = None,
    replicate: int = 0,
) -> Preview:
    """Check the candidate given as ``NAME=VALUE`` strings as :func:`run_candidate` does before it
    creates anything (:meth:`EvaluationSession.check`), and stop there: ``k4opt evaluate
    --dry-run``, with the seeds of ``replicate``. ``warn`` is called with each of the session's
    warnings, as there. Raises
    :class:`~k4opt.evaluation.CandidateRejected` if an evaluator's ``check`` rejects it."""
    # nothing runs: nothing to observe
    with EvaluationSession.open(
        problem_path, implementations, inputs=_parse_inputs(inputs), observe="none"
    ) as session:
        checked, _ = validate_candidate(session.spec, _complete(session, assignments))
        if warn is not None:
            for warning in session.warnings:
                warn(warning)
        configuration = session.check(checked, replicate)
        return Preview(session.spec, checked, configuration, session.targets, session.edits)


def run_candidate(
    problem_path: str | os.PathLike[str],
    assignments: Sequence[str],
    output: str | os.PathLike[str],
    *,
    implementations: Implementations = (),
    inputs: Sequence[str] = (),
    workers: int | Literal["auto", "inline"] = "inline",
    warn: Callable[[str], None] | None = None,
    reuse: Sequence[str | os.PathLike[str]] = (),
    replicate: int = 0,
    observe: Observation = "files",
) -> RunOutcome | Rejected:
    """Evaluate the candidate given as ``NAME=VALUE`` strings; ``output`` must not exist. An
    evaluator's ``check`` may reject it instead (:class:`~k4opt.execution.Rejected`), with
    nothing created.

    :meth:`EvaluationSession.evaluate` in a session of its own: ``inputs`` are
    ``SAMPLE/STAGE=FILE`` strings, ``workers`` and ``observe`` those of
    :meth:`EvaluationSession.open`, and ``reuse`` the runs or studies whose stages a stage with
    the same signature reuses (:meth:`EvaluationSession.reuse`), ``replicate`` that of
    :meth:`EvaluationSession.evaluate`. ``warn``
    is called with each of the session's warnings once the candidate is known to be valid, before
    anything is created, and with its :meth:`~EvaluationSession.notice` of diagnostics; the
    warnings are also kept in the summary.
    """
    with EvaluationSession.open(
        problem_path,
        implementations,
        inputs=_parse_inputs(inputs),
        workers=workers,
        observe=observe,
    ) as session:
        session.reuse(reuse)
        # a wrong candidate is reported before the warnings
        values, _ = validate_candidate(session.spec, _complete(session, assignments))
        if warn is not None:
            for warning in session.warnings:
                warn(warning)
            if (notice := session.notice()) is not None:
                warn(notice)
        return session.evaluate(values, output, replicate=replicate)


def _complete(session: EvaluationSession, assignments: Sequence[str]) -> dict[str, Scalar]:
    """The candidate ``NAME=VALUE`` strings give, each parameter they leave out at its reference
    value (:func:`~k4opt.problem.candidate.with_defaults`, the geometry's included): the one
    candidate a preview shows and an evaluation runs."""
    given = parse_candidate(session.spec, assignments)
    return with_defaults(session.spec, given, session.defaults, session.unsettled)
