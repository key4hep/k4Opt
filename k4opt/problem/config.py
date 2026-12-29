"""Loading and validation of the problem YAML document (``k4opt.problem/v1alpha1``).

A problem file is composed first (``!include``, ``!join``: :func:`k4opt.yamlio.compose`) in its
workspace (:mod:`k4opt.workspace`), whose root every relative path of the problem is relative to;
the composed document is validated as one, and an error names the file a value came from.

:func:`parse_problem` makes the checks that need no Key4hep, in two phases: each section on its
own (shape, types, ranges, syntactic duplicates), then across sections: where each parameter
sends its value, the executors and options of each sample's stages (its own, or the shared
``stages`` it takes or completes) given the options parameters set, and whether the stages fit
together and fit the evaluators that measure the sample. :func:`load_problem` adds the
resolution of the geometry destinations; that an evaluator or metric is defined, or that the
bounds are physically sensible, is deliberately not decided. See
https://key4hep.github.io/k4Opt/reference/problem/."""

from __future__ import annotations

import math
import os
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, cast

from k4opt import ddsim, event_files, k4run
from k4opt.errors import ConfigError
from k4opt.evaluation import OUTPUT_NAME
from k4opt.geometry import (
    AmbiguousTargetError,
    Catalog,
    GeometryError,
    GeometrySource,
    Override,
    TargetError,
)
from k4opt.geometry import Parameter as GeometryParameter
from k4opt.geometry.dimensions import described, read_in
from k4opt.problem._evaluators import _evaluators
from k4opt.problem._fields import (
    _choice,
    _fail,
    _mapping,
    _number,
    _optional_text,
    _seconds,
    _sequence,
    _show,
    _text,
    _title,
)
from k4opt.problem._parameters import _destinations, _parameters
from k4opt.problem._samples import _check_options, _check_pipeline, _samples, _shared_stages
from k4opt.problem.candidate import EXPRESSION_UNITS, expression
from k4opt.problem.errors import ProblemConfigError
from k4opt.problem.models import (
    SCHEMA_VERSION,
    Constraint,
    Criteria,
    Direction,
    GeometryChange,
    MetricRef,
    Number,
    Objective,
    Parameter,
    ProblemSpec,
    ResolvedProblem,
    Sample,
    canonical_reference,
)
from k4opt.workspace import check_reference, find_root
from k4opt.xrootd import is_url
from k4opt.yamlio import Composed, compose

_TOP_KEYS = (
    "schema_version",
    "name",
    "timeout",
    "geometry",
    "parameters",
    "stages",
    "samples",
    "evaluators",
)
_REQUIRED_TOP = (
    "schema_version",
    "geometry",
    "parameters",
    "evaluators",
)
_DIRECTIONS = ("minimize", "maximize")
_SCHEMA_FAMILY = "k4opt.problem/"


def load_problem(
    path: str | os.PathLike[str], root: str | os.PathLike[str] | None = None
) -> ProblemSpec:
    """Read the UTF-8 YAML file ``path``, validate it and resolve its geometry destinations.

    The file is composed in the workspace of ``root``, found from the file when not given
    (:func:`k4opt.workspace.find_root`). The geometry is located in the active k4geo tree
    (``$K4GEO`` for a relative path) and discovered once; every ``geometry`` destination of a
    parameter must then select exactly one attribute of it, and no two the same. Raises
    :class:`ProblemConfigError` for an invalid document or an unresolvable target and
    :class:`~k4opt.geometry.GeometryError` when the geometry itself cannot be located or read."""
    return resolve_problem(path, root).spec


def resolve_problem(
    path: str | os.PathLike[str], root: str | os.PathLike[str] | None = None
) -> ResolvedProblem:
    """:func:`load_problem`, keeping what it resolved: the workspace root, the files the problem
    was composed of, the discovered geometry and the attribute each parameter sets."""
    problem_path = Path(path).expanduser()
    base = find_root(problem_path) if root is None else Path(root)
    spec, composed = _read(problem_path, base)
    return _resolve_geometry(spec, problem_path, base, composed)


def read_problem(
    path: str | os.PathLike[str], root: str | os.PathLike[str] | None = None
) -> ProblemSpec:
    """Read the UTF-8 YAML file ``path`` and validate it, as :func:`parse_problem` does: no
    geometry is read, so no Key4hep is needed, and a geometry destination that does not resolve
    is not noticed. Composed in the workspace of ``root``, found from the file when not given.
    Raises :class:`ProblemConfigError` for an invalid document."""
    problem_path = Path(path).expanduser()
    return _read(problem_path, find_root(problem_path) if root is None else Path(root))[0]


