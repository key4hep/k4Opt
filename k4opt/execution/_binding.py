"""Internal: the evaluator implementations bound to a problem, once per session.

:func:`_bind_problem` checks what does not depend on a candidate: it binds the given evaluator
classes to the problem's ``evaluators`` by what each declares, read without creating it or running
its code, and checks the stage each reads, their settings and collections, each sample's pipeline
stages and that each objective and constraint names a metric its evaluator measures
(:class:`_Binding`). Each candidate is then prepared from that by
:mod:`k4opt.execution._preflight`. :func:`_context` is what every task of the session needs
wherever it runs, and :func:`_implementations` what a record says of each implementation.

An entry of ``evaluators`` is a binding of an implementation, an evaluator class, identified by its
binding name: tasks, records, run directories and metric references use it, with the sample for an
evaluation of one (``gamma/calo.photon``). One implementation may be bound several times, with other
settings. A combined evaluator is bound to the candidate and reads what the problem names for its
inputs: other evaluations, or the stage files of samples; it runs only once all of them succeeded
(``valid``), and every ``valid`` result it reads carries the metrics its inputs declare. An
implementation is bound to its entries once, by what its class declares; each evaluation of each
candidate gets a new instance of it, created where the evaluation runs, so no state of an instance
reaches another sample, binding or candidate.
"""

from __future__ import annotations

import difflib
import json
import os
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from pathlib import Path

from k4opt.errors import ConfigError
from k4opt.evaluation import (
    Declaration,
    Description,
    DescriptionError,
    EvaluationContractError,
    Evaluator,
    EvaluatorLoadError,
    Events,
    Scalar,
    check_bound,
    collection_names,
    declared_inputs,
    declared_settings,
    description_of,
    given_settings,
    load_evaluator,
)
from k4opt.event_files import EventFile, EventFilesError, listed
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
from k4opt.problem.contract import check_bindings, check_entries
from k4opt.problem.models import (
    Criteria,
    Domain,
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
from k4opt.usercode import class_name, source_of
from k4opt.workspace import check_belongs, check_reference
from k4opt.xrootd import is_url

type Implementations = Mapping[str, type[Evaluator]]
"""Classes given for bindings that name no ``implementation``, by binding."""


def implementations_of(
    spec: ProblemSpec, root: Path, given: Implementations | None = None
) -> dict[str, type[Evaluator]]:
    """The class of each binding of the problem, by binding in problem order: the one its entry
    names (``implementation:``), loaded by :func:`~k4opt.evaluation.load_evaluator` (a ``FILE.py``
    of the workspace of ``root``, which it must belong to, or an importable module), or the one
    ``given`` for it. A class given for a binding that names its own, or for none of the
    problem's, is refused: nothing is substituted for what the problem says measures it. Raises
    :class:`EvaluationContractError`."""
    given = given or {}
    named: dict[str, str] = {}
    for entry in spec.evaluators:
        if entry.implementation is not None:
            named[entry.binding] = entry.implementation
    bindings = spec.bindings
    for binding in given:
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
    missing = [binding for binding in bindings if binding not in named and binding not in given]
    if missing:
        raise EvaluationContractError(
            f"no evaluator given for {', '.join(map(repr, missing))}: its entry names no "
            "implementation, so give its class (k4opt evaluate --evaluator BINDING=FILE.py:Class)"
        )
    loaded: dict[str, type[Evaluator]] = {}
    for binding in bindings:
        if binding in given:
            loaded[binding] = given[binding]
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
    spec: ProblemSpec,
    implementations: Mapping[str, type[Evaluator]],
    root: Path | None = None,
    is_run: bool = True,
) -> tuple[_Bound, ...]:
    """Resolve each binding of the problem, in problem order, against what its class declares: what
    needs no candidate. A class that is no evaluator class or declares anything but plain data, and
    an entry that does not fit it, is an :class:`EvaluationContractError`. Nothing is created. The
    files its settings name are taken from the workspace ``root``; to run, they must be there."""
    found = {cls: _declared(cls) for cls in dict.fromkeys(implementations.values())}
    declared = {binding: found[implementations[binding]] for binding in spec.bindings}
    check_entries(
        spec, {name: each.declaration for name, each in declared.items()}, EvaluationContractError
    )
    return tuple(
        _bound(spec, entry, declared[entry.binding], root, is_run) for entry in spec.evaluators
    )


