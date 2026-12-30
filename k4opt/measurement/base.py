"""The class that a measurement is made from, and what is read of it."""

from __future__ import annotations

import inspect
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, ClassVar, NoReturn, get_origin

from k4opt.measurement.declarations import (
    NEEDED,
    Artifact,
    Collection,
    Events,
    Geometry,
    Input,
    Metric,
    Part,
    Results,
    SettingPart,
)
from k4opt.measurement.errors import InconclusiveError, InvalidError
from k4opt.measurement.values import NOWHERE, Sample, Value, raw_of
from k4opt.study.errors import StudyError
from k4opt.study.schema import near
from k4opt.study.values import NUMBER

if TYPE_CHECKING:
    import numpy as np

RESERVED = ("k4opt", "rng", "workdir", "check", "measure", "invalid", "inconclusive")
"""The names that belong to k4Opt in every class."""


@dataclass(frozen=True)
class Declared:
    """What a class declares, by kind, each by its name and in the order it is written."""

    inputs: Mapping[str, Input[Any]]
    collections: Mapping[str, Collection]
    geometry: Mapping[str, Geometry]
    settings: Mapping[str, SettingPart]
    metrics: Mapping[str, Metric]
    artifacts: Mapping[str, Artifact]

    @property
    def lead(self) -> str | None:
        """The input that decides how often the class is measured; ``None`` without inputs."""
        return next((name for name, each in self.inputs.items() if not each.follows), None)

    @property
    def taken(self) -> Mapping[str, Part]:
        """All that a study gives, under ``with:``."""
        return {**self.inputs, **self.collections, **self.settings}


class Configured:
    """A class whose attributes say what it takes; the constructor takes exactly that."""

    k4opt: ClassVar[Declared]

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if cls.__module__ != __name__:
            cls.k4opt = _declared(cls)


def _of(parts: Mapping[str, Part], kind: type[Any]) -> dict[str, Any]:
    return {name: part for name, part in parts.items() if isinstance(part, kind)}


def _declared(cls: type) -> Declared:
    """What ``cls`` and the classes it is made from declare; raises :class:`TypeError` for what
    does not fit together."""
    parts: dict[str, Part] = {}
    kinds: dict[str, Any] = {}
    for base in reversed(cls.__mro__):
        if not issubclass(base, Configured):
            for name, value in vars(base).items():
                if isinstance(value, Part):
                    message = (
                        f"{base.__name__}.{name} is only read if {base.__name__} is a Measurement"
                    )
                    raise TypeError(f"{cls.__name__}: {message}")
        elif base.__module__ != __name__:
            _read(base, parts, kinds)
    try:
        for name in parts:
            if name in RESERVED:
                raise TypeError(f"{name} is k4Opt's own name")
        declared = Declared(
            inputs=_of(parts, Input),
            collections=_of(parts, Collection),
            geometry=_of(parts, Geometry),
            settings=_of(parts, SettingPart),
            metrics=_of(parts, Metric),
            artifacts=_of(parts, Artifact),
        )
        _check(declared)
    except (TypeError, StudyError) as exc:
        text = exc.without_place() if isinstance(exc, StudyError) else str(exc)
        raise TypeError(f"{cls.__name__}: {text}") from None
    return declared


