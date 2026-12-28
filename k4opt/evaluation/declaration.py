"""What an evaluator implementation declares of itself: read from its class, kept as plain data.

An evaluator declares on its class: ``name`` and ``version``, a ``title``, ``about`` (how it
measures, in a sentence or two) and ``labels`` (by group: ``{"Detector": ["ECAL"]}``) for those who
look for one or read what it measured, its inputs (:mod:`k4opt.evaluation.inputs`), its settings
(:mod:`k4opt.evaluation.settings`), its ``metrics`` with their units (:class:`Metric`, to say what
one is) and the ``artifacts`` a ``valid`` result returns. k4opt reads them from the class, never
from an instance, and without running any of the class's code (:func:`check_class`): binding an
evaluator to a problem creates nothing, and an instance, created only where an evaluation runs,
cannot declare otherwise.

:class:`Declaration` is the scientific part of that contract in a normalized form: the name and
version, the stage and the roles (what its inputs read: :func:`declared_stage`,
:func:`declared_roles`), the metrics with their units and the names of the artifacts. It
also holds what the evaluator says of itself and of its metrics, which a record keeps for its
readers and nothing is checked against.
:meth:`Declaration.of` reads it from a class, :meth:`~Declaration.to_dict` writes it as a record
holds it and :meth:`Declaration.from_dict` reads it back, so a record is checked against what its
implementation declared without that implementation. Nothing in it is Python-specific: the
settings, the :class:`Collection` objects and
what each artifact holds stay with the class that declared them.
"""

from __future__ import annotations

import inspect
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from k4opt.errors import K4OptError
from k4opt.evaluation.errors import EvaluationContractError, Verdict
from k4opt.evaluation.inputs import (
    Collection,
    Events,
    Geometry,
    Input,
    Results,
    Role,
    check_about,
    is_name,
)
from k4opt.evaluation.models import check_output_name
from k4opt.evaluation.settings import declared_settings
from k4opt.frozen import FrozenMap, Json
from k4opt.usercode import raised

DECLARED = (
    "name", "version", "title", "about", "labels", "required", "metrics", "artifacts",
)  # fmt: skip
"""What an evaluator class declares, as plain data on the class."""


def described(names: list[str], about: Mapping[str, str | None]) -> str:
    """``names`` for a message, with what each is where its evaluator says so."""
    said = "; ".join(f"{name}: {about[name]}" for name in names if about.get(name))
    return f"{names}" + (f" ({said})" if said else "")


@dataclass(frozen=True, slots=True)
class Metric:
    """A metric an evaluator declares: its ``unit`` (``"mm"``, ``"1"`` for a dimensionless one)
    and, in ``about``, what it is: ``"Share of the events in which both photons are found"``. A
    metric that needs no words is declared as its unit alone."""

    unit: str
    about: str | None = None


def declared_inputs(cls: Any) -> dict[str, Input[Any]]:
    """The inputs the evaluator class ``cls`` declares, by name, a base's first."""
    found: dict[str, Input[Any]] = {}
    for owner in reversed(cls.__mro__):
        for name, value in vars(owner).items():
            if isinstance(value, Input):
                found[name] = value
            else:
                found.pop(name, None)  # what a subclass gives another meaning
    return found


def declared_stage(cls: Any) -> str | None:
    """The stage of an evaluator that measures each sample on its own: its only input is the
    ``Events`` of one sample. ``None`` for any other, which measures the candidate."""
    read = [each for each in declared_inputs(cls).values() if not isinstance(each, Geometry)]
    if len(read) == 1 and isinstance(read[0], Events) and not read[0].many:
        return read[0].stage
    return None


def declared_roles(cls: Any) -> dict[str, Role] | None:
    """What each input of an evaluator that measures the candidate from samples or other
    evaluations must be given, by name; ``None`` for one that measures each sample on its own, or
    reads neither."""
    if declared_stage(cls) is not None:
        return None
    return {
        name: each.role
        for name, each in declared_inputs(cls).items()
        if isinstance(each, (Events, Results))
    } or None


