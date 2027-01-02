"""All results of a study in one file, ``results.json``, for k4Opt Studio and other programs: what
the study is, what it varies and decides, and each candidate with what was measured, tried inside it
and measured again, and the commands to run each candidate's simulation and reconstruction again
by hand (:mod:`k4opt.run.commands`).

It is made from the records of the study alone, written at the end of each run, and so needs
neither the classes nor Key4hep. Values of parameters are numbers in the unit of the first value the
study writes, or texts.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from k4opt.jsonio import replace
from k4opt.measurement.values import NOWHERE
from k4opt.record.write import SUMMARY_NAME
from k4opt.run.candidates import CONFIRM, INSIDE
from k4opt.run.commands import MOST_BYTES as MOST_COMMAND_BYTES
from k4opt.run.commands import commands_of, fitting
from k4opt.run.effects import MOST_BYTES, effects_of, reusable, size_of
from k4opt.run.results import OUTCOMES, Line, read_results
from k4opt.run.search import best_of
from k4opt.study.errors import StudyError
from k4opt.study.values import NUMBER, Interval, Quantity, value_of

FORMAT = "k4opt.results/1"
EXPORT = "results.json"
AGAIN = "measuring_again"
"""The key of ``study.json`` and of the study in ``results.json`` that says its results are being
measured again with a fixed class: until all are, some are of the class before."""
LARGEST = 50 * 2**20
"""The largest file k4Opt Studio opens (``LARGEST`` in ``studio/src/results/read.ts``)."""


def write_export(
    output: Path,
    warn: Callable[[str], None] = lambda message: None,
    effects: bool = True,
    status: Callable[[str], None] = lambda message: None,
    commands: bool = True,
) -> Path:
    """Write ``results.json`` of the study in ``output``, as :func:`exported` has it."""
    path = output / EXPORT
    found = exported(output, warn, effects, status, commands)
    replace(path, json.dumps(found, ensure_ascii=False, separators=(",", ":")) + "\n")
    return path


def exported(
    output: Path,
    warn: Callable[[str], None] = lambda message: None,
    effects: bool = True,
    status: Callable[[str], None] = lambda message: None,
    commands: bool = True,
) -> dict[str, Any]:
    """What ``results.json`` of the study in ``output`` holds. Its parameter effects are those of
    the ``results.json`` there if they are made from the same; otherwise they are made, and
    ``status`` told so, or left out (``null``) without ``effects``. The commands to run a candidate
    again are made, and ``status`` told so, or left out without ``commands``. ``warn`` is told what
    they and the effects lack.

    Both stay within :data:`LARGEST`, the effects first: ``k4opt publish`` moves the commands out
    of the snapshot into a file of their own, so neither the snapshot nor ``results.json`` is
    larger."""
    study = json.loads((output / "study.json").read_text(encoding="utf-8"))
    document: Mapping[str, Any] = study["document"]
    search: Mapping[str, Any] | None = study["search"]
    levels = _levels(document)
    seen: dict[str, Any] = {}  # a value of each parameter, for the unit of a formula
    for line in read_results(output).values():
        for name, value in line["values"].items():
            seen.setdefault(name, value)
    parameters = _parameters(document, levels, seen)
    units = {each["name"]: each["unit"] for each in parameters}
    confirmed = read_results(output / CONFIRM) if search else {}
    found: dict[str, Any] = {
        "format": FORMAT,
        "study": {
            "id": study["id"],
            "name": Path(study["study"]).stem,
            "file": study["study"],
            **{key: document[key] for key in ("title", "description", "topics") if key in document},
            "authors": list(document.get("authors", [])),
            "started": study["started"],
            "detector": _section(document, "geometry").get("use"),
            "seed": document.get("seed"),
            "events": _events(document),
            "kind": "search" if search else "scan" if "scan" in document else "evaluation",
            "strategy": None if search is None else search["strategy"],
            "confirm": None if search is None else search.get("confirm"),
            "sources": _sources(study),
            AGAIN: bool(study.get(AGAIN)),
        },
        "parameters": parameters,
        "map": study.get("map"),
    }
    found |= _level(output, output, search, units, 0, confirmed)
    found["commands"] = None
    found["effects"] = _effects(output, found, effects, warn, status)
    if commands:
        name = study["id"]
        status(f"making the commands to run the candidates of {name} again")
        try:
            made = commands_of(output)
        except Exception as exc:  # the results are written without them
            made = None
            warn(f"no commands to run a candidate of {name} again: {type(exc).__name__}: {exc}")
        room = min(MOST_COMMAND_BYTES, LARGEST - size_of(found) - 2**10)
        found["commands"] = fitting(made, max(room, 0), lambda message: warn(f"{name}: {message}"))
    return found


def _effects(
    output: Path,
    found: dict[str, Any],
    effects: bool,
    warn: Callable[[str], None],
    status: Callable[[str], None],
) -> dict[str, Any] | None:
    """The parameter effects of ``found``, whose commands are not made yet."""
    room = min(MOST_BYTES, LARGEST - size_of(found) - 2**10)
    held = reusable(_effects_in(output / EXPORT), found, room)
    if held is not None or not effects:
        return held
    name = found["study"]["id"]
    status(f"computing the parameter effects of {name}")
    try:
        return effects_of(found, warn, max(room, 0))
    except Exception as exc:  # the results are written without them
        warn(f"no parameter effects of {name}: {type(exc).__name__}: {exc}")
        return None


def _effects_in(path: Path) -> object:
    """The parameter effects ``path``, a ``results.json``, holds; ``None`` if it holds none, or
    cannot be read."""
    try:
        return json.loads(path.read_bytes()).get("effects")
    except (OSError, ValueError, AttributeError):
        return None


def _level(
    output: Path,
    directory: Path,
    search: Mapping[str, Any] | None,
    units: Mapping[str, str | None],
    level: int,
    confirmed: Mapping[int, Line],
) -> dict[str, Any]:
    """The objectives, constraints and candidates of the scan or search in ``directory``, of the
    study in ``output``."""
    lines = list(read_results(directory).values())
    places = _places([*lines, *confirmed.values()])
    goals = [each["goal"] == "minimize" for each in (search or {}).get("objectives", ())]
    best = set(best_of(goals, lines)) if search else set()
    inner = search.get("inner") if search else None
    candidates = []
    for line in lines:
        number = line["candidate"]
        found = _candidate(line, units, number in best, places)
        found["tasks"], found["record"] = _tasks(output, line)
        if inner is not None:
            below = directory / INSIDE / f"{number:06}"
            found["inner"] = (
                _level(output, below, inner, units, level + 1, {})
                if (below / "results.jsonl").is_file()
                else None
            )
            found["selected"] = (line.get("inner") or {}).get("candidate")
        if number in confirmed:
            found["confirmed"] = _candidate(confirmed[number], units, False, places) | {
                "round": confirmed[number]["round"]
            }
        candidates.append(found)
    return {
        "objectives": [
            {
                "name": _named(each),
                "title": each.get("title"),
                "unit": each["unit"],
                "goal": each["goal"],
            }
            for each in (search or {}).get("objectives", ())
        ],
        "constraints": [
            {"name": _named(each), "unit": each["unit"], "min": each["min"], "max": each["max"]}
            for each in (search or {}).get("constraints", ())
        ],
        "outcomes": {
            outcome: sum(line["outcome"] == outcome for line in lines)
            for outcome in OUTCOMES
            if any(line["outcome"] == outcome for line in lines)
        },
        "candidates": candidates,
    }


def _candidate(
    line: Line, units: Mapping[str, str | None], best: bool, places: _Places
) -> dict[str, Any]:
    return {
        "number": line["candidate"],
        "outcome": line["outcome"],
        "why": line["why"] or None,
        "best": best,
        "same_as": line.get("same_as"),
        "values": {name: _number(value, units.get(name)) for name, value in line["values"].items()},
        "objectives": [
            {k: v for k, v in each.items() if k in ("name", "unit", "value", "uncertainty")}
            for each in line.get("objectives", ())
        ],
        "limits": list(line.get("limits", ())),
        "measured": list(_measured(line, places)),
        "seconds": line.get("seconds"),
    }


def _tasks(output: Path, line: Line) -> tuple[list[dict[str, Any]], dict[str, str] | None]:
    """What ran for the candidate of ``line``: each stage and each measurement, how it ended, how
    long it took, and whether it was taken over from another candidate; and its record, the id
    and SHA-256 of its summary. Its directory is relative to the study in ``output``."""
    if "directory" not in line:
        return [], None
    try:
        written = (output / line["directory"] / SUMMARY_NAME).read_bytes()
        summary = json.loads(written)
    except (OSError, ValueError):
        return [], None
    record = {"id": str(summary.get("id")), "sha256": hashlib.sha256(written).hexdigest()}
    found = [
        {
            "label": f"{sample}/{stage}",
            "kind": "stage",
            "status": part.get("status"),
            "seconds": part.get("elapsed_seconds"),
            "reused": part.get("reused") is not None,
            "message": part.get("message"),
        }
        for sample, given in summary.get("samples", {}).items()
        for stage, part in given.get("stages", {}).items()
    ]
    found += [
        {
            "label": binding,
            "kind": "measurement",
            "status": part.get("status"),
            "seconds": part.get("elapsed_seconds"),
            "reused": False,
            "message": part.get("message"),
        }
        for binding, part in summary.get("measurements", {}).items()
    ]
    return found, record


type _Places = Mapping[str, Sequence[Mapping[str, Any]]]


def _entries(line: Line) -> list[tuple[str, str, str, str, Mapping[str, Any]]]:
    return [
        (run["measurement"], metric, found["unit"], run["outcome"], each)
        for run in line["measured"].values()
        for metric, found in run["metrics"].items()
        for each in found["values"]
    ]


def _places(lines: Iterable[Line]) -> dict[str, list[Mapping[str, Any]]]:
    """Where each metric has values, over all ``lines``: what tells them apart is the same in each
    line, also in one where some are missing."""
    places: dict[str, list[Mapping[str, Any]]] = {}
    for line in lines:
        for measurement, metric, _, _, each in _entries(line):
            places.setdefault(f"{measurement}.{metric}", []).append(each.get("at", {}))
    return places


def _measured(line: Line, places: _Places) -> Iterable[dict[str, Any]]:
    """Every value of ``line``, each named by its measurement, metric and what tells it apart."""
    for measurement, metric, unit, status, each in _entries(line):
        label = f"{measurement}.{metric}"
        at = each.get("at", {})
        apart = {k: v for k, v in at.items() if any(o.get(k) != v for o in places[label])}
        yield {
            "name": label + (f" at {_at(apart)}" if apart else ""),
            "measurement": measurement,
            "metric": metric,
            "at": at,
            "unit": unit,
            "status": status,
            **{k: each[k] for k in ("value", "uncertainty", "entries", "why") if k in each},
        }


def _at(at: Mapping[str, Any]) -> str:
    return ", ".join(f"{axis}: {_shown(value)}" for axis, value in at.items())


def _shown(value: Any) -> str:
    if isinstance(value, Mapping):
        return "{" + ", ".join(f"{k}: {v}" for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(map(str, value)) + "]"
    return str(value)


def _named(each: Mapping[str, Any]) -> str:
    """An objective or a constraint as the lines of results name it."""
    return str(each["name"])


def _levels(document: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """What is varied at each level: the scan or the search, then the search inside."""
    if "scan" in document:
        return [document["scan"] or {}]
    levels, block = [], document.get("optimize")
    while isinstance(block, Mapping):
        levels.append(block.get("parameters") or {})
        block = block.get("inner")
    return levels


def _sources(study: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The files the study was started with, each with its SHA-256: its study files, and the other
    files it names (options files, a detector in its folder), but for the code of its classes,
    which ``map.measurements`` holds by its content."""
    found = [
        {"name": name, "sha256": hashlib.sha256(text.encode()).hexdigest()}
        for name, text in study["sources"].items()
    ]
    classes = [*study["code"].values(), *filter(None, study.get("strategies") or ())]
    code = {str(each["class"]).rpartition(":")[0] for each in classes}
    found += [
        {"name": name, "sha256": sha256}
        for name, sha256 in sorted(study["contents"].items())
        if name not in study["sources"] and name not in code
    ]
    return found