def _read(base: type, parts: dict[str, Part], kinds: dict[str, Any]) -> None:
    """Add what ``base`` itself declares, over what the classes before it do."""
    try:
        annotations = inspect.get_annotations(base, eval_str=True)
    except Exception as exc:
        raise TypeError(f"{base.__name__}: an annotation cannot be read: {exc}") from exc
    own = {
        name: kind
        for name, kind in annotations.items()
        if not name.startswith("_") and ClassVar not in (kind, get_origin(kind))
    }
    for name, value in vars(base).items():
        if isinstance(value, Part) and not isinstance(value, SettingPart):
            parts[name] = value
        elif name in own:
            kinds[name] = own[name]
            parts[name] = _setting(name, value, parts.get(name))
        elif isinstance(value, SettingPart):
            raise TypeError(f"{base.__name__}: {name} needs a type: {name}: float = Setting(...)")
        elif name in parts:
            if isinstance(parts[name], SettingPart):  # threshold = 0.1 below threshold: float
                parts[name] = _setting(name, value, parts[name])
            else:
                del parts[name]  # a method in its place
    for name, kind in own.items():
        if name not in vars(base):
            kinds[name] = kind
            parts[name] = _setting(name, NEEDED, parts.get(name))
    for name, part in parts.items():
        if isinstance(part, SettingPart) and part.type is None:
            try:
                part.prepare(kinds[name])
            except (TypeError, StudyError) as exc:
                text = exc.without_place() if isinstance(exc, StudyError) else str(exc)
                raise TypeError(f"{base.__name__}.{name}: {text}") from None


def _setting(name: str, value: object, before: Part | None) -> SettingPart:
    """The setting that ``name: type = value`` declares; a value alone keeps the unit and limits of
    the setting it replaces."""
    if isinstance(value, SettingPart):
        return value
    if isinstance(before, SettingPart):
        part = SettingPart(before.unit, before.text, value, before.min, before.max)
    else:
        part = SettingPart(NUMBER, "", value, None, None)
    part.name = name
    return part


def _check(declared: Declared) -> None:
    leading = [name for name, each in declared.inputs.items() if not each.follows]
    if declared.inputs and len(leading) != 1:
        which = f"{' and '.join(leading)} do not say" if leading else "all of them say"
        raise TypeError(
            "one input decides how often the class is measured, the others follow it: "
            f"{which} follows=True"
        )
    for name, each in declared.inputs.items():
        if each.along in declared.settings:
            raise TypeError(f"{each.along} is an axis of {name}, so a setting needs another name")
        if isinstance(each, Events):
            for collection in each.collections:
                if collection not in declared.collections.values():
                    raise TypeError(f"{name} reads a collection that is no attribute of the class")
    axes = {each.along for each in declared.inputs.values()}
    lists = {
        name
        for name, each in declared.settings.items()
        if get_origin(each.type) is list or getattr(each.type, "__name__", "") == "Bins"
    }
    for name, metric in declared.metrics.items():
        if metric.along is not None and metric.along not in axes | lists:
            raise TypeError(
                f"{name}: no input is combined along {metric.along}, and no list has that name"
            )
        if isinstance(metric.unit, Results) and metric.unit not in declared.inputs.values():
            raise TypeError(f"{name} has the unit of an input that is no attribute of the class")