def _read(path: Path, root: Path) -> tuple[ProblemSpec, Composed]:
    """The problem of the file ``path``, composed in the workspace of ``root``, and the document it
    was composed to; an error names the file a value comes from."""
    if not path.is_file():
        raise ProblemConfigError(f"{path}: problem file not found")
    try:
        composed = compose(path, root)
    except ConfigError as exc:
        raise ProblemConfigError(str(exc)) from None
    return _parsed(composed, path, root), composed


def _parsed(composed: Composed, path: Path, root: Path) -> ProblemSpec:
    try:
        return _parse(composed.data, path, root)
    except ProblemConfigError as exc:
        raise ProblemConfigError(f"{path}: {exc}{composed.located(exc.path)}") from exc
    except RecursionError as exc:
        raise ProblemConfigError(f"{path}: document is nested too deeply") from exc


def parse_problem(data: object, *, source: str | os.PathLike[str] | None = None) -> ProblemSpec:
    """Validate an already-decoded document; no file system or Key4hep is needed.

    ``source`` only adds context to error messages and supplies the default ``name``
    (the file stem) when the document has none. No class is looked at, so the document must
    say which stage each evaluator reads (``stage:``), as one of ``ProblemSpec.to_dict()`` does.
    """
    try:
        return _parse(data, None if source is None else Path(source))
    except ProblemConfigError as exc:
        if source is None:
            raise
        raise ProblemConfigError(f"{source}: {exc}") from exc
    except RecursionError as exc:
        where = "" if source is None else f"{source}: "
        raise ProblemConfigError(f"{where}document is nested too deeply") from exc


def _resolve_geometry(
    spec: ProblemSpec, problem_path: Path, root: Path, composed: Composed
) -> ResolvedProblem:
    """``spec`` with its geometry discovered once, every value it writes there and every
    geometry destination resolved, each to an attribute of its own: an attribute is either fixed
    for every candidate or set by one parameter."""
    source = GeometrySource(spec.geometry)
    catalog = source.discover()
    fixed: dict[tuple[str, str, str], str] = {}  # each attribute: where the problem writes it
    set_targets: list[GeometryParameter] = []
    for reference in spec.geometry_values:
        place = spec.geometry_place(reference)
        located = composed.located(f"{place}.{reference}")
        where = f"{problem_path}: {place}: {reference!r}{located}"
        target = _lookup(catalog, source, canonical_reference(reference), where)
        attribute = (target.file, target.locator, target.attribute)
        if attribute in fixed:
            raise ProblemConfigError(
                f"{where} selects attribute {target.attribute!r} of {target.locator} in "
                f"{target.file}, which {fixed[attribute]} sets already; "
                "keep one of them"
            )
        fixed[attribute] = f"{place} {reference!r}"
        _check_unit(catalog, target, [spec.geometry_values[reference]], None, where)
        set_targets.append(target)
    owner: dict[tuple[str, str, str], str] = {}  # each attribute: the parameter that sets it
    targets: list[GeometryParameter] = []
    for parameter, destination in spec.geometry_destinations:
        reference = destination.canonical_target
        where = f"{problem_path}: parameters.{parameter.name}.targets.geometry: {reference!r}"
        target = _lookup(catalog, source, reference, where)
        attribute = (target.file, target.locator, target.attribute)
        if attribute in fixed:
            raise ProblemConfigError(
                f"{where} selects attribute {target.attribute!r} of {target.locator} in "
                f"{target.file}, which {fixed[attribute]} writes for every candidate: an "
                "attribute is either written for every candidate or varied by a parameter; "
                "remove it from one of them"
            )
        if attribute in owner:
            by = owner[attribute]
            whom = "this parameter" if by == parameter.name else f"parameters.{by}"
            raise ProblemConfigError(
                f"{where} selects attribute {target.attribute!r} of {target.locator} in "
                f"{target.file}, which {whom} sets already"
            )
        owner[attribute] = parameter.name
        choices = parameter.choices if parameter.kind == "categorical" else (1.0,)
        written = [expression(value, parameter.unit) for value in choices or ()]
        _check_unit(catalog, target, written, parameter, where)
        targets.append(target)
    defaults, unsettled = _defaults(spec, tuple(targets), problem_path)
    return ResolvedProblem(
        spec,
        problem_path.absolute(),
        root,
        source,
        catalog,
        tuple(targets),
        composed.sources,
        defaults,
        unsettled,
        tuple(set_targets),
    )