def parameter_entries(document: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The parameters of the study ``document`` as ``results.json`` has them, before it ran."""
    return _parameters(document, _levels(document), {})


def _parameters(
    document: Mapping[str, Any], levels: Sequence[Mapping[str, Any]], seen: Mapping[str, Any]
) -> list[dict[str, Any]]:
    declared = _section(document, "parameters")
    found = []
    for name, entry in declared.items():
        entry = entry if isinstance(entry, Mapping) else {}
        level = next((i for i, each in enumerate(levels) if name in each), None)
        domain = None if level is None else levels[level][name]
        values: list[Any] = (
            domain if isinstance(domain, list) else [domain["min"], domain["max"]] if domain else []
        )
        if level is None and "formula" not in entry and entry.get("value") is None:
            continue  # it changes nothing
        if "formula" in entry:
            role = "formula"
        elif level is None:
            role = "fixed"
        else:
            role = "searched" if level == 0 else "tuned"
        given = [*values, entry.get("value"), seen.get(name)]
        first = next((v for v in given if v is not None), None)
        unit = _unit(first)
        found.append(
            {
                "name": name,
                "title": entry.get("title"),
                "unit": unit,
                "role": role,
                "level": level,
                "kind": _kind(values, domain, unit),
                "values": [_number(v, unit) for v in values] if isinstance(domain, list) else None,
                "range": [_number(v, unit) for v in values]
                if isinstance(domain, Mapping)
                else None,
                "step": _number(domain["step"], unit)
                if isinstance(domain, Mapping) and "step" in domain
                else None,
                "value": None if entry.get("value") is None else _number(entry["value"], unit),
            }
        )
    return found


def _kind(values: Sequence[Any], domain: Any, unit: str | None) -> str:
    if any(isinstance(v, str | bool) and _unit(v) is None for v in values):
        return "categorical"
    if unit is None and isinstance(domain, Mapping) and domain.get("step") == 1:
        return "integer"
    if (
        unit is None
        and values
        and all(isinstance(v, int) for v in values)
        and isinstance(domain, list)
    ):
        return "integer"
    return "number"


def _unit(raw: Any) -> str | None:
    """The unit ``raw`` is written in; ``None`` for a bare number or a text."""
    if isinstance(raw, bool) or not isinstance(raw, str):
        return None
    try:
        value = value_of(raw, NOWHERE)
    except StudyError:
        return None
    return value.written if isinstance(value, Quantity) and value.written != NUMBER else None


def _number(raw: Any, unit: str | None) -> Any:
    """``raw`` as a number in ``unit``, or as it is."""
    if unit is None or isinstance(raw, bool) or not isinstance(raw, str):
        return raw
    try:
        value = value_of(raw, NOWHERE)
    except StudyError:
        return raw
    if isinstance(value, Interval) or not isinstance(value, Quantity):
        return raw
    try:
        return value.to(unit)
    except ValueError:
        return raw


def _events(document: Mapping[str, Any]) -> dict[str, int | None]:
    common = document.get("events_per_point")
    return {
        name: (entry.get("events_per_point", common) if isinstance(entry, Mapping) else common)
        for name, entry in _section(document, "samples").items()
    }


def _section(data: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    found = data.get(key)
    return found if isinstance(found, Mapping) else {}


__all__: Sequence[str] = ("EXPORT", "FORMAT", "exported", "parameter_entries", "write_export")