def declared_collections(cls: Any) -> dict[str, Collection]:
    """The collections the inputs of ``cls`` read, by name."""
    return {
        name: collection
        for each in declared_inputs(cls).values()
        if isinstance(each, Events)
        for name, collection in each.collections.items()
    }


def collection_names(evaluator: object, given: Mapping[str, Json]) -> dict[str, str]:
    """The collection each role of ``evaluator`` reads: the one the problem names in ``given``,
    or the declared default. Raises :class:`EvaluationContractError` for an unknown or missing
    role or a name that is not text."""
    declared = declared_collections(evaluator)
    unknown = [role for role in given if role not in declared]
    missing = [r for r, c in declared.items() if c.default is None and r not in given]
    if unknown or missing:
        about = {role: collection.about for role, collection in declared.items()}
        raise EvaluationContractError(
            f"collections: expected {sorted(declared)}"
            + (f", unknown {unknown}" if unknown else "")
            + (f", missing {described(missing, about)}" if missing else "")
        )
    names: dict[str, str] = {}
    for role, collection in declared.items():
        name = given.get(role, collection.default)
        if not isinstance(name, str) or not name.strip():
            raise EvaluationContractError(
                f"collections.{role}: must be the name of a collection, got {name!r}"
            )
        names[role] = name
    return names


def metric_units(evaluator: object) -> dict[str, str] | None:
    """The ``metrics`` that ``evaluator`` declares, each with its unit; ``None`` if it declares
    none. Not those its settings add (:func:`declared_metrics`)."""
    declared = getattr(evaluator, "metrics", None)
    if declared is None:
        return None
    return {key: metric.unit for key, metric in _units(declared, "metrics").items()}


def _planned(
    cls: Any, settings: Mapping[str, object], varied: Mapping[str, str], read: dict[str, None]
) -> Any:
    """An instance of ``cls`` as there is one before any candidate: with ``settings``, but none of
    those ``varied``. Reading one of these is noted in ``read``, also where the evaluator catches
    the error, and refused."""

    def unknown(name: str) -> property:
        def get(_: object) -> object:
            read[name] = None
            raise EvaluationContractError(f"{name} has no value before a candidate")

        return property(get)

    probe: Any = type(cls.__name__, (cls,), {"__module__": cls.__module__})
    for name in varied:
        setattr(probe, name, unknown(name))
    instance = object.__new__(probe)
    vars(instance).update(settings)
    for name, each in declared_settings(cls).items():
        if each.is_file and settings.get(name) is not None:
            vars(instance)[name] = Path(str(settings[name]))
    return instance


def declared_metrics(
    cls: Any, settings: Mapping[str, object] | None = None, varied: Mapping[str, str] | None = None
) -> dict[str, Metric] | None:
    """The metrics the evaluator class ``cls`` declares, by name: its ``metrics`` and, with the
    ``settings`` of a binding, those of its ``extra_metrics()``. ``varied`` are the settings that
    parameters set, each with its parameter: ``extra_metrics()`` may not read one, since what a
    binding measures must be the same for every candidate."""
    declared = getattr(cls, "metrics", None)
    units = None if declared is None else _units(declared, "metrics")
    if settings is None:
        return units
    varied, read = varied or {}, dict[str, None]()
    extra: dict[str, Metric] = {}
    failed = None
    try:
        # read here: it may be a lazy mapping
        extra = _units(_planned(cls, settings, varied, read).extra_metrics(), "extra_metrics")
    except (Exception, Verdict) as exc:
        failed = exc
    if read:
        names = ", ".join(f"{name!r}, which {varied[name]} sets" for name in read)
        raise EvaluationContractError(
            f"extra_metrics() reads the setting {names}: every candidate must be measured by the "
            "same metrics. Give the setting one value in the problem, or return what depends on "
            "it as diagnostics"
        )
    if isinstance(failed, K4OptError):
        raise failed
    if failed is not None:
        raise EvaluationContractError(
            f"{cls.__qualname__}.extra_metrics() failed: {raised(failed, cls)}"
        ) from failed
    if clash := sorted(extra.keys() & (units or {})):
        raise EvaluationContractError(
            f"extra_metrics() names {', '.join(clash)}, which metrics has already"
        )
    return {**(units or {}), **extra} if extra else units


