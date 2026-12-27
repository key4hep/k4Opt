"""Internal: the evaluator implementations bound to a problem, once per session.

:func:`_bind_problem` checks what does not depend on a candidate: it binds the given evaluator
classes to the problem's ``evaluators`` by what each declares, read without creating it or running
its code, and checks the stage each reads, their settings and collections, each sample's pipeline
stages and that each objective and constraint names a metric its evaluator measures
(:class:`_Binding`). Each candidate is then prepared from that by
:mod:`k4opt.execution._preflight`. :func:`_context` is what every task of the session needs
wherever it runs, and :func:`_implementations` what a record says of each implementation.

An entry of ``evaluators`` is a binding of an implementation, an evaluator class, identified by
its binding name (``as:``, the implementation's ``name`` when not given): tasks, records, run
directories and metric references use it, with the sample for an evaluation of one
(``gamma/calo.photon``). One implementation may be bound several times, with other settings. A
combined evaluator is bound to the candidate and reads, by role, what the problem names: the
evaluations of other samples, given to it as :class:`~k4opt.evaluation.RoleInput`, or their stage
files; it runs only once all of them succeeded (``valid``), and every ``valid`` result it reads
carries the metrics its roles name. An implementation is bound to its entries once, by what its
class declares; each evaluation of each candidate gets a new instance of it, created where the
evaluation runs, so no state of an instance reaches another sample, binding or candidate.
"""

from __future__ import annotations

import difflib
import json
import os
from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