class Measurement(Configured):
    """A measurement: what it reads, its settings and its metrics are attributes of the class, and
    :meth:`measure` returns the metrics. A test makes one as a study does, and calls it::

        result = PhotonShower(photons=Sample(events), hits="ECal", threshold="70 keV")()
    """

    def __init__(self, **given: Any) -> None:
        cls, declared = type(self), type(self).k4opt
        takes = {**declared.taken, **declared.geometry}
        for name in given:
            if name not in takes:
                untyped = hasattr(cls, name) and not isinstance(getattr(cls, name), Part)
                hint = (
                    f"it has no type: write {name}: float = ..." if untyped else near(name, takes)
                )
                raise TypeError(f"{cls.__name__} takes no {name}; {hint}")
        for name, part in takes.items():
            default = getattr(part, "default", None)
            value = given.get(name, default)
            if name not in given and (default is None or default is NEEDED):
                raise TypeError(f"{cls.__name__} needs {name}")
            try:
                self.__dict__[name] = _given(part, value)
            except StudyError as exc:
                raise TypeError(f"{cls.__name__}: {exc.without_place()}") from None
            except TypeError as exc:
                raise TypeError(f"{cls.__name__}: {name}: {exc}") from None
        self.check()

    @cached_property
    def rng(self) -> np.random.Generator:
        """Random numbers, the same each time this measurement is repeated."""
        import numpy as np

        return np.random.default_rng(0)

    @cached_property
    def workdir(self) -> Path:
        """An empty directory for the files the class writes."""
        return Path(tempfile.mkdtemp(prefix="k4opt-"))

    def check(self) -> None:
        """Compare settings with each other; raise :class:`TypeError` for what does not fit."""

    def measure(self) -> Mapping[str, Any] | None:
        """The metrics by name: a :class:`Value`, a number, or ``{entry: value}`` for a curve."""
        raise NotImplementedError(f"{type(self).__name__} has no measure()")

    def invalid(self, why: str) -> NoReturn:
        """Say that this detector is wrong."""
        raise InvalidError(why)

    def inconclusive(self, why: str) -> NoReturn:
        """Say that this measurement cannot tell."""
        raise InconclusiveError(why)

    def __call__(self) -> Any:
        """Measure, and return what was measured: each metric as an attribute."""
        cls, declared = type(self), type(self).k4opt
        returned = dict(self.measure() or {})
        wanted = {**declared.metrics, **declared.artifacts}
        if returned.keys() != wanted.keys():
            missing = [name for name in wanted if name not in returned]
            extra = [name for name in returned if name not in wanted]
            text = f"does not return {', '.join(missing)}" if missing else ""
            text += " and " if missing and extra else ""
            text += f"returns {', '.join(extra)}, which it does not declare" if extra else ""
            raise TypeError(f"{cls.__name__} {text}")
        result = SimpleNamespace()
        for name in wanted:
            value, metric = returned[name], declared.metrics.get(name)
            try:
                if metric is None:
                    path = Path(value)
                    if not path.is_file():
                        raise TypeError(f"{path} was not written")
                    setattr(result, name, path)
                elif metric.along is None:
                    setattr(result, name, _value(value))
                else:
                    setattr(result, name, self._curve(value, metric.along))
            except (TypeError, ValueError) as exc:
                raise type(exc)(f"{cls.__name__}.{name}: {exc}") from None
        return result

    def _curve(self, value: object, along: str) -> dict[Any, Value]:
        if not isinstance(value, Mapping):
            raise TypeError(f"it is a curve along {along}: return {{entry: value}}")
        declared = type(self).k4opt
        inputs = [name for name, each in declared.inputs.items() if each.along == along]
        entries = [list(getattr(self, name)) for name in inputs or [along]]
        for each in entries:
            if len(each) == len(value) and all(entry in value for entry in each):
                return {entry: _value(value[entry]) for entry in each}
        raise TypeError(
            f"it needs one value for each entry of {' or '.join(inputs or [along])}, with the "
            "entry itself as the key; Value.missing(why) for one that cannot be measured"
        )


def _value(value: object) -> Value:
    return value if isinstance(value, Value) else Value(value)


def _given(part: Part, value: Any) -> Any:
    """What the attribute of ``part`` holds in an instance that was given ``value``."""
    if isinstance(part, SettingPart):
        return part.convert(raw_of(value), NOWHERE)
    if isinstance(part, Collection):
        names = value if isinstance(value, list) else [value]
        if not names or not all(isinstance(name, str) and name for name in names):
            raise TypeError(f"takes the name of a collection, or a list of names, got {value!r}")
        return value
    if isinstance(part, Input):
        kind = Sample if isinstance(part, Events) else Value
        if part.along is None:
            if not isinstance(value, kind):
                raise TypeError(f"takes one {kind.__name__}, got {type(value).__name__}")
            return value
        entries = list(value) if isinstance(value, list | tuple) else [value]
        if not all(isinstance(entry, kind) for entry in entries):
            raise TypeError(f"takes a list of {kind.__name__}s, one for each {part.along}")
        if len(entries) < part.min_points:
            raise TypeError(
                f"needs at least {part.min_points} values of {part.along}, got {len(entries)}"
            )
        return entries
    return value
