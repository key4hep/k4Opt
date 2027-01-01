"""Internal: the measurement classes bound to a problem, once per session.

:func:`_bind_problem` checks what does not depend on a candidate: it binds the class each entry of
the problem's ``evaluators`` names to it by what the class declares, without creating it, and
checks their settings and each sample's pipeline stages (:class:`_Binding`). Each candidate is then
prepared from that by :mod:`k4opt.execution._preflight`. :func:`_context` is what every task of the
session needs wherever it runs, and :func:`_implementations` what a record says of each class.

An entry of ``evaluators`` is a binding of a class, identified by its binding name: tasks, records,
run directories and references use it. One class may be bound several times, with other settings.
An evaluation reads what the problem names for its inputs: other evaluations, or the stage files of
samples; it runs only once all of them succeeded (``valid``). Each evaluation of each candidate
creates a new instance of its class where it runs, so no state of an instance reaches another
binding or candidate.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from k4opt.errors import ConfigError, EvaluationContractError
from k4opt.event_files import EventFile
from k4opt.execution._conditions import StageContext
from k4opt.execution._instances import _Bound
from k4opt.execution._measure import (
    SETTINGS,
    check_setting,
    declaration_of,
    load_measurement,
)
from k4opt.execution._stages import Resolved, check_stages, resolve_edits, stage_cpus
from k4opt.execution._tasks import Measuring, SessionContext
from k4opt.execution.contract import check_bindings, check_entries
from k4opt.execution.errors import RunError
from k4opt.execution.spec import (
    EvaluatorSpec,
    FileDestination,
    Parameter,
    ProblemSpec,
    SettingDestination,
    canonical_reference,
)
from k4opt.execution.tasks import (
    Judging,
    Kind,
    Plan,
    Task,
    TaskId,
    evaluations,
    judged_plan,
    read_stages,
    rejecting,
    stage_task,
)
from k4opt.frozen import FrozenMap, Json, freeze
from k4opt.geometry import Catalog, GeometrySource
from k4opt.measurement import Measurement
from k4opt.usercode import class_name, source_of
from k4opt.workspace import check_belongs


def implementations_of(spec: ProblemSpec, root: Path) -> dict[str, type[Measurement]]:
    """The measurement class of each binding of the problem, by binding in problem order: the one
    its entry names (``implementation:``), loaded by
    :func:`~k4opt.execution._measure.load_measurement` (a ``FILE.py`` of the workspace of
    ``root``, which it must belong to, or an importable module). Raises
    :class:`EvaluationContractError`."""
    loaded: dict[str, type[Measurement]] = {}
    for entry in spec.evaluators:
        reference = entry.implementation
        if reference is None:
            raise EvaluationContractError(
                f"evaluator {entry.binding!r}: its entry names no implementation"
            )
        where, _, attribute = reference.rpartition(":")
        if where.endswith(".py") or "/" in where:
            path = root / where
            try:
                check_belongs(
                    root, path, f"evaluator {entry.binding!r}: implementation {reference}"
                )
            except ConfigError as exc:
                raise EvaluationContractError(str(exc)) from None
            reference = f"{path}:{attribute}"
        try:
            loaded[entry.binding] = load_measurement(reference)
        except EvaluationContractError as exc:
            raise EvaluationContractError(f"evaluator {entry.binding!r}: {exc}") from None
    return loaded


def _bind(
    spec: ProblemSpec, implementations: Mapping[str, type[Measurement]]
) -> tuple[_Bound, ...]:
    """Resolve each binding of the problem, in problem order, against what its class declares: what
    needs no candidate. An entry that does not fit it is an :class:`EvaluationContractError`.
    Nothing is created."""
    found = {cls: declaration_of(cls) for cls in dict.fromkeys(implementations.values())}
    declared = {binding: found[implementations[binding]] for binding in spec.bindings}
    check_entries(spec, declared, EvaluationContractError)
    bound = []
    for entry in spec.evaluators:
        _check_settings(spec, entry)
        cls = implementations[entry.binding]
        bound.append(_Bound(entry, cls, declared[entry.binding]))
    return tuple(bound)


def _check_settings(spec: ProblemSpec, entry: EvaluatorSpec) -> None:
    """Raise :class:`EvaluationContractError` unless ``entry`` and the parameters that set its
    settings give each of :data:`~k4opt.execution._measure.SETTINGS` once, of its type."""
    varied = _set_by(spec, entry.binding)
    for parameter, destination in spec.destinations:
        if isinstance(destination, SettingDestination) and destination.evaluator == entry.binding:
            try:
                check_setting(destination.setting, _values(parameter))
            except EvaluationContractError as exc:
                raise EvaluationContractError(
                    f"parameters.{parameter.name}.targets.evaluators.{entry.binding}: {exc}"
                ) from None
    given = {*entry.settings, *varied}
    if given != set(SETTINGS) or entry.settings.keys() & varied.keys():
        raise EvaluationContractError(
            f"evaluator {entry.binding!r}: its settings are {', '.join(SETTINGS)}, each given once"
        )


def _set_by(spec: ProblemSpec, binding: str) -> dict[str, str]:
    """The settings of ``binding`` that parameters set, each with its parameter, as a setting
    of its own: ``{key: "parameters.<name>"}``."""
    return {
        destination.setting: f"parameters.{parameter.name}"
        for parameter, destination in spec.destinations
        if isinstance(destination, SettingDestination) and destination.evaluator == binding
    }


def _values(parameter: Parameter) -> type:
    """The type of the values of ``parameter``: ``float`` or ``int`` for a number, ``str`` or
    ``bool`` for choices of either."""
    if parameter.kind != "categorical":
        return int if parameter.kind == "integer" else float
    choices = parameter.choices or ()
    if all(isinstance(choice, bool) for choice in choices):
        return bool
    if all(isinstance(choice, str) for choice in choices):
        return str
    return int if all(isinstance(choice, int) for choice in choices) else float


def _unused_constants(spec: ProblemSpec, catalog: Catalog | None) -> tuple[str, ...]:
    """A warning for each constant that a parameter or the problem itself writes and nothing in the
    geometry's XML files uses (:meth:`~k4opt.geometry.Catalog.unused`): a scan of it would show
    that nothing depends on it, whatever it is called. Only a warning: detector code may read it."""
    if catalog is None:
        return ()
    places = {canonical_reference(key): spec.geometry_place(key) for key in spec.geometry_values}
    fixed = {canonical_reference(target): value for target, value in spec.geometry_values.items()}
    unused = catalog.unused(fixed)
    written = [(f"parameter {p.name!r}", d.canonical_target) for p, d in spec.geometry_destinations]
    written += [(place, target) for target, place in places.items()]
    return tuple(
        f"{who} sets {target}, which no XML file of the geometry uses: its value changes nothing "
        "unless detector code reads the constant by its name. Compare two values before a study"
        for who, target in written
        if target in unused
    )


@dataclass(frozen=True, slots=True)
class _Binding:
    """What holds for every candidate: the implementations bound to the problem, the stages of
    each sample they read and the tasks of a candidate, for each judging the session evaluates
    for (``plans``: the problem's own first, :class:`~k4opt.execution.tasks.Judging`): the same
    tasks, but for which of them are required and whether diagnostics run."""

    contexts: Mapping[str, StageContext]  # by sample
    evaluators: tuple[_Bound, ...]  # problem order
    evaluations: tuple[tuple[TaskId, _Bound], ...]  # plan order
    targets: Mapping[str, tuple[str, ...]]  # the pipeline stages tasks read, by sample
    plans: Mapping[Judging, Plan]  # the tasks of a candidate, by judging
    # constants that a parameter or the problem sets and nothing uses
    warnings: tuple[str, ...] = ()
    properties: Mapping[str, Mapping[str, Json]] = FrozenMap({})  # by sample
    # seconds a stage that runs or an evaluation may take unless it sets its own: the problem's
    timeout: float | None = None
    # by judging, the tasks that may reject a candidate before anything of it is created
    rejecting: Mapping[Judging, tuple[TaskId, ...]] = FrozenMap({})
    # each value in a file of a stage that runs that a parameter sets, where the session found it,
    # in problem order
    edits: tuple[Resolved, ...] = ()

    @property
    def plan(self) -> Plan:
        """The plan of the problem's own judging: every task a candidate may have."""
        return next(iter(self.plans.values()))

    def judged(self, judging: Judging | None) -> Judging:
        """``judging`` (the problem's own if ``None``), one the session evaluates for. Raises
        :class:`ValueError` for another."""
        if judging is None:
            return next(iter(self.plans))
        if judging not in self.plans:
            raise ValueError(
                f"the session was opened to judge by {', '.join(_label(j) for j in self.plans)}, "
                f"not by {_label(judging)}"
            )
        return judging


def _label(judging: Judging) -> str:
    if judging.criteria is None:
        return "no criteria (a standalone evaluation)"
    labels = ", ".join(judging.criteria.required) or "no required evaluator"
    return f"{labels}{'' if judging.diagnostics else ' (without the others)'}"


def _bind_problem(
    spec: ProblemSpec,
    implementations: Mapping[str, type[Measurement]],
    *,
    root: Path | None = None,
    catalog: Catalog | None = None,
    judgings: Sequence[Judging] = (),
    event_files: Mapping[str, Sequence[EventFile]] | None = None,
) -> _Binding:
    """Check what does not depend on a candidate, before a file is created or a stage runs.

    ``root`` is the problem's workspace root, against which a relative stage ``file`` is read;
    ``catalog`` the problem's geometry, whose constants nothing uses are a warning; ``judgings``
    what the session evaluates candidates for (a study's levels; a standalone evaluation without);
    ``event_files`` the files that hold the events of a sample read from files, by sample.

    Binds ``implementations`` to the problem by what each class declares, without creating any:
    checks the stages of each sample they read, each binding's settings, and each binding against
    what the classes declare (:mod:`k4opt.execution.contract`). What the parameters set is pending
    in both: a stage option, as its executor will check it once a candidate gives it, and a
    setting, of a kind the parameter's values fit. Raises :class:`EvaluationContractError`."""
    found = event_files or {}
    contexts = {
        name: replace(StageContext.of(spec, name, root), event_files=tuple(found.get(name, ())))
        for name in spec.samples
    }
    targets = {sample: read_stages(sample, spec.evaluators) for sample in spec.samples}
    evaluators = _bind(spec, implementations)
    of = {bound.entry.binding: bound for bound in evaluators}
    for sample, context in contexts.items():
        check_stages(context, *targets[sample])
    judged = list(dict.fromkeys(judgings or [Judging()]))
    check_bindings(
        spec, {name: bound.declaration for name, bound in of.items()}, EvaluationContractError
    )
    warnings = _unused_constants(spec, catalog)
    planned = tuple(
        (task, of[entry.binding]) for task, entry in evaluations(spec.samples, spec.evaluators)
    )
    plans = {judging: judged_plan(spec, judging) for judging in judged}
    plan = plans[judged[0]]
    runs = {task.id for task in plan.of(Kind.STAGE) if task.given is None}
    contexts = {
        sample: context.running(
            [name for name in context.stages if stage_task(name, sample) in runs]
        )
        for sample, context in contexts.items()
    }
    edits = _edits(spec, contexts, runs)
    sources: dict[str, dict[str, dict[str, Mapping[str, Json]]]] = {}
    for edit in edits:
        sources.setdefault(edit.sample, {}).setdefault(edit.stage, {})[edit.location.file] = (
            edit.source
        )
    contexts = {
        sample: replace(context, sources=FrozenMap(sources.get(sample, {})))
        for sample, context in contexts.items()
    }
    return _Binding(
        contexts,
        evaluators,
        planned,
        FrozenMap(targets),
        FrozenMap(plans),
        warnings,
        FrozenMap({name: sample.properties for name, sample in spec.samples.items()}),
        None if spec.timeout is None else float(spec.timeout),
        FrozenMap(
            {key: rejecting(each, spec.samples, spec.parameters) for key, each in plans.items()}
        ),
        edits,
    )


def _edits(
    spec: ProblemSpec, contexts: Mapping[str, StageContext], runs: Collection[TaskId]
) -> tuple[Resolved, ...]:
    """Where each value in a file of a stage that runs, that a parameter sets, lies
    (:func:`~k4opt.execution._stages.resolve_edits`), in problem order: by destination, then by
    sample in its order. A stage that does not run (given as a file) is not edited."""
    found: dict[tuple[str, str, str, str, str], Resolved] = {}
    for sample, context in contexts.items():
        for name, targets in spec.file_targets(sample).items():
            if stage_task(name, sample) not in runs:
                continue
            for (parameter, destination), resolved in zip(
                targets, resolve_edits(context, name, targets), strict=True
            ):
                key = (parameter.name, sample, name, destination.file, destination.xpath)
                found[key] = resolved
    ordered = []
    for parameter, each in spec.destinations:
        if isinstance(each, FileDestination):
            for sample in each.samples:
                at = (parameter.name, sample, each.stage, each.file, each.xpath)
                if at in found:
                    ordered.append(found[at])
    return tuple(ordered)


def _context(
    spec: ProblemSpec,
    binding: _Binding,
    externals: Mapping[str, Json] | None = None,
    source: GeometrySource | None = None,
    catalog: Catalog | None = None,
) -> SessionContext:
    """What every task of the candidates of ``binding`` needs (:class:`SessionContext`), with the
    session geometry's ``externals`` and the geometry candidates start from (``source``,
    discovered as ``catalog``). Its stage conditions hold no stages: each stage task brings those
    of its candidate, and its time limit."""
    return SessionContext(
        spec,
        FrozenMap({name: c.configured(FrozenMap({})) for name, c in binding.contexts.items()}),
        FrozenMap(
            {task: Measuring(bound.entry, bound.declaration) for task, bound in binding.evaluations}
        ),
        FrozenMap(externals or {}),
        source,
        catalog,
    )


def task_cpus(contexts: Mapping[str, StageContext], task: Task) -> int:
    """How many processors ``task`` keeps busy, with the stages of ``contexts`` (by sample): a
    stage that runs as many as its runner says (:func:`~k4opt.execution._stages.stage_cpus`),
    one for every other task."""
    if task.id.kind is not Kind.STAGE or task.given is not None:
        return 1
    assert task.id.sample is not None
    return stage_cpus(task.id.name, contexts[task.id.sample].stages[task.id.name])


def _implementations(binding: _Binding) -> dict[str, Mapping[str, Json]]:
    """What a record says of the implementation of each binding, by binding in problem order:
    what its class declares (:meth:`~k4opt.execution.results.Declaration.to_dict`), which class
    (``class``) and the identity of its source. Two bindings of one class say the same."""
    taken: dict[str, Mapping[str, Json]] = {}
    for bound in binding.evaluators:
        declaration = bound.declaration
        data = {
            **declaration.to_dict(),
            "class": class_name(bound.implementation),
            "source": source_of(bound.implementation),
        }
        frozen = freeze(data, f"evaluator {bound.entry.binding}", RunError)
        assert isinstance(frozen, Mapping)
        taken[bound.entry.binding] = frozen
    return taken
