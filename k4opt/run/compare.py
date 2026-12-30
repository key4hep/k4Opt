"""Two results compared by the parts of their keys (``k4opt compare``): which are the same, and
which differ, for each measurement and point.

A result is named by the directory of a study, or of results within one, and the number of its
candidate: ``runs/cells:3``, ``runs/cells/confirm:3``, ``runs/cells/inner/000003:2``. Results of
two studies are matched by the name of their measurement and their point.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from k4opt.errors import ConfigError
from k4opt.run.keys import PARTS, TOLD
from k4opt.run.results import RESULTS, Line, ResultsError, read_results


@dataclass(frozen=True, slots=True)
class Compared:
    """A result of both: its ``measurement`` and ``point``, and the parts of its key that are the
    ``same`` and that are ``different``."""

    measurement: str
    point: Mapping[str, Any]
    same: tuple[str, ...]
    different: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Comparison:
    """The results of two candidates, ``first`` and ``second``, by binding: those that both have,
    and those that only one has. ``points`` says where each was measured."""

    first: str
    second: str
    both: Mapping[str, Compared]
    only_first: tuple[str, ...]
    only_second: tuple[str, ...]
    points: Mapping[str, Mapping[str, Any]]


def named_line(given: str) -> tuple[Path, int, dict[int, Line]]:
    """The directory of results that ``given``, ``DIR`` or ``DIR:N``, names, the number of its
    candidate (the only one for ``DIR``), and the lines of all its candidates."""
    place, colon, number = given.rpartition(":")
    if not colon or not number.isdigit():
        place, number = given, ""
    directory = Path(place).expanduser()
    if not (directory / RESULTS).is_file():
        raise ConfigError(f"{place} holds no results of a study ({RESULTS})")
    try:
        lines = read_results(directory)
    except ResultsError as exc:
        raise ConfigError(str(exc)) from None
    if not lines:
        raise ConfigError(f"{place} has no results yet")
    if not number:
        if len(lines) != 1:
            first = next(iter(lines), 1)
            raise ConfigError(f"{place} has {len(lines)} candidates: name one, {place}:{first}")
        number = str(next(iter(lines)))
    if int(number) not in lines:
        raise ConfigError(f"{place} has no candidate {number}")
    return directory, int(number), lines


def line_of(given: str) -> Line:
    """The line of the candidate ``given`` as ``DIR`` or ``DIR:N``."""
    _, number, lines = named_line(given)
    place = given.rpartition(":")[0] if given.rpartition(":")[2].isdigit() else given
    line = lines[number]
    if line.get("same_as") in lines:  # proposed again: its results are those of the first
        line = lines[line["same_as"]]
    if not line["measured"]:
        why = f": {line['why']}" if line.get("why") else ""
        raise ConfigError(
            f"candidate {number} of {place} measured nothing ({line['outcome']}{why})"
        )
    return line


def compared(first: Line, second: Line, names: tuple[str, str] = ("A", "B")) -> Comparison:
    """How the results of ``first`` and ``second``, two lines of results, differ."""
    one, other = first["measured"], second["measured"]
    pairs = _pairs(one, other)
    both = {}
    for binding, its in pairs.items():
        a, b = one[binding]["key"], other[its]["key"]
        parts = [part for part in PARTS if part in a or part in b]
        both[binding] = Compared(
            one[binding]["measurement"],
            _point(one[binding]),
            tuple(part for part in parts if a.get(part) == b.get(part)),
            tuple(part for part in parts if a.get(part) != b.get(part)),
        )
    only_second = tuple(each for each in other if each not in pairs.values())
    points = {binding: _point(run) for binding, run in one.items()}
    # a result only the second has is told by its point; its binding may name another in the first
    points |= {_apart_name(each, points): _point(other[each]) for each in only_second}
    return Comparison(
        *names,
        both,
        tuple(each for each in one if each not in pairs),
        tuple(_apart_name(each, points) for each in only_second),
        points,
    )


def _pairs(one: Mapping[str, Any], other: Mapping[str, Any]) -> dict[str, str]:
    """The results of ``one`` and ``other`` that are the same result, by their bindings: the same
    measurement at the same point, or of the same binding where a point does not tell them apart."""

    def identity(binding: str, run: Mapping[str, Any]) -> tuple[str, str]:
        return binding.partition(".")[0], json.dumps(_point(run), sort_keys=True, default=str)

    mine = {binding: identity(binding, run) for binding, run in one.items()}
    theirs = {binding: identity(binding, run) for binding, run in other.items()}
    counts = Counter(mine.values()), Counter(theirs.values())
    by_identity = {ident: binding for binding, ident in theirs.items()}
    pairs = {
        binding: by_identity[ident]
        for binding, ident in mine.items()
        if counts[0][ident] == counts[1][ident] == 1
    }
    for binding, ident in mine.items():  # where a point does not tell them apart: by binding
        unclear = counts[0][ident] > 1 or counts[1][ident] > 1 or ident[1] == "{}"
        free = binding not in pairs and binding not in pairs.values()
        if unclear and free and binding in theirs and theirs[binding] == ident:
            pairs[binding] = binding
    return pairs


SECOND = "B:"
"""Before a binding of the second that the first has too, for another result: never shown."""


def _apart_name(binding: str, taken: Mapping[str, Any]) -> str:
    """``binding`` of the second, as a key that no binding of the first has."""
    return binding if binding not in taken else SECOND + binding


def _shown(key: str) -> str:
    return key.removeprefix(SECOND)


def _point(run: Mapping[str, Any]) -> dict[str, Any]:
    """Where ``run`` measured: the coordinates that all its values share."""
    values = [each.get("at", {}) for metric in run["metrics"].values() for each in metric["values"]]
    if not values:
        return {}
    return {
        axis: value
        for axis, value in values[0].items()
        if all(v.get(axis) == value for v in values)
    }


def told(comparison: Comparison) -> str:
    """``comparison`` for a person: a line for each result."""
    labels = _labels(comparison)
    width = max(map(len, labels.values()), default=0)
    lines = [f"{comparison.first} and {comparison.second}"]
    for binding, each in comparison.both.items():
        if each.different:
            said = "differs in " + ", ".join(TOLD[part] for part in each.different)
        else:
            said = "the same"
        lines.append(f"  {labels[binding]:<{width}}  {said}")
    for bindings, where in (
        (comparison.only_first, comparison.first),
        (comparison.only_second, comparison.second),
    ):
        lines += [f"  {labels[binding]:<{width}}  only in {where}" for binding in bindings]
    return "\n".join(lines) + "\n"


def _labels(comparison: Comparison) -> dict[str, str]:
    """A name for each binding: its measurement, and where it was if it has several runs."""
    names = {binding: _shown(binding).partition(".")[0] for binding in comparison.points}
    counts = Counter(names.values())
    labels = {}
    for binding, name in names.items():
        at = ", ".join(f"{axis} {value}" for axis, value in _apart(comparison, binding).items())
        labels[binding] = f"{name} at {at}" if counts[name] > 1 and at else _shown(binding)
    return labels


def _apart(comparison: Comparison, binding: str) -> dict[str, Any]:
    """The coordinates by which ``binding`` differs from the other runs of its measurement."""
    name = _shown(binding).partition(".")[0]
    others = [
        p
        for b, p in comparison.points.items()
        if b != binding and _shown(b).partition(".")[0] == name
    ]
    point = comparison.points[binding]
    return {axis: v for axis, v in point.items() if any(other.get(axis) != v for other in others)}


def as_data(comparison: Comparison) -> dict[str, object]:
    return {
        "first": comparison.first,
        "second": comparison.second,
        "results": {
            binding: {
                "measurement": each.measurement,
                "at": dict(each.point),
                "same": list(each.same),
                "different": list(each.different),
            }
            for binding, each in comparison.both.items()
        },
        **{
            key: [{"binding": _shown(each), "at": dict(comparison.points[each])} for each in only]
            for key, only in (
                ("only_first", comparison.only_first),
                ("only_second", comparison.only_second),
            )
        },
    }


__all__: Sequence[str] = (
    "Compared",
    "Comparison",
    "as_data",
    "compared",
    "line_of",
    "named_line",
    "told",
)