def _check_unit(
    catalog: Catalog,
    target: GeometryParameter,
    written: Sequence[str],
    parameter: Parameter | None,
    where: str,
) -> None:
    """Raise :class:`ProblemConfigError` if one of the expressions ``written`` at ``target`` is no
    quantity of the kind the geometry holds there: a number without a unit for ``5.1*mm``, which
    DD4hep would read as cm, or an energy for a length. ``parameter`` is the one that writes them,
    ``None`` for what the problem writes for every candidate."""
    held = catalog.dimension(target.value)
    if not held:  # not known, or a number, which may stand for anything
        return
    for text in written:
        dimension = catalog.dimension(text)
        if dimension is None or dimension == held or not text.strip("+-0. "):  # 0 is 0 in any unit
            continue
        named = [*re.findall(r"[A-Za-z]+", target.value), "mm", "GeV", "deg", "ns", "tesla"]
        alike = (u for u in named if u in EXPRESSION_UNITS and catalog.dimension(u) == held)
        unit = next(alike, None)
        own = parameter is not None and parameter.kind != "categorical"  # its unit is its own
        whose = "the parameter" if own else repr(text)
        if not dimension:
            what = f"{whose} has no unit, so DD4hep would read it in {read_in(held)}"
        else:
            what = f"{whose} is {described(dimension)}"
        if unit is None:  # an area, say
            fix = "; use a categorical parameter, with the unit in each choice" if own else ""
        elif own:
            fix = f"; give the parameter one, e.g. unit: {unit}"
        else:
            fix = f"; write e.g. '5*{unit}'"
        raise ProblemConfigError(
            f"{where} is {target.value!r} in {target.file}, {described(held)}, but {what}" + fix
        )


def _lookup(
    catalog: Catalog, source: GeometrySource, reference: str, where: str
) -> GeometryParameter:
    """The one attribute of the geometry ``reference`` selects; ``where`` begins an error."""
    try:
        return catalog.lookup(reference)
    except AmbiguousTargetError as exc:
        listing = "\n".join(f"  - {c.file}:{c.line} (value {c.value!r})" for c in exc.candidates)
        raise ProblemConfigError(
            f"{where} matches {len(exc.candidates)} attributes in different files and "
            "cannot currently be selected unambiguously from the problem "
            f"specification:\n{listing}"
        ) from exc
    except TargetError as exc:
        raise ProblemConfigError(f"{where} cannot be resolved in {source.compact}: {exc}") from exc


# a number, then its unit if any: what a geometry holds of a parameter with default: geometry
_GEOMETRY_VALUE = re.compile(
    r"\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)\s*(?:\*\s*([A-Za-z]+))?\s*"
)


def _geometry_value(parameter: Parameter, target: GeometryParameter) -> Number | str:
    """The number the geometry holds at ``target`` for ``parameter``, in its unit; or why it holds
    none (text): an expression, another unit, no integer of an integer parameter, or a number no
    double holds (``1e999``)."""
    match = _GEOMETRY_VALUE.fullmatch(target.value)
    at = f"{target.target} is {target.value!r} in {target.file}"
    if match is None or match.group(2) != parameter.unit:
        unit = f"in {parameter.unit}" if parameter.unit else "without a unit"
        return f"{at}, which is no number {unit}"
    text = match.group(1)
    if parameter.kind == "integer":
        if not re.fullmatch(r"[+-]?[0-9]+", text):
            return f"{at}, no integer"
        return int(text)
    number = float(text)
    if not math.isfinite(number):
        return f"{at}, which no double holds"
    return number


