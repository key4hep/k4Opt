"""The base class for evaluators.

An evaluator is a subclass of :class:`Evaluator` with a ``name``, a ``version`` and an ``evaluate``
method. What it declares is on its class, read without creating it
(:mod:`k4opt.evaluation.declaration`):

* ``title`` names the measurement in words, and ``labels = {"Detector": ["ECAL"]}`` says what it is
  for; a :func:`~k4opt.evaluation.Setting`, a ``Collection`` and a ``Role`` take ``about``, what
  each is: for those who look for an evaluator and have to fill these in;
* ``required = True`` says that a problem should mark it ``required: true``, as for a check whose
  failure makes a candidate useless; the problem decides, and k4OptHub shows it with the mark;
* ``collections = {"hits": Collection("SimCalorimeterHit")}`` declares the EDM4hep collections
  the evaluator reads from the file of its stage, by role: the problem names each one (or a
  ``default`` does), and ``self.events(request)`` yields every event with them as attributes
  (``event.hits``), all read from that one event;
* an attribute with a type is a setting (:mod:`k4opt.evaluation.settings`): ``cut: float = 0.5``,
  or ``threshold: float = Setting(unit="GeV", above=0)``, which the problem must give.
  ``self.threshold`` is its value, checked before anything runs, and cannot be changed;
* ``metrics = {"hit_cells": "1"}`` maps each metric to its unit;
* ``artifacts = {"histogram": "shower widths, JSON {edges, counts}"}`` names the files a
  ``valid`` result returns, each with what it holds: every one, written in ``request.workdir``,
  and no other;
* ``roles = {"signal": Role(metrics=["yield"])}`` makes it a combined evaluator,
  which reads no stage but the results of other evaluations, by role: the problem says which
  ones, and ``request.roles["signal"]`` holds them (:class:`~k4opt.evaluation.Role`). With
  ``Role(stage="simulation", many=True)`` it reads the files of several samples itself, and its
  ``collections`` are of these: ``self.events(request, item)`` yields the events of one;
* ``evaluate`` returns ``{"hit_cells": Mean(cells)}``, a value for each metric, or a
  :class:`~k4opt.evaluation.Result` with diagnostics and files as well
  (:mod:`k4opt.evaluation.results`);
* ``self.reject(...)`` in ``check`` rejects the candidate before anything of it runs;
  ``self.invalid(...)`` and ``self.fail(...)`` end an evaluation with that status.

``request.read(stage, collection, type)`` reads one collection of any stage's file; collections
read that way are not matched up event by event.

An instance is created with the settings of a candidate, and its ``check`` called, in the
session's own process, before anything of the candidate is created. Another one is created where the
evaluation runs (a worker process, or that same process), and its ``evaluate`` called once.
"""

from __future__ import annotations

import dataclasses
import inspect
from abc import abstractmethod
from collections.abc import Iterator, Mapping, Sequence
from typing import Any, ClassVar, NoReturn

from k4opt.evaluation.declaration import (
    DECLARED,
    Collection,
    Metric,
    Role,
    collection_names,
    collections_stage,
    declared_collections,
)
from k4opt.evaluation.edm4hep import Event, read_events
from k4opt.evaluation.errors import (
    CandidateRejected,
    EvaluationContractError,
    EvaluationFailed,
    EvaluationInvalid,
    FileUnread,
    ReaderUnavailable,
)
from k4opt.evaluation.models import EvaluationRequest, RoleInput
from k4opt.evaluation.results import Returned


def _named(events: Iterator[Event], label: str) -> Iterator[Event]:
    """``events`` of the input ``label``, which an error of reading them names: the files of all
    samples have the same name."""
    try:
        yield from events
    except ReaderUnavailable:  # says nothing about this file
        raise
    except FileUnread as exc:
        raise FileUnread(f"{label}: {exc}", exc.path) from exc
    except EvaluationFailed as exc:
        raise EvaluationFailed(f"{label}: {exc}") from exc


