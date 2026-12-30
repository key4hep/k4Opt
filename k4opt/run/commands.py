"""The commands to run one candidate's simulation and reconstruction again by hand, without k4opt.

:func:`commands_of` reads the records of a study's candidates and makes of each ``ddsim`` and
``k4run`` that ran a command that stands alone: the arguments as they were recorded, but each path
k4opt chose (the detector, the event files, its own options file) names a file in a folder a person
prepares, one for each candidate and sample point. Studio shows that preparation and the commands
(``studio/src/results/commands.ts``). Beside the commands are what no copy of the release has: the
detector and job files k4opt changed, as they ran, and its options file, ``k4opt.opts.py``.

A command is made only if it holds. Every path k4opt chose is found once, and each file it gives
is checked against the SHA-256 its record holds: a command whose file of k4opt changed since, or is
gone, is left out (``changed``); so is one whose file of the study's own changed since, but one that
is not here (published from another machine) is checked by who runs it again. Nothing in a command
leads anywhere but below the folder, into ``/cvmfs`` or the public EOS (``/eos/experiment``,
``/eos/opendata``), or to a file of the study by the name its author gave it, nor looks like a
secret. What is left out says why (:data:`REASONS`).

They take at most :data:`MOST_BYTES` of ``results.json`` (:func:`fitting`): beyond that, the texts
of the changed files are left out first, each naming its changed values (``left_out``), then all
commands.

``runs`` names a level of the study (its id, then ``-<candidate>`` for each level inside), a
candidate by its number, and a sample point::

    {"commands": [["ddsim", "--compactFile=geometry/...", ...], ...],
     "folders": [{"setup": "/cvmfs/.../setup.sh", "detector": ["FCCee/..."], "job": null}],
     "files": {"<sha256>": "<text>"},
     "runs": {"<study>": {"4": {"pi0_1": {
         "folder": 0,
         "files": {"geometry/....xml": {"text": "<sha256>", "check": "verified", "values": [...]},
                   "reco.py": {"text": null, "sha256": "<sha256>", "check": "own"}},
         "steps": [{"stage": "simulation", "command": 0,
                    "reused": {"study": "<study>", "trial": 3}}, ...]}}}}}
"""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from k4opt.credentials import secrets_in
from k4opt.event_files import FILES
from k4opt.record.write import SUMMARY_NAME
from k4opt.run.candidates import INSIDE
from k4opt.run.private import PUBLIC, accounts, private_paths, without_paths
from k4opt.run.results import read_results

REASONS = (
    "arguments",
    "changed",
    "detector",
    "events",
    "job",
    "path",
    "record",
    "secret",
    "setup",
    "unknown",
)
"""Why there is no command: its ``arguments`` are not as k4opt writes them; a file it reads
``changed`` since the run, or is gone; the ``detector`` is not of the release (``$K4GEO``); the
``events`` it reads come of a simulation without a command, or of files; the ``job`` directory is
the author's own; a ``path`` in it is of the author's machine; the ``record`` of the candidate is
not as this k4opt writes it; it holds what looks like a ``secret``; the ``setup`` script of Key4hep
is not a public one; the run it reused is ``unknown``, of no candidate of the study."""

SIMULATION, RECONSTRUCTION = "simulation.edm4hep.root", "reconstruction.edm4hep.root"
OPTIONS, JOB_OPTIONS = "k4opt.opts.py", "joboptions.txt"
GEOMETRY = "geometry"
_EVENTS = "events.edm4hep.root"  # what either program's output is recorded as
_PROGRAMS = {"simulation": "ddsim", "reconstruction": "k4run"}