def _defaults(
    spec: ProblemSpec, targets: tuple[GeometryParameter, ...], problem_path: Path
) -> tuple[dict[str, str | bool | Number], dict[str, str]]:
    """The reference value of each parameter that has one, in problem order: its ``default``, or
    for ``default: geometry`` the value the geometry holds at every geometry destination of the
    parameter, which must be one number in the parameter's unit (``5.1*mm``) at all of them, so
    that its default writes back the geometry as it is; and, apart, why the geometry gives no such
    value for a parameter whose default is the geometry's (an expression or another unit is not
    converted, attributes that differ are not chosen between), which is said only where that
    default is needed: a candidate or a study that gives the parameter a value of its own needs
    none."""
    held: dict[str, list[GeometryParameter]] = {}
    for (parameter, _), target in zip(spec.geometry_destinations, targets, strict=True):
        held.setdefault(parameter.name, []).append(target)
    found: dict[str, str | bool | Number] = {}
    unsettled: dict[str, str] = {}
    for parameter in spec.parameters:
        if not parameter.geometry_default:
            if parameter.default is not None:
                found[parameter.name] = parameter.default
            continue
        where = f"{problem_path}: parameters.{parameter.name}.default: geometry"
        values = [_geometry_value(parameter, target) for target in held[parameter.name]]
        why = next((value for value in values if isinstance(value, str)), None)
        if why is not None:
            unsettled[parameter.name] = f"{where}: {why}; give the default as a number"
        elif any(value != values[0] for value in values[1:]):
            shown = ", ".join(
                f"{target.target} = {target.value!r}" for target in held[parameter.name]
            )
            unsettled[parameter.name] = (
                f"{where}: the geometry holds different values where the parameter sets it "
                f"({shown}), and no one of them is its reference; give the default as a number"
            )
        else:
            found[parameter.name] = values[0]
    return found, unsettled


# --- sections --------------------------------------------------------------------------


def _parse(data: object, source: Path | None, root: Path | None = None) -> ProblemSpec:
    if isinstance(data, Mapping) and "schema_version" in data:
        _check_version(data["schema_version"])  # before anything else: other keys may differ
    top = _mapping(data, "", _TOP_KEYS, _REQUIRED_TOP)

    name = _optional_text(top, "name", "")
    if name is None and source is not None:
        name = source.stem
    geometry = _geometry(top["geometry"])
    # each section on its own first, then the parameters' destinations against the samples and
    # evaluators, and the stages' options with what the parameters set
    declared = _parameters(top["parameters"])
    shared = _shared_stages(top["stages"]) if "stages" in top else {}
    if "samples" in top:
        samples, places, written = _samples(top["samples"], shared)
    elif shared:
        raise _fail("stages", "there are no samples to take these stages; add samples:")
    else:
        samples, places, written = {}, {}, {}
    evaluators = _evaluators(top["evaluators"], written, root)
    parameters = _destinations(declared, samples, places, evaluators, written)
    _check_options(samples, places, parameters)
    _check_pipeline(samples, written, places, evaluators, parameters)
    _check_paths(samples)
    return ProblemSpec(
        name=name,
        **geometry,
        parameters=parameters,
        samples=samples,
        scans={name: made for name, made in written.items() if made != (name,)},
        evaluators=evaluators,
        timeout=_seconds(top["timeout"], "timeout") if "timeout" in top else None,
    )


_GEOMETRY_KEYS = ("file", "description", "set", "changes")
_CHANGE_KEYS = ("title", "description", "set")


def _geometry(value: object) -> dict[str, Any]:
    """The ``geometry`` of a problem, as fields of :class:`ProblemSpec`: the compact file it starts
    from, what its author says of it, and what is written into it for every candidate.

    ``geometry`` is the compact file alone, or a mapping with the ``file`` and what is written into
    it: ``set``, the text of each attribute by its reference, or ``changes``, the same in groups,
    each with a ``title`` and a ``description``."""
    if not isinstance(value, Mapping):
        return {"geometry": _text(value, "geometry")}
    entry = _mapping(value, "geometry", _GEOMETRY_KEYS, ("file",))
    if "set" in entry and "changes" in entry:
        raise _fail(
            "geometry",
            "has both set and changes; move what set writes into changes, with a title",
        )
    found: dict[str, Any] = {
        "geometry": _text(entry["file"], "geometry.file"),
        "geometry_description": _optional_text(entry, "description", "geometry"),
    }
    if "set" in entry:
        found["geometry_set"] = _values(entry["set"], "geometry.set")
    if "changes" in entry:
        found["geometry_changes"] = _changes(entry["changes"])
    return found


