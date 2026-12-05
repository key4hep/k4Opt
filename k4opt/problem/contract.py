"""What a problem asks of the implementations that measure it, checked one way live and from a
record.

A session checks each binding of the problem against the
:class:`~k4opt.evaluation.Declaration` of the implementation it is given, once
(:func:`check_entries`, :func:`check_bindings`), and each result of an evaluation as it comes
(:func:`check_result`: its measurements, :func:`check_measurements`, and its artifacts,
:func:`check_artifacts`). Reading a record back checks the declarations and results the record
holds with the same functions, without the implementation. Each caller passes its own error
(:class:`~k4opt.evaluation.EvaluationContractError` live, a record error when read back), so a
record holds up only where a live evaluation would have accepted what it says. What only an
instance has (the kinds of its settings, its collections, that each instance declares what the
first did) is checked live alone, and what only a record has (where its files are, how its tasks
ended) when it is read.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence

from k4opt.errors import K4OptError
from k4opt.evaluation import Declaration, Measurement, Status
from k4opt.problem.models import Constraint, Criteria, ProblemSpec, measured
from k4opt.problem.plan import TaskId, evaluator_task, reference_task

type MetricKey = tuple[str, str]
"""A metric as an evaluator declares and measures it: ``(stage, metric)``."""

type Demands = Mapping[TaskId, tuple[MetricKey, ...]]
"""The metrics a valid evaluation must carry, by the evaluation that measures them: those the
criteria it may be judged by name, and those the roles of combined evaluators read."""


def show(metrics: Collection[MetricKey]) -> str:
    return ", ".join(f"{stage}/{metric}" for stage, metric in metrics)


def check_entries(
    spec: ProblemSpec, declarations: Mapping[str, Declaration], error: type[K4OptError]
) -> None:
    """Each binding of the problem (``declarations``: what its class declares, by binding)
    declares the version its entry expects, if it expects one, reads the stage it reads, and is
    given roles exactly if it is a combined evaluator (one that declares roles). Raises
    ``error``."""
    for entry in spec.evaluators:
        declaration = declarations[entry.binding]
        name, version, stage = entry.binding, declaration.version, declaration.stage
        if entry.version is not None and version != entry.version:
            raise error(
                f"evaluator {name!r}: the problem expects version {entry.version!r} of "
                f"{declaration.name}, but its class declares {version!r}"
            )
        if stage != entry.stage:
            if entry.stage is None:
                fix = f"add stage: {stage} to its entry in the problem"
            elif stage is None:
                fix = f"it reads no stage; remove stage: {entry.stage} from its entry"
            else:
                fix = f"it reads {stage!r}, not {entry.stage!r}"
            raise error(f"evaluator {name!r} does not read the stage the problem says: {fix}")
        if entry.roles and not declaration.roles:
            raise error(
                f"evaluator {name!r} declares no roles, so it is no combined evaluator; remove "
                "roles: from its entry"
            )
        if declaration.roles and not entry.roles:
            raise error(
                f"evaluator {name!r} is a combined evaluator with the roles "
                f"{', '.join(declaration.roles)}; say what each reads under roles: in its entry"
            )


def check_bindings(
    spec: ProblemSpec,
    declarations: Mapping[str, Declaration],
    error: type[K4OptError],
    criteria: Sequence[Criteria] = (),
    tasks: Mapping[TaskId, Declaration] | None = None,
) -> dict[TaskId, tuple[MetricKey, ...]]:
    """Each metric that ``criteria`` name (all a candidate may be judged by: a study's at each of
    its levels; none for a standalone evaluation) is one its evaluator measures, if that one
    declares its ``metrics``, and a constraint ``unit`` is the unit it declares for it; otherwise
    the result decides. Each
    combined evaluator gets for its roles what its implementation declares: every role and no
    other, one item unless the role reads ``many``, evaluations where the role reads them (of
    evaluators that declare the metrics and artifacts it reads) and the files of its stage
    otherwise. Returns what a ``valid`` result of each evaluation must carry: the metrics of it
    ``measured`` names, then those the roles read. With ``tasks``, what each evaluation declares
    (an evaluator whose metrics depend on its settings, ``metrics_for``, may declare others for
    each sample), a metric is checked against the evaluation that measures it; otherwise against
    its binding's ``declarations``. Raises ``error``."""
    of = {entry.binding: declarations[entry.binding] for entry in spec.evaluators}

    def declaration_of(binding: str, sample: str | None) -> Declaration:
        task = evaluator_task(binding, sample)
        return tasks[task] if tasks is not None and task in tasks else of[binding]

    refs = measured(criteria)
    for ref in refs:
        metrics = declaration_of(ref.evaluator, ref.sample).metrics
        if metrics is not None and (ref.stage, ref.metric) not in metrics:
            raise error(
                f"evaluator {ref.evaluator!r} does not measure {ref.stage}/{ref.metric}; "
                f"supported: {show(sorted(metrics))}"
            )
    for constraint in dict.fromkeys(c for each in criteria for c in each.constraints):
        metrics = declaration_of(constraint.evaluator, constraint.sample).metrics
        if metrics is None or constraint.unit is None:
            continue
        unit = metrics[(constraint.stage, constraint.metric)]
        if constraint.unit != unit:
            raise error(
                f"constraint on {constraint.label} declares unit {constraint.unit!r} but "
                f"evaluator {constraint.evaluator!r} measures it in {unit!r}"
            )
    demands: dict[TaskId, dict[MetricKey, None]] = {}
    for ref in refs:
        demands.setdefault(evaluator_task(ref.evaluator, ref.sample), {})[
            (ref.stage, ref.metric)
        ] = None
    for entry in spec.evaluators:
        declared = declarations[entry.binding].roles
        if not entry.roles or declared is None:
            continue  # check_entries: roles exactly for a combined evaluator
        where = f"evaluator {entry.binding!r}"
        unknown = [role for role in entry.roles if role not in declared]
        missing = [role for role in declared if role not in entry.roles]
        if unknown or missing:
            raise error(
                f"{where}: its roles are {', '.join(declared)}"
                + (f"; unknown {', '.join(unknown)}" if unknown else "")
                + (f"; missing {', '.join(missing)}" if missing else "")
            )
        for name, role in declared.items():
            items, at = entry.roles[name], f"{where}: role {name!r}"
            if not role.many and len(items) > 1:
                raise error(
                    f"{at} reads one item, but the problem gives {len(items)}: "
                    f"{', '.join(item.label for item in items)}"
                )
            for item in items:
                if role.stage is not None:
                    if item.stage != role.stage:
                        raise error(
                            f"{at} reads the {role.stage} file of a sample, as "
                            f"{{sample: ..., stage: {role.stage}}}; got {item.label}"
                        )
                    continue
                if item.evaluator is None:
                    raise error(
                        f"{at} reads evaluations, as {{sample: ..., evaluator: ...}}; got the "
                        f"stage {item.label}"
                    )
                upstream = declaration_of(item.evaluator, item.sample)
                undeclared = [key for key in role.metrics if key not in (upstream.metrics or {})]
                if undeclared:
                    raise error(
                        f"{at} reads {show(undeclared)} of {item.label}, but {upstream.name} "
                        f"does not declare {'it' if len(undeclared) == 1 else 'them'}"
                    )
                absent = [name for name in role.artifacts if name not in (upstream.artifacts or ())]
                if absent:
                    raise error(
                        f"{at} reads the artifact(s) {', '.join(absent)} of {item.label}, but "
                        f"{upstream.name} does not declare {'it' if len(absent) == 1 else 'them'}"
                    )
                demands.setdefault(reference_task(item), {}).update(dict.fromkeys(role.metrics))
    return {task: tuple(keys) for task, keys in demands.items()}


