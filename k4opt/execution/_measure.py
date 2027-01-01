"""Internal: a :class:`~k4opt.measurement.Measurement` run as one evaluation of a candidate.

The problem binds each measurement of a study to its class (``implementation:``,
:func:`load_measurement`), with three settings that :mod:`k4opt.run.problem` writes: ``points``,
which points each input receives, with their coordinates; ``given``, what the study gives the
class; and ``random``, the seed of its random numbers. Each input of the class is a role of the
evaluation, filled with the files of sample stages or the results of other measurements; a
:class:`~k4opt.measurement.Geometry` input gets the candidate's compact file. What the class
measured is the artifact ``result`` (:data:`RESULT`), a JSON file with the values of every metric in
the order of their points and the files it wrote, which is also what a measurement of results reads.
"""

from __future__ import annotations

import contextlib
import json
import traceback
from collections.abc import Mapping, MutableMapping, MutableSequence, MutableSet
from pathlib import Path
from typing import Any

from k4opt import edm4hep
from k4opt.errors import (
    MACHINE,
    CandidateRejected,
    CodeLoadError,
    EvaluationContractError,
    EvaluationFailed,
    FileUnread,
    Verdict,
    is_io_failure,
)
from k4opt.execution._files import unless_read_lost
from k4opt.execution.errors import InfrastructureLossError
from k4opt.execution.results import Declaration, EvaluationRequest, EvaluationResult, Role
from k4opt.frozen import Json
from k4opt.measurement import Events, InconclusiveError, InvalidError, Measurement, Results, Value
from k4opt.measurement.base import entries_of, measured
from k4opt.measurement.values import converted, sample_of, value_of_point
from k4opt.usercode import load_class, raised

RESULT = "result"
"""The artifact that holds what was measured."""

READS = (RESULT,)
"""What an evaluation reads of another."""

SETTINGS: Mapping[str, type] = {"points": str, "given": str, "random": int}
"""The settings of an evaluation, each with the type of its value."""


def load_measurement(reference: str) -> type[Measurement]:
    """The measurement class that ``reference`` names, ``FILE.py:Class`` or ``module:Class``,
    loaded and identified by :func:`~k4opt.usercode.load_class`. Raises
    :class:`EvaluationContractError`."""
    try:
        cls = load_class(reference, "measurement")
    except CodeLoadError as exc:
        raise EvaluationContractError(str(exc)) from exc
    except Verdict as exc:  # a file it reads as it is imported, say
        raise EvaluationContractError(
            f"importing {reference} failed: {type(exc).__name__}: {exc}"
        ) from exc
    if not issubclass(cls, Measurement):
        raise EvaluationContractError(
            f"{reference} is no measurement: write class {cls.__name__}(Measurement), of "
            "k4opt.measurement"
        )
    return cls


def declaration_of(cls: type[Measurement]) -> Declaration:
    """What an evaluation of ``cls`` declares, as a record keeps it: a role for each input, which
    reads the files of a stage of samples or the results of other measurements, and the one
    artifact :data:`RESULT`."""
    roles = {
        name: Role(True, stage=each.stage)
        if isinstance(each, Events)
        else Role(True, {}, (RESULT,))
        for name, each in cls.k4opt.inputs.items()
    }
    return Declaration(None, {}, (RESULT,), roles or None)


def check_settings(settings: Mapping[str, Json]) -> None:
    """Raise :class:`EvaluationContractError` unless ``settings`` are those of an evaluation
    (:data:`SETTINGS`), each of its type."""
    if settings.keys() != SETTINGS.keys():
        raise EvaluationContractError(
            f"settings: expected {', '.join(SETTINGS)}, got {', '.join(settings) or 'none'}"
        )
    for name, kind in SETTINGS.items():
        value = settings[name]
        if isinstance(value, bool) or not isinstance(value, kind):
            raise EvaluationContractError(f"settings.{name} must be a {kind.__name__}")


def check_setting(name: str, kind: type) -> None:
    """Raise :class:`EvaluationContractError` unless a parameter whose values are of ``kind`` may
    set the setting ``name``."""
    if name not in SETTINGS:
        raise EvaluationContractError(
            f"there is no setting {name!r}; the settings are {', '.join(SETTINGS)}"
        )
    if kind is not SETTINGS[name]:
        raise EvaluationContractError(f"{name} takes a {SETTINGS[name].__name__}")


def prepare(cls: type[Measurement]) -> None:
    """Import the EDM4hep reader where ``cls`` reads events, before it measures: every measurement
    in a process then reads the same files beside those it is given, which its record lists, the
    first one as any other. A reader that cannot be imported is said as it is used."""
    if any(isinstance(each, Events) for each in cls.k4opt.inputs.values()):
        with contextlib.suppress(Exception):  # a reader that fails to load fails where it reads
            import podio.reading  # noqa: F401


