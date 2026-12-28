"""The settings of an evaluator: attributes of its class, with a type.

::

    class Hits(Evaluator):
        threshold: float = Setting(unit="GeV", above=0, about="Energy above which a cell fires")
        layers: int = 11

declares a setting that the problem or a parameter must give, and one it may give. An instance has
their values: ``self.threshold`` is a number in GeV. One of the type ``Path`` is a file or a
directory, such as a calibration: k4opt identifies it by content and stops if it changes. A class is
a standard frozen dataclass of its settings (:class:`~k4opt.evaluation.Evaluator` makes it one), so
a subclass inherits them.

:func:`declared_settings` reads what a class declares, :func:`given_settings` makes of what a
problem writes the values an instance gets, and :func:`check_bound` says whether a parameter can
set a setting. None of it needs a candidate or an instance.
"""

from __future__ import annotations

import dataclasses
import difflib
import math
import sys
import types
import typing
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, overload

from k4opt.evaluation import units
from k4opt.evaluation.errors import EvaluationContractError
from k4opt.evaluation.inputs import check_about
from k4opt.frozen import FrozenMap, Json

_LIMITS: Mapping[str, tuple[str, Any]] = {
    "min": ("at least", lambda value, limit: value >= limit),
    "max": ("at most", lambda value, limit: value <= limit),
    "above": ("above", lambda value, limit: value > limit),
}
_NAMES = {
    float: "a number",
    int: "an integer",
    str: "a text",
    bool: "true or false",
    Path: "a path",
}
_GIVEN = {float: "numbers", int: "integers", str: "texts", bool: "true or false"}


@overload
def Setting[T](
    default: T,
    *,
    unit: str | None = None,
    min: float | None = None,
    max: float | None = None,
    above: float | None = None,
    about: str | None = None,
) -> T: ...
@overload
def Setting(
    *,
    unit: str | None = None,
    min: float | None = None,
    max: float | None = None,
    above: float | None = None,
    about: str | None = None,
) -> Any: ...
def Setting(  # noqa: N802 - as a class
    default: Any = dataclasses.MISSING,
    *,
    unit: str | None = None,
    min: float | None = None,
    max: float | None = None,
    above: float | None = None,
    about: str | None = None,
) -> Any:
    """A setting with more to say than its type and default: ``x: float = Setting(unit="GeV")``.

    Without ``default`` the problem or a parameter must give it. With ``unit``, an energy, length,
    angle or time, the problem writes ``{value: 70, unit: keV}`` in any unit of that kind, and the
    evaluator gets the number in ``unit``. ``min``, ``max`` and ``above`` are limits in ``unit``,
    of each number where there are several. ``about`` says what it is to whoever must give it.
    """
    if isinstance(default, Mapping):
        default = FrozenMap(default)  # what a dataclass takes as a default: nothing can change it
    said = {"unit": unit, "min": min, "above": above, "max": max, "about": about}
    return dataclasses.field(default=default, metadata=said)


