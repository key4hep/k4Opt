"""The class that a measurement is made from, and what is read of it."""

from __future__ import annotations

import inspect
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, ClassVar, NoReturn, get_args, get_origin

from k4opt.fields import near
from k4opt.measurement.declarations import (
    MADE,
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
from k4opt.measurement.values import NOWHERE, Sample, Value, raw_of, reading
from k4opt.study.errors import StudyError

if TYPE_CHECKING:
    import numpy as np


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
    """A class whose attributes say what it takes; the constructor takes exactly that. A kind of
    such classes, a direct subclass, names what is ``reserved`` for k4Opt in all of them, and what
    of k4Opt's a class writes as its ``own``."""

    k4opt: ClassVar[Declared]

    def __init_subclass__(
        cls, reserved: Sequence[str] = (), own: Sequence[str] = (), **kwargs: Any
    ) -> None:
        super().__init_subclass__(**kwargs)
        made = vars(cls).get(MADE, ())
        if made:
            delattr(cls, MADE)
        if _is_kind(cls):
            _KINDS[cls] = _Kind(frozenset(reserved), frozenset(own))
        else:
            cls.k4opt = _declared(cls)
            _check_unbound(cls, made)


@dataclass(frozen=True, slots=True)
class _Kind:
    """The names that belong to k4Opt in each class of a kind: ``reserved`` ones, and those that a
    class writes as its ``own``."""

    reserved: frozenset[str]
    own: frozenset[str]

    def __contains__(self, name: str) -> bool:
        return name in self.reserved or name in self.own


_KINDS: dict[type, _Kind] = {}


def _check_unbound(cls: type, made: Sequence[tuple[Part, int]]) -> None:
    """Raise if a part ``made`` in the body of ``cls`` is no attribute of it: a later attribute of
    the same name took its place, or it was never bound to a name (in a list, or deleted)."""
    kept = {id(value) for value in vars(cls).values()}
    for part, line in made:
        if id(part) not in kept:
            raise TypeError(
                f"{cls.__name__}: {_kind_text(part)} made at line {line} is no attribute of the "
                "class: give each part its own name in the class"
            )


def _is_kind(cls: type) -> bool:
    return Configured in cls.__bases__


def _kind_of(cls: type) -> type:
    """The kind of ``cls``, such as :class:`Measurement`."""
    return next(each for each in cls.__mro__ if _is_kind(each))


def _before(cls: type, base: type) -> bool:
    """Whether what ``base`` holds comes before what the kind of ``cls`` does."""
    return cls.__mro__.index(base) < cls.__mro__.index(_kind_of(cls))


def _of(parts: Mapping[str, Part], kind: type[Any]) -> dict[str, Any]:
    return {name: part for name, part in parts.items() if isinstance(part, kind)}


def _declared(cls: type) -> Declared:
    """What ``cls`` and the classes it is made from declare; raises :class:`TypeError` for what
    does not fit together."""
    parts: dict[str, Part] = {}
    kinds: dict[str, Any] = {}
    names: dict[int, str] = {}  # of the inputs and collections, by the object the class body holds
    kind, k4opts = _kind_of(cls).__name__, _KINDS[_kind_of(cls)]
    for base in reversed(cls.__mro__):
        if not issubclass(base, Configured):
            for name, value in vars(base).items():
                if name in k4opts.reserved and _before(cls, base):
                    raise TypeError(f"{cls.__name__}: {base.__name__}.{name} is k4Opt's own name")
                if name in parts:
                    message = f"{base.__name__}.{name} hides what the class declares"
                    hint = f"make {base.__name__} a {kind}"
                    raise TypeError(f"{cls.__name__}: {message}; {hint}")
                if isinstance(value, Part):
                    message = f"{base.__name__}.{name} is only read if {base.__name__} is a {kind}"
                    raise TypeError(f"{cls.__name__}: {message}")
        elif base is not Configured and not _is_kind(base):
            try:
                _read(base, parts, kinds, names, k4opts)
            except TypeError as exc:
                raise TypeError(f"{base.__name__}: {exc}") from None
    for name, part in parts.items():
        if isinstance(part, SettingPart):
            try:
                part.prepare(kinds[name])
            except (TypeError, StudyError) as exc:
                raise TypeError(f"{cls.__name__}: {_about(name, exc)}") from None
    declared = Declared(
        inputs=_of(parts, Input),
        collections=_of(parts, Collection),
        geometry=_of(parts, Geometry),
        settings=_of(parts, SettingPart),
        metrics=_of(parts, Metric),
        artifacts=_of(parts, Artifact),
    )
    try:
        _check(declared)
    except TypeError as exc:
        raise TypeError(f"{cls.__name__}: {exc}") from None
    return declared


def _read(
    base: type,
    parts: dict[str, Part],
    kinds: dict[str, Any],
    names: dict[int, str],
    k4opts: _Kind,
) -> None:
    """Add what ``base`` itself declares, over what the classes before it do."""
    try:
        annotations = inspect.get_annotations(base, eval_str=True)
    except Exception as exc:
        raise TypeError(f"an annotation cannot be read: {exc}") from exc
    own = {name: value for name, value in vars(base).items() if not name.startswith("_")}
    for name in annotations:
        if name in k4opts:
            raise TypeError(f"{name} is k4Opt's own name")
    for name, value in own.items():
        may = isinstance(value, Declared) or (name in k4opts.own and not isinstance(value, Part))
        if name in k4opts and not may:
            raise TypeError(f"{name} is k4Opt's own name")
        if isinstance(value, Input | Collection) and names.setdefault(id(value), name) != name:
            if own.get(names[id(value)]) is value:
                raise TypeError(f"{names[id(value)]} and {name} are one object: write it twice")
            names[id(value)] = name
    typed = set[str]()
    for name, kind in annotations.items():
        if not name.startswith("_") and ClassVar not in (kind, get_origin(kind)):
            kinds[name] = kind
            typed.add(name)
            own.setdefault(name, NEEDED)
        elif isinstance(own.get(name), SettingPart):
            raise TypeError(f"{name} is a ClassVar, so it is no setting")
    for name, value in own.items():
        before = parts.get(name)
        if value is NEEDED and _other_kind(before):  # an annotation alone over a part types it
            continue
        # an annotation over a metric or a collection in one class only types it
        setting = not _other_kind(value) and (name in typed or isinstance(value, SettingPart))
        other = value if isinstance(before, SettingPart) else before if setting else None
        if isinstance(other, Collection) and isinstance(value, str | list):
            raise TypeError(
                f"{name} is a collection: to give its name, write {name} = {value!r} without a type"
            )
        if _other_kind(other):
            assert isinstance(other, Part)
            raise TypeError(
                f"{name} is a setting and {_kind_text(other)}, which share the attributes of the "
                "class: give one of them another name"
            )
        if isinstance(value, Part) and not isinstance(value, SettingPart):
            parts[name] = _resolved(value.named(name), names)
        elif name in typed or (
            isinstance(before, SettingPart) and _is_value(name, value, annotations)
        ):
            parts[name] = _setting(name, value, before)
        elif isinstance(value, SettingPart):
            raise TypeError(f"{name} needs a type: {name}: float = Setting(...)")
        elif isinstance(before, Collection) and isinstance(value, str | list):  # hits = "ECal"
            parts[name] = before.named(name)
            parts[name].default = value  # type: ignore[attr-defined]
        else:
            parts.pop(name, None)  # a method in its place


def _other_kind(part: object) -> bool:
    """Whether ``part`` is declared, and no setting."""
    return isinstance(part, Part) and not isinstance(part, SettingPart)


def _kind_text(part: Part) -> str:
    kinds = {Metric: "a metric", Collection: "a collection", Input: "an input"}
    kinds |= {SettingPart: "a setting"}
    found = (text for kind, text in kinds.items() if isinstance(part, kind))
    return next(found, "a file" if isinstance(part, Artifact) else "the geometry")


def _is_value(name: str, value: object, annotations: Mapping[str, object]) -> bool:
    """Whether ``name = value`` in a class body gives a setting a value, and is no method,
    property or ``ClassVar`` in its place."""
    method = callable(value) or isinstance(value, property | cached_property)
    return not method and name not in annotations


def _about(name: str, exc: Exception) -> str:
    """The message of ``exc``, which names the attribute ``name``."""
    text = exc.without_place() if isinstance(exc, StudyError) else str(exc)
    named = text.startswith(
        tuple(name + word for word in (":", " is ", " takes ", " needs ", " must "))
    )
    return text if named else f"{name}: {text}"


def _resolved(part: Part, names: Mapping[int, str]) -> Part:
    """``part`` with the names of the attributes it was given."""
    if isinstance(part, Events):
        for each in part.given:
            if id(each) not in names:
                raise TypeError(
                    f"{part.name} reads a collection that is no attribute of the class, "
                    "or whose name is used again"
                )
        part.collections = tuple(names[id(each)] for each in part.given)
    elif isinstance(part, Metric) and isinstance(part.given, Results):
        if id(part.given) not in names:
            raise TypeError(
                f"{part.name} has the unit of an input that is no attribute of the class"
            )
        part.unit_of = names[id(part.given)]
    return part


def _setting(name: str, value: object, before: Part | None) -> SettingPart:
    """The setting that ``name: type = value`` declares; what it does not say it keeps from the
    setting it replaces."""
    part = value if isinstance(value, SettingPart) else SettingPart(None, "", value)
    part = part.named(name)
    return part.over(before) if isinstance(before, SettingPart) else part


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
                if collection not in declared.collections:
                    raise TypeError(f"{name} reads {collection}, which the class does not declare")
    axes = {each.along for each in declared.inputs.values()}
    lists = {
        name
        for name, each in declared.settings.items()
        if (get_origin(each.type) is list and get_origin(get_args(each.type)[0]) is not list)
        or getattr(each.type, "__name__", "") == "Bins"
    }
    for name, metric in declared.metrics.items():
        if metric.along is not None and metric.along not in axes | lists:
            raise TypeError(
                f"{name}: no input is combined along {metric.along}, and no list has that name"
            )
        if metric.unit_of and not isinstance(declared.inputs.get(metric.unit_of), Results):
            raise TypeError(
                f"{name} has the unit of {metric.unit_of}, which is no input of results"
            )


class Measurement(
    Configured,
    reserved=("k4opt", "rng", "workdir", "invalid", "inconclusive"),
    own=("check", "measure"),
):
    """A measurement: what it reads, its settings and its metrics are attributes of the class, and
    :meth:`measure` returns the metrics. A test makes one as a study does, and calls it::

        result = PhotonShower(photons=Sample(events), hits="ECal", threshold="70 keV")()
    """

    __rng: np.random.Generator | None
    __workdir: Path | None
    __seed = 0
    __place: Path | None = None  # where a study lets it write
    __lists: dict[str, list[Any]]  # as they were given, whatever the class does with its own

    def __init__(self, **given: Any) -> None:
        declared = type(self).k4opt
        takes = {**declared.taken, **declared.geometry}
        configure(self, takes, given)
        _read_files(self)
        along = {metric.along for metric in declared.metrics.values()}
        along |= {name for name, each in declared.inputs.items() if each.along}
        self.__lists = {name: list(getattr(self, name)) for name in takes if name in along}
        self.__made = True
        self.__new()
        if not _missing(self):
            self.check()

    @property
    def rng(self) -> np.random.Generator:
        """Random numbers, the same each time this measurement is repeated."""
        import numpy as np

        if self.__rng is None:
            self.__rng = np.random.default_rng(self.__seed)
        return self.__rng

    @property
    def workdir(self) -> Path:
        """An empty directory for the files the class writes."""
        if self.__workdir is None:
            self.__workdir = self.__place or Path(tempfile.mkdtemp(prefix="k4opt-"))
        return self.__workdir

    def __new(self) -> None:
        """Start again: the same random numbers, and an empty directory, each time."""
        self.__rng = None
        self.__workdir = None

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
        if "_Measurement__made" not in vars(self):
            message = "its __init__ has to call super().__init__(**given); it is no @dataclass"
            raise TypeError(f"{cls.__name__}: {message}")
        self.__new()
        if why := _missing(self):
            return SimpleNamespace(
                {name: _no_value(self, metric, why) for name, metric in declared.metrics.items()}
                | dict.fromkeys(declared.artifacts)
            )
        try:
            returned = self.measure()
        except AttributeError as exc:
            if exc.name == "fail" and exc.obj is self:  # a class that calls self.fail()
                exc.args = (f"{cls.__name__} has no fail(): raise an exception, such as {_FAIL}",)
            raise
        if not isinstance(returned, Mapping):
            if returned is not None or declared.metrics or declared.artifacts:
                got = "nothing" if returned is None else type(returned).__name__
                raise TypeError(f"{cls.__name__}.measure returns {{name: value}}, got {got}")
            returned = {}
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
                    if not isinstance(value, str | Path):
                        raise TypeError(f"it is a file: return its path, got {value!r}")
                    path = (self.workdir / value).resolve()
                    if not path.is_relative_to(self.workdir.resolve()):
                        raise TypeError(f"{path} is not in self.workdir")
                    if not path.is_file():
                        raise TypeError(f"{path} was not written")
                    setattr(result, name, path)
                elif metric.along is None:
                    setattr(result, name, _value(value))
                else:
                    setattr(result, name, _curve(self, value, metric.along))
            except (TypeError, ValueError) as exc:
                raise type(exc)(f"{cls.__name__}.{name}: {exc}") from None
        return result


_FAIL = "ValueError(why), to say that the measurement failed"


def measured(made: Measurement, seed: int, workdir: Path) -> Any:
    """What ``made`` measures in a study, with random numbers of ``seed`` and files in
    ``workdir``."""
    vars(made).update(_Measurement__seed=seed, _Measurement__place=workdir)
    return made()


def entries_of(part: SettingPart, value: Any) -> list[Any]:
    """What a class goes along that is given ``value`` for the list ``part``."""
    return list(_given(part, part.default if value is None else value))


# These are functions, so that a class can give its own methods any name that starts with _.


def _lists(made: Measurement) -> dict[str, list[Any]]:
    """What ``made`` was given to go along, by attribute, also if it has sorted or cut its own."""
    given: dict[str, list[Any]] = vars(made)["_Measurement__lists"]
    return given


def configure(made: Configured, takes: Mapping[str, Part], given: Mapping[str, Any]) -> None:
    """Set each attribute of ``made`` that it ``takes`` to what is ``given``, or its default."""
    cls = type(made)
    for name in given:
        if name not in takes:
            raise TypeError(f"{cls.__name__} takes no {name}; {_no_setting(cls, name, takes)}")
    for name, part in takes.items():
        default = getattr(part, "default", None)
        value = given.get(name, default)
        needed = default is NEEDED or (default is None and not getattr(part, "optional", False))
        if name not in given and needed:
            raise TypeError(f"{cls.__name__} needs {name}")
        try:
            vars(made)[name] = _given(part, value)
        except (TypeError, StudyError) as exc:
            raise TypeError(f"{cls.__name__}: {_about(name, exc)}") from None


def _read_files(made: Measurement) -> None:
    """Let the samples of files that ``made`` is given read the collections it names."""
    declared = type(made).k4opt
    for name, part in declared.inputs.items():
        if not isinstance(part, Events):
            continue
        collections = {}
        for key in part.collections:
            names = vars(made)[key]
            collections[key] = (
                names if isinstance(names, list) else [names],
                declared.collections[key].type,
            )
        given = vars(made)[name]
        if isinstance(given, list):
            vars(made)[name] = [reading(each, collections) for each in given]
        else:
            vars(made)[name] = reading(given, collections)


def _missing(made: Measurement) -> str:
    """Why nothing can be measured: a result that it reads is missing."""
    for name, each in type(made).k4opt.inputs.items():
        if isinstance(each, Results):
            for value in _lists(made)[name] if each.along else [getattr(made, name)]:
                if value.value is None:
                    return f"{name}: {value.why}"
    return ""


def _no_value(made: Measurement, metric: Metric, why: str) -> Value | dict[Any, Value]:
    if metric.along is None:
        return Value.missing(why)
    [entries, *_] = _entries(made, metric.along)[1]
    return {entry: Value.missing(why) for entry in entries}


def _entries(made: Measurement, along: str) -> tuple[list[str], list[list[Any]]]:
    """The names of what a curve along ``along`` may have as its entries, and these."""
    declared = type(made).k4opt
    inputs = [name for name, each in declared.inputs.items() if each.along == along]
    inputs.sort(key=lambda name: name != declared.lead)  # whose points a curve has
    return inputs or [along], [_lists(made)[name] for name in inputs or [along]]


def _curve(made: Measurement, value: object, along: str) -> dict[Any, Value]:
    if not isinstance(value, Mapping):
        raise TypeError(f"it is a curve along {along}: return {{entry: value}}")
    names, entries = _entries(made, along)
    for name, each in zip(names, entries, strict=True):
        if len(set(each)) < len(each):
            how = f": give each its {along}, axes={{...}}" if name != along else ""
            raise TypeError(f"{name} has equal entries{how}")
        if len(set(each)) == len(value) and all(entry in value for entry in each):
            return {entry: _value(value[entry]) for entry in each}
    raise TypeError(
        f"it needs one value for each entry of {' or '.join(names)} as it was given, with the "
        "entry itself as the key; Value.missing(why) for one that cannot be measured"
    )


def _no_setting(cls: type, name: str, takes: Mapping[str, Part]) -> str:
    """Why a class with an attribute ``name`` does not take it, or which name was meant."""
    owner = next((each for each in cls.__mro__ if name in vars(each)), None)
    kind = _kind_of(cls)
    if owner is None or name in _KINDS[kind] or callable(getattr(cls, name)):
        return near(name, takes)
    if isinstance(vars(owner)[name], Part):
        return "it is what the class returns"
    if name in inspect.get_annotations(owner):
        return "it is a ClassVar"
    if not issubclass(owner, Configured):
        return f"it belongs to {owner.__name__}, which is no {kind.__name__}"
    if isinstance(vars(owner)[name], property | cached_property):
        return "the class computes it itself"
    return f"it has no type: write {name}: float = ..."


def _value(value: object) -> Value:
    if isinstance(value, tuple | list) and len(value) == 2:
        raise TypeError(f"for a value and its uncertainty return Value{tuple(value)!r}")
    return value if isinstance(value, Value) else Value(value)


def _given(part: Part, value: Any) -> Any:
    """What the attribute of ``part`` holds in an instance that was given ``value``."""
    if isinstance(part, SettingPart):
        return part.convert(raw_of(value), NOWHERE)
    if isinstance(part, Collection):
        names = value if isinstance(value, list) else [value]
        if not names or not all(isinstance(name, str) and name for name in names):
            raise TypeError(f"takes the name of a collection, or a list of names, got {value!r}")
        return list(value) if isinstance(value, list) else value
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