from k4opt.errors import ConfigError
from k4opt.evaluation import (
    Declaration,
    EvaluationContractError,
    EvaluatorLoadError,
    EvaluatorProtocol,
    check_bound,
    check_settings,
    collection_names,
    collections_stage,
    declared_collections,
    load_evaluator,
    with_defaults,
)
from k4opt.execution._conditions import StageContext, stage_paths
from k4opt.execution._instances import _Bound, _Declared, _declared
from k4opt.execution._stages import (
    Resolved,
    check_stages,
    expected_collections,
    no_edm4hep_file,
    resolve_edits,
    stage_cpus,
)
from k4opt.execution._tasks import Measuring, SessionContext
from k4opt.execution.errors import RunError
from k4opt.frozen import FrozenMap, Json, freeze, thaw
from k4opt.geometry import Catalog, GeometrySource
from k4opt.problem.contract import MetricKey, check_bindings, check_entries
from k4opt.problem.models import (
    Criteria,
    EvaluatorSpec,
    FileDestination,
    Parameter,
    ProblemSpec,
    SettingDestination,
    StageDestination,
    canonical_reference,
)
from k4opt.problem.plan import (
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
from k4opt.problem.statistics import seeded
from k4opt.usercode import class_name, source_of
from k4opt.workspace import check_belongs

type Implementations = Mapping[str, type[EvaluatorProtocol]] | Sequence[type[EvaluatorProtocol]]
"""Classes given for bindings that name no ``implementation``: by binding, or a sequence whose
each class is given for the binding named as the evaluator it declares (``name``)."""


def implementations_of(
    spec: ProblemSpec, root: Path, given: Implementations = ()
) -> dict[str, type[EvaluatorProtocol]]:
    """The class of each binding of the problem, by binding in problem order: the one its entry
    names (``implementation:``), loaded by :func:`~k4opt.evaluation.load_evaluator` (a ``FILE.py``
    of the workspace of ``root``, which it must belong to, or an importable module), or the one
    ``given`` for it. A class given for a binding that names its own, or for none of the
    problem's, is refused: nothing is substituted for what the problem says measures it. Raises
    :class:`EvaluationContractError`."""
    named: dict[str, str] = {}
    for entry in spec.evaluators:
        if entry.implementation is not None:
            named.setdefault(entry.binding, entry.implementation)
    bindings = spec.bindings
    if isinstance(given, Mapping):
        by_binding = dict(given)
    else:
        by_binding = {}
        for cls in given:
            name = _declared(cls).declaration.name
            if name in by_binding:
                raise EvaluationContractError(f"evaluator {name!r} is given twice")
            by_binding[name] = cls
    for binding in by_binding:
        if binding not in bindings:
            raise EvaluationContractError(
                f"a class is given for {binding!r}, but the problem binds no evaluator so; its "
                f"evaluators are {', '.join(bindings)}"
            )
        if binding in named:
            raise EvaluationContractError(
                f"evaluator {binding!r}: the problem names its implementation, {named[binding]}; "
                "give a class only for a binding whose entry names none"
            )
    missing = [
        binding for binding in bindings if binding not in named and binding not in by_binding
    ]
    if missing:
        raise EvaluationContractError(
            f"no evaluator given for {', '.join(map(repr, missing))}: its entry names no "
            "implementation, so give its class (k4opt evaluate --evaluator BINDING=FILE.py:Class)"
        )
    loaded: dict[str, type[EvaluatorProtocol]] = {}
    for binding in bindings:
        if binding in by_binding:
            loaded[binding] = by_binding[binding]
            continue
        reference = named[binding]
        where, _, attribute = reference.rpartition(":")
        if where.endswith(".py") or "/" in where:
            path = root / where
            try:
                check_belongs(root, path, f"evaluator {binding!r}: implementation {reference}")
            except ConfigError as exc:
                raise EvaluationContractError(str(exc)) from None
            reference = f"{path}:{attribute}"
        try:
            loaded[binding] = load_evaluator(reference)
        except EvaluatorLoadError as exc:
            raise EvaluationContractError(f"evaluator {binding!r}: {exc}") from None
    return loaded


def _bind(
    spec: ProblemSpec, implementations: Mapping[str, type[EvaluatorProtocol]]
) -> list[tuple[EvaluatorSpec, _Declared]]:
    """Pair every entry the problem declares with what the class of its binding declares, in
    problem order. A class that is no evaluator class or declares anything but plain data is an
    :class:`EvaluationContractError` (:func:`~k4opt.evaluation.check_class`). Nothing is
    created. Bindings of one class share what it declares."""
    found: dict[type, _Declared] = {}
    for cls in implementations.values():
        if cls not in found:
            found[cls] = _declared(cls)
    return [(entry, found[implementations[entry.binding]]) for entry in spec.evaluators]


def _identical(
    spec: ProblemSpec, evaluators: Sequence[tuple[EvaluatorSpec, type]]
) -> tuple[str, ...]:
    """A warning for each binding that binds an implementation as an earlier one does on the same
    sample, or on the candidate: with the same settings (their defaults filled in), collections
    and roles, it measures the same twice. And one for each sample whose stages are those of an
    earlier one: it simulates the same conditions again, on events of its own (each sample's
    seeds are its own, :func:`~k4opt.problem.statistics.stage_seed`), or reads the same files."""
    keys = {  # by entry: one binding name may bind its samples with other settings
        id(entry): (
            evaluator,
            # with the parameters that set its settings: each sets them anew for a candidate
            _canonical(
                {**with_defaults(evaluator, entry.settings), **_set_by(spec, entry.binding)}
            ),
            _canonical(collection_names(evaluator, entry.collections)),
            _canonical(
                {role: tuple(i.label for i in items) for role, items in entry.roles.items()}
            ),
        )
        for entry, evaluator in evaluators
    }
    classes = {id(entry): getattr(cls, "name", cls.__name__) for entry, cls in evaluators}
    seen: dict[tuple[str | None, tuple[object, str, str, str]], str] = {}
    warnings: dict[str, None] = {}
    for task, entry in evaluations(spec.samples, [entry for entry, _ in evaluators]):
        key = (task.sample, keys[id(entry)])
        if key not in seen:
            seen[key] = entry.binding
            continue
        where = "" if task.sample is None else f" on {task.sample}"
        warning = (
            f"evaluators {seen[key]!r} and {entry.binding!r} bind {classes[id(entry)]} with the "
            f"same settings and {'roles' if entry.roles else 'collections'}{where}; each is "
            "evaluated separately"
        )
        warnings[warning] = None
    first: dict[object, str] = {}
    for name, sample in spec.samples.items():
        # with the parameter that sets each option or value in a file: two samples alike but for
        # which parameter sets one are made alike for no candidate
        set_by = sorted(
            (
                destination.stage,
                destination.option
                if isinstance(destination, StageDestination)
                else f"{destination.file}: {destination.xpath}",
                parameter.name,
            )
            for parameter, destination in spec.destinations
            if isinstance(destination, (StageDestination, FileDestination))
            and name in destination.samples
        )
        stages = (tuple(sample.stages.items()), tuple(set_by))
        if stages in first:
            alike = f"samples {first[stages]} and {name} have identical stages"
            warnings[
                f"{alike}: each is made from seeds of its own, so they measure the same "
                "conditions on other events"
                if seeded(sample)
                else f"{alike}: they read the same files and measure the same events"
            ] = None
        else:
            first[stages] = name
    return tuple(warnings)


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


def pending_settings(spec: ProblemSpec, binding: str) -> dict[str, tuple[type, str | None]]:
    """The settings of ``binding`` that parameters set, each with the type of its parameter's
    values and its unit (:func:`~k4opt.evaluation.check_settings`)."""
    return {
        destination.setting: (_values(parameter), parameter.unit)
        for parameter, destination in spec.destinations
        if isinstance(destination, SettingDestination) and destination.evaluator == binding
    }


def _canonical(settings: Mapping[str, Json]) -> str:
    """``settings`` as text that is the same for equal settings, whatever the key order of any
    nested mapping; a default that is not JSON is written as its ``repr``."""
    return json.dumps(thaw(settings), sort_keys=True, default=repr)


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


def _files_read(entry: EvaluatorSpec, evaluator: type) -> tuple[str, list[str]] | None:
    """The stage whose files ``evaluator`` reads its collections from and the samples ``entry``
    has it read them of, itself or by its roles; ``None`` if it declares no collections."""
    stage = collections_stage(evaluator)
    if stage is None or not declared_collections(evaluator):
        return None
    of_roles = [item.sample for item in entry.reads if item.stage == stage]
    return stage, list(dict.fromkeys([*entry.samples, *of_roles]))


def _unexpected_collections(
    spec: ProblemSpec,
    catalog: Catalog | None,
    evaluators: Sequence[tuple[EvaluatorSpec, type]],
    provided: Collection[TaskId],
) -> tuple[str, ...]:
    """A warning for each collection an evaluator reads from a stage of a sample that its
    executor is not expected to write for the problem's geometry (``catalog``, none without
    one; :func:`~k4opt.execution._stages.expected_collections`), with the closest expected
    name; once per binding, however many of its samples run that stage.

    Only a warning: for ddsim, the prediction comes from the unmodified geometry's readouts, and
    custom sensitive actions can name collections of their own. The stage's output decides.
    """
    if catalog is None:
        return ()
    warnings: dict[str, None] = {}
    for entry, evaluator in evaluators:
        files = _files_read(entry, evaluator)
        if files is None:
            continue
        read, samples = files
        for sample in samples:
            stage = spec.samples[sample].stages.get(read)
            # a supplied file is checked itself, before it is read
            if stage is None or stage_task(read, sample) in provided:
                continue
            expected = expected_collections(read, stage, catalog)
            if expected is None:
                continue
            for role, name in collection_names(evaluator, entry.collections).items():
                if name in expected:
                    continue
                close = difflib.get_close_matches(name, expected, n=1)
                hint = f"; did you mean {close[0]!r}?" if close else "."
                warning = (
                    f"evaluator {entry.binding!r}: {stage.executor} is not expected to write the "
                    f"collection {name!r} ({role}) for {spec.geometry}{hint} The {read}'s output "
                    "decides."
                )
                warnings[warning] = None
    return tuple(warnings)


@dataclass(frozen=True, slots=True)
class _Binding:
    """What holds for every candidate: the implementations bound to the problem, the stages of
    each sample they read and the tasks of a candidate, for each judging the session evaluates
    for (``plans``: the problem's own first, :class:`~k4opt.problem.plan.Judging`): the same
    tasks, but for which of them are required and whether diagnostics run."""

    contexts: Mapping[str, StageContext]  # by sample
    evaluators: tuple[_Bound, ...]  # problem order
    evaluations: tuple[tuple[TaskId, _Bound], ...]  # plan order
    targets: Mapping[str, tuple[str, ...]]  # the pipeline stages tasks read, by sample
    plans: Mapping[Judging, Plan]  # the tasks of a candidate, by judging; ``provided`` given
    # collections the simulation is not expected to write, what is measured or simulated twice
    warnings: tuple[str, ...] = ()
    # the metrics a valid evaluation must carry, by the evaluation that measures them
    demands: Mapping[TaskId, tuple[MetricKey, ...]] = FrozenMap({})
    properties: Mapping[str, Mapping[str, Json]] = FrozenMap({})  # by sample
    # seconds a stage that runs or an evaluation may take unless it sets its own: the problem's
    timeout: float | None = None
    # by judging, the tasks that may reject a candidate before anything of it is created
    rejecting: Mapping[Judging, tuple[TaskId, ...]] = FrozenMap({})
    # each value in a file of a stage that runs that a parameter sets, where the session found it,
    # in problem order
    edits: tuple[Resolved, ...] = ()
    # the files each binding's evaluator reads beyond the stages (its data), by name, resolved
    # once, when the session opened: those it identified
    data: Mapping[str, Mapping[str, Path]] = FrozenMap({})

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
    labels = [o.label for o in judging.criteria.objectives]
    return f"{', '.join(labels)}{'' if judging.diagnostics else ' (no diagnostics)'}"


@contextmanager
def _named(binding: str) -> Iterator[None]:
    """A mistake about the evaluator ``binding``, as an error that names it."""
    try:
        yield
    except EvaluationContractError as exc:
        raise EvaluationContractError(f"evaluator {binding!r}: {exc}") from None


type _Entries = list[tuple[EvaluatorSpec, _Declared]]


def _declarations(
    spec: ProblemSpec, probed: _Entries
) -> tuple[dict[int, Declaration], dict[str, Declaration], dict[TaskId, Declaration]]:
    """What each entry declares (by ``id``): its class's declaration, with the metrics its settings
    add; each binding's, over its entries, which its record holds; and each evaluation's."""
    of_entry: dict[int, Declaration] = {}
    for entry, found in probed:
        with _named(entry.binding):
            of_entry[id(entry)] = Declaration.of(
                found.cls, [with_defaults(found.cls, entry.settings)]
            )
    of_binding = {
        binding: Declaration.of(
            found.cls,
            [with_defaults(found.cls, e.settings) for e, _ in probed if e.binding == binding],
        )
        for binding, found in {entry.binding: found for entry, found in probed}.items()
    }
    of_task = {
        task: of_entry[id(entry)] for task, entry in evaluations(spec.samples, spec.evaluators)
    }
    return of_entry, of_binding, of_task


def _check_entry(spec: ProblemSpec, entry: EvaluatorSpec, evaluator: type) -> None:
    """Check the settings and collections of ``entry``, and the parameters that set its settings,
    against what ``evaluator`` declares: what needs no candidate, before any."""
    # a setting a parameter sets, first, so that a refusal names that parameter
    for parameter, destination in spec.destinations:
        if isinstance(destination, SettingDestination) and destination.evaluator == entry.binding:
            try:
                check_bound(evaluator, destination.setting, _values(parameter), parameter.unit)
            except EvaluationContractError as exc:
                raise EvaluationContractError(
                    f"parameters.{parameter.name}.targets.evaluators.{entry.binding}: setting "
                    f"{destination.setting!r} {exc}"
                ) from None
    with _named(entry.binding):
        check_settings(
            evaluator,
            with_defaults(evaluator, entry.settings),
            pending_settings(spec, entry.binding),
        )
        collection_names(evaluator, entry.collections)


def check_evaluators(
    spec: ProblemSpec,
    implementations: Mapping[str, type[EvaluatorProtocol]],
    criteria: Sequence[Criteria] = (),
) -> dict[str, Declaration]:
    """Check each evaluator of the problem against what its class declares, and that the metrics
    ``criteria`` name are measured, as a session does before its first candidate, but without the
    stages, the geometry and the files of the problem. Returns what each binding declares, with the
    metrics its settings add. Raises :class:`~k4opt.evaluation.EvaluationContractError`."""
    probed = _bind(spec, implementations)
    _, declarations, of_task = _declarations(spec, probed)
    check_entries(spec, declarations, EvaluationContractError)
    for entry, found in probed:
        _check_entry(spec, entry, found.cls)
    check_bindings(spec, declarations, EvaluationContractError, criteria, of_task)
    return declarations


def _bind_problem(
    spec: ProblemSpec,
    implementations: Mapping[str, type[EvaluatorProtocol]],
    provided: Mapping[TaskId, Path] | None = None,
    *,
    root: Path | None = None,
    catalog: Catalog | None = None,
    judgings: Sequence[Judging] = (),
) -> _Binding:
    """Check what does not depend on a candidate, before a file is created or a stage runs.

    ``root`` is the problem's workspace root, against which a relative stage ``file`` is read;
    ``catalog`` the problem's geometry, from which the collections ddsim writes are predicted;
    ``judgings`` what the session evaluates candidates for (a study's levels; a standalone
    evaluation without), whose metrics the implementations must measure.

    Binds ``implementations`` to the problem by what each class declares, without creating any:
    checks the stages of each sample they read (those in ``provided``, the files the caller
    supplies by stage task, are not run), each binding's settings and collections against what its
    implementation declares, and each binding, objective and constraint against what the
    implementations declare (:mod:`k4opt.problem.contract`). What the parameters set is pending in
    both: a stage option, as its executor will check it once a candidate gives it, and a setting,
    which the implementation must declare, of a kind the parameter's values fit. An evaluator that
    declares collections of a stage without an EDM4hep file (the gun's, or a HepMC file) is refused.
    Raises :class:`EvaluationContractError`. Collections the simulation is not expected to write,
    and what is measured or simulated twice, are only warnings."""
    provided = provided or {}
    contexts = {name: StageContext.of(spec, name, root) for name in spec.samples}
    targets = {sample: read_stages(sample, spec.evaluators) for sample in spec.samples}
    probed = _bind(spec, implementations)
    entry_declarations, declarations, task_declarations = _declarations(spec, probed)
    check_entries(spec, declarations, EvaluationContractError)
    bound: list[tuple[EvaluatorSpec, type]] = [(entry, found.cls) for entry, found in probed]
    for sample, context in contexts.items():
        given = {task.name: path for task, path in provided.items() if task.sample == sample}
        check_stages(context, *targets[sample], provided=given)
    for entry, evaluator in bound:
        stage, samples = _files_read(entry, evaluator) or ("", [])
        for sample in samples:
            given = {task.name: path for task, path in provided.items() if task.sample == sample}
            reason = no_edm4hep_file(contexts[sample], stage, given)
            if reason is not None:
                raise EvaluationContractError(
                    f"evaluator {entry.binding!r} reads collections from the {stage!r} stage of "
                    f"{sample}, but {reason}"
                )
        # before any candidate: a check() may depend on it
        _check_entry(spec, entry, evaluator)
    judged = list(dict.fromkeys(judgings or [Judging()]))
    criteria = [j.criteria for j in judged if j.criteria is not None]
    demands = check_bindings(
        spec, declarations, EvaluationContractError, criteria, task_declarations
    )
    warnings = (
        _unused_constants(spec, catalog)
        + _unexpected_collections(spec, catalog, bound, provided)
        + _identical(spec, bound)
    )
    evaluators = tuple(
        _Bound(entry, found, entry_declarations[id(entry)], declarations[entry.binding])
        for entry, found in probed
    )
    of = {id(bound.entry): bound for bound in evaluators}
    planned = tuple(
        (task, of[id(entry)]) for task, entry in evaluations(spec.samples, spec.evaluators)
    )
    plans = {judging: judged_plan(spec, judging, provided) for judging in judged}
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
        sample: replace(
            context,
            sources=FrozenMap(sources.get(sample, {})),
            supplied=frozenset(task.name for task in provided if task.sample == sample),
        )
        for sample, context in contexts.items()
    }
    return _Binding(
        contexts,
        evaluators,
        planned,
        FrozenMap(targets),
        FrozenMap(plans),
        warnings,
        FrozenMap(demands),
        FrozenMap({name: sample.properties for name, sample in spec.samples.items()}),
        None if spec.timeout is None else float(spec.timeout),
        FrozenMap(
            {key: rejecting(each, spec.samples, spec.parameters) for key, each in plans.items()}
        ),
        edits,
        FrozenMap({entry.binding: _evaluator_data(entry, root) for entry in spec.evaluators}),
    )