@dataclass(frozen=True, slots=True)
class SettingSpec:
    """What a class declares of one setting: its ``type``, whether it is ``required`` or else its
    ``default``, its ``unit``, ``limits`` (``min``, ``max``, ``above``) and ``about``."""

    name: str
    type: Any
    required: bool = False  # said here: dataclasses.MISSING is another object in each process
    default: Any = None
    unit: str | None = None
    limits: Mapping[str, float] = FrozenMap({})
    about: str | None = None

    @property
    def kind(self) -> str:
        """The type as an author writes it, such as ``tuple[float, ...]``; the same in every
        version of Python, with ``None`` last."""
        kinds = [each for each in _alternatives(self.type) if each is not types.NoneType]
        written = " | ".join(_written(each) for each in kinds or [self.type])
        return f"{written} | None" if kinds else written

    @property
    def choices(self) -> tuple[Any, ...]:
        """The values of a ``Literal``, also of an optional one; none for any other type."""
        for kind in (self.type, *_alternatives(self.type)):
            if typing.get_origin(kind) is Literal:
                return typing.get_args(kind)
        return ()

    @property
    def is_file(self) -> bool:
        """Whether it names a file or a directory (``Path``, or an optional one)."""
        return self.type is Path or Path in _alternatives(self.type)

    def read(self, given: Json, where: str) -> Any:
        """``given``, as the problem writes it, as the evaluator gets it, but for a path, which
        stays the text it is. Raises :class:`EvaluationContractError`, with ``where`` it is."""
        at = f"{where}.{self.name}" + (f" ({self.about})" if self.about else "")
        if self.unit is not None and given is not None:
            given = self._converted(given, at)
        value = _typed(self.type, given, at)
        if (self.required or self.is_file) and isinstance(value, str) and not value.strip():
            raise EvaluationContractError(f"{at} must not be blank")
        self._check_limits(value, at)
        return value

    def _converted(self, given: Json, at: str) -> Json:
        assert self.unit is not None
        dimension = units.dimension(self.unit)
        assert dimension is not None
        if not isinstance(given, Mapping) or set(given) != {"value", "unit"}:
            shown: object = list(given) if isinstance(given, tuple) else given
            number = shown if _holds_numbers(given) else 70
            raise EvaluationContractError(
                f"{at} needs a unit, such as {{value: {number}, unit: {self.unit}}}; got {shown!r}"
            )
        number, unit = given["value"], given["unit"]
        if not isinstance(unit, str) or units.dimension(unit) != dimension:
            raise EvaluationContractError(
                f"{at}: unit must be one of {dimension} ({', '.join(units.units(dimension))}), "
                f"got {unit!r}"
            )
        if isinstance(number, (list, tuple)):
            return tuple(self._scaled(each, unit, f"{at}[{i}]") for i, each in enumerate(number))
        return self._scaled(number, unit, at)

    def _scaled(self, number: Json, unit: str, at: str) -> float:
        assert self.unit is not None
        value = _typed(float, number, at) if not isinstance(number, int) else number
        if isinstance(value, bool):
            raise EvaluationContractError(f"{at} must be a number, got {value!r}")
        converted = units.convert(value, unit, self.unit)
        if not math.isfinite(converted):
            raise EvaluationContractError(f"{at}: too large to express in {self.unit}")
        if value != 0 and abs(converted) < sys.float_info.min:  # zero, or a subnormal float
            raise EvaluationContractError(
                f"{at}: {value!r} {unit} is too small to express in {self.unit}"
            )
        return converted

    def _check_limits(self, value: Any, at: str) -> None:
        if isinstance(value, tuple):
            for index, each in enumerate(value):
                self._check_limits(each, f"{at}[{index}]")
        elif isinstance(value, Mapping):
            for key, each in value.items():
                self._check_limits(each, f"{at}.{key}")
        elif value is not None:
            for name, limit in self.limits.items():
                words, holds = _LIMITS[name]
                if not holds(value, limit):
                    unit = f" {self.unit}" if self.unit else ""
                    raise EvaluationContractError(
                        f"{at} must be {words} {limit}{unit}, got {value}"
                    )


def _holds_numbers(given: object) -> bool:
    each = given if isinstance(given, (list, tuple)) and given else [given]
    return all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in each)


def _alternatives(kind: Any) -> tuple[Any, ...]:
    """The types of ``T | None``; none for any other."""
    if typing.get_origin(kind) in (types.UnionType, typing.Union):
        return typing.get_args(kind)
    return ()


def _written(kind: Any) -> str:
    if isinstance(kind, type) and not typing.get_args(kind):
        return kind.__name__
    return str(kind).replace("collections.abc.", "").replace("typing.", "")


def _is_scalar(kind: Any) -> bool:
    """Whether ``kind`` is one value that several of may be given."""
    if typing.get_origin(kind) is Literal:  # as typing has it, which knows no Literal[0.5]
        return all(type(each) in (bool, int, str) for each in typing.get_args(kind))
    return kind in (bool, int, float, str)


def _is_supported(kind: Any) -> bool:
    origin, args = typing.get_origin(kind), typing.get_args(kind)
    if alternatives := _alternatives(kind):
        return len(alternatives) == 2 and types.NoneType in alternatives and _one_of(alternatives)
    if origin is tuple:
        return len(args) == 2 and args[1] is Ellipsis and _is_scalar(args[0])
    if origin is Mapping:
        return len(args) == 2 and args[0] is str and _is_scalar(args[1])
    return _is_scalar(kind) or kind is Path


