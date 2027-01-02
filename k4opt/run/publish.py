"""Publishing studies: a directory that k4Opt Studio serves as it is (``k4opt publish``).

::

    catalog.json                                     k4opt.catalog/1, the one file rewritten
    studies/<study id>/snapshots/<sha256[:16]>.json  results.json of a study, never changed
    studies/<study id>/commands/<sha256[:16]>.json   k4opt.commands/1, to run a candidate again
    studies/<study id>/software/<sha256[:16]>.json   k4opt.software/1, its software sheet
    studies/<study id>/files/<sha256[:16]>           a file its author approved

The commands to run a candidate again by hand, with the detector and job files k4opt changed, are a
file of their own beside the snapshot, read only when someone opens them; a shell downloads the
changed files from it. A snapshot is named by its content, so a name stands for one content
forever, and a study published again adds a snapshot and changes its entry in the catalog. The
catalog has an entry for each study, with all that a list of studies shows, searches and sorts by,
so that nobody opens a study to find it, and a small plot of its results (``preview``).

The software sheet says what the study ran on and whether it can be run again, and lists the files
published with it (:mod:`k4opt.run.sheet`). Nothing private is published (:mod:`k4opt.run.private`):
what looks like a secret is withheld or stops the publication, and paths of the machine of the run
are cut to their last part.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import re
import socket
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from k4opt.errors import K4OptError
from k4opt.jsonio import publish as create
from k4opt.jsonio import replace
from k4opt.run.export import AGAIN, exported
from k4opt.run.lock import LOCK_NAME, holder, now
from k4opt.run.private import SecretError, cleaned
from k4opt.run.results import OUTCOMES
from k4opt.run.sheet import LARGEST, SHEET, FilesError, Offered, checked, key4hep, offered, software
from k4opt.study import file_name

CATALOG = "catalog.json"
FORMAT = "k4opt.catalog/1"
COMMANDS = "k4opt.commands/1"
_ID = re.compile(r"[0-9a-f]{32}|[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


class PublicationError(K4OptError):
    """A study cannot be published, or the publication cannot be read."""


@dataclass(frozen=True, slots=True)
class Published:
    """A study as it was published: its ``id`` and ``title``, the ``directory`` of its results,
    where its ``snapshot`` and its ``sheet`` are in the publication, whether the snapshot is
    ``new``, how many candidates had each outcome, the ``files`` published with it, whether the
    commands to run a candidate again are, what a rerun from what is public still ``misses``, and
    what was ``withheld``, and why, and what is to be said of it (``warning``), such as that
    it has not ended."""

    id: str
    snapshot: str
    title: str
    directory: Path
    sheet: str
    new: bool
    outcomes: Mapping[str, int]
    files: Sequence[str]
    commands: bool
    misses: Sequence[str]
    withheld: Sequence[str]
    warning: str | None


@dataclass(frozen=True, slots=True)
class Files:
    """The files published with each study: its ``own`` (study file, the files it names, its
    classes, its detector unless Key4hep holds it), those the measurements ``artifacts`` wrote
    (``NAME`` or ``NAME.ARTIFACT``), the ``named`` files, and at most ``most`` bytes of them
    (``None``: as many as there are)."""

    own: bool = False
    artifacts: Sequence[str] = ()
    named: Sequence[Path] = ()
    most: int | None = LARGEST


def publish(
    studies: Iterable[Path],
    to: Path,
    warn: Callable[[str], None] = lambda message: None,
    status: Callable[[str], None] = lambda message: None,
    files: Files = Files(),
) -> list[Published]:
    """Publish the ``studies``, directories of results, in the publication ``to``, each with its
    software sheet and the ``files`` approved. Raises :class:`PublicationError` for one that is no
    study, whose lock is held, that lacks a title or a description or that has the id of another,
    and for a publication that cannot be written, that another k4opt publish writes to or whose
    catalog cannot be read, before any study is exported; for one that holds a secret where it
    cannot be withheld, before anything is written; and for an approved file that changed since
    it was checked, before the catalog names it. The studies are only read; one publication is
    changed by one command at a time, and held from the first check to the end. ``warn`` is told
    what the parameter effects of a study lack and what was left out, each thing once,
    and ``status`` which effects are made: those of a ``results.json`` made from the same are
    kept. What was withheld each :class:`Published` says."""
    said: set[str] = set()

    def once(message: str) -> None:
        if message not in said:
            said.add(message)
            warn(message)

    read = [(directory, _study(directory)) for directory in studies]
    where: dict[str, Path] = {}
    for directory, study in read:
        if study["id"] in where:
            raise PublicationError(
                f"{where[study['id']]} and {directory} are the same study: publish one of them"
            )
        where[study["id"]] = directory
    lock = to / LOCK_NAME
    owner = {"host": socket.gethostname(), "pid": os.getpid(), "started": now()}
    made_here = not to.exists()  # a publication refused before anything is in it is not left
    try:
        to.mkdir(parents=True, exist_ok=True)
        create(lock, json.dumps(owner) + "\n")
    except FileExistsError:
        if not to.is_dir():
            raise PublicationError(f"cannot write to {to}: it is no directory") from None
        raise PublicationError(
            f"another k4opt publish writes to {to}; once none does, remove {lock}"
        ) from None
    except OSError as exc:
        raise PublicationError(f"cannot write to {to}: {exc.strerror or exc}") from None
    try:
        _catalog(to)
        made = [_export(directory, study, once, status, files) for directory, study in read]
        try:
            return _publish(made, to)
        except OSError as exc:
            raise PublicationError(f"cannot write to {to}: {exc.strerror or exc}") from None
    finally:
        lock.unlink(missing_ok=True)
        if made_here:
            with contextlib.suppress(OSError):  # still empty: nothing was published in it
                to.rmdir()


@dataclass(frozen=True, slots=True)
class _Made:
    """A study as it is published: its ``results.json`` without the commands, as bytes and read,
    its record, its commands, the files approved, its software sheet but for the snapshot, and
    what is to be said of it."""

    directory: Path
    exported: bytes
    data: dict[str, Any]
    study: dict[str, Any]
    commands: dict[str, Any] | None
    files: list[Offered]
    sheet: dict[str, object]
    entry: dict[str, Any]
    withheld: list[str]
    warning: str | None


def _study(directory: Path) -> dict[str, Any]:
    """The ``study.json`` in ``directory``, if the study can be published: before anything slow
    is done for any study."""
    if not (directory / "study.json").is_file():
        raise PublicationError(f"{directory} holds no study: give the directory of its results")
    lock = directory / LOCK_NAME
    if lock.exists():
        raise PublicationError(
            f"k4opt run works on {directory}: {lock} names {holder(lock)}; publish it once "
            f"that ends, or remove {lock} if nothing runs"
        )
    try:
        study: dict[str, Any] = json.loads((directory / "study.json").read_text(encoding="utf-8"))
        if study.get(AGAIN):
            raise PublicationError(
                f"{directory} is being measured again with a fixed class: finish it with the same "
                "k4opt run command first"
            )
        document = study["document"]
        if "ended" not in study:  # of a k4opt that did not say whether it ended
            raise KeyError("ended")
        if not _ID.fullmatch(str(study["id"])):
            raise PublicationError(f"{directory}: {study['id']!r} is no id of a study")
        if not document.get("title") or not document.get("description"):
            raise PublicationError(
                f"{directory}: give the study a title and a description to publish it"
            )
    except OSError as exc:
        raise PublicationError(f"{directory} cannot be read: {exc.strerror or exc}") from None
    except (KeyError, TypeError, ValueError, AttributeError):
        raise PublicationError(f"{directory} was not run by this k4opt: run it again") from None
    return study


def _export(
    directory: Path,
    study: dict[str, Any],
    warn: Callable[[str], None],
    status: Callable[[str], None],
    files: Files,
) -> _Made:
    """The study in ``directory``, whose ``study.json`` is ``study``, as it is published."""
    withheld: list[str] = []
    why: list[str] = []  # what was withheld, and why

    def hold(where: str) -> None:
        withheld.append(where.partition(" looks like")[0])
        why.append(f"{where}: published as a note saying so")

    try:
        study = json.loads((directory / "study.json").read_text(encoding="utf-8"))
        if isinstance(study, dict) and study.get(AGAIN):
            raise PublicationError(
                f"{directory} is being measured again with a fixed class: finish it with the same "
                "k4opt run command first"
            )
        written = exported(directory, warn, status=status)
        commands = written.pop("commands", None)
        data: dict[str, Any] = cleaned(written, "results", hold)  # type: ignore[assignment]
        _apart(directory, written["parameters"], data["parameters"])
        if commands is not None:
            commands = _commands(commands, hold, why.append)
        found = offered(directory, files.own, files.artifacts, files.named, warn)
        approved, left = checked(found, files.most, warn, why.append)
        sheet = software(directory, approved, [*withheld, *left])
        sheet = cleaned(sheet, "the software sheet", hold)  # type: ignore[assignment]
    except (SecretError, FilesError) as exc:
        raise PublicationError(f"{directory}: {exc}") from None
    except OSError as exc:
        raise PublicationError(f"{directory} cannot be read: {exc.strerror or exc}") from None
    except (KeyError, TypeError, ValueError):
        raise PublicationError(f"{directory} was not run by this k4opt: run it again") from None
    text = (json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    entry = entry_of(data, study, directory, hashlib.sha256(text).hexdigest(), len(text))
    try:
        entry = cleaned(entry, "the catalog entry", hold)  # type: ignore[assignment]
    except SecretError as exc:
        raise PublicationError(f"{directory}: {exc}") from None
    measured = len(data["candidates"])
    warning = (
        None
        if study["ended"] is True
        else f"{directory} has not ended: {measured} candidate{'' if measured == 1 else 's'} "
        "measured; k4opt run on it again finishes it"
    )
    return _Made(directory, text, data, study, commands, approved, sheet, entry, why, warning)


def _apart(
    directory: Path, written: Sequence[Mapping[str, Any]], shown: Sequence[Mapping[str, Any]]
) -> None:
    """Raise :class:`PublicationError` if cutting paths (:func:`~k4opt.run.private.cleaned`)
    makes two values of a parameter, ``written``, the same as published, ``shown``: its candidates
    could not be told apart."""
    for parameter, published in zip(written, shown, strict=True):
        seen: dict[str, str] = {}
        for value, as_shown in zip(
            parameter.get("values") or (), published.get("values") or (), strict=True
        ):
            if isinstance(value, str) and (other := seen.setdefault(as_shown, value)) != value:
                raise PublicationError(
                    f"{directory}: parameter {parameter['name']}: {other} and {value} are both "
                    f"published as {as_shown}: give the files different names, then publish"
                )


def _commands(
    commands: dict[str, Any], hold: Callable[[str], None], warn: Callable[[str], None]
) -> dict[str, Any]:
    """The commands as they are published: the files k4opt changed as they are, which a reader
    checks by their SHA-256; the commands hold none that looks like it holds a secret or names a
    path of this machine (:mod:`k4opt.run.commands`). ``warn`` is told of each
    changed file left out because it names a path of this machine or looks like a secret, as
    :func:`~k4opt.run.sheet.checked` tells of the approved files."""
    for name in sorted(_withheld(commands.get("runs"))):
        warn(
            f"{name}, as k4opt changed it, is not in the commands: it names a path of this "
            "machine or looks like it holds a secret"
        )
    rest = cleaned(
        {k: v for k, v in commands.items() if k != "files"}, "commands", hold, xpaths=True
    )
    assert isinstance(rest, dict)
    return {**rest, "files": commands.get("files") or {}}


def _withheld(found: object) -> set[str]:
    """The names of the changed files of the commands ``found`` withheld (``check``)."""
    names: set[str] = set()
    if isinstance(found, Mapping):
        files = found.get("files")
        for name, file in files.items() if isinstance(files, Mapping) else ():
            if isinstance(file, Mapping) and file.get("check") == "withheld":
                names.add(str(name))
        for value in found.values():
            names |= _withheld(value)
    return names


def _publish(made: Sequence[_Made], to: Path) -> list[Published]:
    entries = {entry["id"]: entry for entry in _catalog(to)["studies"]}
    done = []
    for each in made:
        data, commands = each.data, each.commands
        identity = str(data["study"]["id"])
        digest = hashlib.sha256(each.exported).hexdigest()
        path = f"studies/{identity}/snapshots/{digest[:16]}.json"
        _write_once(to / path, each.exported)
        entry = each.entry
        for file in each.files:  # before the sheet that names them
            _write_once(to / f"studies/{identity}/files/{str(file.sha256)[:16]}", _content(file))
        sheet = {"format": SHEET, "study": identity, "snapshot": digest, **each.sheet}
        entry["software"] = _beside(to, identity, "software", sheet)
        if commands is not None:  # before the catalog that names them
            held = {"format": COMMANDS, "snapshot": digest, **commands}
            entry["commands"] = _beside(to, identity, "commands", held)
        before = entries.get(identity) or {}
        new = (before.get("snapshot") or {}).get("sha256") != digest
        entry["published"] = now() if new else before["published"]  # as it was: nothing new
        entries[identity] = entry
        rerun = each.sheet.get("rerun")
        done.append(
            Published(
                identity,
                path,
                title=str(entry["title"]),
                directory=each.directory,
                sheet=f"studies/{identity}/software/{entry['software']['sha256'][:16]}.json",
                new=new,
                outcomes={k: v for k, v in entry["outcomes"].items() if v},
                files=[file.name for file in each.files],
                commands=commands is not None,
                misses=list(rerun.get("missing") or []) if isinstance(rerun, Mapping) else [],
                withheld=each.withheld,
                warning=each.warning,
            )
        )
    ordered = sorted(entries.values(), key=lambda e: e["published"], reverse=True)
    replace(to / CATALOG, json.dumps({"format": FORMAT, "studies": ordered}, indent=1) + "\n")
    return done


def _beside(to: Path, identity: str, kind: str, data: Mapping[str, Any]) -> dict[str, object]:
    """Write ``data`` beside the snapshot of the study ``identity``, as ``kind``; its SHA-256 and
    size, as the catalog names it."""
    text = (json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    digest = hashlib.sha256(text).hexdigest()
    _write_once(to / f"studies/{identity}/{kind}/{digest[:16]}.json", text)
    return {"sha256": digest, "bytes": len(text)}


def _content(file: Offered) -> bytes | Iterator[bytes]:
    """The bytes of the approved ``file``, of one on disk read piece by piece: raises
    :class:`PublicationError` at the end if they are not those :func:`~k4opt.run.sheet.checked`
    read."""
    if isinstance(file.data, bytes):
        return file.data
    return _read(file.data, file.name, str(file.sha256))


def _read(path: Path, name: str, sha256: str) -> Iterator[bytes]:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            while piece := handle.read(1 << 20):
                digest.update(piece)
                yield piece
    except OSError as exc:  # not the publication's to say
        raise PublicationError(f"{name} cannot be read: {exc.strerror or exc}") from None
    if digest.hexdigest() != sha256:
        raise PublicationError(f"{name} changed while it was published: publish again")


def _write_once(target: Path, content: bytes | Iterable[bytes]) -> None:
    """``content`` at ``target``, which is named by it: once there, it is never written again."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.is_file():
        replace(target, content)


