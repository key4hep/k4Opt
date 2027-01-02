"""What a class takes and returns, as plain data for people, Studio and other programs."""

from __future__ import annotations

import inspect
from typing import get_args, get_origin

from k4opt.frozen import Json
from k4opt.measurement.base import Configured, Declared
from k4opt.measurement.declarations import (
    NEEDED,
    Events,
    Input,
    Metric,
    Results,
    SettingPart,
)


def describe(cls: type[Configured]) -> dict[str, Json]:
    """What ``cls`` declares. A key is left out if there is nothing to say."""
    declared = cls.k4opt
    return _filled(
        {
            "name": cls.__name__,
            "text": inspect.cleandoc(cls.__doc__) if cls.__doc__ else None,
            "inputs": {
                name: _input(name, each, declared.lead) for name, each in declared.inputs.items()
            },
            "collections": {
                name: _filled({"type": each.type, "default": each.default})
                for name, each in declared.collections.items()
            },
            "reads_geometry": bool(declared.geometry),
            "settings": {name: _setting(each) for name, each in declared.settings.items()},
            "metrics": {
                name: _filled(
                    {"unit": _unit(declared, each), "text": each.text, "along": each.along}
                )
                for name, each in declared.metrics.items()
            },
            "artifacts": {
                name: _filled({"text": each.text}) for name, each in declared.artifacts.items()
            },
        }
    )


def _filled(entries: dict[str, Json]) -> dict[str, Json]:
    return {key: value for key, value in entries.items() if value not in (None, "", False, {})}


def _unit(declared: Declared, metric: Metric) -> str:
    """The unit of a metric; one that has the unit of what it reads names that input."""
    source = declared.inputs.get(metric.unit_of or "")
    if isinstance(source, Results):
        return source.unit or f"unit of {source.name}"
    return metric.unit


def _input(name: str, each: Input[object], lead: str | None) -> Json:
    entry: dict[str, Json] = {"leads": name == lead, "along": each.along}
    if isinstance(each, Events):
        entry |= {
            "reads": each.stage,
            "collections": each.collections,
            "min_events": each.min_events if each.min_events > 1 else None,
        }
    elif isinstance(each, Results):
        entry |= {"reads": "results", "unit": each.unit}
    return _filled(entry | {"min_points": each.min_points if each.min_points > 1 else None})


def _setting(each: SettingPart) -> Json:
    entry = _filled(
        {
            "type": _type(each.type),
            "unit": each.unit,
            "text": each.text,
            "choices": _plain(each.choices) if each.choices else None,
            "optional": each.optional,
        }
    )
    for key in ("default", "min", "max", "above", "below"):
        value = getattr(each, key)
        if value is not NEEDED and value is not None:
            entry[key] = _plain(value)
    return entry


def _type(kind: object) -> str:
    if get_origin(kind) is list:
        return f"list of {_type(get_args(kind)[0])}"
    return str(getattr(kind, "__name__", kind)).lower()


def _plain(value: object) -> Json:
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return tuple(_plain(item) for item in value)
    assert isinstance(value, str | int | float | bool)  # checked with the class
    return value