def _make_dataclass(cls: type) -> None:
    """Make the evaluator class ``cls`` a frozen dataclass of its settings. Raises
    :class:`EvaluationContractError` for one whose settings could not be what they look like."""
    label = cls.__qualname__
    for method in ("__init__", "__post_init__"):
        if method in vars(cls):
            raise EvaluationContractError(
                f"{label} has an {method}(): k4opt creates an evaluator with its settings; prepare "
                "what it needs in evaluate()"
            )
    own = inspect.get_annotations(cls)
    for name in own:
        if (name in DECLARED or name in vars(Evaluator)) and not _is_class_var(own[name]):
            fix = "leave out its type" if name in DECLARED else "give the setting another name"
            raise EvaluationContractError(f"{label}.{name} is k4opt's own and no setting: {fix}")
    inherited: dict[str, dataclasses.Field[Any]] = {}  # as dataclass() takes them from the bases
    for base in reversed(cls.__mro__[1:]):
        _check_base(cls, base)
        if dataclasses.is_dataclass(base):
            for name in vars(base).get("__dataclass_fields__", {}):
                inherited.pop(name, None)  # it may be a constant there (ClassVar)
            inherited |= {field.name: field for field in dataclasses.fields(base)}
    for field in inherited.values():
        _check_overridden(cls, field, own)
    for name, value in vars(cls).items():
        if isinstance(value, dataclasses.Field) and name not in own:
            raise EvaluationContractError(
                f"{label}.{name} needs a type: write {name}: float = Setting(...)"
            )
    try:
        dataclasses.dataclass(frozen=True, kw_only=True, eq=False)(cls)
    except ValueError as exc:  # a list, a dict or a set as a default
        name = next((name for name in own if f" {name} " in str(exc)), "a setting")
        raise EvaluationContractError(
            f"{label}.{name}: a default cannot be a list or a dict: write a tuple, (1, 2), or "
            "Setting({...})"
        ) from None
    for field in dataclasses.fields(cls):
        name = field.name
        if name in own and name in vars(cls):  # cls.name would be the default, whatever is given
            delattr(cls, name)
        for base in cls.__mro__[1:]:
            kind = inspect.get_annotations(base).get(name)
            if name in vars(base) or (kind is not None and _is_class_var(kind)):
                raise EvaluationContractError(
                    f"{label}.{name} is a setting, but in its base {base.__qualname__} it is "
                    "none: make it a setting there too, or give the setting another name"
                )
        nearest = next(base for base in cls.__mro__ if name in inspect.get_annotations(base))
        if vars(nearest)["__dataclass_fields__"][name] is not field:
            raise EvaluationContractError(
                f"{label}.{name}: its bases declare it differently; write {name}: ... = ... in "
                f"{label} itself"
            )
    cls.__setattr__ = _refuse_to_set  # type: ignore[assignment,method-assign]


def _refuse_to_set(self: object, name: str, value: object) -> NoReturn:
    raise dataclasses.FrozenInstanceError(
        f"self.{name} cannot be set: an evaluator keeps nothing on self; use a local variable"
    )


def _check_base(cls: type, base: type) -> None:
    """Raise :class:`EvaluationContractError` for a ``base`` of ``cls`` that is no evaluator and
    has settings, which would be none in ``cls``."""
    if issubclass(base, Evaluator):
        return
    typed = [n for n, kind in inspect.get_annotations(base).items() if not _is_class_var(kind)]
    typed += [name for name, value in vars(base).items() if isinstance(value, dataclasses.Field)]
    if typed:
        raise EvaluationContractError(
            f"{cls.__qualname__}: {typed[0]} of its base {base.__qualname__} is a setting only in "
            f"an evaluator: write class {base.__name__}(Evaluator)"
        )


def _is_class_var(annotation: object) -> bool:
    return "ClassVar" in str(annotation)


def _check_overridden(cls: type, field: dataclasses.Field[Any], own: Mapping[str, object]) -> None:
    """Raise :class:`EvaluationContractError` if ``cls``, whose annotations are ``own``, changes the
    setting ``field`` of a base in a way that would not do what it looks like: a default without
    the type would be ignored, and the unit and limits of the base would be lost silently."""
    name, given = field.name, vars(cls).get(field.name)
    kept = {
        key: value for key, value in field.metadata.items() if key != "about" and value is not None
    }
    if name in own:
        if not kept or isinstance(given, dataclasses.Field) or _is_class_var(own[name]):
            return
        problem = "has a unit or limits in its base, which this would drop: write them again"
    elif name in vars(cls):
        problem = "is a setting of its base: write its type again to give it another default"
    else:
        return
    if kept and not isinstance(given, dataclasses.Field):
        said = [repr(given)] if name in vars(cls) else []
        said += [f"{key}={value!r}" for key, value in kept.items()]
        written = f"Setting({', '.join(said)})"
    else:
        written = "Setting(...)" if isinstance(given, dataclasses.Field) else repr(given)
    raise EvaluationContractError(f"{cls.__qualname__}.{name} {problem}, {name}: ... = {written}")