def _units(declared: object, what: str) -> dict[str, Metric]:
    """``declared`` (``metrics``, or what ``extra_metrics()`` returned) as ``{metric: Metric}``;
    raises :class:`EvaluationContractError` for what is not such a mapping."""
    if not isinstance(declared, Mapping):
        raise EvaluationContractError(
            f"{what}: declare a mapping of metric to its unit, such as "
            f"{{'ecal.cells': '1', 'rms': 'mm'}}; got {declared!r}"
        )
    units: dict[str, Metric] = {}
    for name, given in declared.items():
        check_output_name(name, "metric")
        metric = given if isinstance(given, Metric) else Metric(given)
        unit = metric.unit
        if not isinstance(unit, str) or not unit.strip():
            raise EvaluationContractError(
                f"metric {name}: unit must be a nonblank string such as 'mm' or '1' "
                f"(dimensionless), got {unit!r}"
            )
        check_about(f"metric {name}", metric.about)
        units[name] = metric
    return units


def declared_artifacts(evaluator: object) -> dict[str, str] | None:
    """The ``artifacts`` ``evaluator`` declares, each name with what the file holds; ``None`` if
    it declares none. Raises :class:`EvaluationContractError` for a declaration that cannot be
    read."""
    declared = getattr(evaluator, "artifacts", None)
    if declared is None:
        return None
    if not isinstance(declared, Mapping):
        raise EvaluationContractError(
            "artifacts: declare a mapping of name to what the file holds, such as "
            f"{{'histogram': 'shower widths, JSON {{edges, counts}}'}}; got {declared!r}"
        )
    for name, described in declared.items():
        check_output_name(name, "artifacts: name")
        if not isinstance(described, str) or not described.strip():
            raise EvaluationContractError(
                f"artifacts.{name}: say what the file holds, got {described!r}"
            )
    return dict(declared)


def declared_labels(evaluator: object) -> dict[str, tuple[str, ...]]:
    """The ``labels`` ``evaluator`` declares, by group; raises :class:`EvaluationContractError` for
    a declaration that cannot be read. k4opt does not say which groups and labels there are."""
    declared = getattr(evaluator, "labels", None)
    if declared is None:
        return {}
    if not isinstance(declared, Mapping) or not all(
        isinstance(group, str)
        and group.strip()
        and isinstance(labels, (list, tuple))
        and all(isinstance(label, str) and label.strip() for label in labels)
        for group, labels in declared.items()
    ):
        raise EvaluationContractError(
            f"labels: declare a list for each group, such as {{'Detector': ['ECAL']}}; "
            f"got {declared!r}"
        )
    return {group: tuple(labels) for group, labels in declared.items()}


