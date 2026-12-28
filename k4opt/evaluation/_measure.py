"""An evaluator called by hand, on files or on events made up for a test (:func:`measure`)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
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
from k4opt.evaluation.errors import EvaluationContractError, EvaluationFailed, EvaluationInvalid
from k4opt.evaluation.inputs import Events, Geometry, Given, Results, Role, give
from k4opt.evaluation.models import Artifact, EvaluationRequest, EvaluationResult, RoleInput
from k4opt.evaluation.results import Result, Values, conclude
from k4opt.evaluation.settings import declared_settings, given_settings
from k4opt.frozen import FrozenMap, Json

type Source = str | Path | Iterable[Event] | Values | Result
"""What stands in for an input: the file of its events or geometry, a list of events, or what the
evaluator it reads would return."""


def measure(
    evaluator: type[Evaluator],
    *,
    inputs: Mapping[str, Source | Mapping[str, Source]] = FrozenMap({}),
    collections: Mapping[str, str] = FrozenMap({}),
    settings: Mapping[str, Json | Path] = FrozenMap({}),
    seed: int | None = None,
    workdir: Path | None = None,
) -> EvaluationResult:
    """What ``evaluator`` measures, without a problem or a study, in a test or a notebook::

        result = measure(HitMultiplicity, inputs={"events": [Event(hits=[1, 2])]})
        result["cells"].value

    ``inputs`` gives each input by name: for ``Events`` a file or a list of :class:`Event`, for
    ``Results`` what the other evaluator returns, for ``Geometry`` the compact file; for one with
    ``many=True`` a mapping of name to these. ``collections`` and ``settings`` are written as in a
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
        name: Path(cast(str, values[name])).expanduser().absolute()
        for name, each in declared_settings(cls).items()
        if each.is_file and values[name] is not None
    }
    metrics = {name: each.unit for name, each in (declared_metrics(cls, values) or {}).items()}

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
                key: tuple(each) for key, each in items.items() if not isinstance(each, (str, Path))
            }
            roles[name] = tuple(
                _sample(key, read.stage, each, events[name].get(key)) for key, each in items.items()
            )
            if len(events[name]) == len(items):  # an event has them by the names of the class
                names = {key: key for key in read.collections} | names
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

    instance(running=False).check()
    try:
        result = conclude(instance(running=True).evaluate(), metrics)
    except EvaluationInvalid as exc:
        result = conclude({} if exc.result is None else exc.result, metrics, str(exc))
    except EvaluationFailed as exc:
        return EvaluationResult.failed(str(exc))
    expected = declared_artifacts(cls) or {}
    wrong = set(result.artifacts) - set(expected)
    if result.status == "valid":
        wrong |= set(expected) - set(result.artifacts)
    if wrong:
        raise EvaluationContractError(
            f"evaluate() returned the artifacts {sorted(result.artifacts)}, but the class declares "
            f"{sorted(expected)}"
        )
    for name, path in result.artifacts.items():
        _file(path, f"the artifact {name}")
    return result


def _file(given: object, what: str) -> Path:
    if not isinstance(given, (str, Path)):
        raise EvaluationContractError(f"{what} must be a path, got {given!r}")
    path = Path(given).expanduser().absolute()
    if not path.exists():
        raise EvaluationContractError(f"{what}: {path} does not exist")
    return path


def _artifact(ref: str, given: object, what: str) -> Artifact:
    path = _file(given, what)
    return Artifact(ref, path, path.stat().st_size)


def _sample(name: str, stage: str, given: object, events: tuple[Event, ...] | None) -> RoleInput:
    """The sample ``name``, whose events are in the file ``given`` or are ``events``."""
    if events is not None:
        return RoleInput(name, stage=stage, events=len(events) or None)
    made = _artifact(f"{name}/{stage}#events", given, f"inputs: {name}")
    return RoleInput(name, stage=stage, artifacts={stage: made})


def _evaluation(name: str, given: Values | Result, read: Role) -> RoleInput:
    """The evaluation ``name`` that returned ``given``, of which an input reads ``read``."""
    returned = given if isinstance(given, Result) else Result(given)
    for what, wanted, there in (
        ("metric", read.metrics, returned.values),
        ("artifact", read.artifacts, returned.artifacts),
    ):
        if set(wanted) != set(there):
            raise EvaluationContractError(
                f"inputs: {name} reads the {what}s {sorted(wanted)}, but {sorted(there)} are given"
            )
    return RoleInput(
        binding=name,
        measurements=conclude(returned, read.metrics).measurements,
        artifacts={
            key: _artifact(f"{name}#{key}", path, f"inputs: {name}: {key}")
            for key, path in returned.artifacts.items()
        },
    )