def check(cls: type[Measurement], settings: Mapping[str, Json]) -> None:
    """Ask ``cls`` about the ``settings`` of a candidate, before anything of it is made; raises
    :class:`~k4opt.errors.CandidateRejected` if its ``check`` refuses them. What it needs events
    for shows when it measures."""
    declared = cls.k4opt
    if cls.check is Measurement.check or declared.geometry:
        return
    if any(not isinstance(each, Events) for each in declared.inputs.values()):
        return
    try:
        cls(**_given(cls, settings, {}))
    except InconclusiveError:
        return
    except (InvalidError, TypeError, ValueError) as exc:
        raise CandidateRejected(_said(exc, cls)) from None
    except Exception:  # a mistake in the class: it fails as it measures, which says where
        return


def measure(
    cls: type[Measurement],
    request: EvaluationRequest,
    where: str,
    made_as: Mapping[Path, str | None],
) -> EvaluationResult:
    """What ``cls`` measures with ``request``, written into its ``workdir`` as the artifact
    :data:`RESULT`: a ``valid`` result, or an ``invalid`` one if the class says the detector is
    wrong. A measurement that cannot tell is ``valid``, each metric with why. Raises
    :class:`~k4opt.errors.EvaluationFailed` for one that failed, from what it raised, whose
    traceback goes to the log; a verdict of what read its files as it is (a result of another
    measurement that cannot be read, or is no JSON, a :class:`~k4opt.errors.FileUnread`), and the
    :class:`OSError` of a machine that failed it (:data:`~k4opt.errors.MACHINE`). An ``invalid``
    or inconclusive measurement raised from or while handling an error of k4opt's reader is asked
    of the filesystem first (:func:`~k4opt.execution._files.unless_read_lost`, ``where`` names the
    evaluation, ``made_as`` the files it was given); a :data:`RESULT` that cannot be written for
    the filesystem raises :class:`~k4opt.execution.errors.InfrastructureLossError`, one the class
    took (it made a ``result.json``, or removed its ``workdir``) :class:`EvaluationContractError`.
    Whatever its verdict, raises :class:`EvaluationContractError` if a list, dict or set of the
    class changed: the next candidate in this process would find the values of this one there."""
    held = _held(cls)
    try:
        return _measure(cls, request, where, made_as)
    finally:
        _check_kept_nothing(cls, held)


def _held(cls: type) -> dict[tuple[type, str], str]:
    """What each list, dict or set on ``cls`` or a base of it holds, as text, by the class it is
    on and its name: what every candidate in one process shares."""
    return {
        (owner, name): repr(value)
        for owner in cls.__mro__
        for name, value in vars(owner).items()
        if isinstance(value, MutableSequence | MutableMapping | MutableSet)
        and not name.startswith("__")
    }


def _check_kept_nothing(cls: type, before: Mapping[tuple[type, str], str]) -> None:
    now = _held(cls)
    changed = [
        f"{owner.__qualname__}.{name}"
        for owner, name in {**before, **now}
        if now.get((owner, name)) != before.get((owner, name))
    ]
    if changed:
        raise EvaluationContractError(
            f"{cls.__name__}: {', '.join(changed)} changed as it measured, so the values of one "
            "candidate would count for the next; keep nothing on the class, make it in measure()"
        )


def _measure(
    cls: type[Measurement],
    request: EvaluationRequest,
    where: str,
    made_as: Mapping[Path, str | None],
) -> EvaluationResult:
    workdir = request.workdir
    assert workdir is not None
    declared = cls.k4opt
    files: dict[tuple[str, str], Path] = {}
    results: dict[tuple[str, str], tuple[Mapping[str, Any], Path]] = {}
    for name, each in declared.inputs.items():
        for item in request.roles[name]:
            if isinstance(each, Events):
                files[name, item.sample or ""] = item.artifacts[each.stage].path
            else:
                path = item.artifacts[RESULT].path
                results[name, item.binding or ""] = _result_of(item.label, path), path.parent
    out: dict[str, Any] = {"metrics": {}, "files": {}}
    try:
        given = _given(cls, request.settings, files, results)
        for name in declared.geometry:
            given[name] = request.inputs["geometry"]
        made = cls(**given)
        found = measured(made, _random(request.settings), workdir)
        for name, metric in declared.metrics.items():
            values = getattr(found, name)
            if metric.along is not None:
                values = _in_order(cls, request.settings, given, values, metric.along)
            out["metrics"][name] = list(map(_plain, values if metric.along else [values]))
        for name in declared.artifacts:
            path = getattr(found, name)
            there = None if path is None else path.relative_to(workdir.resolve())
            out["files"][name] = None if there is None else str(there)
    except InvalidError as exc:
        unless_read_lost(exc, where, made_as)  # a reader the filesystem failed: no verdict
        return EvaluationResult.invalid(str(exc) or "invalid")
    except InconclusiveError as exc:
        unless_read_lost(exc, where, made_as)
        out["metrics"] = dict.fromkeys(declared.metrics, str(exc) or "inconclusive")
    except Exception as exc:  # of this candidate: another may work
        if isinstance(exc, OSError) and exc.errno in MACHINE:  # the machine's, not the class's
            raise
        traceback.print_exc()  # to the log
        raise EvaluationFailed(raised(exc, cls)) from exc
    path = workdir / f"{RESULT}.json"
    try:
        with path.open("x", encoding="utf-8") as file:  # made by k4opt alone
            file.write(json.dumps(out, indent=1) + "\n")
    except FileExistsError:
        raise EvaluationContractError(
            f"{cls.__name__}: {path.name} is k4opt's own file in self.workdir: name yours otherwise"
        ) from None
    except OSError as exc:
        if is_io_failure(exc):
            raise InfrastructureLossError(
                f"{where}: {path} cannot be written: {exc.strerror or exc}"
            ) from None
        raise EvaluationContractError(
            f"{cls.__name__}: {path} cannot be written: {exc.strerror or exc}; leave self.workdir "
            "as k4opt made it"
        ) from None
    return EvaluationResult.valid(artifacts={RESULT: path})