def check_class(cls: object) -> type:
    """``cls`` if it is an evaluator class whose declarations can be read without running its
    code; :class:`EvaluationContractError` otherwise.

    It must be a subclass of :class:`~k4opt.evaluation.Evaluator` with ``name``, ``version`` and an
    ``evaluate`` method of its own. Each of :data:`DECLARED` it has must be plain data on the class
    (a string, a mapping, ``None``), not a property, a method or another descriptor, whose value
    only code could give.
    """
    from k4opt.evaluation.base import Evaluator  # which reads the declarations below

    if not isinstance(cls, type):
        # a function that builds an instance could configure it in ways the class's source,
        # which the records identify as the code that ran, does not say
        raise EvaluationContractError(
            f"got a {type(cls).__name__} object, not an evaluator class: give the class, whose "
            "source is recorded and of which k4opt creates an instance per evaluation"
        )
    label = cls.__qualname__
    if not issubclass(cls, Evaluator):
        raise EvaluationContractError(
            f"{label} is no evaluator: write class {label}(Evaluator), of k4opt.evaluation"
        )
    for method in ("evaluate", "check", "extra_metrics"):
        its = inspect.getattr_static(cls, method)
        if isinstance(its, (classmethod, staticmethod)):
            raise EvaluationContractError(
                f"{label}.{method} would not see the settings of the problem: remove the "
                f"@{type(its).__name__} above it"
            )
        if method != "evaluate" and not callable(its):
            raise EvaluationContractError(
                f"{label}.{method} must be a method; give what it is now another name"
            )
    missing = [
        member
        for member in ("name", "version", "evaluate")
        if inspect.getattr_static(cls, member, None) is None
    ]
    evaluate = inspect.getattr_static(cls, "evaluate", None)
    if missing or not callable(evaluate):
        raise EvaluationContractError(
            f"{label} is not an evaluator: needs name, version and an evaluate() method"
            + (f" (missing {', '.join(missing)})" if missing else "")
        )
    for attribute in ("name", "version"):
        value = inspect.getattr_static(cls, attribute)
        if not hasattr(type(value), "__get__") and (
            not isinstance(value, str) or not value.strip()
        ):
            raise EvaluationContractError(
                f"{label}.{attribute} must be a text in quotes that is not blank, got {value!r}"
            )
    if getattr(evaluate, "__isabstractmethod__", False):
        raise EvaluationContractError(
            f"{label} does not implement evaluate(): it inherits the abstract one of its base"
        )
    for method in ("evaluate", "check", "extra_metrics"):
        _check_takes_nothing(label, method, inspect.getattr_static(cls, method))
    for attribute in DECLARED:
        value = inspect.getattr_static(cls, attribute, None)
        if hasattr(type(value), "__get__"):
            raise EvaluationContractError(
                f"{label}.{attribute} is a {type(value).__name__}: declare it as plain data on the "
                "class, which k4opt reads without creating an instance or running its code"
            )
    title = getattr(cls, "title", None)
    if title is not None and (not isinstance(title, str) or not title.strip()):
        raise EvaluationContractError(f"{label}.title must be a text, got {title!r}")
    check_about(label, getattr(cls, "about", None))
    if "__dataclass_params__" not in vars(cls):
        raise EvaluationContractError(
            f"{label}: the __init_subclass__() of its base must call super().__init_subclass__()"
        )
    if not vars(cls)["__dataclass_params__"].frozen:
        raise EvaluationContractError(
            f"{label}: remove @dataclass, which would drop the units and limits of its settings"
        )
    required = getattr(cls, "required", False)
    if not isinstance(required, bool):
        raise EvaluationContractError(f"{label}.required must be True or False, got {required!r}")
    try:
        declared_labels(cls)
    except EvaluationContractError as exc:
        raise EvaluationContractError(f"{label}.{exc}") from None
    return cls


def _check_takes_nothing(label: str, name: str, method: object) -> None:
    """Raise unless k4opt can call ``method`` with nothing but the instance: found when the class
    is loaded, not once everything before it ran."""
    if inspect.isfunction(method):
        try:
            inspect.signature(method).bind(None)
        except TypeError:
            raise EvaluationContractError(
                f"{label}.{name} must be written as def {name}(self): what an evaluator reads are "
                "attributes, such as self.events and self.workdir"
            ) from None


