"""An evaluator called by hand, on files or on events made up for a test (:func:`measure`)."""

from __future__ import annotations

import os
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from k4opt.evaluation.base import Evaluator
from k4opt.evaluation.declaration import (
    check_class,
    collection_names,
    declared_artifacts,
    declared_inputs,
    declared_metrics,
)
from k4opt.evaluation.edm4hep import Event
from k4opt.evaluation.errors import (
    CandidateRejected,
    EvaluationContractError,
    EvaluationFailed,
    EvaluationInvalid,
    ReaderUnavailable,
    Verdict,
)
from k4opt.evaluation.inputs import Events, Geometry, Given, Results, Role, give
from k4opt.evaluation.models import Artifact, EvaluationRequest, EvaluationResult, RoleInput
from k4opt.evaluation.results import Result, Values, conclude
from k4opt.evaluation.settings import declared_settings, given_settings
from k4opt.frozen import FrozenMap, Json

type Source = str | Path | Iterable[Event] | Values | Result | EvaluationResult
"""What stands in for an input: the file of its events or geometry, a list of events, or what the
evaluator it reads would return or :func:`measure` gave for it."""


@dataclass(frozen=True, slots=True)
class _Measured(EvaluationResult):
    """What :func:`measure` gives: a result that knows which of its measurements are ``metrics``,
    the only ones another evaluator can read."""

    metrics: frozenset[str] = frozenset()


def measure(
    evaluator: type[Evaluator],
    *,
    inputs: Mapping[str, Source | Mapping[str, Source]] = FrozenMap({}),
    collections: Mapping[str, str] = FrozenMap({}),
    settings: Mapping[str, Json | Path] = FrozenMap({}),
    seed: int | None = None,
    workdir: str | Path | None = None,
) -> EvaluationResult:
    """What ``evaluator`` measures, without a problem or a study, in a test or a notebook::

        result = measure(HitMultiplicity, inputs={"events": [Event(hits=[1, 2])]})
        result["cells"].value

    ``inputs`` gives each input by name: for ``Events`` a file or a list of :class:`Event`, for
    ``Results`` what the other evaluator returns or ``measure`` gave for it, for ``Geometry`` the
    compact file; for one with ``many=True`` a mapping of name to these, where ``sample/evaluator``
    names both of a result. ``collections`` and ``settings`` are written as in a
    problem, but a relative path is taken from the current directory. ``workdir`` is an existing
    directory for the files it writes, if it writes any.

    Settings, ``check()`` and the result are checked as in a study. ``self.invalid(...)`` and
    ``self.fail(...)`` give a result of that status, and any other exception is raised."""
    cls = check_class(evaluator)
    declared = declared_inputs(cls)
    if set(inputs) != set(declared):
        raise EvaluationContractError(
            f"inputs: {cls.__qualname__} reads {', '.join(declared) or 'nothing'}, but "
            f"{', '.join(inputs) or 'nothing'} is given"
        )
    values = given_settings(
        cls, {name: str(v) if isinstance(v, Path) else v for name, v in settings.items()}
    )
    files = {
        name: _file(values[name], f"settings.{name}")
        for name, each in declared_settings(cls).items()
        if each.is_file and values[name] is not None
    }
    if workdir is not None:
        workdir = _file(workdir, "workdir")
        if not workdir.is_dir():
            raise EvaluationContractError(f"workdir: {workdir} is no directory")
    metrics = {
        name: each.unit for name, each in (declared_metrics(cls, {**values, **files}) or {}).items()
    }

    roles: dict[str, tuple[RoleInput, ...]] = {}
    events: dict[str, dict[str, tuple[Event, ...]]] = {}
    geometry: dict[str, Path] = {}
    names = dict(collections)
    for name, read in declared.items():
        given: Any = inputs[name]
        if isinstance(read, Geometry):
            geometry["geometry"] = _file(given, f"inputs.{name}")
        elif isinstance(read, (Events, Results)):
            if read.many and (not isinstance(given, Mapping) or not given):
                raise EvaluationContractError(
                    f"inputs.{name} reads one or more: give a mapping of a name to each"
                )
            items = given if read.many else {name: given}
            if isinstance(read, Results):
                roles[name] = tuple(
                    _evaluation(key, each, read.role) for key, each in items.items()
                )
                continue
            events[name] = {
                key: _events(each, f"inputs.{name}", read.collections)
                for key, each in items.items()
                if not isinstance(each, (str, Path))
            }
            roles[name] = tuple(
                _sample(key, read.stage, each, events[name].get(key)) for key, each in items.items()
            )
            if len(events[name]) == len(items):  # an event has them by the names of the class
                unnamed = [key for key, each in read.collections.items() if each.default is None]
                names = {key: key for key in unnamed} | names
    request = EvaluationRequest(
        settings=values,
        collections=collection_names(cls, names),
        inputs=geometry,
        workdir=workdir,
        seed=seed,
        roles=roles,
        data=files,
    )

    def instance(running: bool) -> Evaluator:
        made: Evaluator = cls(**{**values, **files})
        give(made, Given(request, running=running, events=events))
        return made

    try:
        instance(running=False).check()
    except Verdict as exc:
        raise EvaluationContractError(
            f"check() ended with {type(exc).__name__} ({exc}); reject the candidate with "
            "self.reject('...')"
        ) from exc
    try:
        result = conclude(instance(running=True).evaluate(), metrics)
    except EvaluationInvalid as exc:
        result = conclude({} if exc.result is None else exc.result, metrics, str(exc))
    except CandidateRejected as exc:
        raise EvaluationContractError(
            f"evaluate() rejected the candidate ({exc}); only check() can: end an evaluation that "
            "found it unusable with self.invalid('...')"
        ) from exc
    except ReaderUnavailable:  # says nothing about the evaluator
        raise
    except EvaluationFailed as exc:
        return EvaluationResult.failed(str(exc))
    measured = {each.metric for each in result.measurements}
    if result.status == "valid" and (absent := [name for name in metrics if name not in measured]):
        raise EvaluationContractError(
            f"evaluate() did not return {', '.join(absent)}, which the class declares; return "
            "every metric, or end the evaluation with self.invalid('...')"
        )
    expected = declared_artifacts(cls)
    returned = set(result.artifacts)
    # a result the evaluator itself calls invalid may lack files
    if expected is not None and (
        returned - set(expected) or (result.status == "valid" and returned != set(expected))
    ):
        raise EvaluationContractError(
            f"evaluate() returned the artifacts {sorted(result.artifacts)}, but the class declares "
            f"{sorted(expected)}"
        )
    for name, path in result.artifacts.items():
        if workdir is None or not path.resolve().is_relative_to(workdir.resolve()):
            raise EvaluationContractError(
                f"the artifact {name} ({path}) is not in the directory of the evaluation; write it "
                "in self.workdir"
            )
        if not path.is_file():
            raise EvaluationContractError(f"the artifact {name}: {path} is no file")
    return _Measured(
        result.status, result.measurements, result.artifacts, result.message, frozenset(metrics)
    )


