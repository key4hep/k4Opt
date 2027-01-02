"""What a study gives a class under ``with:``: its settings and the names of its collections."""

from __future__ import annotations

import os
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Any, get_args, get_origin

from k4opt.measurement.base import Declared
from k4opt.measurement.declarations import NEEDED, Input, SettingPart
from k4opt.measurement.values import NOWHERE, Bins, raw_of
from k4opt.measurement.values import Interval as Span
from k4opt.plan.parameters import Parameter, Parameters, Target
from k4opt.study.errors import Code, Place, StudyError
from k4opt.study.reading import List, Map, Raw
from k4opt.study.samples import Coordinate
from k4opt.study.schema import near
from k4opt.study.values import NUMBER, UNITS, Interval, Quantity, Value, value_of


@dataclass(frozen=True, slots=True)
class Settings:
    """The settings and collections of one measurement: ``known`` as they are written, a file as
    its whole path, and ``open``, those that only a candidate or the detector decides.
    ``geometry``: a dimension of the detector is among them."""

    known: Mapping[str, Raw]
    open: frozenset[str]
    geometry: bool

    def entries(self, declared: Declared, name: str, place: Place) -> dict[str, tuple[Any, ...]]:
        """The values of the lists along which the measurement ``name`` has a curve."""
        found: dict[str, tuple[Coordinate, ...]] = {}
        for metric in declared.metrics.values():
            along = metric.along
            if along is None or along not in declared.settings:
                continue
            if along in self.open:
                message = f"{name}.{metric.name} is a curve along {along}, so its values are fixed"
                raise _error("input-invalid", message, place)
            part = declared.settings[along]
            raw = self.known.get(along, None)
            raw = raw_of(part.default) if raw is None else raw
            items = raw if isinstance(raw, List) else [raw]
            values: list[Any] = [value_of(item, place) for item in items]
            if part.type is Bins:
                values = [Interval(low, high) for low, high in pairwise(values)]
            if len(set(values)) < len(values):
                message = f"{name}.{metric.name} is a curve along {along}, which has equal entries"
                raise _error("input-invalid", message, place)
            found[along] = tuple(values)
        return found


def settings_of(
    name: str,
    declared: Declared,
    given: Map,
    place: Place,
    parameters: Parameters | None,
    root: Path,
) -> Settings:
    """What the measurement ``name``, written at ``place``, takes from ``given`` (its ``with:``)
    and from ``parameters`` (``None`` for a strategy, of which none is a setting). Paths of files
    start at ``root``."""
    for key in given:
        if key not in declared.taken:
            hint = near(key, declared.taken)
            raise _error("key-unknown", f"{name} takes no {key}", given.places[key], hint)
    set_by = {} if parameters is None else _set_by(name, declared, parameters)
    fixed = {} if parameters is None else parameters.values({})[0]
    known: dict[str, Raw] = {}
    unknown: set[str] = set()
    geometry = False
    for key, part in declared.settings.items():
        if key in set_by:
            parameter = set_by[key]
            if parameter.moves:
                unknown.add(key)
            else:
                known[key] = written(fixed[parameter.name])
        elif key in given:
            raw, of_detector = _checked(part, given[key], given.places[key], root)
            geometry |= of_detector
            if of_detector:
                unknown.add(key)
            else:
                known[key] = raw
        elif part.default is NEEDED:
            raise _error("key-missing", f"{name} needs {key}", place, part.text or None)
    for key, collection in declared.collections.items():
        if key in given:
            known[key] = _names(key, given[key], given.places[key])
        elif collection.default is None:
            message = f"{name} needs {key}, the name of a {collection.type} collection"
            raise _error("key-missing", message, place)
    return Settings(known, frozenset(unknown), geometry)


def written(value: Value) -> Raw:
    """``value`` as a study file writes it."""
    if isinstance(value, Interval):
        result = Map()
        for key in ("min", "max", "step"):
            if (end := getattr(value, key)) is not None:
                result.put(key, written(end), NOWHERE)
        return result
    if isinstance(value, Quantity) and value.written == NUMBER:
        number = value.value
        return int(number) if number == number.to_integral_value() else float(number)
    return value if isinstance(value, bool | str) else str(value)


def _error(code: Code, message: str, place: Place, hint: str | None = None) -> StudyError:
    return StudyError(code, message, place, hint)


def _names(key: str, raw: Raw, place: Place) -> Raw:
    names = raw if isinstance(raw, List) else [raw]
    if not names or not all(isinstance(each, str) and each for each in names):
        message = f"{key} takes the name of a collection, or a list of names"
        raise _error("input-invalid", message, place)
    return raw


# --- a value, a file, or a dimension of the detector ----------------------------------------------


def _checked(part: SettingPart, raw: Raw, place: Place, root: Path) -> tuple[Raw, bool]:
    """``raw`` with the paths of its files, checked as far as it can be without the detector, and
    whether a dimension of the detector is part of it."""
    if _is_reference(raw):
        value = _reference(part, raw, place, root)
        if value is None:
            return raw, True
        part.convert(value, place)
        return value, False
    if not isinstance(raw, List) or not (get_origin(part.type) is list or part.type is Bins):
        _convert(part, raw, place)
        return raw, False
    whole, sure = List(), List()
    for item, at in zip(raw, raw.places, strict=True):
        given = _reference(part, item, at, root, True) if _is_reference(item) else item
        whole.put(item if given is None else given, at)
        if given is not None:
            sure.put(given, at)
    of_detector = len(sure) < len(whole)
    if not of_detector or len(sure) > (part.type is Bins):  # one edge alone makes no bin
        _convert(part, sure, place)
    return whole, of_detector