_SETUP = re.compile(
    r"/cvmfs/(?:sw|sw-nightlies)\.hsf\.org/[\w./+-]+/setup\.sh"
    r"|/cvmfs/(?:sft|sft-nightlies)\.cern\.ch/[\w./+-]+/setup\.sh"
)
# the line of k4opt's options file that says where Gaudi writes the job's options
_DUMPED = re.compile(r"^JobOptionsSvc\(\)\.DUMPFILE = .*$", re.MULTILINE)
_REMOTE = re.compile(r"\b(?!file:)[a-z][a-z0-9+.-]*://[^\s\"'<>]*")
# a path the same for everyone: /cvmfs, /eos/experiment, /eos/opendata
_PUBLIC = re.compile(rf"(?<![\w./-])(?:{'|'.join(map(re.escape, PUBLIC))})[^\s\"'<>:,;]*")
# an absolute path of two parts or more (not a closing tag, a division, a comment or the name of a
# detector as DD4hep's plugins take it, "/InnerTrackerEndcap/"), or one of a place people keep
# their files in, whatever stands before it (-I/home/...)
_ABSOLUTE = re.compile(
    r"(?:(?<![\w.)\]}/<~*-])|(?<=file:/)|(?<=file://))/[\w.+-]+/[\w.+-]|/(?:afs|eos|home|tmp|Users)/"
)
_HOME = re.compile(r"(?<![\w.)\]}/-])~[\w.-]*/")
_UP = re.compile(r"(?:^|[=/\s:,\"'])\.\.(?:/|$)")
_NAME = re.compile(r"[\w.+][\w.+-]*(?:/[\w.+][\w.+-]*)*")

MOST_BYTES = 16 * 2**20
"""The most bytes of JSON the commands take in ``results.json``, and so in the file of them
``k4opt publish`` writes beside its snapshot. Studio opens files of up to 50 MB and reads them whole
into the browser: twice the most the parameter effects take (``MOST_BYTES`` in
:mod:`k4opt.run.effects`), it leaves more than half of the file to the candidates. It holds some 800
distinct texts of a 20 kB compact file, or, with only the changed values named, the commands of
tens of thousands of candidates."""


class _Withheld(Exception):  # noqa: N818 - no error: why there is no command
    """There is no command, for ``reason`` (:data:`REASONS`)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def commands_of(output: Path) -> dict[str, Any] | None:
    """The commands of the candidates of the study in ``output``, at every level (see the module);
    ``None`` if no candidate ran a program."""
    study = json.loads((output / "study.json").read_text(encoding="utf-8"))
    made = _Made({}, dict(study.get("contents") or {}))
    _collect(output, output, str(study["id"]), made)
    runs: dict[str, dict[str, Any]] = {}
    for record in made.records.values():
        found = _samples(record, made)
        if found:
            runs.setdefault(record.study, {})[str(record.candidate)] = found
    if not runs:
        return None
    return {
        "commands": [list(argv) for argv in made.commands],
        "folders": [json.loads(folder) for folder in made.folders],
        "files": made.texts,
        "runs": runs,
    }


def fitting(
    found: Mapping[str, Any] | None, room: int, warn: Callable[[str], None]
) -> dict[str, Any] | None:
    """``found`` (:func:`commands_of`) in at most ``room`` bytes of JSON: as it is, else without
    the texts of the changed files, else none. ``warn`` is told which, once."""
    if found is None or _size(found) <= room:
        return None if found is None else dict(found)
    whole, kept = _size(found), without_changed_files(found)
    if _size(kept) <= room:
        warn(
            f"the changed files are left out of the commands ({_mb(whole)}, more than "
            f"{_mb(room)}): their changed values are named"
        )
        return kept
    least = _mb(_size(kept))
    warn(f"the commands to run a candidate again are left out: {least}, more than {_mb(room)}")
    return None


def without_changed_files(found: Mapping[str, Any]) -> dict[str, Any]:
    """``found`` without the text of any file of the detector or of its jobs: it still names each,
    with the values to set in it by hand. k4opt's options file is kept."""
    kept: dict[str, Any] = json.loads(json.dumps(found))
    used = set()
    for entry in _entries(kept):
        for path, file in entry["files"].items():
            if path == OPTIONS:
                used.add(file["text"])
            elif file["text"] is not None and file["check"] != "own":
                file["text"], file["check"] = None, "left_out"
    kept["files"] = {sha256: text for sha256, text in kept["files"].items() if sha256 in used}
    return kept


def _entries(found: Mapping[str, Any]) -> Iterator[dict[str, Any]]:
    for candidates in found["runs"].values():
        for samples in candidates.values():
            for entry in samples.values():
                if "files" in entry:
                    yield entry