def _catalog(to: Path) -> dict[str, Any]:
    path = to / CATALOG
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"format": FORMAT, "studies": []}
    except (OSError, ValueError) as exc:
        raise PublicationError(f"{path} cannot be read: {exc}") from None
    if not isinstance(found, dict) or found.get("format") != FORMAT:
        raise PublicationError(f"{path} is no catalog of k4opt ({FORMAT})")
    entries = found.get("studies")
    if not isinstance(entries, list) or not all(map(_is_entry, entries)):
        raise PublicationError(
            f"{path} is damaged: each study needs an id, when it was published and a snapshot"
        )
    return found


def _is_entry(entry: object) -> bool:
    """Whether ``entry`` of a catalog has what :func:`publish` reads of it."""
    if not isinstance(entry, dict):
        return False
    snapshot = entry.get("snapshot")
    return (
        isinstance(entry.get("id"), str)
        and isinstance(entry.get("published"), str)
        and isinstance(snapshot, dict)
        and isinstance(snapshot.get("sha256"), str)
    )


def _particle(given: Any) -> str | None:
    """The particle of a sample as one text, also where it fires several."""
    return ", ".join(map(str, given)) if isinstance(given, list) else given


def entry_of(
    data: Mapping[str, Any], study: Mapping[str, Any], directory: Path, digest: str, size: int
) -> dict[str, Any]:
    """The entry of the catalog of the study whose ``results.json`` is ``data``; when it was
    published is set as it is published."""
    about, document = data["study"], study["document"]
    own = yaml.safe_load(study["sources"].get(study["study"], "")) or {}
    problem = own.get("problem") if isinstance(own, Mapping) else None
    problem = file_name(problem) if isinstance(problem, str) else None
    levels = _levels(data, study)
    return {
        "id": about["id"],
        "name": about["name"],
        "title": about["title"],
        "description": about["description"],
        "authors": list(about.get("authors", [])),
        "topics": list(about.get("topics", [])),
        "created": about["started"],
        "published": None,
        "trials": len(data["candidates"]),
        "outcomes": {name: data["outcomes"].get(name, 0) for name in OUTCOMES},
        "detector": _detector(about.get("detector") or ""),
        "key4hep": _key4hep(directory),
        "samples": [
            {
                "name": name,
                "title": name,
                "particle": _particle(
                    entry.get("particle") if isinstance(entry, Mapping) else None
                ),
            }
            for name, entry in (document.get("samples") or {}).items()
        ],
        "parameters": [
            {"name": p["name"], "title": p.get("title") or p["name"], "level": p["level"]}
            for p in data["parameters"]
            if p.get("level") is not None
        ],
        "objectives": [
            {
                "label": o["name"],
                "title": o.get("title") or o["name"],
                "metric": o["name"],
                "direction": o["goal"],
                "level": level,
            }
            for level, of in enumerate(levels)
            for o in of["objectives"]
        ],
        "constraints": [
            {
                "label": c["name"],
                "title": c["name"],
                "metric": c["name"],
                "min": c["min"],
                "max": c["max"],
                "unit": None if c["unit"] in (None, "1") else c["unit"],
            }
            for c in data["constraints"]
        ],
        "levels": [
            {"strategy": of["strategy"], "class": of["class"], "trials": of["trials"]}
            for of in levels
        ],
        "problem": problem,
        "evaluators": [
            {"binding": name, "class": str(entry.get("use", "")).rpartition(":")[2]}
            for name, entry in (document.get("measurements") or {}).items()
        ],
        # the files it may share with other studies
        "files": sorted(set(study["sources"]) - {study["study"], problem}),
        "preview": preview(data),
        "snapshot": {"sha256": digest, "bytes": size},
        "software": None,
        "commands": None,
    }