def _file(given: object, what: str) -> Path:
    if not isinstance(given, (str, Path)):
        raise EvaluationContractError(f"{what} must be a path, got {given!r}")
    path = Path(os.path.expandvars(os.path.expanduser(given))).absolute()
    if not path.exists():
        raise EvaluationContractError(f"{what}: {path} does not exist")
    return path


def _events(given: object, what: str, declared: Collection[str]) -> tuple[Event, ...]:
    # an empty mapping or text is no list without events
    listed = isinstance(given, Iterable) and not isinstance(given, (str, bytes, Mapping))
    events = tuple(given) if listed else (None,)  # type: ignore[arg-type]
    if not all(isinstance(event, Event) for event in events):
        raise EvaluationContractError(f"{what} must be a file or a list of Event, got {given!r}")
    made = cast("tuple[Event, ...]", events)
    for index, event in enumerate(made):  # as one of a file, which has all of them and no others
        if missing := [name for name in declared if name not in event._collections]:
            raise EvaluationContractError(
                f"{what}: event {index} lacks the collections {', '.join(missing)}, which the "
                f"class declares; give an empty one as {missing[0]}=[]"
            )
        if others := sorted(set(event._collections) - set(declared)):
            raise EvaluationContractError(
                f"{what}: event {index} has the collections {', '.join(others)}, which the class "
                f"does not declare; it reads {', '.join(declared) or 'none'}"
            )
    return made


def _artifact(ref: str, given: object, what: str) -> Artifact:
    path = _file(given, what)
    return Artifact(ref, path, path.stat().st_size)


def _sample(name: str, stage: str, given: object, events: tuple[Event, ...] | None) -> RoleInput:
    """The sample ``name``, whose events are in the file ``given`` or are ``events``."""
    if events is not None:
        return RoleInput(name, stage=stage, events=len(events) or None)
    made = _artifact(f"{name}/{stage}#events", given, f"inputs: {name}")
    return RoleInput(name, stage=stage, artifacts={stage: made})


def _evaluation(name: str, given: Values | Result | EvaluationResult, read: Role) -> RoleInput:
    """The evaluation ``name`` (``[sample/]evaluator``) that gave ``given``, of which an input reads
    ``read``: like in a study, what else it gave is left out."""
    if isinstance(given, EvaluationResult):
        result = given
    else:
        returned = given if isinstance(given, Result) else Result(given)
        units = {metric: unit for metric, unit in read.metrics.items() if metric in returned.values}
        values = {metric: returned.values[metric] for metric in units}
        result = conclude(Result(values, artifacts=returned.artifacts), units)
    if result.status != "valid":
        raise EvaluationContractError(
            f"inputs: {name} is {result.status} ({result.message}); only a valid one is read"
        )
    measured = {each.metric: each for each in result.measurements if each.metric in read.metrics}
    if isinstance(result, _Measured) and (others := measured.keys() - result.metrics):
        raise EvaluationContractError(
            f"inputs: {name} gives {', '.join(sorted(others))} as a diagnostic, which no evaluator "
            "can read; declare it in metrics"
        )
    for what, wanted, there in (
        ("metric", read.metrics, measured),
        ("artifact", read.artifacts, result.artifacts),
    ):
        if missing := [each for each in wanted if each not in there]:
            raise EvaluationContractError(f"inputs: {name} lacks the {what} {', '.join(missing)}")
    for metric, unit in read.metrics.items():
        if measured[metric].unit != unit:
            raise EvaluationContractError(
                f"inputs: {name} gives {metric} in {measured[metric].unit!r}, but it is read in "
                f"{unit!r}"
            )
    sample, _, binding = name.rpartition("/")
    return RoleInput(
        sample=sample or None,
        binding=binding,
        measurements=tuple(measured.values()),
        artifacts={
            key: _artifact(f"{name}#{key}", result.artifacts[key], f"inputs: {name}: {key}")
            for key in read.artifacts
        },
    )
