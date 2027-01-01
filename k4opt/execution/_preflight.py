"""Internal: one candidate's evaluations prepared before anything of it is created or runs.

:func:`_preflight` prepares a candidate from its configuration
(:func:`~k4opt.execution.candidate.configure`) and what holds for every candidate
(:class:`~k4opt.execution._binding._Binding`): the stages of each sample with what the candidate
sets in them, checked complete; each evaluation's settings with what it sets in them, the
request it gets (:class:`_Prepared`). Then the ``check`` of each measurement is asked about its
request: a required evaluation may reject the candidate (:class:`Rejected`), which is
then neither created nor run. A diagnostic cannot: what the candidate's status does not depend on
cannot veto it either, so a diagnostic whose ``check`` rejects the candidate is only not run, and
recorded ``invalid``. The instance that runs is another one, created where it runs.

``check`` runs in the session's own process and is not time-limited: it is the measurement's
inexpensive check of its settings, not part of the evaluation.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from k4opt.errors import CandidateRejected, EvaluationContractError, K4OptError, is_io_failure
from k4opt.execution._binding import _Binding
from k4opt.execution._conditions import StageContext
from k4opt.execution._measure import check, check_settings
from k4opt.execution._reconstruction import DryRuns, try_candidate
from k4opt.execution._stages import check_stages
from k4opt.execution.candidate import Configuration
from k4opt.execution.errors import InfrastructureLossError, as_loss
from k4opt.execution.results import EvaluationRequest
from k4opt.execution.spec import EvaluatorSpec
from k4opt.execution.tasks import Judging, Kind, Plan, TaskId, evaluations
from k4opt.frozen import FrozenMap
from k4opt.usercode import raised


@dataclass(frozen=True, slots=True)
class Rejected:
    """A candidate rejected before anything of it was created, ``by`` a required task, and why
    (``message``): the evaluation whose ``check`` rejected it (``gamma/calo.photon``,
    ``readout``), or the reconstruction whose job does not take the arguments the candidate sets
    (``gamma/reconstruction``). It was not evaluated, so it has no record, no measurement and no
    status of an evaluation."""

    by: str
    message: str

    def __str__(self) -> str:
        return f"rejected by {self.by}: {self.message}"


@dataclass(frozen=True, slots=True)
class _Prepared:
    """What the preflight of one candidate established before anything runs: its
    ``configuration``, the stage conditions of each sample with the stages it configures
    (``contexts``, checked complete), and by evaluation, in plan order, the entry that binds it
    with what the candidate sets (``entries``) and the request its evaluator's ``check`` was
    asked about (``requests``); ``declined`` holds, with its message, each diagnostic whose
    ``check`` rejected the candidate, which is not run. ``judging`` is what it is evaluated for
    (:class:`~k4opt.execution.tasks.Judging`), whose :attr:`plan` says which of its tasks run and
    which are required.
    """

    binding: _Binding
    configuration: Configuration
    contexts: Mapping[str, StageContext]  # by sample
    entries: Mapping[TaskId, EvaluatorSpec]
    requests: Mapping[TaskId, EvaluationRequest]
    declined: Mapping[TaskId, str] = FrozenMap({})
    judging: Judging | None = None

    @property
    def plan(self) -> Plan:
        """The candidate's tasks, those required by the criteria it is judged by."""
        return self.binding.plans[self.binding.judged(self.judging)]