def _one_of(alternatives: tuple[Any, ...]) -> bool:
    return any(_is_scalar(each) or each is Path for each in alternatives)


def _number_type(kind: Any) -> bool:
    """Whether ``kind`` is ``float``, or several or an optional one."""
    return kind is float or any(each is float for each in typing.get_args(kind))


def _typed(kind: Any, value: Any, at: str) -> Any:
    """``value`` as a ``kind``; an integer is a number, true and false are not."""
    origin, args = typing.get_origin(kind), typing.get_args(kind)
    if alternatives := _alternatives(kind):
        (inner,) = (each for each in alternatives if each is not types.NoneType)
        return None if value is None else _typed(inner, value, at)
    if origin is Literal:
        if not any(type(value) is type(each) and value == each for each in args):
            raise EvaluationContractError(
                f"{at} must be one of {', '.join(map(str, args))}, got {value!r}"
            )
        return value
    if origin is tuple:
        if not isinstance(value, (list, tuple)):
            raise EvaluationContractError(f"{at} must be a list, got {value!r}")
        return tuple(_typed(args[0], each, f"{at}[{i}]") for i, each in enumerate(value))
    if origin is Mapping:
        if not isinstance(value, Mapping):
            raise EvaluationContractError(f"{at} must be a mapping, got {value!r}")
        return FrozenMap({k: _typed(args[1], each, f"{at}.{k}") for k, each in value.items()})
    if kind is float and isinstance(value, int) and not isinstance(value, bool):
        try:
            return float(value)
        except OverflowError:
            raise EvaluationContractError(f"{at} is too large a number") from None
    if (
        not isinstance(value, str if kind is Path else kind)
        or (isinstance(value, bool) and kind is not bool)
        or (isinstance(value, float) and not math.isfinite(value))
    ):
        raise EvaluationContractError(f"{at} must be {_NAMES[kind]}, got {value!r}")
    return value


def _spec(label: str, field: dataclasses.Field[Any], kind: Any) -> SettingSpec:
    """The setting ``field`` declares, whose own mistakes are the evaluator's."""
    at = f"{label}.{field.name}"
    said = {key: value for key, value in field.metadata.items() if value is not None}
    unit, about = said.pop("unit", None), said.pop("about", None)
    if not _is_supported(kind):
        raise EvaluationContractError(
            f"{at}: a setting cannot be {kind!r}; use bool, int, float, str or a Literal of them, "
            "each also as T | None, tuple[T, ...] or Mapping[str, T], or Path or Path | None"
        )
    check_about(at, about)
    if unit is not None and (not isinstance(unit, str) or units.dimension(unit) is None):
        known = ", ".join(each for name in units.DIMENSIONS for each in units.units(name))
        raise EvaluationContractError(f"{at}: unit must be one of {known}, got {unit!r}")
    if unit is not None and (not _number_type(kind) or typing.get_origin(kind) is Mapping):
        raise EvaluationContractError(f"{at}: only a float, or a tuple of them, has a unit")
    for name, limit in said.items():
        if type(limit) not in (int, float) or not math.isfinite(limit):
            raise EvaluationContractError(f"{at}: {name} must be a number, got {limit!r}")
    if said and not (_number_type(kind) or kind is int or int in typing.get_args(kind)):
        raise EvaluationContractError(f"{at}: only a number has limits")
    most = said.get("max", math.inf)
    if said.get("min", -math.inf) > most or said.get("above", -math.inf) >= most:
        raise EvaluationContractError(f"{at}: no value is within its limits")
    required = field.default is dataclasses.MISSING
    spec = SettingSpec(field.name, kind, required, None, unit, FrozenMap(said), about)
    if required:
        return spec
    given = field.default
    if spec.is_file and given is not None:
        if not isinstance(given, Path):
            raise EvaluationContractError(f"{at}: write Path({given!r})")
        given = str(given)
    default = _typed(kind, given, at)  # in its unit already
    spec._check_limits(default, at)
    return dataclasses.replace(spec, default=default)