class Evaluator:
    """Base class of evaluators; see the module documentation. ``name`` and ``version`` are
    required; ``stage`` (the pipeline stage it reads), ``collections``, ``metrics``, ``artifacts``
    and ``roles`` (a combined evaluator's inputs) are optional, each plain data on the class. Every
    other attribute with a type is a setting."""

    name: ClassVar[str]
    version: ClassVar[str]
    title: ClassVar[str | None] = None
    about: ClassVar[str | None] = None
    labels: ClassVar[Mapping[str, Sequence[str]] | None] = None
    required: ClassVar[bool] = False
    stage: ClassVar[str | None] = None
    collections: ClassVar[Mapping[str, Collection] | None] = None
    metrics: ClassVar[Mapping[str, str | Metric] | None] = None
    artifacts: ClassVar[Mapping[str, str] | None] = None
    roles: ClassVar[Mapping[str, Role] | None] = None

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        _make_dataclass(cls)

    @abstractmethod
    def evaluate(self, request: EvaluationRequest) -> Returned:
        """Measure the candidate of ``request``; every evaluator implements it."""
        raise NotImplementedError

    def check(self, request: EvaluationRequest) -> None:
        """Check what a candidate gives this evaluator, before anything of the candidate is
        created; ``self.reject("...")`` rejects the candidate.

        The type, unit and limits of each setting are checked already: this is for rules beyond
        them, such as one setting that must be below another. It is called in the session's own
        process and without a time limit, so keep it to inexpensive checks of the settings and the
        request (its collections, events, seed and sample properties): no files, geometry or
        physics, which belong in ``evaluate()``."""

    def extra_metrics(self) -> Mapping[str, str | Metric]:
        """More ``{metric: unit}``, for metrics whose names depend on the settings, such as a
        resolution at each energy a setting lists. It is called once, when the study starts, and
        may not read a setting that a parameter sets: every candidate has the same metrics."""
        return {}

    def reject(self, message: str) -> NoReturn:
        """Reject the candidate (in ``check`` only): it cannot be evaluated, nothing of it runs,
        and an optimizer goes on with the next."""
        raise CandidateRejected(message)

    def events(self, request: EvaluationRequest, item: RoleInput | None = None) -> Iterator[Event]:
        """Each event of the file of ``stage``, or of ``item``, a stage a role of a combined
        evaluator reads, with the declared ``collections`` as attributes (``event.hits``), all
        read from that one event; see :func:`~k4opt.evaluation.edm4hep.read_events`."""
        declared, stage = declared_collections(self), collections_stage(self)
        if stage is None or not declared:
            raise EvaluationContractError(
                "events() needs stage = <stage> and collections = {role: Collection(type)}"
            )
        if self.stage is None:
            if item is None or item.stage is None:
                raise EvaluationContractError(
                    "events() of a combined evaluator needs an item of a role that reads a stage: "
                    "self.events(request, item)"
                )
            if item.stage not in item.artifacts:
                raise EvaluationContractError(f"{item.label}: its {item.stage} file is missing")
            path = item.artifacts[item.stage].path
        elif item is not None:
            raise EvaluationContractError("events(): only a combined evaluator reads items")
        elif stage not in request.inputs:
            raise EvaluationContractError(f"inputs[{stage!r}] is missing")
        else:
            path = request.inputs[stage]
        names = collection_names(self, request.collections)
        wanted = {role: (names[role], declared[role].podio_type) for role in declared}
        events = read_events(path, wanted)
        return events if item is None else _named(events, item.label)

    def invalid(self, message: str, result: Returned | None = None) -> NoReturn:
        """End the evaluation: it ran, but its result is not usable. ``result``, anything
        ``evaluate`` may return, keeps what was found out all the same."""
        raise EvaluationInvalid(message, result)

    def fail(self, message: str) -> NoReturn:
        """End the evaluation: the execution failed."""
        raise EvaluationFailed(message)
