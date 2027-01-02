"""Loading and validation of the old problem document (``k4opt.problem/v1alpha1``). Every relative
path in it starts at the workspace root.

:func:`parse_problem` makes the checks that need no Key4hep, in two phases: each section on its
own (shape, types, ranges, syntactic duplicates), then across sections: where each parameter
sends its value, the executors and options of each sample's stages (its own, or the shared
``stages`` it takes or completes) given the options parameters set, and whether the stages fit
together and fit the evaluators that measure the sample. :func:`load_problem` adds the
resolution of the geometry destinations; that an evaluator or metric is defined, or that the
bounds are physically sensible, is deliberately not decided."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from k4opt import ddsim, event_files, k4run
from k4opt.errors import ConfigError
from k4opt.execution.resolve import resolve
from k4opt.execution.spec import (
    SCHEMA_VERSION,
    GeometryChange,
    ProblemSpec,
    ResolvedProblem,
    Sample,
    canonical_reference,
)
from k4opt.geometry import (
    GeometryError,
    Override,
)
from k4opt.problem._evaluators import _evaluators
from k4opt.problem._fields import (
    _fail,
    _mapping,
    _optional_text,
    _seconds,
    _sequence,
    _show,
    _text,
    _title,
)
from k4opt.problem._parameters import _destinations, _parameters
from k4opt.problem._samples import _check_options, _check_pipeline, _samples, _shared_stages
from k4opt.problem.errors import ProblemConfigError
from k4opt.workspace import check_reference, find_root
from k4opt.xrootd import is_url
from k4opt.yamlio import Source, read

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
_SCHEMA_FAMILY = "k4opt.problem/"


def load_problem(
    path: str | os.PathLike[str], root: str | os.PathLike[str] | None = None
) -> ProblemSpec:
    """Read the UTF-8 YAML file ``path``, validate it and resolve its geometry destinations.

    Its references start at ``root``, found from the file when not given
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
    was read from, the discovered geometry and the attribute each parameter sets."""
    problem_path = Path(path).expanduser()
    base = find_root(problem_path) if root is None else Path(root)
    spec, _ = _read(problem_path, base)
    try:
        return resolve(spec, base)
    except ProblemConfigError as exc:
        raise ProblemConfigError(f"{problem_path}: {exc}") from exc


def read_problem(
    path: str | os.PathLike[str], root: str | os.PathLike[str] | None = None
) -> ProblemSpec:
    """Read the UTF-8 YAML file ``path`` and validate it, as :func:`parse_problem` does: no
    geometry is read, so no Key4hep is needed, and a geometry destination that does not resolve
    is not noticed. Its references start at ``root``, found from the file when not given.
    Raises :class:`ProblemConfigError` for an invalid document."""
    problem_path = Path(path).expanduser()
    return _read(problem_path, find_root(problem_path) if root is None else Path(root))[0]


def _read(path: Path, root: Path) -> tuple[ProblemSpec, Source]:
    """The problem of the file ``path``, whose references start at ``root``, and that file."""
    if not path.is_file():
        raise ProblemConfigError(f"{path}: problem file not found")
    try:
        document, source = read(path, root)
        return _parse(document, path, root), source
    except ProblemConfigError as exc:
        raise ProblemConfigError(f"{path}: {exc}") from exc
    except ConfigError as exc:
        raise ProblemConfigError(str(exc)) from None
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


_GEOMETRY_KEYS = ("file", "root", "description", "set", "changes")
_CHANGE_KEYS = ("title", "description", "set")


def _geometry(value: object) -> dict[str, Any]:
    """The ``geometry`` of a problem, as fields of :class:`ProblemSpec`: the compact file it starts
    from, what its author says of it, and what is written into it for every candidate.

    ``geometry`` is the compact file alone, or a mapping with the ``file``, the ``root`` of its tree
    where that is not to be looked for, and what is written into it: ``set``, the text of each
    attribute by its reference, or ``changes``, the same in groups, each with a ``title`` and a
    ``description``."""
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
        "geometry_root": _optional_text(entry, "root", "geometry"),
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