def _preflight(
    binding: _Binding,
    configuration: Configuration,
    dry_runs: DryRuns | None = None,
    judging: Judging | None = None,
) -> _Prepared | Rejected:
    """Prepare one candidate, configured as ``configuration`` says, before a file is created or a
    stage runs; :class:`Rejected` if the ``check`` of a required evaluation rejects it, or the job
    of a required reconstruction does not take the arguments the candidate's values set in it:
    required by the criteria of ``judging``, what it is evaluated for (the problem's own by
    default).

    Checks the stages of each sample that its level runs with what the candidate sets in them,
    complete (a stage the problem defines is checked as a whole when the session opens), and the
    settings of each evaluation, with what the candidate sets in them; then calls the ``check`` of
    each measurement once with those settings, without files or values
    (:func:`~k4opt.execution._measure.check`), in plan order, up to the first required
    evaluation whose ``check`` rejects it (:class:`~k4opt.errors.CandidateRejected`); a
    diagnostic's rejection only keeps that diagnostic from running (``declined``). Then, with
    ``dry_runs``, each required reconstruction whose arguments the candidate sets is dry-run
    (:func:`~k4opt.execution._reconstruction.try_candidate`). Raises
    :class:`EvaluationContractError` for settings an evaluation does not take, and what a stage's
    check raises; an :class:`~k4opt.execution.errors.InfrastructureLossError` if a dry run could
    not be made at all (the machine's failure): the candidate is then neither rejected nor
    prepared.
    """
    contexts = {
        sample: context.configured(configuration.samples[sample].stages)
        for sample, context in binding.contexts.items()
    }
    # what its judging runs: every evaluation with diagnostics, what its criteria read without,
    # and the stages these read; a stage it does not run is not checked for this candidate
    judging = binding.judged(judging)
    plan = binding.plans[judging]
    for sample, configured in contexts.items():
        targets = [task.id.name for task in plan.of(Kind.STAGE) if task.id.sample == sample]
        if targets:
            try:
                check_stages(configured, *targets)
            except OSError as exc:
                # k4opt's look at the files the stages are given (an event file, an option's
                # file, a reconstruction's job and data), not the problem's code: a filesystem
                # that cannot say is no file that is missing
                raise as_loss(exc, f"samples.{sample}: its stages cannot be checked") from exc
    entries = dict(evaluations(configuration.samples, configuration.evaluators))
    ids = {task.id for task in plan.tasks}
    planned = [(task, bound) for task, bound in binding.evaluations if task in ids]
    requests = {task: _request(entries[task]) for task, _ in planned}
    declined: dict[TaskId, str] = {}
    for task, bound in planned:
        try:
            check(bound.implementation, requests[task].settings)
        except CandidateRejected as exc:
            if plan[task].required:
                return Rejected(task.label, str(exc))
            declined[task] = str(exc)  # a diagnostic decides nothing of the candidate
        except Exception as exc:
            if isinstance(exc, K4OptError) or (isinstance(exc, OSError) and is_io_failure(exc)):
                raise
            raise EvaluationContractError(
                f"evaluator {entries[task].binding!r}: check() failed: "
                f"{raised(exc, bound.implementation)}"
            ) from exc
    # a diagnostic reconstruction that refuses its arguments fails, and decides nothing; one the
    # session could not try when it opened is tried for each candidate
    tried = list(binding.rejecting[judging]) if dry_runs is not None else []
    tried += [
        task.id
        for task in plan.of(Kind.STAGE)
        if dry_runs is not None
        and task.required
        and task.given is None
        and task.id.name == "reconstruction"
        and task.id.sample in dry_runs.untried
        and task.id not in tried
    ]
    for task in tried:
        if task.kind is Kind.STAGE and task.name == "reconstruction" and dry_runs is not None:
            assert task.sample is not None
            pending = binding.contexts[task.sample].pending.get("reconstruction", ())
            try:
                reason = try_candidate(contexts[task.sample], pending, dry_runs)
            except OSError as exc:
                # the dry run itself failed (its scratch directory, a k4run that could not be
                # started): the job refused nothing, so the candidate is not rejected for it
                raise InfrastructureLossError(
                    f"{task.label}: whether the job takes the candidate's arguments could not "
                    f"be tried: {exc}"
                ) from exc
            if reason is not None:
                return Rejected(task.label, reason)
    return _Prepared(
        binding,
        configuration,
        FrozenMap(contexts),
        FrozenMap({task: entries[task] for task, _ in planned}),
        FrozenMap(requests),
        FrozenMap(declined),
        judging,
    )


def _request(entry: EvaluatorSpec) -> EvaluationRequest:
    """The request an evaluation receives, for ``check`` and ``measure`` alike: the settings of its
    ``entry`` in the problem, with what the candidate sets in them."""
    try:
        check_settings(entry.settings)
    except EvaluationContractError as exc:
        raise EvaluationContractError(f"evaluator {entry.binding!r}: {exc}") from None
    return EvaluationRequest(settings=entry.settings)