def _levels(data: Mapping[str, Any], study: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The scan or search, and the one inside each candidate: how each proposes candidates, and
    what it decides by."""
    search, levels = study["search"], []
    if search is None:  # a scan, or one evaluation
        trials = len(data["candidates"])
        return [
            {"strategy": data["study"]["kind"], "class": None, "trials": trials, "objectives": []}
        ]
    level = 0
    while search is not None:
        strategy = str(search["strategy"])
        levels.append(
            {
                "strategy": "own" if ":" in strategy else strategy,
                "class": strategy.rpartition(":")[2] if ":" in strategy else None,
                "trials": search["trials"],
                "objectives": [
                    {"name": o["name"], "goal": o["goal"]} for o in search["objectives"]
                ],
            }
        )
        search, level = search.get("inner"), level + 1
    return levels


def _detector(geometry: str) -> dict[str, object]:
    """The detector of the compact file ``geometry``, by where k4geo keeps one."""
    match PurePosixPath(geometry).parts:
        case (*_, concept, "compact", model, _) if concept not in ("/", "..") and model != "..":
            return {"concept": concept, "model": model}
    return {"concept": None, "model": PurePosixPath(geometry).stem or "no detector"}


def _key4hep(directory: Path) -> dict[str, object]:
    """The build of Key4hep the study ran on, as the catalog says it."""
    return {k: v for k, v in key4hep(directory).items() if k != "release"}


# --- the small plot -------------------------------------------------------------------------------

STRIPS = 5
"""How many objectives are drawn by themselves: more strips are too thin to read."""
MOST_DOTS = 250
"""How many candidates are drawn as dots that are stacked where they are equal."""
MOST_CHOICES = 8
"""How many choices of a parameter have a column each: the names of more cannot be read."""
LARGEST = 5000
"""How many characters the positions of its marks take at most."""
_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
_STEPS = 4095
CLASSES = ("front", "feasible", "infeasible")
"""What a mark stands for, the most important first."""
OUTSIDE = -1.0
"""Where a value beyond the ends of an axis lies."""

type _Point = tuple[float, ...]
type _Marks = dict[str, list[_Point]]
type _Candidate = Mapping[str, Any]


def preview(data: Mapping[str, Any]) -> dict[str, object] | None:
    """The small plot of the study whose ``results.json`` is ``data``: ``front``, two objectives
    against each other; ``parameter``, one objective against the one parameter searched;
    ``progress``, one objective against the number of the candidate, for Optuna, with the best so
    far as ``line``; ``dots``, the values of one objective alone; ``strips``, of more objectives,
    each by itself. A scan has no objectives: its first value measured stands for one, with no
    direction. ``None`` if fewer than two candidates measured it."""
    candidates = [c for c in data["candidates"] if c.get("same_as") is None]
    if data["objectives"]:
        measured = [c for c in candidates if c["objectives"]]
        metric = None
    else:
        metric = next((m["name"] for c in candidates for m in c["measured"] if _is_value(m)), None)
        measured = [c for c in candidates if _value(c, metric) is not None]
    if len(measured) < 2:
        return None
    front = {c["number"] for c in measured if c["best"]}
    shown = [c for c in measured if c["outcome"] == "complete"] or measured
    objectives = (
        [_objective(data, shown, i) for i in range(len(data["objectives"]))]
        if metric is None
        else [_first(metric, shown)]
    )
    searched = [p for p in data["parameters"] if p["role"] == "searched"]
    if len(objectives) == 2:
        kind, axes = "front", objectives
    elif len(objectives) > 2:
        kind, axes = "strips", objectives[:STRIPS]
    elif len(searched) == 1 and _choices(searched[0]) <= MOST_CHOICES:
        kind, axes = "parameter", [_parameter(searched[0], shown), *objectives]
    elif len(searched) > 1 and data["study"]["strategy"] == "optuna":
        kind, axes = (
            "progress",
            [_Axis("Trial", lambda c: c["number"], data["candidates"]), *objectives],
        )
    else:
        kind, axes = "dots" if len(measured) <= MOST_DOTS else "strips", objectives
    marks: _Marks = {of: [] for of in CLASSES}
    line: list[_Point] = []
    best: float | None = None
    outside = 0
    for candidate in measured:  # by number: of equals, the first is kept
        at = tuple(axis.place(candidate) for axis in axes)
        if OUTSIDE in at:
            outside += 1
            continue
        of = "front" if candidate["number"] in front else _class(candidate)
        marks[of].append(at)
        if kind == "progress" and of != "infeasible":
            value = axes[1].value(candidate)
            if best is None or (value > best if axes[1].direction == "maximize" else value < best):
                best = value
                line.append(at)
    if kind == "strips":
        drawn = [
            _thinned({of: [(at[i],) for at in found] for of, found in marks.items()}, len(axes))
            for i in range(len(axes))
        ]
    else:
        drawn = [marks if kind == "dots" else _thinned(marks, 1)]
    return {
        "kind": kind,
        "axes": [axis.to_dict() for axis in axes],
        "points": [{of: _written(found) for of, found in each.items()} for each in drawn],
        # from its end, so that it reaches the best candidate, and has no place twice
        "line": _written(_kept(_kept(line[::-1], 128, {}), _STEPS, {})[::-1])
        if kind == "progress"
        else None,
        "front": len(front),
        "outside": outside,
    }


def _class(candidate: _Candidate) -> str:
    return "feasible" if candidate["outcome"] == "complete" else "infeasible"


class _Axis:
    """An axis: what it shows of a candidate (``value``), and where that lies on it, 0 to 1."""

    def __init__(
        self,
        title: str,
        value: Any,
        shown: Sequence[_Candidate],
        *,
        unit: str | None = None,
        direction: str | None = None,
        choices: Sequence[object] | None = None,
    ) -> None:
        self.title, self.unit, self.direction = title, unit, direction
        self.value, self.choices = value, choices
        found = [value(each) for each in shown]
        self.ends = None if choices is not None else (min(found), max(found))

    def place(self, candidate: _Candidate) -> float:
        value = self.value(candidate)
        if self.choices is not None:  # in the middle of a column of its own
            return (list(self.choices).index(value) + 0.5) / len(self.choices)
        assert self.ends is not None
        low, high = self.ends
        if not low <= value <= high:
            return OUTSIDE
        if low == high:
            return 0.5
        # exact: the difference of two of the largest floats is no float
        start = Fraction(low)
        return float((Fraction(value) - start) / (Fraction(high) - start))

    def to_dict(self) -> dict[str, object]:
        return {
            "title": self.title,
            "unit": self.unit,
            "direction": self.direction,
            "ends": None if self.ends is None else list(self.ends),
            "choices": None if self.choices is None else list(self.choices),
        }


def _objective(data: Mapping[str, Any], shown: Sequence[_Candidate], index: int) -> _Axis:
    objective = data["objectives"][index]
    return _Axis(
        objective.get("title") or objective["name"],
        lambda candidate: candidate["objectives"][index]["value"],
        shown,
        unit=shown[0]["objectives"][index].get("unit"),
        direction=objective["goal"],
    )


def _is_value(measured: Mapping[str, Any]) -> bool:
    value = measured.get("value")
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def _value(candidate: _Candidate, metric: str | None) -> float | None:
    """The value ``metric`` of ``candidate``, a name of its ``measured``."""
    found = (m["value"] for m in candidate["measured"] if m["name"] == metric and _is_value(m))
    return next(found, None)


def _first(metric: str, shown: Sequence[_Candidate]) -> _Axis:
    unit = next(m["unit"] for m in shown[0]["measured"] if m["name"] == metric)
    return _Axis(metric, lambda candidate: _value(candidate, metric), shown, unit=unit)


def _choices(parameter: Mapping[str, Any]) -> int:
    """How many choices ``parameter`` has; 0 for one that takes numbers."""
    return len(parameter.get("values") or ()) if parameter["kind"] == "categorical" else 0


def _parameter(parameter: Mapping[str, Any], shown: Sequence[_Candidate]) -> _Axis:
    name = parameter["name"]
    return _Axis(
        parameter.get("title") or name,
        lambda candidate: candidate["values"][name],
        shown,
        unit=parameter["unit"],
        choices=parameter["values"] if parameter["kind"] == "categorical" else None,
    )


def _thinned(marks: _Marks, share: int) -> _Marks:
    """``marks`` with one for each place, and on so coarse a grid that they take at most their
    share, one of ``share``, of :data:`LARGEST`. What is on the front keeps its places as long as it
    takes half of that."""
    room = LARGEST // share
    front, steps = marks["front"], _STEPS
    while _size(found := _kept(front, steps, {})) > room // 2:
        steps //= 2
    front, steps = found, _STEPS
    while True:
        taken: dict[tuple[int, ...], None] = {}
        _kept(front, steps, taken)
        others = {of: _kept(marks[of], steps, taken) for of in CLASSES if of != "front"}
        if _size(front) + sum(map(_size, others.values())) <= room:
            return {"front": front, **others}
        steps //= 2


def _size(points: Sequence[_Point]) -> int:
    """How many characters :func:`_written` takes for ``points``."""
    return sum(len(at) * 2 for at in points)


def _kept(points: Sequence[_Point], steps: int, taken: dict[tuple[int, ...], None]) -> list[_Point]:
    """The first of the ``points`` at each place of a grid of ``steps`` that is not ``taken``."""
    found = []
    for at in points:
        place = tuple(round(value * steps) for value in at)
        if place not in taken:
            taken[place] = None
            found.append(at)
    return found


def _written(points: Sequence[_Point]) -> str:
    """The positions of ``points``, axis by axis, each as two digits to the base 64."""
    steps = [round(value * _STEPS) for at in points for value in at]
    return "".join(_ALPHABET[step >> 6] + _ALPHABET[step & 63] for step in steps)


__all__: Sequence[str] = (
    "CATALOG",
    "FORMAT",
    "Files",
    "PublicationError",
    "Published",
    "preview",
    "publish",
)