def declared_settings(cls: Any) -> dict[str, SettingSpec]:
    """The settings the evaluator class ``cls`` declares, by name, a base's first. Raises
    :class:`EvaluationContractError` for one that no problem could give."""
    try:
        hints = typing.get_type_hints(cls)
    except Exception as exc:  # a name in an annotation that is not there
        raise EvaluationContractError(
            f"{cls.__qualname__}: the type of a setting cannot be read: {exc}"
        ) from None
    return {
        field.name: _spec(cls.__qualname__, field, hints[field.name])
        for field in dataclasses.fields(cls)
    }


def given_settings(
    cls: Any, given: Mapping[str, Json], varied: Collection[str] = ()
) -> FrozenMap[str, Any]:
    """The value of each setting of ``cls``, as an instance gets it: what ``given`` says, as the
    problem writes it, or its default. ``varied`` are those that parameters set, which are left
    out: each candidate gives them. Raises :class:`EvaluationContractError` for a setting that is
    missing, unknown or of the wrong type or unit, or beyond its limits."""
    declared = declared_settings(cls)
    for name in given:
        if name not in declared:
            raise EvaluationContractError(_unknown(cls, name, declared))
    missing = [
        name + (f" ({spec.about})" if spec.about else "")
        for name, spec in declared.items()
        if spec.required and name not in given and name not in varied
    ]
    if missing:
        raise EvaluationContractError(f"settings: {', '.join(missing)} must be given")
    return FrozenMap(
        {
            name: spec.read(given[name], "settings") if name in given else spec.default
            for name, spec in declared.items()
            if name not in varied
        }
    )


def _unknown(cls: Any, name: str, declared: Mapping[str, SettingSpec]) -> str:
    said = f"{cls.__qualname__} has no setting {name!r}"
    if close := difflib.get_close_matches(name, declared, 1):
        return f"{said}; did you mean {close[0]!r}?"
    if not name.startswith("_") and isinstance(
        value := getattr(cls, name, None), (bool, int, float, str, tuple)
    ):
        return f"{said}, but a constant; to make it one, write {name}: {type(value).__name__} = ..."
    return f"{said}; it has {', '.join(declared) or 'none'}"


def check_bound(cls: Any, name: str, kind: type, unit: str | None) -> None:
    """Raise :class:`EvaluationContractError` unless a parameter whose values are of the type
    ``kind`` (``float``, ``int``, ``str`` or ``bool``), in ``unit``, can set the setting ``name``
    of ``cls``: one it has, of one value, of a type and a kind of unit those values fit."""
    declared = declared_settings(cls)
    if name not in declared:
        raise EvaluationContractError(_unknown(cls, name, declared))
    spec = declared[name]
    given = _GIVEN[kind]
    if kind in (int, float):
        given += " without a unit" if unit is None else f" in {unit}"
    but = f"but the parameter's values are {given}"
    if spec.unit is not None:
        dimension = units.dimension(spec.unit)
        assert dimension is not None
        if typing.get_origin(spec.type) is tuple:
            raise EvaluationContractError(f"{name!r} is a list, which no parameter can set")
        if kind in (int, float) and unit is not None and units.dimension(unit) == dimension:
            return
        known = ", ".join(units.units(dimension))
        raise EvaluationContractError(f"{name!r} needs a unit of {dimension} ({known}), {but}")
    inner = next((x for x in _alternatives(spec.type) if x is not types.NoneType), spec.type)
    if inner is Path:
        raise EvaluationContractError(f"{name!r} is a file, which no parameter can set")
    if typing.get_origin(inner) in (tuple, Mapping):
        what = "list" if typing.get_origin(inner) is tuple else "mapping"
        raise EvaluationContractError(f"{name!r} is a {what}, which no parameter can set")
    if typing.get_origin(inner) is Literal:
        fits = any(type(each) is kind for each in typing.get_args(inner))
        expected = f"one of {', '.join(map(str, typing.get_args(inner)))}"
    else:
        fits = kind in (int, float) if inner is float else kind is inner
        expected = _NAMES[inner]
    if not fits:
        raise EvaluationContractError(f"{name!r} is {expected}, {but}")
    if unit is not None:
        raise EvaluationContractError(
            f"{name!r} has no unit, {but}: give the setting a unit, or the parameter none"
        )