def _result_of(label: str, path: Path) -> Mapping[str, Any]:
    """What the measurement ``label`` wrote into ``path``; raises
    :class:`~k4opt.errors.FileUnread` if it cannot be read or is no JSON, which the filesystem
    decides as for any file k4opt reads (:func:`~k4opt.execution._files.unless_read_lost`)."""
    try:
        found: Mapping[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise FileUnread(
            f"the result of {label} cannot be read: {exc.strerror or exc} ({path})", path
        ) from exc
    except ValueError as exc:  # not JSON, or not UTF-8
        raise FileUnread(f"the result of {label} is no JSON: {exc} ({path})", path) from exc
    return found


def _random(settings: Mapping[str, Json]) -> int:
    seed = settings["random"]
    assert isinstance(seed, int)
    return seed


def _text(settings: Mapping[str, Json], name: str) -> Any:
    value = settings[name]
    assert isinstance(value, str)
    return json.loads(value)


def _in_order(
    cls: type[Measurement],
    settings: Mapping[str, Json],
    given: Mapping[str, Any],
    curve: Mapping[Any, Value],
    along: str,
) -> list[Value]:
    """The values of ``curve`` in the order of the plan, which is that of what the class was
    ``given``, whatever it does with it."""
    declared, points = cls.k4opt, _text(settings, "points")
    inputs = [name for name, each in declared.inputs.items() if each.along == along]
    if not inputs:
        entries = entries_of(declared.settings[along], given.get(along))
        if set(entries) != curve.keys():
            raise TypeError(f"a curve along {along} has its entries as the study gives them")
        return [curve[entry] for entry in entries]
    found = {}
    for name in inputs:
        for entry, point in zip(given[name], points[name], strict=True):
            if entry in curve and point["place"] is not None:
                found[point["place"]] = curve[entry]
    places = {point["place"] for name in inputs for point in points[name]} - {None}
    if found.keys() != places:
        lead = declared.lead if declared.lead in inputs else inputs[0]
        raise TypeError(f"a curve along {along} has the entries of {lead} as its keys")
    return [found[place] for place in sorted(found)]


def _given(
    cls: type[Measurement],
    settings: Mapping[str, Json],
    files: Mapping[tuple[str, str], Path],
    results: Mapping[tuple[str, str], tuple[Mapping[str, Any], Path]] = {},
) -> dict[str, Any]:
    """What the class is given; the events of ``files``, by input and sample (none: only to be
    checked)."""
    declared = cls.k4opt
    given: dict[str, Any] = _text(settings, "given")
    for name, points in _text(settings, "points").items():
        each = declared.inputs[name]
        unit = each.unit if isinstance(each, Results) else None
        values: list[Any] = []
        for point in points:
            if isinstance(each, Events):  # the class says which collections it reads
                there = [files[name, point["of"]]] if files else []
                events = edm4hep.FileEvents(there)
                values.append(sample_of(point["sample"], point["at"], events, there))
            else:
                if each.along == "sample":  # these tell equal values apart
                    point["at"].setdefault("sample", point["sample"])
                    point["at"].setdefault("metric", point["sample"])
                values.append(_value(*results[name, point["of"]], point, unit))
        given[name] = values if each.along is not None else values[0]
    return given


def _plain(value: Value) -> dict[str, Any]:
    found = {"value": value.value, "uncertainty": value.uncertainty, "entries": value.entries}
    return {**found, "why": value.why} if value.value is None else found


def _value(
    result: Mapping[str, Any], directory: Path, point: Mapping[str, Any], unit: str | None
) -> Value:
    """The value at ``point`` of what another class measured, in ``unit``, with the files it wrote
    into ``directory``."""
    files = {
        name: directory / where for name, where in result["files"].items() if where is not None
    }
    found = result["metrics"][point["metric"]]
    if isinstance(found, str):  # nothing was measured
        return value_of_point(point["at"], None, why=found, files=files)
    entry = found[point["entry"]]
    value, uncertainty = (
        None if entry[key] is None else converted(entry[key], point["unit"], unit or point["unit"])
        for key in ("value", "uncertainty")
    )
    why = entry.get("why", "")
    return value_of_point(point["at"], value, uncertainty, entry["entries"], why, files)


def _said(exc: Exception, cls: type[Measurement]) -> str:
    return str(exc).removeprefix(f"{cls.__name__}: ") or type(exc).__name__