def named_files(spec: ProblemSpec, root: Path) -> dict[str, Path]:
    """Every file or directory the problem names for its stages and evaluators, whether it is there
    or not, by where it is named, relative paths taken from the workspace ``root``. A path with an
    environment variable that is not set is left out."""
    named: dict[str, Path] = {}
    for sample in spec.samples:
        context = StageContext.of(spec, sample, root)
        for name, stage in context.stages.items():
            for text in stage_paths(stage):
                path = context.path(text, variables=stage.executor == "k4run")
                if "$" not in str(path):
                    named[f"samples.{sample}.{name}: {text}"] = path
    for entry in spec.evaluators:
        for name, value in entry.data.items():
            path = _data_path(value, root)
            if "$" not in str(path):
                named[f"evaluators.{entry.binding}.data.{name}"] = path
    return named


def _data_path(value: str, root: Path | None) -> Path:
    """The path ``value`` of an evaluator's ``data`` stands for now."""
    path = Path(os.path.expandvars(os.path.expanduser(value)))
    return Path(os.path.abspath(path if path.is_absolute() else (root or Path.cwd()) / path))


def _evaluator_data(entry: EvaluatorSpec, root: Path | None) -> FrozenMap[str, Path]:
    """The absolute path of each file or directory the ``data`` of ``entry`` names, by name: a
    relative one from the workspace ``root``, ``~`` and ``$VARIABLE`` expanded as they are now.
    Raises :class:`EvaluationContractError` for one that is not there."""
    found = {}
    for name, value in entry.data.items():
        path = _data_path(value, root)
        if not path.exists():
            raise EvaluationContractError(
                f"evaluators.{entry.binding}.data.{name}: {path} is no file or directory"
            )
        found[name] = path
    return FrozenMap(found)