def _size(found: Mapping[str, Any]) -> int:
    return len(json.dumps(found, ensure_ascii=False, separators=(",", ":")).encode())


def _mb(size: int) -> str:
    return f"{size / 1e6:.1f} MB"


def _collect(output: Path, directory: Path, study: str, made: _Made) -> None:
    """The records of the candidates in ``directory`` and of the searches inside them."""
    for number, line in read_results(directory).items():
        if "directory" in line:
            path = output / line["directory"]
            try:
                data = json.loads((path / SUMMARY_NAME).read_bytes())
            except (OSError, ValueError):
                data = None
            if isinstance(data, dict) and "id" in data:
                made.records[str(data["id"])] = _Record(study, number, path, data)
        inside = directory / INSIDE / f"{number:06}"
        if (inside / "results.jsonl").is_file():
            _collect(output, inside, f"{study}-{number}", made)


@dataclass(slots=True)
class _Record:
    """The record of one candidate: whose it is, where it is now and its ``summary.json``."""

    study: str
    candidate: int
    directory: Path
    data: dict[str, Any]

    @property
    def ran_in(self) -> str:
        """Where the candidate was when it ran; :attr:`directory` is where it is now."""
        return str(self.data["run_dir"])

    def stages(self, sample: str) -> dict[str, Any]:
        found: dict[str, Any] = self.data.get("samples", {}).get(sample, {}).get("stages", {})
        return found


@dataclass(slots=True)
class _Made:
    """What is made so far; each command, folder and text once, however many candidates use it."""

    records: dict[str, _Record]
    contents: dict[str, str]  # the study's own files, by the names its author gave, and SHA-256
    commands: dict[tuple[str, ...], int] = field(default_factory=dict)
    folders: dict[str, int] = field(default_factory=dict)
    texts: dict[str, str] = field(default_factory=dict)
    detectors: dict[str, tuple[dict[str, Any], dict[str, Any]]] = field(default_factory=dict)

    def index(self, argv: tuple[str, ...]) -> int:
        return self.commands.setdefault(argv, len(self.commands))

    def folder(self, held: Mapping[str, Any]) -> int:
        return self.folders.setdefault(json.dumps(held), len(self.folders))

    def keep(self, text: str) -> str:
        sha256 = hashlib.sha256(text.encode()).hexdigest()
        self.texts[sha256] = text
        return sha256


def _samples(record: _Record, made: _Made) -> dict[str, Any]:
    """The commands of each sample point of ``record`` for which a program ran."""
    found: dict[str, Any] = {}
    samples = record.data.get("samples")
    for sample in samples if isinstance(samples, dict) else ():
        try:
            ran = {
                stage: _where(record, sample, stage, made)
                for stage in _PROGRAMS
                if {"argv", "reused"} & record.stages(sample).get(stage, {}).keys()
                and not _of_files(record, sample, stage)
            }
            if ran:
                found[sample] = _sample(record, sample, ran, made)
        except _Withheld as withheld:
            found[sample] = {"none": withheld.reason}
        except (AttributeError, KeyError, IndexError, OSError, TypeError, ValueError):
            found[sample] = {"none": "record"}  # the other candidates keep theirs
    return found


def _of_files(record: _Record, sample: str, stage: str) -> bool:
    """Whether the events of ``stage`` were read from files that existed: no program made them."""
    definition = record.stages(sample).get(stage, {}).get("definition") or {}
    return bool(definition.get("executor") == FILES)


def _where(record: _Record, sample: str, stage: str, made: _Made) -> tuple[_Record, str] | None:
    """The record and the sample whose ``stage`` ran for that of ``sample`` in ``record``: another's
    if it was reused; ``None`` if that is of no candidate of the study."""
    seen = set()
    while (reused := record.stages(sample).get(stage, {}).get("reused")) is not None:
        other = made.records.get(str(reused.get("record")))
        if other is None or reused["record"] in seen or "/" not in reused.get("task", ""):
            return None
        seen.add(reused["record"])
        record, sample = other, reused["task"].rpartition("/")[0]
    return (record, sample) if "argv" in record.stages(sample).get(stage, {}) else None


