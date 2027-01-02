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
from k4opt.run.progress import with_unit
from k4opt.run.results import RESULTS, Line, ResultsError, read_results
from k4opt.run.sheet import kept_software, software


@dataclass(frozen=True, slots=True)
class Compared:
    """A result of both: its ``measurement`` and ``point``, and the parts of its key that are the
    ``same`` and that are ``different``."""

    measurement: str
    point: Mapping[str, Any]
    same: tuple[str, ...]
    different: tuple[str, ...]
    metrics: tuple[tuple[str, str, str], ...]
    """Each value it measured: the metric, where if it has several, and the value of each."""


@dataclass(frozen=True, slots=True)
class Comparison:
    """The results of two candidates, ``first`` and ``second``, by binding: those that both have,
    and those that only one has. ``points`` says where each was measured, ``differences`` what
    the candidates were measured with that differs."""

    first: str
    second: str
    both: Mapping[str, Compared]
    only_first: tuple[str, ...]
    only_second: tuple[str, ...]
    points: Mapping[str, Mapping[str, Any]]
    differences: tuple[tuple[str, str], ...]
    """What differs between the two candidates, by kind (:func:`differing`)."""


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


def located(given: str) -> tuple[Path, Line]:
    """The directory of results of the candidate ``given`` as ``DIR`` or ``DIR:N``, and its
    line."""
    directory, number, lines = named_line(given)
    place = given.rpartition(":")[0] if given.rpartition(":")[2].isdigit() else given
    line = lines[number]
    if line.get("same_as") in lines:  # proposed again: its results are those of the first
        line = lines[line["same_as"]]
    if not line["measured"]:
        why = f": {line['why']}" if line.get("why") else ""
        raise ConfigError(
            f"candidate {number} of {place} measured nothing ({line['outcome']}{why})"
        )
    return directory, line


def compared(
    first: Line,
    second: Line,
    names: tuple[str, str] = ("A", "B"),
    differences: Sequence[tuple[str, str]] = (),
) -> Comparison:
    """How the results of ``first`` and ``second``, two lines of results, differ; ``differences``
    are what they were measured with that differs (:func:`differing`)."""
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
            _metrics(one[binding], other[its]),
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
        tuple(differences),
    )


def _metrics(one: Mapping[str, Any], other: Mapping[str, Any]) -> tuple[tuple[str, str, str], ...]:
    """The values of two results of one measurement, side by side: each where it was measured,
    ``-`` where one has no value there."""
    rows = []
    for metric in dict.fromkeys((*one["metrics"], *other["metrics"])):
        mine, theirs = _values(one, metric), _values(other, metric)
        points = {key: at for key, (at, _) in (*mine.items(), *theirs.items())}
        axes = dict.fromkeys(axis for at in points.values() for axis in at)
        apart = [a for a in axes if len({str(at.get(a)) for at in points.values()}) > 1]
        for key, at in points.items():
            where = ", ".join(f"{a}={at[a]}" for a in apart if a in at)
            a_value, b_value = (side[key][1] if key in side else NONE for side in (mine, theirs))
            rows.append((f"{metric}[{where}]" if where else metric, a_value, b_value))
    return tuple(rows)


NONE = "-"
"""What stands for a value that is not there."""


def _values(run: Mapping[str, Any], metric: str) -> dict[str, tuple[dict[str, Any], str]]:
    """The values of ``metric`` of ``run`` by where they were measured: that place, and the
    value."""
    given = run["metrics"].get(metric) or {"unit": "1", "values": []}
    return {
        json.dumps(each.get("at", {}), sort_keys=True, default=str): (
            each.get("at", {}),
            with_unit(each, given["unit"]) if "value" in each else NONE,
        )
        for each in given["values"]
    }


# --- what the candidates were measured with -------------------------------------------------------

MOST = 5
"""How many differences of one kind are told; the others are counted."""
_NOT_COMPARED = ("title", "description", "topics", "authors", "scan", "optimize", "include")
"""What a study file says that is no part of what its candidates are measured with."""


def differing(first: tuple[Path, Line], second: tuple[Path, Line]) -> list[tuple[str, str]]:
    """What two candidates, each the directory of its results and its line, were measured with
    that differs, by kind: ``values`` of the parameters; of two studies also the ``study`` file,
    a ``class``, a ``file`` that it names, and the ``software``."""
    (a_place, a), (b_place, b) = first, second
    found = [
        ("values", f"{name}: {_side(a['values'].get(name), b['values'].get(name))}")
        for name in dict.fromkeys((*a["values"], *b["values"]))
        if a["values"].get(name) != b["values"].get(name)
    ]
    a_root, b_root = _study(a_place), _study(b_place)
    if a_root is None or b_root is None or a_root == b_root:
        return found
    a_study, b_study = (
        json.loads((r / "study.json").read_text(encoding="utf-8")) for r in (a_root, b_root)
    )
    found += _limited("study", _documents(a_study["document"], b_study["document"], ()))
    found += _limited("class", _classes(a_study["code"], b_study["code"]))
    then, now = a_study["contents"], b_study["contents"]
    found += _limited(
        "file",
        [
            f"{name} differs" if name in then and name in now else f"{name}: {_only(name in then)}"
            for name in sorted({*then, *now})
            if then.get(name) != now.get(name)
        ],
    )
    return found + _limited("software", _software(a_root, b_root))