def _edits(
    spec: ProblemSpec, contexts: Mapping[str, StageContext], runs: Collection[TaskId]
) -> tuple[Resolved, ...]:
    """Where each value in a file of a stage that runs, that a parameter sets, lies
    (:func:`~k4opt.execution._stages.resolve_edits`), in problem order: by destination, then by
    sample in its order. A stage that does not run (given as a file, or supplied) is not
    edited."""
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
            {
                task: Measuring(
                    bound.entry,
                    # units by the binding's declaration, as the record holds it: a metric has
                    # one unit in every evaluation of a binding
                    bound.binding_declaration,
                    binding.demands.get(task, ()),
                )
                for task, bound in binding.evaluations
            }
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
    the evaluator its class declares (its ``name``, version and contract:
    :meth:`~k4opt.evaluation.Declaration.to_dict`), which class (``class``) and the identity of
    its source. Two bindings of one class say the same; two classes that declare the same name
    and version are told apart by their class and source."""
    taken: dict[str, Mapping[str, Json]] = {}
    for bound in binding.evaluators:
        if bound.entry.binding in taken:
            continue
        declaration = bound.binding_declaration
        data = {
            "name": declaration.name,
            **declaration.to_dict(),
            "class": class_name(bound.implementation),
            "source": source_of(bound.implementation),
        }
        frozen = freeze(data, f"evaluator {bound.entry.binding}", RunError)
        assert isinstance(frozen, Mapping)
        taken[bound.entry.binding] = frozen
    return taken