def _sample(
    record: _Record, sample: str, ran: Mapping[str, tuple[_Record, str] | None], made: _Made
) -> dict[str, Any]:
    """The folder one sample point of a candidate is run again in, what goes into it and its
    commands."""
    folder, changed = _detector(record, made)
    files = dict(changed)
    steps: list[dict[str, Any]] = []
    job = None
    for stage, where in ran.items():
        step: dict[str, Any] = {"stage": stage}
        try:
            if where is None:
                raise _Withheld("unknown")
            other, its = where
            if other is not record:
                step["reused"] = {"study": other.study, "trial": other.candidate}
                if _detector(other, made) != (folder, changed):  # it read the same detector
                    raise _Withheld("detector")
            if stage == "reconstruction" and _of_files(other, its, "simulation"):
                raise _Withheld("events")
            argv, own = _argv(other, its, stage, made)
            if stage == "reconstruction":
                reads = SIMULATION in argv or any(a.endswith(f"={SIMULATION}") for a in argv)
                if reads and not any("command" in earlier for earlier in steps):
                    raise _Withheld("events")
                directory, options = _job(other, its), _options(other, its, made)
                files |= {**_job_files(other, its, made), OPTIONS: options}
                job = directory
            files |= own
            step["command"] = made.index(argv)
        except _Withheld as withheld:
            if withheld.reason == "changed":  # no command can be trusted to run what ran
                raise
            step["none"] = withheld.reason
        steps.append(step)
    return {"folder": made.folder({**folder, "job": job}), "files": files, "steps": steps}


def _argv(
    record: _Record, sample: str, stage: str, made: _Made
) -> tuple[tuple[str, ...], dict[str, Any]]:
    """The arguments ``stage`` ran with, each path k4opt chose named as in the folder, and the
    study's own files they name, by the names its author gave them."""
    stages, geometry = record.stages(sample), record.data["geometry"]
    entry = stages[stage]

    def at(*parts: str) -> str:
        return posixpath.normpath(posixpath.join(record.ran_in, *parts))

    attempt = at(entry["directory"], "attempts", entry["attempt"])
    expected = {
        at(geometry["compact"]): f"{GEOMETRY}/{_manifest(record)['source']['compact']}",
        f"{attempt}/{_EVENTS}": SIMULATION if stage == "simulation" else RECONSTRUCTION,
    }
    if stage == "reconstruction":
        expected[f"{attempt}/{OPTIONS}"] = OPTIONS
        simulation = stages.get("simulation", {})
        if (reused := simulation.get("reused")) is not None:
            expected[at(reused["run_dir"], reused["path"])] = SIMULATION
        elif "argv" in simulation:
            of_it = at(simulation["directory"], "attempts", simulation["attempt"])
            expected[f"{of_it}/{_EVENTS}"] = SIMULATION
    named = _own(entry, made)
    program, *arguments = entry["argv"]
    if posixpath.basename(program) != _PROGRAMS[stage]:
        raise _Withheld("arguments")
    found, own = [], {}
    argv = [_PROGRAMS[stage]]
    for argument in arguments:
        name, _, value = argument.partition("=")
        path = argument if argument in expected or argument in named else value
        if path in expected:
            found.append(path)
            argv.append(expected[path] if path == argument else f"{name}={expected[path]}")
        elif path in named:
            given, held = named[path]
            own[given] = held
            argv.append(given if path == argument else f"{name}={given}")
        else:
            argv.append(argument)
    if sorted(found) != sorted(expected):  # each once, whatever else a problem passes
        raise _Withheld("arguments")
    for argument in argv[1:]:
        _refuse_private(argument)
        if _UP.search(argument):
            raise _Withheld("path")
    return tuple(argv), own


def _own(entry: Mapping[str, Any], made: _Made) -> dict[str, tuple[str, dict[str, Any]]]:
    """The study's own files ``entry`` read, by the path it ran with: the name the author gave
    each, and how the run lists it. Raises :class:`_Withheld` for one that changed since."""
    found = {}
    for identity in (entry.get("files") or {}).values():
        if not isinstance(identity, Mapping) or not isinstance(identity.get("path"), str):
            continue
        path, sha256 = identity["path"], identity.get("sha256")
        if not isinstance(sha256, str):
            continue
        given = next(
            (
                name
                for name, its in made.contents.items()
                if its == sha256
                and path.endswith(f"/{name}")
                and _NAME.fullmatch(name)
                and not _UP.search(name)
            ),
            None,
        )
        if given is None:
            continue
        try:
            now = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        except OSError:
            now = sha256  # not here to check: who runs it again checks it
        if now != sha256:
            raise _Withheld("changed")
        found[path] = (given, {"text": None, "sha256": sha256, "check": "own"})
    return found


