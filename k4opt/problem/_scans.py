"""Internal: a sample whose particle gun gives ``values`` for a setting stands for one ordinary
sample per value, a *point*: ``energy: {values: [10, 20], unit: GeV}`` of ``photons`` makes
``photons_10gev`` and ``photons_20gev``. Several settings with ``values`` multiply.

The points are made while the problem is read, so whatever plans, runs and records samples knows
of points only. The name of the sample stands for all of them wherever a list of samples is
written (:func:`expanded`), and for the events of each in a study.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from itertools import chain, combinations, product
from typing import Any

from k4opt.frozen import thaw
from k4opt.problem._fields import _fail

_VALUES = "values"
# the settings of the gun that take values, in the order they name the points
_SETTINGS = (
    ("particle",),
    ("energy",),
    ("momentum",),
    ("direction", "theta"),
    ("direction", "phi"),
    ("vertex",),
)
_QUANTITIES = ("energy", "momentum", "vertex")  # {values: [...], unit: ...} for {value, unit}


@dataclass(frozen=True, slots=True)
class Point:
    """One point of a scan: what its name adds to the sample's (``10gev``), its value for a reader
    (``10 GeV``), its ``generation`` as a sample of its own would write it, and where each value it
    takes was written (``{"energy.value": "energy.values[0]"}``, for messages)."""

    suffix: str
    label: str
    generation: Mapping[str, Any]
    written: Mapping[str, str]


def points(generation: Mapping[str, Any], at: Callable[[str], str]) -> list[Point]:
    """The points of the particle gun ``generation``, each key of which was written ``at`` a path:
    none if no setting has ``values``. A value itself is checked with the gun of its point."""
    scanned = [
        (setting, choices)
        for setting in _SETTINGS
        if (choices := _choices(generation, setting, at)) is not None
    ]
    if not scanned:
        return []
    made = []
    for picked in product(*(range(len(choices)) for _, choices in scanned)):
        gun, suffixes, labels, written = dict(generation), [], [], {}
        for index, (setting, choices) in zip(picked, scanned, strict=True):
            value, key = choices[index], ".".join(setting)
            if setting[0] in _QUANTITIES:
                given = {k: v for k, v in gun[key].items() if k != _VALUES}
                gun[key], unit = {**given, "value": value}, given.get("unit")
                written[f"{key}.value"] = f"{key}.{_VALUES}[{index}]"
            else:
                unit = None
                if len(setting) == 2:
                    gun[setting[0]] = {**gun[setting[0]], setting[1]: value}
                    unit = gun[setting[0]].get("unit")
                else:
                    gun[key] = value
                written[key] = f"{key}.{_VALUES}[{index}]"
            suffixes.append(_spelled(value, unit))
            labels.append(_shown(value, unit))
        made.append(Point("_".join(suffixes), ", ".join(labels), gun, written))
    return made


def settings_of(generation: Mapping[str, Any]) -> dict[str, tuple[Any, str | None]]:
    """The settings of the particle gun ``generation`` that may take ``values``, each with its value
    and unit: ``{"particle": ("gamma", None), "theta": ([85, 95], "deg")}``."""
    found = {}
    for setting in _SETTINGS:
        held: Any = generation
        for key in setting[:-1]:
            held = held.get(key, {})
        value, unit = held.get(setting[-1]), held.get("unit")
        if setting[0] in _QUANTITIES and value is not None:
            value, unit = value.get("value"), value.get("unit")
        if value is not None:
            found[setting[-1]] = (thaw(value), None if setting == ("particle",) else unit)
    return found


def scanned(name: str, guns: Mapping[str, Mapping[str, Any]]) -> tuple[str, ...]:
    """The settings of the particle gun that the sample ``name`` gives ``values``, of the
    ``generation`` of each of its points by the point's name, which says them: also one of a
    single value. None for a sample without ``values``."""
    settings = {point: settings_of(gun) for point, gun in guns.items()}
    first = next(iter(settings.values()))
    for chosen in chain.from_iterable(combinations(first, n) for n in range(len(first) + 1)):
        if all(
            point == "_".join([name, *(_spelled(*held[setting]) for setting in chosen)])
            for point, held in settings.items()
        ):
            return chosen
    raise ValueError(f"{', '.join(guns)} are no points of {name}")


def _choices(
    generation: Mapping[str, Any], setting: tuple[str, ...], at: Callable[[str], str]
) -> Sequence[Any] | None:
    """The ``values`` of one setting of the gun, ``None`` if it has none."""
    held: Any = generation
    for key in setting:
        held = held.get(key) if isinstance(held, Mapping) else None
    if len(setting) == 1:  # a pair of angles is a range
        one = held.get("value") if isinstance(held, Mapping) and setting != ("vertex",) else held
        if isinstance(one, (list, tuple)):
            if setting == ("vertex",) and not any(isinstance(v, (list, tuple)) for v in one):
                raise _fail(at("vertex"), "write {value: [x, y, z], unit: ...}")
            unit = ", unit: ..." if setting[0] in _QUANTITIES else ""
            raise _fail(at(setting[0]), f"for several, write {{values: [...]{unit}}}")
    if not isinstance(held, Mapping) or _VALUES not in held:
        return None
    where = ".".join((at(setting[0]), *setting[1:]))
    others = [key for key in held if key != _VALUES]
    if "value" in others:
        raise _fail(where, "needs either value or values, not both")
    if others and setting[0] not in _QUANTITIES:
        raise _fail(where, f"with values, it takes no {others}")
    values = held[_VALUES]
    if not isinstance(values, (list, tuple)) or not values:
        raise _fail(f"{where}.{_VALUES}", f"must be a list of at least one value, got {values!r}")
    for index, value in enumerate(values):
        if value in values[:index]:
            raise _fail(f"{where}.{_VALUES}[{index}]", f"{value!r} is listed twice")
    return values


def _number(value: object) -> str:
    whole = isinstance(value, float) and value.is_integer() and abs(value) < 1e15
    return str(int(value) if whole else value)  # type: ignore[call-overload]


def _spelled(value: object, unit: object) -> str:
    """``value`` as part of a name: ``45p6gev``, ``25to40deg``, ``piminus``."""
    if isinstance(value, str):  # a particle
        text = value.replace("-", "minus").replace("+", "plus")
    elif isinstance(value, (list, tuple)):
        ends = [_spelled(each, None) for each in value]
        text = ends[0] if _is_fixed(value) else ("to" if len(ends) == 2 else "_").join(ends)
    else:
        text = _number(value).replace("e+", "e").replace("-", "m").replace(".", "p")
    return re.sub("[^a-z0-9_]", "_", f"{text}{unit or ''}".lower())


def _shown(value: object, unit: object) -> str:
    """``value`` for a reader: ``45.6 GeV``, ``25–40 deg``, ``[0, 0, 100] mm``."""
    if isinstance(value, (list, tuple)):
        ends = [_number(each) for each in value]
        if len(ends) == 2:
            text = ends[0] if _is_fixed(value) else "–".join(ends)
        else:
            text = f"[{', '.join(ends)}]"
    else:
        text = _number(value)
    return f"{text} {unit}" if unit else text


def _is_fixed(value: Sequence[object]) -> bool:
    return len(value) == 2 and value[0] == value[1]


def expanded(
    names: Sequence[str], written: Mapping[str, Sequence[str]], path: str
) -> tuple[str, ...]:
    """The samples that the list ``names`` at ``path`` stands for, each once: those ``written`` in
    the problem under each name, or a single point of one."""
    found: list[str] = []
    for index, name in enumerate(names):
        for sample in written.get(name) or (name,):
            check_sample(sample, written, f"{path}[{index}]")
            if sample in found:
                raise _fail(f"{path}[{index}]", f"{sample!r} is listed twice")
            found.append(sample)
    return tuple(found)


def check_sample(name: str, written: Mapping[str, Sequence[str]], path: str) -> None:
    """Refuse a ``name`` at ``path`` that is no single sample of the problem."""
    if any(name in samples for samples in written.values()):
        return
    if name in written:
        raise _fail(
            path,
            f"{name!r} is a scan; name one of its samples {', '.join(written[name])}, or list it "
            "under samples:",
        )
    known = f"its samples are {named(written)}" if written else "it has none"
    raise _fail(path, f"the problem has no sample {name!r}; {known}")


def written_name(sample: str, written: Mapping[str, Sequence[str]]) -> str:
    """The name under which the problem writes ``sample``: of a point, its scan's."""
    return next((name for name, samples in written.items() if sample in samples), sample)


def named(written: Mapping[str, Sequence[str]]) -> str:
    """The samples ``written`` in a problem, for a message: ``photons (photons_10gev,
    photons_20gev), pions``."""
    return ", ".join(
        name if tuple(samples) == (name,) else f"{name} ({', '.join(samples)})"
        for name, samples in written.items()
    )