def _changes(value: object) -> tuple[GeometryChange, ...]:
    """``geometry.changes``: at least one, each of which writes something. That no attribute is
    written twice is :class:`ProblemSpec`'s to check."""
    changes = []
    entries = _sequence(value, "geometry.changes")
    if not entries:
        raise _fail("geometry.changes", "must list at least one change")
    for index, item in enumerate(entries):
        path = f"geometry.changes[{index}]"
        entry = _mapping(item, path, _CHANGE_KEYS, ("title", "set"))
        title = _title(entry, path)
        assert title is not None  # a required key
        values = _values(entry["set"], f"{path}.set")
        if not values:
            raise _fail(f"{path}.set", "must write at least one attribute")
        changes.append(GeometryChange(title, values, _optional_text(entry, "description", path)))
    return tuple(changes)


def _values(written: object, where: str) -> dict[str, str]:
    """What is written at ``where`` (a ``set``): the text of each attribute by its reference.
    A value is written as it is (a DD4hep expression is evaluated by DD4hep, never by k4opt);
    ``true``/``false`` and integers are written as YAML gives them, a fractional number is refused
    since it has no unit and DD4hep would read it in its own (``2.5*mm`` says what it means)."""
    if not isinstance(written, Mapping):
        raise _fail(
            where,
            "must map the reference of each attribute (as k4opt geometry inspect prints it) to "
            f"the text written there, got {type(written).__name__} {_show(written)}",
        )
    values: dict[str, str] = {}
    for reference, text in written.items():
        path = f"{where}.{reference}"
        if not isinstance(reference, str):
            raise _fail(where, f"keys must be references (strings), got {_show(reference)}")
        if isinstance(text, bool):
            text = "true" if text else "false"
        elif isinstance(text, int):
            text = str(text)
        elif isinstance(text, float):
            raise _fail(
                path,
                f"{text!r} has no unit, and DD4hep would read it in its own; write the value as "
                f"text with its unit, e.g. '{text!r}*mm', or as an expression",
            )
        text = _text(text, path)
        try:
            # the reference's syntax and XML-valid text
            Override(target=canonical_reference(reference), value=text)
        except GeometryError as exc:
            raise _fail(path, str(exc)) from None
        values[reference] = text
    return values


def _check_paths(samples: Mapping[str, Sample]) -> None:
    """Each path of a stage that is read from the workspace when relative (a stage's ``file`` or
    ``files``, a file a ddsim option names, a reconstruction's ``directory``, its ``options``
    without one, its ``data``) is a workspace reference: relative without ``..``, or absolute, ``~``
    or ``$VARIABLE`` for data elsewhere (:func:`k4opt.workspace.check_reference`)."""
    for name, sample in samples.items():
        for stage_name, stage in sample.stages.items():
            path = f"samples.{name}.{stage_name}"
            found: list[tuple[str, object]] = []
            if stage.file is not None:
                found.append(("file", stage.file))
            if stage.is_source:
                listed = event_files.texts(stage.options)
                found += [(f"{event_files.FILES}[{i}]", text) for i, text in enumerate(listed)]
            options = stage.options
            found += [(key, options[key]) for key in ddsim.FILE_OPTIONS if key in options]
            if stage.executor == "k4run":
                if k4run.DIRECTORY in options:
                    found.append((k4run.DIRECTORY, options[k4run.DIRECTORY]))
                else:
                    files = k4run.options_files(options)
                    found += [(f"{k4run.OPTIONS}[{i}]", item) for i, item in enumerate(files)]
                data = k4run.data_arguments(options)
                found += [(f"data.{key}", value) for key, value in data.items()]
            for key, value in found:
                if not isinstance(value, str):
                    continue  # its own checks say what it must be
                if is_url(value) and stage.is_source:
                    continue
                problem = check_reference(value, external=True)
                if problem is not None:
                    raise _fail(f"{path}.{key}", f"{value!r} {problem}")


def _check_version(value: object) -> None:
    if not isinstance(value, str):
        raise _fail("schema_version", f"must be a string, got {type(value).__name__}")
    if not value.startswith(_SCHEMA_FAMILY):
        raise _fail(
            "schema_version",
            f"{_show(value)} is not a k4opt problem schema; use {SCHEMA_VERSION!r}",
        )
    if value != SCHEMA_VERSION:
        raise _fail(
            "schema_version", f"unsupported version {value!r}; this k4opt reads {SCHEMA_VERSION!r}"
        )