def _refuse_private(text: str) -> None:
    """Raise :class:`_Withheld` for a ``text`` that looks like it holds a secret, or a path that is
    not public: absolute and outside :data:`~k4opt.run.private.PUBLIC`, or of a home directory; so
    that publishing, which cuts such paths (:func:`~k4opt.run.private.without_paths`), changes no
    command."""
    if secrets_in(text.encode()):
        raise _Withheld("secret")
    if any(_UP.search(path) for path in (*_PUBLIC.findall(text), *_REMOTE.findall(text))):
        raise _Withheld("path")  # which may lead out of it
    local = _PUBLIC.sub("", _REMOTE.sub("", text))
    if _HOME.search(local) or _ABSOLUTE.search(local) or private_paths(local.encode()):
        raise _Withheld("path")
    rest = f"/{_PUBLIC.sub('', text)}/"  # root://host//eos/user/...
    if any(f"/{account}/" in rest for account in accounts()):
        raise _Withheld("path")
    if without_paths(text) != text:  # what publishing would cut, root://eosuser.cern.ch//eos/user
        raise _Withheld("path")


def _refuse_private_location(name: str) -> None:
    """:func:`_refuse_private` for where a value is in its file, an XPath: its steps look like an
    absolute path, so only what it compares with, in quotes, is held to be one."""
    if _HOME.search(name) or secrets_in(name.encode()):
        raise _Withheld("path")
    for quoted in re.findall(r"'[^']*'|\"[^\"]*\"", name):
        _refuse_private(quoted[1:-1])


def _manifest(record: _Record) -> dict[str, Any]:
    geometry = record.data.get("geometry", {})
    if "manifest" not in geometry:
        raise _Withheld("detector")
    try:
        found: dict[str, Any] = json.loads((record.directory / geometry["manifest"]).read_bytes())
    except (OSError, ValueError):
        raise _Withheld("changed") from None
    return found


def _detector(record: _Record, made: _Made) -> tuple[dict[str, Any], dict[str, Any]]:
    """What the folder of a candidate starts from, and the files of its detector k4opt changed."""
    key = str(record.directory)
    if key not in made.detectors:
        made.detectors[key] = _read_detector(record, made)
    return made.detectors[key]


def _read_detector(record: _Record, made: _Made) -> tuple[dict[str, Any], dict[str, Any]]:
    manifest, geometry = _manifest(record), record.data["geometry"]
    environment = manifest["environment"]
    if environment.get("K4GEO", "").rstrip("/") != manifest["source"]["root"].rstrip("/"):
        raise _Withheld("detector")
    others = [*geometry.get("externals", {}).values()]
    others += geometry.get("candidate_externals", {}).values()
    if any(not str(other.get("path")).startswith("/cvmfs/") for other in others):
        raise _Withheld("detector")
    setup = environment.get("KEY4HEP_STACK", "")
    if not _SETUP.fullmatch(setup) or ".." in setup:
        raise _Withheld("setup")
    names = [*manifest["reachable_files"], *manifest["resources"], *manifest["added"]]
    folders = sorted({posixpath.dirname(name) for name in names})
    if any(folder in ("", ".") or _UP.search(folder) or folder[0] == "/" for folder in folders):
        raise _Withheld("detector")
    outer = [f for f in folders if not any(f.startswith(f"{other}/") for other in folders)]
    root = (record.directory / geometry["manifest"]).parent
    sums = {
        file["path"]: file["output_sha256"]
        for file in manifest["files"]
        if file["output_sha256"] != file["source_sha256"]
    }
    files = {}
    for path, sha256 in sums.items():
        values = [
            _value(change["target"].partition(".")[2], change)
            for change in geometry["changes"]
            if change["file"] == path and change["old_value"] != change["new_value"]
        ]
        held = _held(root / path, sha256, values, made)
        for name in (path, *_links(root, folders, path)):  # copied, a link is a file of its own
            files[f"{GEOMETRY}/{name}"] = held
    return {"setup": setup, "detector": outer}, files


