"""A study and one of its candidates for a person (``k4opt show``).

Everything is read from the directory of the study: ``study.json``, the lines of results and the
``summary.json`` of each candidate. Neither Key4hep nor the classes of the study are needed, so a
study can be looked at anywhere it was copied to. Paths in the data are relative to the directory
of the study, as in ``results.jsonl``.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from k4opt.errors import ConfigError
from k4opt.run.candidates import CANDIDATES, CONFIRM, INSIDE, SELECTED
from k4opt.run.compare import named_line
from k4opt.run.export import AGAIN, EXPORT
from k4opt.run.lock import LOCK_NAME, alive
from k4opt.run.progress import (
    confirmed_of,
    gist,
    tabled,
    told_of,
    told_table,
    values_table,
    with_unit,
)
from k4opt.run.results import OUTCOMES, RESULTS, TABLE, Line, ResultsError, read_results
from k4opt.run.search import PROPOSALS, best_of, proposals_in, to_confirm
from k4opt.run.study import STUDY
from k4opt.terminal import Style, printable
from k4opt.workspace import as_given

LABEL = 12
"""The width of the labels before the lines."""

MOST_BEST = 5
"""So many of the best candidates are listed; the data names all."""


def study_shown(directory: Path) -> dict[str, Any]:
    """The study in ``directory`` as it stands: what it is, how its candidates ended, the best,
    what is left to do, and where its files are."""
    study = _study(directory)
    search: Mapping[str, Any] | None = study["search"]
    lines = _lines(directory)
    ended = [lines[number] for number in sorted(lines)]  # --repeat-failed writes one at the end
    document = study["document"]
    planned = study.get("candidates") if search is None else search.get("trials")
    left = None if planned is None else max(planned - len(ended), 0)
    if search is not None:
        proposed, stopped = _proposed(directory)
        if stopped or _selected(directory):  # the strategy has nothing more
            planned, left = proposed, max(proposed - len(ended), 0)
    confirmed = _lines(directory / CONFIRM) if search else {}
    found: dict[str, Any] = {
        "study": Path(study["study"]).stem,
        "file": study["study"],
        "title": document.get("title"),
        "kind": "search" if search else "scan" if "scan" in document else "evaluation",
        "strategy": None if search is None else search["strategy"],
        "started": study["started"],
        "directory": os.path.abspath(directory),
        "candidates": {
            "ended": len(ended),
            "planned": planned,
            "outcomes": {
                outcome: sum(line["outcome"] == outcome for line in ended)
                for outcome in OUTCOMES
                if any(line["outcome"] == outcome for line in ended)
            },
        },
        "best": None,
        "values": values_table(ended) if search is None and tabled(ended) else None,
        "confirmed": None,
        "to_finish": {
            "candidates": left,
            "confirm": 0,
            "failed": [line["candidate"] for line in ended if line["outcome"] == "failed"],
            "again": bool(study.get(AGAIN)),
        },
        "running": _running(directory),
        "files": [
            name
            for name in (TABLE, EXPORT, CANDIDATES, INSIDE, f"{CONFIRM}/{TABLE}")
            if (directory / name).exists()
        ],
    }
    if search is not None:
        minimize = [each["goal"] == "minimize" for each in search["objectives"]]
        found["best"] = [_brief(lines[number]) for number in best_of(minimize, ended)]
        if (confirm := search.get("confirm")) is not None:
            found["confirmed"] = [_brief(line) for line in confirmed.values()]
            wanted = set(_selected(directory)) | set(
                to_confirm(minimize, ended, confirm["candidates"])
            )
            found["to_finish"]["confirm"] = len(wanted - set(confirmed))
    return found


def candidate_shown(given: str) -> dict[str, Any]:
    """The candidate ``given`` as ``DIR:N``: its values, how it ended and why, every value it
    measured, its tasks and its files."""
    directory, number, lines = named_line(given)
    top = _top(directory)
    study = _study(top)
    line = lines[number]
    first = lines.get(line.get("same_as", 0), line)  # proposed again: its results are the first's
    found: dict[str, Any] = {
        "study": Path(study["study"]).stem,
        "directory": os.path.abspath(top),
        "results": _relative(directory, top),
        "candidate": number,
        **{key: line[key] for key in ("within", "round") if key in line},
        "values": line["values"],
        "outcome": line["outcome"],
        "why": line["why"] or None,
        "same_as": line.get("same_as"),
        "objectives": list(line.get("objectives", ())),
        "limits": list(line.get("limits", ())),
        "measured": _measured(first),
        "seconds": first.get("seconds"),
        "inner": None,
        "confirmed": None,
        "tasks": [],
        "files": {
            "directory": first.get("directory"),
            "record": None,
            "detector": None,
            "events": dict(first.get("events") or {}),
        },
    }
    if (inner := line.get("inner")) is not None:
        tried = _lines(top / inner["directory"])
        found["inner"] = {
            "candidate": inner["candidate"],
            "of": len(tried),
            "directory": inner["directory"],
        }
    again = _lines(top / CONFIRM).get(number) if os.path.samefile(directory, top) else None
    if again is not None:
        found["confirmed"] = _brief(again)
    if "directory" in first:
        _record(top, first["directory"], found)
    return found


def _study(directory: Path) -> dict[str, Any]:
    path = directory / STUDY
    if not path.is_file():
        if (directory / RESULTS).is_file():
            raise ConfigError(f"{directory} is part of a study: name a candidate, {directory}:N")
        raise ConfigError(f"{directory} holds no study ({STUDY})")
    try:
        study: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        if not study.keys() >= {"document", "search", "study", "started"}:
            raise ValueError("it is damaged")
    except (OSError, ValueError, AttributeError) as exc:
        raise ConfigError(f"{path} cannot be read: {exc}") from None
    return study


def _lines(directory: Path) -> dict[int, Line]:
    try:
        return read_results(directory)
    except ResultsError as exc:
        raise ConfigError(str(exc)) from None


def _top(directory: Path) -> Path:
    """The directory of the study that the results in ``directory`` are of: itself, or the one
    above a search inside a candidate or a confirmation."""
    here = Path(os.path.abspath(directory))
    for each in (here, *here.parents):
        if (each / STUDY).is_file():
            return directory / os.path.relpath(each, here)
    raise ConfigError(f"{directory} is in no study ({STUDY})")


def _relative(path: Path, top: Path) -> str:
    found = os.path.relpath(os.path.abspath(path), os.path.abspath(top))
    return "" if found == "." else found


def _selected(directory: Path) -> list[int]:
    """The candidates chosen to be measured again."""
    try:
        text = (directory / CONFIRM / SELECTED).read_text(encoding="utf-8")
        return [int(json.loads(line)["candidate"]) for line in text.splitlines() if line]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ConfigError(f"{directory / CONFIRM / SELECTED} cannot be read: {exc}") from None


def _proposed(directory: Path) -> tuple[int, bool]:
    """How many candidates the strategy proposed, and whether it has nothing more."""
    path = directory / PROPOSALS
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return 0, False
    except (OSError, ValueError) as exc:
        raise ConfigError(f"{path} cannot be read: {exc}") from None
    try:
        lines, stopped = proposals_in(text, path)
    except ResultsError as exc:
        raise ConfigError(str(exc)) from None
    return len(lines), stopped


def _running(directory: Path) -> dict[str, Any] | None:
    """Who works on the study now, as its lock says."""
    try:
        owner = json.loads((directory / LOCK_NAME).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {"host": None, "pid": None, "started": None, "alive": None}
    if not isinstance(owner, Mapping):
        return {"host": None, "pid": None, "started": None, "alive": None}
    found = {key: owner.get(key) for key in ("host", "pid", "started")}
    return found | {"alive": alive(found["host"], found["pid"])}


def _brief(line: Line) -> dict[str, Any]:
    """What decides of ``line``: its values, how it ended, its objectives and limits."""
    keys = ("candidate", "round", "values", "outcome", "why", "objectives", "limits")
    return {key: line[key] for key in keys if key in line}


def _measured(line: Line) -> list[dict[str, Any]]:
    """Every value of ``line``, and each measurement that gave none, with why."""
    found = []
    for binding, run in line["measured"].items():
        named = {"binding": binding, "measurement": run["measurement"], "outcome": run["outcome"]}
        if not run["metrics"]:
            found.append(named | {"metric": None, "why": run.get("why") or None})
        found.extend(
            named
            | {"metric": metric, "unit": given["unit"], "at": each.get("at", {})}
            | {k: each[k] for k in ("value", "uncertainty", "entries", "why") if k in each}
            for metric, given in run["metrics"].items()
            for each in given["values"]
        )
    return found


def _record(top: Path, directory: str, found: dict[str, Any]) -> None:
    """Add the tasks and files of the candidate in ``directory``, below the study in ``top``, from
    its ``summary.json``."""
    path = top / directory / "summary.json"
    try:
        summary = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return  # it ended before its record was written
    files = found["files"]
    files["record"] = f"{directory}/summary.json"
    geometry = summary.get("geometry") or {}
    if geometry.get("compact"):
        files["detector"] = f"{directory}/{geometry['compact']}"
    tasks = found["tasks"]
    for sample, given in (summary.get("samples") or {}).items():
        for stage, part in (given.get("stages") or {}).items():
            reused = part.get("reused")
            if part.get("directory") is None and reused is None:
                continue  # a particle gun, which runs inside the simulation
            logs = [value for key, value in (part.get("logs") or {}).items() if key == "stderr"]
            tasks.append(
                {
                    "task": f"{sample}/{stage}",
                    "status": part.get("status"),
                    "seconds": part.get("elapsed_seconds"),
                    "message": part.get("message"),
                    "reused_from": None
                    if reused is None
                    else _within(top, directory, str(reused.get("run_dir"))),
                    "logs": None
                    if reused is not None or not logs
                    else f"{directory}/{os.path.dirname(logs[0])}",
                }
            )
    for binding, part in (summary.get("measurements") or {}).items():
        log = part.get("log") or part.get("workdir")
        tasks.append(
            {
                "task": binding,
                "status": part.get("status"),
                "seconds": part.get("elapsed_seconds"),
                "message": part.get("message"),
                "reused_from": None,
                "logs": None if log is None else f"{directory}/{log}",
            }
        )


def _within(top: Path, directory: str, other: str) -> str:
    """The directory ``other``, given from that of a candidate, from the study in ``top``; an
    absolute path if it is in another study."""
    path = os.path.normpath(os.path.join(directory, other))
    if path.startswith(("..", "/")):
        return os.path.normpath(os.path.join(os.path.abspath(top), path))
    return path


# --- for a person ---------------------------------------------------------------------------------


def told_study(found: Mapping[str, Any], place: str, *, color: bool = False) -> str:
    """``found`` of :func:`study_shown` for a person; ``place`` is the study as it was named."""
    style = Style(color)
    rows: list[str] = []
    add = _adder(rows, style)
    kind = found["kind"] if found["strategy"] is None else f"{found['kind']} ({found['strategy']})"
    add("study", f"{style.bold(printable(found['study']))}, a {kind}, started {found['started']}")
    if found["title"]:
        add("title", printable(found["title"]))
    counts = found["candidates"]
    planned = "" if counts["planned"] is None else f" of {counts['planned']}"
    told = ", ".join(f"{count} {outcome}" for outcome, count in counts["outcomes"].items())
    add("candidates", f"{counts['ended']}{planned} ended" + (f": {told}" if told else ""))
    lines = {each["candidate"]: each for each in found["best"] or ()}
    if found["best"] is not None:
        add("best", *_best(found, lines))
    if found["values"] and found["values"]["rows"]:
        add("values", *told_table(found["values"], TABLE))
    if found["confirmed"]:
        add("again", *(confirmed_of(_whole(each)) for each in found["confirmed"]))
    add("to finish", _to_finish(found))
    if failed := found["to_finish"]["failed"]:
        numbers = ", ".join(map(str, failed))
        add("failed", f"candidate{'s' * (len(failed) > 1)} {numbers}: --repeat-failed runs again")
    if (running := found["running"]) is not None:
        who = f"process {running['pid']} on {running['host']}, since {running['started']}"
        if running["alive"] is False:
            lock = found["directory"] + "/" + LOCK_NAME
            who += f", which no longer runs: remove {lock} to go on"
        elif running["alive"] is None and running["host"]:
            who += " (another machine: whether it still runs is not known here)"
        add("running", printable(who if running["host"] else "a process; its lock is damaged"))
    add("files", *(printable(os.path.join(place, name)) for name in found["files"]))
    rows.append(style.dim(f"k4opt show {printable(place)}:N shows one of the candidates"))
    return "\n".join(rows) + "\n"


def _best(found: Mapping[str, Any], lines: Mapping[int, Mapping[str, Any]]) -> list[str]:
    best = found["best"]
    if not best:
        outcomes = found["candidates"]["outcomes"]
        if not outcomes:
            return ["none yet"]
        return ["none meets all constraints" if "infeasible" in outcomes else "none is complete"]
    rows = [printable(told_of(_whole(lines[each["candidate"]]))) for each in best[:MOST_BEST]]
    if len(best) > MOST_BEST:
        rows.append(f"and {len(best) - MOST_BEST} more; --json names all")
    if len(best) > 1:
        rows.insert(0, f"{len(best)} candidates, none worse than another in every objective")
    return rows


def _to_finish(found: Mapping[str, Any]) -> str:
    left = found["to_finish"]
    parts = []
    if left["candidates"]:
        parts.append(f"{left['candidates']} candidate{'s' * (left['candidates'] > 1)}")
    if left["confirm"]:
        parts.append(f"{left['confirm']} to measure again on new events")
    if left["candidates"] is None:
        parts.insert(0, "unknown, as the strategy decides when the search ends")
    if left["again"]:
        parts.insert(0, "results of a class before its fix (--repeat-failed measures them again)")
    return ", ".join(parts) or "nothing"


def _whole(brief: Mapping[str, Any]) -> Line:
    return {"objectives": [], "limits": [], "why": "", **brief}


def told_candidate(found: Mapping[str, Any], place: str, *, color: bool = False) -> str:
    """``found`` of :func:`candidate_shown` for a person; ``place`` is the study as it was
    named."""
    style = Style(color)
    rows: list[str] = []
    add = _adder(rows, style)
    results = os.path.join(place, found["results"]) if found["results"] else place
    number = found["candidate"]
    add("candidate", f"{style.bold(str(number))} of {printable(results)}")
    values = [
        style.dim(f"{printable(name)}=") + style.cyan(printable(value))
        for name, value in found["values"].items()
    ]
    add("values", "  ".join(values) or "none")
    outcome = found["outcome"]
    painted = (
        style.green(outcome)
        if outcome == "complete"
        else style.red(outcome)
        if outcome == "failed"
        else style.yellow(outcome)
    )
    add("outcome", painted + (f": {gist(as_given(found['why']))}" if found["why"] else ""))
    if found["same_as"] is not None:
        add("same as", f"candidate {found['same_as']}: proposed again, so measured once")
    if found["objectives"]:
        add("objectives", *(_decided(each) for each in found["objectives"]))
    if found["limits"]:
        add("limits", *(_decided(each) for each in found["limits"]))
    add("measured", *(_value(each, style) for each in found["measured"]))
    if found["tasks"]:
        width = max(len(each["task"]) for each in found["tasks"])
        add("tasks", *(_task(each, width, place) for each in found["tasks"]))
    if (inner := found["inner"]) is not None:
        chosen = f"{os.path.join(place, inner['directory'])}:{inner['candidate']}"
        add("inside", f"the best of {inner['of']} was candidate {printable(chosen)}")
    if (again := found["confirmed"]) is not None:
        add("again", printable(confirmed_of(_whole(again))) + f", round {again['round']}")
    if found["seconds"] is not None:
        add("time", f"{found['seconds']:.1f} s")
    add("files", *_files(found["files"], place))
    return "\n".join(rows) + "\n"


def _decided(each: Mapping[str, Any]) -> str:
    said = printable(f"{each['name']} = {with_unit(each, each['unit'])}")
    return said + (f", {printable(each['goal'])}" if each.get("goal") else "")


def _value(each: Mapping[str, Any], style: Style) -> str:
    if each["metric"] is None:
        why = gist(as_given(each["why"])) if each["why"] else ""
        return printable(f"{each['binding']}  {each['outcome']}") + (f": {why}" if why else "")
    name = printable(f"{each['measurement']}.{each['metric']}")
    at = ", ".join(f"{axis} {_plain(value)}" for axis, value in each["at"].items())
    where = f" at {printable(at)}" if at else ""
    if "value" not in each:
        return f"{name}{where}: {printable(each.get('why') or 'no value')}"
    entries = f" ({each['entries']} entries)" if each.get("entries") is not None else ""
    return f"{name} = {style.bold(with_unit(each, each['unit']))}{where}{entries}"


def _plain(value: object) -> str:
    if isinstance(value, Mapping):
        return " to ".join(str(value.get(key)) for key in ("min", "max"))
    if isinstance(value, list):
        return "(" + ", ".join(map(str, value)) + ")"
    return str(value)


def _task(each: Mapping[str, Any], width: int, place: str) -> str:
    parts = [printable(f"{each['task']:<{width}}  {each['status']}")]
    if each["reused_from"] is not None:
        parts.append(f"taken from {printable(os.path.join(place, each['reused_from']))}")
    elif each["seconds"] is not None:
        parts.append(f"{each['seconds']:.1f} s")
    if each["message"]:
        parts.append(gist(as_given(each["message"])))
    return ", ".join(parts)


def _files(files: Mapping[str, Any], place: str) -> list[str]:
    if files["directory"] is None:
        return ["none"]
    rows = [printable(os.path.join(place, files["directory"]))]
    named = [("record", files["record"]), ("detector", files["detector"])]
    named += [(task, path) for task, path in files["events"].items()]
    width = max(len(name) for name, _ in named)
    rows += [
        printable(f"{name:<{width}}  {os.path.join(place, path)}") for name, path in named if path
    ]
    return rows


def _adder(rows: list[str], style: Style) -> Callable[..., None]:
    """A function that adds lines under a label to ``rows``, the label on the first."""

    def add(label: str, *lines: str) -> None:
        for index, line in enumerate(lines):
            head = f"{label}:" if index == 0 else ""
            rows.append(f"{style.dim(head.ljust(LABEL))}{line}")

    return add


def place_of(given: str) -> str:
    """The directory of the study that ``given``, ``DIR`` or ``DIR:N``, is of, as it was named."""
    place, colon, number = given.rpartition(":")
    if not (colon and number.isdigit()):
        return given
    top = _top(Path(place).expanduser())
    return os.path.normpath(top)


__all__: Sequence[str] = (
    "candidate_shown",
    "place_of",
    "study_shown",
    "told_candidate",
    "told_study",
)