def _owner(m: Mapping[str, Any], path: str, spec: ProblemSpec) -> tuple[str | None, str]:
    """``(sample, evaluator)``: the evaluation an objective or constraint takes its metric from.

    Either may be left out when the problem leaves one choice: the sample of an evaluator that
    measures only one, the evaluator of a sample that only one measures, or both when the
    problem has only one evaluation. ``sample`` is ``None`` for an evaluator that measures the
    candidate."""
    measures: dict[str, list[str]] = {}  # the samples of each binding; none: the candidate
    for entry in spec.evaluators:
        measures.setdefault(entry.binding, []).extend(entry.samples)
    sample = _text(m["sample"], f"{path}.sample") if "sample" in m else None
    if "evaluator" in m:
        binding = _text(m["evaluator"], f"{path}.evaluator")
        if binding not in measures:
            raise _fail(
                f"{path}.evaluator",
                f"the problem has no evaluator {binding!r}; its evaluators are "
                f"{', '.join(measures)}",
            )
        measured = measures[binding]
        if not measured:
            if sample is not None:
                raise _fail(
                    f"{path}.sample",
                    f"evaluator {binding!r} measures the candidate, not a sample; remove sample:",
                )
            return None, binding
        if sample is None:
            if len(measured) > 1:
                raise _fail(
                    path,
                    f"evaluator {binding!r} measures the samples {', '.join(measured)}; add "
                    "sample: with the one this metric is measured on",
                )
            return measured[0], binding
        if sample not in measured:
            raise _fail(
                f"{path}.sample",
                f"evaluator {binding!r} does not measure {sample!r}; it measures "
                f"{', '.join(measured)}",
            )
        return sample, binding
    evaluations: list[tuple[str | None, str]] = [
        (s, b) for b, on in measures.items() for s in ([*on] if on else [None])
    ]
    if sample is not None:
        held = [b for s, b in evaluations if s == sample]
        if not held:
            known = dict.fromkeys(s for s, _ in evaluations if s is not None)
            if not known:
                raise _fail(
                    f"{path}.sample",
                    "the evaluators of the problem measure the candidate, not a sample; remove "
                    "sample:",
                )
            alike = [s for s in known if s in spec.scans.get(str(sample), ())] or known
            raise _fail(
                f"{path}.sample",
                f"{sample!r} is no single sample that an evaluator measures; name one of "
                f"{', '.join(alike)}",
            )
        if len(held) > 1:
            raise _fail(
                path,
                f"{sample} is measured by the evaluators {', '.join(held)}; add evaluator: with "
                "one of them",
            )
        return sample, held[0]
    if len(evaluations) > 1:
        labels = [b if s is None else f"{s}/{b}" for s, b in evaluations]
        raise _fail(
            path,
            f"the problem has the evaluations {', '.join(labels)}; add evaluator: (and sample:) "
            "to say which one measures this metric",
        )
    return evaluations[0]


def objectives_of(
    spec: ProblemSpec, raw: object, path: str = "objectives"
) -> tuple[Objective, ...]:
    """The objectives ``raw`` lists at ``path`` (a study's), each a metric of an evaluation of
    ``spec``, none twice. Raises :class:`ProblemConfigError`."""
    return _objectives(raw, spec, path)


def constraints_of(
    spec: ProblemSpec, raw: object, path: str = "constraints"
) -> tuple[Constraint, ...]:
    """The constraints ``raw`` lists at ``path`` (a study's), each a limit on a metric of an
    evaluation of ``spec``, with a scale where there are several. Raises
    :class:`ProblemConfigError`."""
    return _constraints(raw, spec, path)


def _objectives(raw: object, spec: ProblemSpec, at: str = "objectives") -> tuple[Objective, ...]:
    items = _sequence(raw, at)
    if not items:
        raise _fail(at, "must list at least one objective")
    objectives: list[Objective] = []
    first: dict[MetricRef, int] = {}
    for index, item in enumerate(items):
        path = f"{at}[{index}]"
        objective = _objective(item, path, spec)
        if objective.ref in first:
            raise _fail(path, f"duplicates {at}[{first[objective.ref]}] ({objective.label})")
        first[objective.ref] = index
        objectives.append(objective)
    return tuple(objectives)


def _metric(m: Mapping[str, Any], path: str) -> str:
    metric = _text(m["metric"], f"{path}.metric")
    if not OUTPUT_NAME.fullmatch(metric):
        raise _fail(
            f"{path}.metric",
            f"{metric!r} must start with a letter or digit and hold only letters, digits, '.', "
            "'_' and '-'",
        )
    return metric