@dataclass(frozen=True, slots=True)
class Declaration:
    """What an implementation declares: ``name`` and ``version``, the ``stage`` it reads
    (``None``: none), its ``metrics`` by name with the unit every measurement of
    one carries, the names of the ``artifacts`` a ``valid`` result of it returns and its
    ``roles``; ``None`` for metrics, artifacts or roles it does not declare at all. ``files`` are
    its settings that name a file."""

    name: str
    version: str
    stage: str | None = None
    metrics: Mapping[str, str] | None = None
    artifacts: tuple[str, ...] | None = None
    roles: Mapping[str, Role] | None = field(default=None)
    files: tuple[str, ...] = ()
    # not of the contract a record holds and is checked against
    title: str | None = field(default=None, compare=False)
    about: str | None = field(default=None, compare=False)
    said: Mapping[str, str] = field(default_factory=dict, compare=False)
    """What each metric is, of those the evaluator says it of."""

    def __post_init__(self) -> None:
        object.__setattr__(self, "said", FrozenMap(dict(self.said)))
        if self.metrics is not None:
            object.__setattr__(self, "metrics", FrozenMap(dict(self.metrics)))
        if self.artifacts is not None:
            object.__setattr__(self, "artifacts", tuple(self.artifacts))
        if self.roles is not None:
            object.__setattr__(self, "roles", FrozenMap(dict(self.roles)))

    @classmethod
    def of(
        cls,
        implementation: object,
        settings: Mapping[str, object] | None = None,
        varied: Mapping[str, str] | None = None,
    ) -> Declaration:
        """What the evaluator class ``implementation`` declares, read without running its code
        (:func:`check_class`), but for ``extra_metrics()``, which gives those that depend on the
        ``settings`` of a binding, if given, and may read none that a parameter sets (``varied``:
        :func:`declared_metrics`); raises
        :class:`EvaluationContractError` for a class that is no evaluator or a declaration that
        cannot be read."""
        evaluator: Any = check_class(implementation)
        artifacts = declared_artifacts(evaluator)
        metrics = declared_metrics(evaluator, settings, varied)
        return cls(
            evaluator.name,
            evaluator.version,
            declared_stage(evaluator),
            None if metrics is None else {key: metric.unit for key, metric in metrics.items()},
            None if artifacts is None else tuple(artifacts),
            declared_roles(evaluator),
            tuple(name for name, each in declared_settings(evaluator).items() if each.is_file),
            getattr(evaluator, "title", None),
            getattr(evaluator, "about", None),
            {key: metric.about for key, metric in (metrics or {}).items() if metric.about},
        )

    def to_dict(self) -> dict[str, Json]:
        """The declaration as a record holds it, by its implementation's name: all but the
        name, each metric as ``{metric, unit}``, with its ``about`` if there is one, and
        each role as ``{many, stage, metrics, artifacts}``."""
        metrics: tuple[Json, ...] | None = None
        if self.metrics is not None:
            metrics = tuple(
                {"metric": name, "unit": unit}
                | ({"about": self.said[name]} if name in self.said else {})
                for name, unit in self.metrics.items()
            )
        roles: dict[str, Json] | None = None
        if self.roles is not None:
            roles = {
                name: {
                    "many": role.many,
                    "stage": role.stage,
                    "metrics": role.metrics,
                    "artifacts": role.artifacts,
                }
                for name, role in self.roles.items()
            }
        return {
            "version": self.version,
            "title": self.title,
            "about": self.about,
            "stage": self.stage,
            "metrics": metrics,
            "artifacts": self.artifacts,
            "roles": roles,
            **({"files": self.files} if self.files else {}),
        }

    @classmethod
    def from_dict(cls, name: str, data: object, error: type[K4OptError]) -> Declaration:
        """The declaration of the implementation ``name`` that a record holds as ``data``
        (:meth:`to_dict`); raises ``error`` for data that is no such declaration."""
        where = f"implementation {name!r}"
        entry = _mapping(data, where, error)
        version, stage = entry.get("version"), entry.get("stage")
        if not isinstance(version, str) or not version.strip():
            raise error(f"{where}: version must be a nonblank string, got {version!r}")
        if stage is not None and (not isinstance(stage, str) or not stage.strip()):
            raise error(f"{where}: stage must be null or a nonblank string, got {stage!r}")
        return cls(
            name,
            version,
            stage,
            _metrics(entry.get("metrics"), where, error),
            _names(entry.get("artifacts"), f"{where}: artifacts", error),
            _roles(entry.get("roles"), where, error),
            tuple(
                _text(name, f"{where}: files", error)
                for name in _list(entry.get("files", []), f"{where}: files", error)
            ),
            _said(entry, "title", where, error),
            _said(entry, "about", where, error),
            _metrics_said(entry.get("metrics"), where, error),
        )