def _study(directory: Path) -> Path | None:
    """The directory of the study that the results in ``directory`` are of."""
    directory = directory.resolve()  # 000003 from inside inner/ has parents too
    for each in (directory, *directory.parents[:2]):
        if (each / "study.json").is_file():
            return each
    return None


def _side(one: object, other: object) -> str:
    """Two values side by side."""
    return f"{NONE if one is None else one} | {NONE if other is None else other}"


def _only(first: bool) -> str:
    return "only in the first" if first else "only in the second"


def _limited(kind: str, texts: Sequence[str]) -> list[tuple[str, str]]:
    shown = [(kind, text) for text in texts[:MOST]]
    if len(texts) > MOST:
        shown.append((kind, f"and {len(texts) - MOST} more"))
    return shown


def _documents(one: object, other: object, keys: tuple[str, ...]) -> list[str]:
    """Where two study files, as the studies keep them, differ, with both values."""
    if isinstance(one, dict) and isinstance(other, dict):
        found = []
        for key in dict.fromkeys((*one, *other)):
            if keys or key not in _NOT_COMPARED:
                found += _documents(one.get(key), other.get(key), (*keys, key))
        return found
    if one == other or (keys[-2:-1] == ("parameters",) and keys[-1] == "title"):
        return []
    return [f"{'.'.join(keys)}: {_side(_short(one), _short(other))}"]


def _short(value: object) -> str | None:
    if value is None:
        return None
    text = value if isinstance(value, str) else json.dumps(value)
    return text if len(text) <= 40 else f"{text[:37]}..."


def _classes(one: Mapping[str, Any], other: Mapping[str, Any]) -> list[str]:
    """Which classes of the measurements, or the files they import, differ."""
    found = []
    for name in dict.fromkeys((*one, *other)):
        a, b = one.get(name), other.get(name)
        if a is None or b is None:
            found.append(f"{name}: {_only(a is not None)}")
            continue
        where = str(b["class"])
        if a["class"] != b["class"]:
            found.append(f"{name}: {_side(a['class'], b['class'])}")
        elif a.get("sha256") != b.get("sha256"):
            found.append(f"{where.rpartition(':')[0] or where}, the file of {name}, differs")
        helpers = (a.get("helpers") or {}), (b.get("helpers") or {})
        found += [
            f"{helper}, which {name} imports, differs"
            for helper in sorted({*helpers[0], *helpers[1]})
            if helpers[0].get(helper) != helpers[1].get(helper)
        ]
    return found


def _software(one: Path, other: Path) -> list[str]:
    """What the software of two studies differs in: the Key4hep build, k4opt, a package, local
    code, an environment variable."""
    a: Any = software(one, (), ())
    b: Any = software(other, (), ())
    found = []
    builds = [" ".join(str(v) for v in each["key4hep"].values() if v) for each in (a, b)]
    if builds[0] != builds[1]:
        found.append(f"Key4hep: {_side(*builds)}")
    if a["k4opt"] != b["k4opt"]:
        found.append(f"k4opt: {_side(_k4opt(a['k4opt']), _k4opt(b['k4opt']))}")
    for kind, key, part in (("package", "version", "packages"), ("local", "commit", "local")):
        old, new = ({each["name"]: each.get(key) for each in side[part]} for side in (a, b))
        found += [
            f"{kind} {name}: {_side(old.get(name), new.get(name))}"
            for name in sorted({*old, *new})
            if old.get(name) != new.get(name)
        ]
    mine, theirs = (
        (kept_software(each).get("software") or {}).get("variables") or {} for each in (one, other)
    )
    found += [
        f"variable {name}: "
        + ("differs" if name in mine and name in theirs else _only(name in mine))
        for name in sorted({*mine, *theirs})
        if mine.get(name) != theirs.get(name)
    ]
    return found


def _k4opt(about: Any) -> str:
    commit = str(about.get("commit") or "")[:10]
    changed = " with changes" if about.get("changed") else ""
    return f"{about.get('version')} {commit}{changed}".strip()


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
    lines += [f"  {kind + ':':<9} {text}" for kind, text in comparison.differences]
    for binding, each in comparison.both.items():
        if each.different:
            said = "differs in " + ", ".join(TOLD[part] for part in each.different)
        else:
            said = "the same"
        lines.append(f"  {labels[binding]:<{width}}  {said}")
        named = max((len(name) for name, _, _ in each.metrics), default=0)
        lines += [f"    {name:<{named}}  {_side(a, b)}" for name, a, b in each.metrics]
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
        "differences": [{"kind": kind, "text": text} for kind, text in comparison.differences],
        "results": {
            binding: {
                "measurement": each.measurement,
                "at": dict(each.point),
                "same": list(each.same),
                "different": list(each.different),
                "values": [
                    {"metric": name, "first": a, "second": b} for name, a, b in each.metrics
                ],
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
    "differing",
    "located",
    "named_line",
    "told",
)
