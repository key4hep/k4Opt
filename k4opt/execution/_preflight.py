"""Internal: one candidate's evaluations prepared before anything of it is created or runs.

:func:`_preflight` prepares a candidate from its configuration
(:func:`~k4opt.problem.candidate.configure`) and what holds for every candidate
(:class:`~k4opt.execution._binding._Binding`): the stages of each sample with what the candidate
sets in them, checked complete; each evaluator's settings with what it sets in them, and the
request each evaluation gets (:class:`_Prepared`). Then each evaluator's ``check`` is asked
about its request: a required evaluation may reject the candidate (:class:`Rejected`), which is
then neither created nor run. A diagnostic cannot: what the candidate's status does not depend on
cannot veto it either, so a diagnostic whose ``check`` rejects the candidate is only not run, and
recorded ``invalid``. The instance that runs is another one, created where it runs.

``check`` runs in the session's own process and is not time-limited: it is the evaluator's
inexpensive check of its request, not part of the evaluation.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from k4opt.errors import K4OptError, is_io_failure
from k4opt.evaluation import (
    CandidateRejected,
    EvaluationContractError,
    EvaluationRequest,
    RoleInput,
    Verdict,
    given_settings,
)
from k4opt.execution._binding import _Binding
from k4opt.execution._conditions import StageContext
from k4opt.execution._instances import _Bound, instance_of
from k4opt.execution._reconstruction import DryRuns, try_candidate
from k4opt.execution._stages import check_stages
from k4opt.execution.errors import InfrastructureLossError, as_loss
from k4opt.frozen import FrozenMap, Json
from k4opt.problem.candidate import Configuration
from k4opt.problem.models import EvaluatorSpec, Reference
from k4opt.problem.plan import Judging, Kind, Plan, TaskId, evaluations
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
    (:class:`~k4opt.problem.plan.Judging`), whose :attr:`plan` says which of its tasks run and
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

    Checks that each evaluator class declares what it did when the session bound it, the stages
    of each sample that its level runs with what the candidate sets in them, complete (a stage
    the problem defines is checked as a whole when the session opens), and the settings of each
    evaluation, with what the candidate sets in them; then calls
    each evaluator's ``check`` once with the request its evaluation would get for this
    candidate (its settings and collections resolved, the events, seed and properties of its
    sample, or what its inputs will read, without files or values), in plan order, up to the first
    required evaluation whose ``check`` rejects it (:class:`~k4opt.evaluation.CandidateRejected`);
    a diagnostic's rejection only keeps that diagnostic from running (``declined``). Then, with
    ``dry_runs``, each required reconstruction whose arguments the candidate sets is dry-run
    (:func:`~k4opt.execution._reconstruction.try_candidate`): the ends of a parameter's domain,
    which the session tried, do not decide every value between them. Raises
    :class:`EvaluationContractError` for settings that do not match what an evaluator declares
    and for a ``check`` that ends with ``EvaluationFailed`` or ``EvaluationInvalid`` (nothing ran
    that could fail or be invalid) or a mistake in it, and what a stage's check raises; an
    :class:`~k4opt.execution.errors.InfrastructureLossError` if a dry run could not be made at
    all (the machine's failure): the candidate is then neither rejected nor prepared.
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
                check_stages(configured, *targets, provided=_supplied(binding, sample))
            except OSError as exc:
                # k4opt's look at the files the stages are given (an event file, an option's
                # file, a reconstruction's job and data), not the problem's code: a filesystem
                # that cannot say is no file that is missing
                raise as_loss(exc, f"samples.{sample}: its stages cannot be checked") from exc
    entries = dict(evaluations(configuration.samples, configuration.evaluators))
    ids = {task.id for task in plan.tasks}
    planned = [(task, bound) for task, bound in binding.evaluations if task in ids]
    requests = {}
    for task, bound in planned:
        context = None if task.sample is None else contexts[task.sample]
        properties = {} if task.sample is None else binding.properties[task.sample]
        requests[task] = _request(
            context,
            entries[task],
            bound,
            properties,
            binding.data.get(task.name, FrozenMap({})),
        )
    declined: dict[TaskId, str] = {}
    for task, bound in planned:
        try:
            asked = replace(requests[task], roles=_planned_roles(entries[task], binding, contexts))
            instance_of(bound, asked, task.sample, running=False).check()
        except CandidateRejected as exc:
            if plan[task].required:
                return Rejected(task.label, str(exc))
            declined[task] = str(exc)  # a diagnostic decides nothing of the candidate
        except Verdict as exc:
            raise EvaluationContractError(
                f"evaluator {entries[task].binding!r}: check() ended with "
                f"{type(exc).__name__} ({exc}), but nothing has run that could fail or be "
                "invalid; reject the candidate with self.reject('...'), or raise "
                "EvaluationContractError for settings the evaluator cannot work with"
            ) from exc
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


def _supplied(binding: _Binding, sample: str) -> set[str]:
    """The stages of ``sample`` the caller supplies, by name."""
    return {
        task.id.name
        for task in binding.plan.of(Kind.STAGE)
        if task.id.sample == sample and task.given == "supplied"
    }


def _settings(bound: _Bound, entry: EvaluatorSpec) -> Mapping[str, Json]:
    """What the instances of an evaluation get as settings, with what the candidate sets."""
    try:
        return given_settings(bound.implementation, entry.settings)
    except EvaluationContractError as exc:
        raise EvaluationContractError(f"evaluator {entry.binding!r}: {exc}") from None


def _planned_roles(
    entry: EvaluatorSpec, binding: _Binding, contexts: Mapping[str, StageContext]
) -> dict[str, tuple[RoleInput, ...]]:
    """What the inputs of ``entry`` will read, as far as it is known before anything runs: the
    sample of each item, and the events, seed and properties of that sample."""
    stages = {each.entry.binding: each.entry.stage for each in binding.evaluators}

    def planned(item: Reference) -> RoleInput:
        events: int | None = None
        seed: int | None = None
        properties: Mapping[str, Json] = {}
        if item.sample is not None:
            stage = item.stage if item.evaluator is None else stages[item.evaluator]
            events, seed = contexts[item.sample].conditions(stage)
            properties = binding.properties[item.sample]
        return RoleInput(
            item.sample, item.evaluator, item.stage, events=events, seed=seed, properties=properties
        )

    return {name: tuple(map(planned, items)) for name, items in entry.roles.items()}


def _request(
    context: StageContext | None,
    entry: EvaluatorSpec,
    bound: _Bound,
    properties: Mapping[str, Json],
    data: Mapping[str, Path],
) -> EvaluationRequest:
    """The request an evaluator receives, for ``check`` and ``evaluate`` alike.

    ``settings`` are those of its ``entry`` in the problem plus the defaults the evaluator class
    declares, each quantity in its declared unit; ``collections`` the collection of each role it
    declares; ``events`` and ``seed`` are those of the stage it reads in the sample of
    ``context``, ``None`` for an evaluation of the candidate (``context`` is ``None``), and
    ``properties`` those of that sample; ``data`` the files its entry names for it to read,
    resolved and identified when the session opened.
    """
    events, seed = (None, None) if context is None else context.conditions(entry.stage)
    return EvaluationRequest(
        settings=_settings(bound, entry),
        collections=bound.collections,
        events=events,
        seed=seed,
        properties=properties,
        data=data,
    )