def _links(root: Path, folders: list[str], path: str) -> Iterator[str]:
    """The other names of the detector's file ``path``: links to it in its ``folders``."""
    real = os.path.realpath(root / path)
    for folder in folders:
        try:
            entries = sorted(os.scandir(root / folder), key=lambda entry: entry.name)
        except OSError:
            continue
        for entry in entries:
            if entry.is_symlink() and os.path.realpath(entry.path) == real:
                yield f"{folder}/{entry.name}"


def _value(name: str, change: Mapping[str, Any]) -> dict[str, Any]:
    return {"name": name, "old": change["old_value"], "new": change["new_value"]}


def _held(path: Path, sha256: object, values: list[Any], made: _Made) -> dict[str, Any]:
    """A changed file as the run lists it: its text, named by its SHA-256, if it may be shown; else
    only its changed ``values``, if each may be. Raises :class:`_Withheld` for a file that is not
    the one that ran."""
    try:
        data = path.read_bytes()
    except OSError:
        raise _Withheld("changed") from None
    if not isinstance(sha256, str) or hashlib.sha256(data).hexdigest() != sha256:
        raise _Withheld("changed")
    try:
        for value in values:
            _refuse_private_location(value["name"])
            _refuse_private(value["old"])
            _refuse_private(value["new"])
    except _Withheld:
        return {"text": None, "check": "withheld"}
    try:
        text = data.decode()
        _refuse_private(text)
    except (UnicodeDecodeError, _Withheld):
        held: dict[str, Any] = {"text": None, "check": "withheld"}
    else:
        held = {"text": made.keep(text), "check": "verified"}
    return {**held, "values": values} if values else held


def _job(record: _Record, sample: str) -> str | None:
    """The directory whose files the reconstruction ran with, as its study names it."""
    directory = record.stages(sample)["reconstruction"]["definition"].get("directory")
    if directory is None:
        return None
    if not re.fullmatch(
        r"(?:\$[A-Z][A-Z0-9_]*|\$\{[A-Z][A-Z0-9_]*\}|/cvmfs)(?:/[\w.+-]+)*/?", str(directory)
    ) or _UP.search(str(directory)):
        raise _Withheld("job")
    return re.sub(r"^\$\{(\w+)\}", r"$\1", str(directory)).rstrip("/")


def _job_files(record: _Record, sample: str, made: _Made) -> dict[str, Any]:
    """The files of the job's directory k4opt changed, as the reconstruction read them."""
    entry = record.stages(sample)["reconstruction"]
    root = record.directory / entry["directory"] / "attempts" / entry["attempt"] / "job"
    files = {}
    for name, identity in (entry.get("edited") or {}).items():
        values = [
            _value(edit["xpath"], edit) for edit in entry.get("edits", ()) if edit["file"] == name
        ]
        sha256 = (identity.get("prepared") or {}).get("sha256")
        files[name] = _held(root / name, sha256, values, made)
    return files


def _options(record: _Record, sample: str, made: _Made) -> dict[str, Any]:
    """k4opt's options file, but that Gaudi writes the job's options into the folder."""
    entry = record.stages(sample)["reconstruction"]
    path = record.directory / entry["directory"] / "attempts" / entry["attempt"] / OPTIONS
    recorded = (entry.get("options_file") or {}).get("sha256")
    try:
        data = path.read_bytes()
        text, count = _DUMPED.subn(f"JobOptionsSvc().DUMPFILE = '{JOB_OPTIONS}'", data.decode())
    except (OSError, UnicodeDecodeError):
        raise _Withheld("changed") from None
    if count != 1 or hashlib.sha256(data).hexdigest() != recorded:
        raise _Withheld("changed")
    _refuse_private(text)
    return {"text": made.keep(text), "check": "verified"}


__all__ = ("MOST_BYTES", "REASONS", "commands_of", "fitting", "without_changed_files")