def check_result(
    spec: ProblemSpec,
    task: TaskId,
    declaration: Declaration,
    demanded: Sequence[MetricKey],
    status: Status,
    measurements: Sequence[Measurement],
    artifacts: Collection[str],
    error: type[K4OptError],
    constraints: Sequence[Constraint] = (),
) -> None:
    """The result of the evaluation ``task``, by the implementation ``declaration`` says,
    returned with ``status``, ``measurements`` and the ``artifacts`` named: its measurements
    (:func:`check_measurements`, with the ``constraints`` it may be judged by) and its artifacts
    (:func:`check_artifacts`). Raises ``error``."""
    check_measurements(spec, task, declaration, demanded, status, measurements, error, constraints)
    check_artifacts(task, declaration, status, artifacts, error)


def check_measurements(
    spec: ProblemSpec,
    task: TaskId,
    declaration: Declaration,
    demanded: Sequence[MetricKey],
    status: Status,
    measurements: Sequence[Measurement],
    error: type[K4OptError],
    constraints: Sequence[Constraint] = (),
) -> None:
    """The measurements the evaluation ``task`` returned with ``status``, by the implementation
    ``declaration`` says: every measurement of a metric it declares carries the declared unit,
    whatever the status (diagnostic values of an ``invalid`` result are recorded too). A
    ``valid`` one carries every metric ``demanded`` of it (:func:`check_bindings`: those the
    criteria name and those the roles read), a constraint's metric in the unit it declares. What a
    study's JSON form, which names no artifact, is checked with as well. Raises ``error``."""
    declared = declaration.metrics
    if declared is not None:
        for m in measurements:
            unit = declared.get((m.stage, m.metric))
            if (m.stage, m.metric) in declared and m.unit != unit:
                raise error(
                    f"measurement {m.stage}/{m.metric} has unit {m.unit!r} but evaluator "
                    f"{declaration.name!r} declares {unit!r}"
                )
    if status is not Status.VALID:
        return
    measured = {(m.stage, m.metric): m for m in measurements}
    missing = [key for key in dict.fromkeys(demanded) if key not in measured]
    if missing:
        raise error(
            f"evaluator {task.label!r} returned a valid result without required metric(s): "
            f"{show(missing)}"
        )
    for constraint in constraints:
        if constraint.ref.invocation != task.label:
            continue
        unit = measured[(constraint.stage, constraint.metric)].unit
        if constraint.unit is not None and unit != constraint.unit:
            raise error(
                f"constraint on {constraint.label} declares unit {constraint.unit!r} but the "
                f"measurement has unit {unit!r}"
            )


def check_artifacts(
    task: TaskId,
    declaration: Declaration,
    status: Status,
    artifacts: Collection[str],
    error: type[K4OptError],
) -> None:
    """The artifacts the evaluation ``task`` returned with ``status``, by name: none that
    ``declaration`` does not declare, and for a ``valid`` one every one it declares. Raises
    ``error``."""
    names = declaration.artifacts
    if names is not None:
        where = f"evaluator {task.label!r}"
        unknown = [name for name in artifacts if name not in names]
        if unknown:
            raise error(
                f"{where} returned the artifact(s) {', '.join(unknown)}, which it does not "
                f"declare; it declares {', '.join(names) or 'none'}"
            )
        lacking = [name for name in names if name not in artifacts]
        if lacking and status is Status.VALID:
            raise error(
                f"{where} returned a valid result without its declared artifact(s) "
                f"{', '.join(lacking)}"
            )