def _objective(item: object, path: str, spec: ProblemSpec) -> Objective:
    """One objective: a metric of an evaluation of the problem, and its direction."""
    m = _mapping(
        item,
        path,
        ("sample", "evaluator", "metric", "title", "direction"),
        ("metric", "direction"),
    )
    sample, evaluator = _owner(m, path, spec)
    return Objective(
        evaluator=evaluator,
        metric=_metric(m, path),
        direction=cast(Direction, _choice(m["direction"], f"{path}.direction", _DIRECTIONS)),
        sample=sample,
        title=_title(m, path),
    )


def objective_of(
    spec: ProblemSpec, raw: object, path: str, objectives: tuple[Objective, ...]
) -> Objective:
    """The objective ``raw`` names at ``path`` of a document about ``spec`` (a study's level
    below its top): one of ``objectives`` (the top level's), by label or metric, or any metric of
    an evaluation of the problem, with its direction; the one of ``objectives`` if there is one
    and ``raw`` is ``None``. Raises :class:`ProblemConfigError`."""
    labels = ", ".join(objective.label for objective in objectives)
    if raw is None:
        if len(objectives) == 1:
            return objectives[0]
        raise _fail(
            path,
            f"the study has the objectives {labels}; say which one (objective: METRIC or "
            "LABEL), or give one of any metric (objective: {evaluator, sample, metric, "
            "direction})",
        )
    if not isinstance(raw, str):
        return _objective(raw, f"{path}.objective", spec)
    found = [o for o in objectives if o.label == raw] or [o for o in objectives if o.metric == raw]
    if len(found) == 1:
        return found[0]
    if found:
        raise _fail(
            f"{path}.objective",
            f"{raw!r} is the metric of the objectives {', '.join(o.label for o in found)}; name "
            "one by its label",
        )
    raise _fail(
        f"{path}.objective",
        f"{raw!r} is no objective of the study ({labels}); name one by its metric or label, or "
        "give one of any metric (objective: {evaluator, sample, metric, direction})",
    )


def criteria_of(spec: ProblemSpec, data: object, path: str = "criteria") -> Criteria:
    """The criteria a record holds (:meth:`Criteria.to_dict`), each a metric of an evaluation of
    ``spec``. Raises :class:`ProblemConfigError`."""
    m = _mapping(data, path, ("objectives", "constraints"), ("objectives", "constraints"))
    objectives = _objectives(m["objectives"], spec, f"{path}.objectives")
    raw = m["constraints"]
    constraints = _constraints(raw, spec, f"{path}.constraints") if raw else ()
    return Criteria(objectives, constraints)


def _constraints(raw: object, spec: ProblemSpec, at: str = "constraints") -> tuple[Constraint, ...]:
    constraints: list[Constraint] = []
    first: dict[MetricRef, int] = {}
    for index, item in enumerate(_sequence(raw, at)):
        path = f"{at}[{index}]"
        m = _mapping(
            item,
            path,
            ("sample", "evaluator", "metric", "title", "min", "max", "unit", "scale"),
            ("metric",),
        )
        if "min" not in m and "max" not in m:
            raise _fail(path, "needs 'min' and/or 'max'")
        low = _number(m["min"], f"{path}.min") if "min" in m else None
        high = _number(m["max"], f"{path}.max") if "max" in m else None
        if low is not None and high is not None and low > high:
            raise _fail(path, f"min must not exceed max, got min={low}, max={high}")
        scale = _number(m["scale"], f"{path}.scale") if "scale" in m else None
        if scale is not None and not scale > 0:
            raise _fail(
                f"{path}.scale",
                f"must be positive: a characteristic size of the metric, got {scale!r}",
            )
        sample, evaluator = _owner(m, path, spec)
        constraint = Constraint(
            evaluator=evaluator,
            metric=_metric(m, path),
            min=low,
            max=high,
            unit=_optional_text(m, "unit", path),
            sample=sample,
            scale=scale,
            title=_title(m, path),
        )
        if constraint.ref in first:
            raise _fail(path, f"duplicates {at}[{first[constraint.ref]}] ({constraint.label})")
        first[constraint.ref] = index
        constraints.append(constraint)
    unscaled = [f"{at}[{i}]" for i, c in enumerate(constraints) if c.scale is None]
    if len(constraints) > 1 and unscaled:
        raise _fail(
            ", ".join(unscaled),
            "needs a scale: with constraints on several metrics, an optimizer adds how far a "
            "candidate is beyond each limit, which means something only in units of a "
            "characteristic size of each metric: give each a scale, in the unit of its limits",
        )
    return tuple(constraints)