def _bound(
    spec: ProblemSpec, entry: EvaluatorSpec, declared: _Declared, root: Path | None, is_run: bool
) -> _Bound:
    cls = declared.cls
    # a setting a parameter sets, first, so that a refusal names that parameter
    for parameter, destination in spec.destinations:
        if isinstance(destination, SettingDestination) and destination.evaluator == entry.binding:
            try:
                check_bound(cls, destination.setting, _values(parameter), parameter.unit)
            except EvaluationContractError as exc:
                raise EvaluationContractError(
                    f"parameters.{parameter.name}.targets.evaluators.{entry.binding}: {exc}"
                ) from None
    with _named(entry.binding):
        varied = _set_by(spec, entry.binding)
        settings = given_settings(cls, entry.settings, varied)
        files = FrozenMap(_paths(cls, entry, root))
        if is_run:
            _check_there(entry, files)
        return _Bound(
            entry,
            declared,
            Declaration.of(cls, {**settings, **files}, varied),
            FrozenMap(collection_names(cls, entry.collections)),
            files,
        )


def _identical(spec: ProblemSpec, evaluators: Sequence[_Bound]) -> tuple[str, ...]:
    """A warning for each binding that binds an implementation as an earlier one does on the same
    sample, or on the candidate: with the same settings (their defaults filled in), collections
    and roles, it measures the same twice. And one for each sample whose stages are those of an
    earlier one: it reads the same files, or simulates with the same seeds
    (:func:`~k4opt.problem.statistics.stage_seed`)."""
    keys = {
        bound.entry.binding: (
            bound.implementation,
            # with the parameters that set its settings: each sets them anew for a candidate
            _canonical(
                {
                    **given_settings(bound.implementation, bound.entry.settings, varied),
                    **varied,
                }
            ),
            _canonical(bound.collections),
            _canonical(
                {role: tuple(i.label for i in items) for role, items in bound.entry.roles.items()}
            ),
        )
        for bound in evaluators
        for varied in [_set_by(spec, bound.entry.binding)]
    }
    names = {bound.entry.binding: class_name(bound.implementation) for bound in evaluators}
    seen: dict[tuple[str | None, tuple[object, str, str, str]], str] = {}
    warnings: dict[str, None] = {}
    for task, entry in evaluations(spec.samples, spec.evaluators):
        key = (task.sample, keys[entry.binding])
        if key not in seen:
            seen[key] = entry.binding
            continue
        where = "" if task.sample is None else f" on {task.sample}"
        warning = (
            f"evaluators {seen[key]!r} and {entry.binding!r} bind {names[entry.binding]} with "
            f"the same settings and {'inputs' if entry.roles else 'collections'}{where}; each is "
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
            warnings[
                f"samples {first[stages]} and {name} have identical stages: they measure the same "
                "events, not independent ones"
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


def check_study_values(
    spec: ProblemSpec,
    evaluators: Sequence[_Bound],
    domains: Mapping[str, Domain],
    held: Mapping[str, Scalar],
) -> None:
    """Raise :class:`EvaluationContractError` if a study gives a setting a value it does not take,
    such as one beyond its limits: one of the ``domains`` it searches, or the value of a parameter
    it does not search, in ``held`` (by parameter). Found before anything runs, not at the first
    candidate that gets there."""
    of = {bound.entry.binding: bound for bound in evaluators}
    for parameter, destination in spec.destinations:
        if not isinstance(destination, SettingDestination):
            continue
        name, unit = parameter.name, parameter.unit
        setting = declared_settings(of[destination.evaluator].implementation)[destination.setting]
        tried: Iterable[Json]
        if (domain := domains.get(name)) is None:
            tried = [held[name]] if name in held else []
        elif setting.choices and domain.range is not None:  # integers: each one between them, too
            low, high = domain.range
            tried = range(int(low), int(high) + 1)  # ends at the first that is no choice
        else:
            tried = domain.edges
        for value in tried:
            try:
                setting.read(value if unit is None else {"value": value, "unit": unit}, "settings")
            except EvaluationContractError as exc:
                does = "keeps it at" if domain is None else "tries"
                raise EvaluationContractError(
                    f"parameters.{name}: the study {does} {value}"
                    f"{'' if unit is None else f' {unit}'}, but of evaluator "
                    f"{destination.evaluator!r} {exc}"
                ) from None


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


def _files_read(bound: _Bound) -> Iterator[tuple[str, list[str], dict[str, str]]]:
    """For each input of ``bound`` that reads collections of events: the stage whose files it reads,
    the samples it reads them of, and the collections, by the name the evaluator gives each."""
    for name, each in declared_inputs(bound.implementation).items():
        if isinstance(each, Events) and each.collections:
            items = bound.entry.roles.get(name, ())
            samples = bound.entry.samples or [item.sample for item in items if item.sample]
            read = {collection: bound.collections[collection] for collection in each.collections}
            yield each.stage, list(dict.fromkeys(samples)), read


def _unexpected_collections(
    spec: ProblemSpec,
    catalog: Catalog | None,
    evaluators: Sequence[_Bound],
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
    for bound in evaluators:
        for read, samples, collections in _files_read(bound):
            for sample in samples:
                stage = spec.samples[sample].stages.get(read)
                # a supplied file is checked itself, before it is read
                if stage is None or stage_task(read, sample) in provided:
                    continue
                expected = expected_collections(read, stage, catalog)
                if expected is None:
                    continue
                for role, name in collections.items():
                    if name in expected:
                        continue
                    close = difflib.get_close_matches(name, expected, n=1)
                    hint = f"; did you mean {close[0]!r}?" if close else "."
                    warning = (
                        f"evaluator {bound.entry.binding!r}: {stage.executor} is not expected to "
                        f"write the collection {name!r} ({role}) for {spec.geometry}{hint} The "
                        f"{read}'s output decides."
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
    properties: Mapping[str, Mapping[str, Json]] = FrozenMap({})  # by sample
    # seconds a stage that runs or an evaluation may take unless it sets its own: the problem's
    timeout: float | None = None
    # by judging, the tasks that may reject a candidate before anything of it is created
    rejecting: Mapping[Judging, tuple[TaskId, ...]] = FrozenMap({})
    # each value in a file of a stage that runs that a parameter sets, where the session found it,
    # in problem order
    edits: tuple[Resolved, ...] = ()
    # the files the settings of each binding's evaluator name, by setting, resolved once, when the
    # session opened: those it identified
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
    return f"{', '.join(labels)}{'' if judging.diagnostics else ' (without the others)'}"


@contextmanager
def _named(binding: str) -> Iterator[None]:
    """A mistake about the evaluator ``binding``, as an error that names it."""
    try:
        yield
    except EvaluationContractError as exc:
        raise EvaluationContractError(f"evaluator {binding!r}: {exc}") from None


def check_evaluators(
    spec: ProblemSpec,
    implementations: Mapping[str, type[Evaluator]],
    criteria: Sequence[Criteria] = (),
    domains: Mapping[str, Domain] = FrozenMap({}),
    held: Mapping[str, Scalar] = FrozenMap({}),
    root: Path | None = None,
) -> dict[str, Declaration]:
    """Check each evaluator of the problem against what its class declares, that the metrics
    ``criteria`` name are measured and that the settings take the values of a study
    (:func:`check_study_values`), as a session does before its first candidate, but without the
    stages, the geometry and the files of the problem, which may be elsewhere (a setting names one
    from ``root``). Returns what each binding declares, with the metrics its settings add. Raises
    :class:`~k4opt.evaluation.EvaluationContractError`."""
    bound = _bind(spec, implementations, root, is_run=False)
    declarations = {each.entry.binding: each.declaration for each in bound}
    check_bindings(spec, declarations, EvaluationContractError, criteria)
    check_study_values(spec, bound, domains, held)
    return declarations


def _bind_problem(
    spec: ProblemSpec,
    implementations: Mapping[str, type[Evaluator]],
    provided: Mapping[TaskId, Path] | None = None,
    *,
    root: Path | None = None,
    catalog: Catalog | None = None,
    judgings: Sequence[Judging] = (),
    event_files: Mapping[str, Sequence[EventFile]] | None = None,
) -> _Binding:
    """Check what does not depend on a candidate, before a file is created or a stage runs.

    ``root`` is the problem's workspace root, against which a relative stage ``file`` is read;
    ``catalog`` the problem's geometry, from which the collections ddsim writes are predicted;
    ``judgings`` what the session evaluates candidates for (a study's levels; a standalone
    evaluation without), whose metrics the implementations must measure; ``event_files`` the files
    that hold the events of a sample read from files, by sample.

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
    found = event_files or {}
    contexts = {
        name: replace(StageContext.of(spec, name, root), event_files=tuple(found.get(name, ())))
        for name in spec.samples
    }
    targets = {sample: read_stages(sample, spec.evaluators) for sample in spec.samples}
    evaluators = _bind(spec, implementations, root)
    of = {bound.entry.binding: bound for bound in evaluators}
    for sample, context in contexts.items():
        given = {task.name: path for task, path in provided.items() if task.sample == sample}
        check_stages(context, *targets[sample], provided=given)
    for bound in evaluators:
        for stage, samples, _ in _files_read(bound):
            for sample in samples:
                given = {
                    task.name: path for task, path in provided.items() if task.sample == sample
                }
                reason = no_edm4hep_file(contexts[sample], stage, given)
                if reason is not None:
                    raise EvaluationContractError(
                        f"evaluator {bound.entry.binding!r} reads collections from the {stage!r} "
                        f"stage of {sample}, but {reason}"
                    )
    judged = list(dict.fromkeys(judgings or [Judging()]))
    criteria = [j.criteria for j in judged if j.criteria is not None]
    check_bindings(
        spec,
        {name: bound.declaration for name, bound in of.items()},
        EvaluationContractError,
        criteria,
    )
    warnings = (
        _unused_constants(spec, catalog)
        + _unexpected_collections(spec, catalog, evaluators, provided)
        + _identical(spec, evaluators)
        + _misdescribed(evaluators)
    )
    planned = tuple(
        (task, of[entry.binding]) for task, entry in evaluations(spec.samples, spec.evaluators)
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
        FrozenMap({name: sample.properties for name, sample in spec.samples.items()}),
        None if spec.timeout is None else float(spec.timeout),
        FrozenMap(
            {key: rejecting(each, spec.samples, spec.parameters) for key, each in plans.items()}
        ),
        edits,
        FrozenMap({bound.entry.binding: bound.files for bound in evaluators}),
    )


def named_files(spec: ProblemSpec, root: Path) -> list[tuple[str, Path]]:
    """Every file or directory the problem names for its stages, whether it is there or not, each
    after where it is named, relative paths taken from the workspace ``root``. A pattern stands for
    the files of the workspace that match it, and for itself if none does or it is of files
    elsewhere, which are not looked for. The URL of a file of a server is left out, as is a path
    with an environment variable that is not set."""
    named: list[tuple[str, Path]] = []
    for sample in spec.samples:
        context = StageContext.of(spec, sample, root)
        for name, stage in context.stages.items():
            for text in stage_paths(stage):
                if is_url(text) and stage.is_source:
                    continue
                path = context.path(text, variables=stage.executor == "k4run")
                if "$" in str(path):
                    continue
                paths = [path]
                if stage.is_source and Path(os.path.abspath(path)).is_relative_to(root):
                    with suppress(EventFilesError):
                        paths = [Path(file) for file in listed([text], context.path)]
                named += [(f"samples.{sample}.{name}: {text}", path) for path in paths]
    return named


def named_by_settings(
    spec: ProblemSpec, implementations: Mapping[str, type[Evaluator]], root: Path
) -> dict[str, Path]:
    """As :func:`named_files`, the files that the settings of the evaluators name."""
    named = {}
    for entry in spec.evaluators:
        for name, path in _paths(implementations[entry.binding], entry, root).items():
            if "$" not in str(path):
                named[f"evaluators.{entry.binding}.settings.{name}"] = path
    return named


def _paths(cls: type[Evaluator], entry: EvaluatorSpec, root: Path | None) -> dict[str, Path]:
    """The absolute path that each setting of ``entry`` that is a file stands for now, its default
    included: a relative one from the workspace ``root``, ``~`` and ``$VARIABLE`` expanded."""
    found = {}
    for name, spec in declared_settings(cls).items():
        value = entry.settings.get(name, spec.default)
        if not spec.is_file or value is None:
            continue
        if (why := check_reference(str(value), external=True)) is not None:
            raise EvaluationContractError(f"evaluators.{entry.binding}.settings.{name} {why}")
        path = Path(os.path.expandvars(os.path.expanduser(str(value))))
        found[name] = Path(os.path.abspath((root or Path.cwd()) / path))
    return found


def _check_there(entry: EvaluatorSpec, files: Mapping[str, Path]) -> None:
    for name, path in files.items():
        if not path.exists():
            raise EvaluationContractError(
                f"evaluators.{entry.binding}.settings.{name}: {path} is no file or directory"
            )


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


def _described(cls: type[Evaluator]) -> tuple[Description | None, list[str]]:
    """The words of ``cls`` (:mod:`k4opt.evaluation.description`) and what is wrong with them:
    they are for readers, so a mistake there stops nothing."""
    try:
        words = description_of(cls)
        return words, [] if words is None else words.mistakes(cls)
    except DescriptionError as exc:
        return None, [str(exc)]


def _misdescribed(evaluators: Iterable[_Bound]) -> tuple[str, ...]:
    classes = dict.fromkeys(bound.implementation for bound in evaluators)
    return tuple(mistake for cls in classes for mistake in _described(cls)[1])


def _implementations(binding: _Binding) -> dict[str, Mapping[str, Json]]:
    """What a record says of the implementation of each binding, by binding in problem order:
    what its class declares (:meth:`~k4opt.evaluation.Declaration.to_dict`), what it is in words
    (``description``), which class (``class``) and the identity of its source. Two bindings of one
    class say the same."""
    taken: dict[str, Mapping[str, Json]] = {}
    for bound in binding.evaluators:
        declaration = bound.declaration
        words = _described(bound.implementation)[0]
        metrics = declaration.metrics or {}
        data = {
            **declaration.to_dict(),
            "description": None
            if words is None
            else {
                "title": words.title,
                "summary": words.summary,
                "metrics": {n: said for n in metrics if (said := words.of("metrics", n))},
                "diagnostics": dict(words.said.get("diagnostics", {})),  # any trial has its own
            },
            "class": class_name(bound.implementation),
            "source": source_of(bound.implementation),
        }
        frozen = freeze(data, f"evaluator {bound.entry.binding}", RunError)
        assert isinstance(frozen, Mapping)
        taken[bound.entry.binding] = frozen
    return taken