def _mapping(value: object, where: str, error: type[K4OptError]) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise error(f"{where} must be a mapping, got {type(value).__name__}")
    return value


def _list(value: object, where: str, error: type[K4OptError]) -> list[object]:
    """A list as JSON reads it back, or a tuple as :meth:`Declaration.to_dict` writes it."""
    if not isinstance(value, (list, tuple)):
        raise error(f"{where} must be a list, got {type(value).__name__}")
    return list(value)


def _text(value: object, where: str, error: type[K4OptError]) -> str:
    if not isinstance(value, str) or not value.strip():
        raise error(f"{where} must be a nonblank string, got {value!r}")
    return value


def _said(entry: Mapping[str, object], key: str, where: str, error: type[K4OptError]) -> str | None:
    value = entry.get(key)
    return None if value is None else _text(value, f"{where}: {key}", error)


def _metrics_said(value: object, where: str, error: type[K4OptError]) -> dict[str, str]:
    """What each of the metrics, which :func:`_metrics` has read, is said to be."""
    said = {}
    for each in [] if value is None else _list(value, f"{where}: metrics", error):
        metric = _mapping(each, f"{where}: a metric", error)
        about = _said(metric, "about", f"{where}: metric {metric['metric']}", error)
        if about is not None:
            said[str(metric["metric"])] = about
    return said


def _metrics(value: object, where: str, error: type[K4OptError]) -> dict[str, str] | None:
    if value is None:
        return None
    metrics: dict[str, str] = {}
    for index, item in enumerate(_list(value, f"{where}: metrics", error)):
        at = f"{where}: metrics[{index}]"
        entry = _mapping(item, at, error)
        metric = _output_name(entry.get("metric"), f"{at}.metric", error)
        if metric in metrics:
            raise error(f"{where}: {metric} is declared twice")
        metrics[metric] = _text(entry.get("unit"), f"{at}.unit", error)
    return metrics


def _output_name(value: object, where: str, error: type[K4OptError]) -> str:
    try:
        return check_output_name(value, f"{where}:")
    except EvaluationContractError as exc:
        raise error(str(exc)) from None


def _names(value: object, where: str, error: type[K4OptError]) -> tuple[str, ...] | None:
    if value is None:
        return None
    names = tuple(_output_name(name, where, error) for name in _list(value, where, error))
    if len(set(names)) != len(names):
        raise error(f"{where}: {list(names)} names one twice")
    return names


def _roles(value: object, where: str, error: type[K4OptError]) -> dict[str, Role] | None:
    if value is None:
        return None
    roles: dict[str, Role] = {}
    for name, item in _mapping(value, f"{where}: roles", error).items():
        if not is_name(name):  # as declared_roles() refuses it of a live evaluator
            raise error(
                f"{where}: roles: {name!r} must be a Python identifier such as signal, not a "
                "keyword"
            )
        at = f"{where}: roles.{name}"
        entry = _mapping(item, at, error)
        try:
            roles[name] = Role(  # which checks each field as a declared role's
                many=cast(bool, entry.get("many")),
                metrics=cast(Mapping[str, str], entry.get("metrics")),
                artifacts=cast(tuple[str, ...], entry.get("artifacts")),
                stage=cast(str | None, entry.get("stage")),
            )
        except EvaluationContractError as exc:
            raise error(f"{at}: {exc}") from None
    return roles