def _is_reference(raw: Raw) -> bool:
    return isinstance(raw, Map) and not raw.keys() <= {"min", "max", "step"}


def _reference(
    part: SettingPart, raw: Raw, place: Place, root: Path, listed: bool = False
) -> str | None:
    """The path of ``{file: ...}``, or ``None`` for ``{geometry: ...}``; ``listed``: an item of a
    list."""
    assert isinstance(raw, Map)
    kind = part.type
    while get_origin(kind) is list:
        (kind,) = get_args(kind)
    for key in raw:
        if key not in ("file", "geometry"):
            message = f"{part.name} is a setting: it takes a value, no {key}"
            raise _error("input-invalid", message, raw.places[key])
    if "file" in raw and kind in (float, int, bool, Bins, Span):
        raise _error("input-invalid", f"{part.name} takes no file", raw.places["file"])
    if "file" in raw:
        return str(root / os.path.expandvars(str(raw["file"])))
    if kind not in (float, int, Bins) or (kind is Bins and not listed):
        message = f"{part.name} takes no number, so no dimension of the detector"
        raise _error("input-invalid", message, place)
    return None


def _convert(part: SettingPart, raw: Raw, place: Place) -> None:
    try:
        part.convert(raw, place)
    except StudyError as exc:
        if isinstance(raw, str) and raw.startswith("geometry."):
            hint = f"a dimension of the detector is {{geometry: {raw.removeprefix('geometry.')}}}"
            raise _error(exc.code, exc.message, place, hint) from None
        raise


# --- settings that parameters give ----------------------------------------------------------------


def _set_by(name: str, declared: Declared, parameters: Parameters) -> dict[str, Parameter]:
    """The parameters that give the settings of ``name`` a value, by setting."""
    result = {}
    for parameter in parameters.each.values():
        for target in parameter.targets:
            if target.kind != "measurements" or target.of != name:
                continue
            part = declared.settings.get(target.option)
            if part is None:
                message = f"{name} has no setting {target.option}"
                if target.option in declared.taken:
                    kind = "an input" if _is_input(declared, target.option) else "a collection"
                    message = f"{target.option} is {kind} of {name}, which no parameter can change"
                hint = near(target.option, declared.settings)
                raise _error("place-invalid", message, target.place, hint)
            if parameter.known:
                _check_unit(parameter, target, part)
                _check_values(parameter, target, part, parameters)
                result[target.option] = parameter
    return result


def _is_input(declared: Declared, name: str) -> bool:
    return isinstance(declared.taken[name], Input)


def _check_unit(parameter: Parameter, target: Target, part: SettingPart) -> None:
    number = part.type in (float, int)
    if not number and part.type not in (bool, str):
        message = f"{target} takes several numbers, so no parameter can set it"
        raise _error("place-invalid", message, target.place)
    if (parameter.unit is not None) != number:
        takes = "a number" if number else "true or false" if part.type is bool else "a text"
        message = f"{target} takes {takes}, and {parameter.name} has other values"
        raise _error("value-invalid", message, target.place)
    base = UNITS[part.unit][0]
    if number and parameter.unit != base and {parameter.unit, base} != {"deg", "rad"}:
        has = "has no unit" if parameter.unit == NUMBER else f"is in {parameter.unit}"
        takes = "a bare number" if base == NUMBER else f"a value in {part.unit}"
        message = f"{target} takes {takes}, and {parameter.name} {has}"
        raise _error("unit-wrong", message, target.place)


def _check_values(
    parameter: Parameter, target: Target, part: SettingPart, parameters: Parameters
) -> None:
    """Raise if ``part`` does not take a value that the study gives ``parameter``."""
    levels = parameters.levels
    domain = next((level[parameter.name] for level in levels if parameter.name in level), None)
    if domain is None:
        value = parameters.values({})[0].get(parameter.name)
        values = [] if value is None else [value]
    elif isinstance(domain, Interval):
        if part.type is int and domain.step is None:
            message = f"{target} takes whole numbers, and {parameter.name} is varied over all"
            raise _error("value-invalid", message, target.place, "add step: 1 where it is varied")
        ends = (domain.min, domain.max)
        values = list(ends if domain.step is None else domain.values())
    else:
        values = list(domain)
    for error in _refused(parameter.name, values, target, part):
        raise error


def check_computed(
    name: str, declared: Declared, values: Mapping[str, Iterable[Value]], parameters: Parameters
) -> Iterator[str]:
    """Compare what formulas give the settings of the measurement ``name`` in all candidates,
    ``values`` by parameter, with what the class takes. Raises if none of them works, and says so
    if some do not."""
    for key, parameter in _set_by(name, declared, parameters).items():
        if parameter.name not in values:
            continue
        place = f"measurements.{name}.{key}"
        target = next(target for target in parameter.targets if str(target) == place)
        given = list(values[parameter.name])
        errors = list(_refused(parameter.name, given, target, declared.settings[key]))
        if errors and len(errors) == len(given):
            raise errors[0]
        if errors:
            yield f"{name} refuses some candidates: {errors[0].message}"


def _refused(
    name: str, values: Iterable[Value], target: Target, part: SettingPart
) -> Iterator[StudyError]:
    for value in values:
        try:
            part.convert(written(value), target.place)
        except StudyError as exc:
            message = f"{name} is {_text(value)}, but {exc.message}"
            yield _error(exc.code, message, target.place, exc.hint)


def _text(value: Value) -> str:
    return str(value).lower() if isinstance(value, bool) else str(value)
