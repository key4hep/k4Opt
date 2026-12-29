"""The commands of a study's trials, for running one again by hand, without k4opt.

:func:`commands` reads the records in a study's directory and makes of each ``ddsim`` and
``k4run`` that ran a command that stands alone: the arguments as they were recorded, but that each
path k4opt chose (the detector, the event files, its own options file) names a file in a folder a
person prepares, one for each trial and sample. Studio shows that preparation and the commands
(``studio/src/results/commands.ts``). Beside the commands, it holds what no copy of the release has:
the detector and job files k4opt changed, as they ran, and its options file, ``k4opt.opts.py``.

A command is made only if it can hold. Every path k4opt chose is found, once, each file is checked
against the checksum its record holds, and a file that changed since is never given for the one that
ran. Nothing in it leads anywhere but below the folder or ``/cvmfs``, nor looks like a secret: such
a command or file is left out, and why is said (:data:`REASONS`). So it is safe to publish as it
is, but for the changed files, copies of the detector's, which its author approves
(:func:`without_changed_files`).

``runs`` names a study by its id, at every level of a nested one, then a trial by its number and
its sample::

    {"commands": [["ddsim", "--compactFile=geometry/...", ...], ...],
     "folders": [{"setup": "/cvmfs/.../setup.sh", "detector": ["FCCee/..."],
                  "job": "$CLDCONFIG/..."}],
     "files": {"<sha256>": "<text>"},
     "runs": {"<study>": {"4": {"pi0": {
         "folder": 0,
         "files": {"geometry/....xml": {"text": "<sha256>", "check": "verified", "values": [...]}},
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
from pathlib import Path, PurePosixPath
from typing import Any

from k4opt.credentials import secrets_in
from k4opt.event_files import FILES
from k4opt.jsonio import compact
from k4opt.optimization._results import StudyResults

REASONS = (
    "arguments",
    "detector",
    "events",
    "job",
    "options",
    "path",
    "secret",
    "setup",
    "unknown",
)
"""Why there is no command: its ``arguments`` are not as k4opt writes them; the ``detector`` is not
of the release (``$K4GEO``); the ``events`` it reads come of a simulation without a command, or of
files; the ``job`` directory is of the author's own; k4opt's ``options`` file is gone, changed or
not to be shown; a ``path`` in it is of the author's machine; it holds what looks like a
``secret``; the ``setup`` script of Key4hep is not recorded, or not a public one; the run it reused
is ``unknown``, of another study."""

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
_PUBLIC = re.compile(r"(?<![\w./-])/cvmfs/[^\s\"'<>:,;]*")
# an absolute path of two parts or more (not a closing tag, a division, a comment or the name of a
# detector as DD4hep's plugins take it, "/InnerTrackerEndcap/"), or one of a
# place people keep their files in, whatever stands before it (-I/home/...)
_ABSOLUTE = re.compile(
    r"(?:(?<![\w.)\]}/<~*-])|(?<=file:/)|(?<=file://))/[\w.+-]+/[\w.+-]|/(?:afs|eos|home|tmp|Users)/"
)
_HOME = re.compile(r"(?<![\w.)\]}/-])~[\w.-]*/")
_UP = re.compile(r"(?:^|[=/\s:,\"'])\.\.(?:/|$)")


class _Withheld(Exception):  # noqa: N818 - no error: why there is no command
    """There is no command, for ``reason`` (:data:`REASONS`)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def commands(results: StudyResults) -> dict[str, Any] | None:
    """The commands of the trials of ``results``, at every level (see the module); ``None`` for a
    study read from its JSON form, which has no directory to read them from, or one no trial of
    which ran a program."""
    if results.directory is None:
        return None
    made = _Made({})
    for study in _levels(results):
        for trial in study.trials:
            path = study.record_path(trial)
            if path is not None and trial.record is not None:
                made.records[trial.record] = _Record(study.id, trial.number, path, trial.sha256)
    runs: dict[str, dict[str, Any]] = {}
    for record in made.records.values():
        found = _samples(record, made)
        if found:
            runs.setdefault(record.study, {})[str(record.trial)] = found
    if not runs:
        return None
    return {
        "commands": [list(argv) for argv in made.commands],
        "folders": [json.loads(folder) for folder in made.folders],
        "files": made.texts,
        "runs": runs,
    }


def fitting(results: StudyResults, room: int, warn: Callable[[str], None]) -> dict[str, Any] | None:
    """:func:`commands` of ``results`` in at most ``room`` bytes of JSON: without the changed files
    if they do not fit with them, else none. Whatever goes wrong is told to ``warn``: a study is
    exported and published without its commands rather than not at all."""
    try:
        found = commands(results)
        if found is None or _size(found) <= room:
            return found
        found = without_changed_files(found)
        if _size(found) <= room:
            warn("the files k4opt changed are too large to add: their changed values are named")
            return found
        warn("the commands to run a trial again are too large to add")
    except Exception as exc:
        warn(f"no commands to run a trial again: {type(exc).__name__}: {exc}")
    return None


def _size(found: Mapping[str, Any]) -> int:
    return len(compact(found).encode())


def changed_files(found: Mapping[str, Any]) -> dict[str, int]:
    """The files of the detector and of its jobs that k4opt changed and ``found``
    (:func:`commands`) holds, by their path, with how many versions of each."""
    versions: dict[str, set[str]] = {}
    for entry in _entries(found):
        for path, file in entry["files"].items():
            if path != OPTIONS and file["text"] is not None:
                versions.setdefault(path, set()).add(file["text"])
    return {path: len(texts) for path, texts in sorted(versions.items())}


def without_changed_files(found: Mapping[str, Any]) -> dict[str, Any]:
    """``found`` without the text of any file of the detector or of its jobs: it still names each,
    with the values to set in it by hand."""
    kept: dict[str, Any] = json.loads(json.dumps(found))
    used = set()
    for entry in _entries(kept):
        for path, file in entry["files"].items():
            if path == OPTIONS:
                used.add(file["text"])
            elif file["text"] is not None:
                file["text"], file["check"] = None, "left_out"
    kept["files"] = {sha256: text for sha256, text in kept["files"].items() if sha256 in used}
    return kept


def _entries(found: Mapping[str, Any]) -> Iterator[dict[str, Any]]:
    for trials in found["runs"].values():
        for samples in trials.values():
            for entry in samples.values():
                if "files" in entry:
                    yield entry


def _levels(results: StudyResults) -> Iterator[StudyResults]:
    yield results
    for trial in results.trials:
        if trial.inner is not None:
            yield from _levels(trial.inner)


@dataclass(slots=True)
class _Record:
    """The record of one trial: whose it is, and its ``summary.json``, read once."""

    study: str
    trial: int
    path: Path
    sha256: str | None
    _data: dict[str, Any] | None = None

    @property
    def data(self) -> dict[str, Any]:
        if self._data is None:
            try:
                text = self.path.read_bytes()
            except OSError:
                text = b""
            intact = hashlib.sha256(text).hexdigest() == self.sha256
            self._data = json.loads(text) if intact else {}
        return self._data

    @property
    def directory(self) -> Path:
        """Where the trial is now; :attr:`ran_in` is where it was when it ran."""
        return self.path.parent

    @property
    def ran_in(self) -> str:
        return str(self.data["run_dir"])

    def stages(self, sample: str) -> dict[str, Any]:
        found: dict[str, Any] = self.data.get("samples", {}).get(sample, {}).get("stages", {})
        return found


@dataclass(slots=True)
class _Made:
    """What is made so far; each command, folder and text once, however many trials it is of."""

    records: dict[str, _Record]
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
    """The commands of each sample of ``record`` for which a program ran."""
    found = {}
    for sample in record.data.get("samples", {}):
        ran = {
            stage: _where(record, sample, stage, made)
            for stage in _PROGRAMS
            if {"argv", "reused"} & record.stages(sample).get(stage, {}).keys()
            and not _of_files(record, sample, stage)
        }
        if ran:
            try:
                found[sample] = _sample(record, sample, ran, made)
            except _Withheld as withheld:
                found[sample] = {"none": withheld.reason}
    return found


def _of_files(record: _Record, sample: str, stage: str) -> bool:
    """Whether the events of ``stage`` were read from files that existed: no program made them."""
    definition = record.stages(sample).get(stage, {}).get("definition") or {}
    return bool(definition.get("executor") == FILES)


def _where(record: _Record, sample: str, stage: str, made: _Made) -> tuple[_Record, str] | None:
    """The record and the sample whose ``stage`` ran for that of ``sample`` in ``record``: another's
    if it was reused; ``None`` if that is of no trial of the study."""
    seen = set()
    while (reused := record.stages(sample).get(stage, {}).get("reused")) is not None:
        other = made.records.get(reused["record"])
        if other is None or reused["record"] in seen or "/" not in reused["task"]:
            return None
        seen.add(reused["record"])
        record, sample = other, reused["task"].rpartition("/")[0]
    return (record, sample) if "argv" in record.stages(sample).get(stage, {}) else None


def _sample(
    record: _Record, sample: str, ran: Mapping[str, tuple[_Record, str] | None], made: _Made
) -> dict[str, Any]:
    """The folder one sample of a trial is run again in, what goes into it and its commands."""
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
                step["reused"] = {"study": other.study, "trial": other.trial}
                if _detector(other, made) != (
                    folder,
                    changed,
                ):  # what is reused read the same detector
                    raise _Withheld("detector")
            if stage == "reconstruction" and _of_files(other, its, "simulation"):
                raise _Withheld("events")
            argv = _argv(other, its, stage, made)
            if stage == "reconstruction":
                reads = SIMULATION in argv or any(a.endswith(f"={SIMULATION}") for a in argv)
                if reads and not any("command" in earlier for earlier in steps):
                    raise _Withheld("events")
                directory, options = _job(other, its), _options(other, its, made)
                files |= {**_job_files(other, its, made), OPTIONS: options}
                job = directory
            step["command"] = made.index(argv)
        except _Withheld as withheld:
            step["none"] = withheld.reason
        steps.append(step)
    return {"folder": made.folder({**folder, "job": job}), "files": files, "steps": steps}


def _argv(record: _Record, sample: str, stage: str, made: _Made) -> tuple[str, ...]:
    """The arguments ``stage`` ran with, each path k4opt chose named as in the folder."""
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
    program, *arguments = entry["argv"]
    if posixpath.basename(program) != _PROGRAMS[stage]:
        raise _Withheld("arguments")
    found = []
    argv = [_PROGRAMS[stage]]
    for argument in arguments:
        name, equals, value = argument.partition("=")
        if argument in expected:
            found.append(argument)
            argv.append(expected[argument])
        elif equals and value in expected:
            found.append(value)
            argv.append(f"{name}={expected[value]}")
        else:
            argv.append(argument)
    if sorted(found) != sorted(expected):  # each once, whatever else a problem passes
        raise _Withheld("arguments")
    for argument in argv[1:]:
        _refuse_private(argument)
        if _UP.search(argument):
            raise _Withheld("path")
    return tuple(argv)


def _refuse_private(text: str) -> None:
    """Raise :class:`_Withheld` for a ``text`` that looks like it holds a secret, or a path that is
    not public: absolute and outside ``/cvmfs``, or of a home directory."""
    if secrets_in(text.encode()):
        raise _Withheld("secret")
    if any(_UP.search(path) for path in _PUBLIC.findall(text)):  # which may lead out of it
        raise _Withheld("path")
    local = _PUBLIC.sub("", _REMOTE.sub("", text))
    if _HOME.search(local) or _ABSOLUTE.search(local):
        raise _Withheld("path")
    account = PurePosixPath(os.path.expanduser("~")).name
    if (
        account and f"/{account}/" in f"{_PUBLIC.sub('', text)}/"
    ):  # root://host//eos/user/a/account/...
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
        raise _Withheld("detector") from None
    return found


def _detector(record: _Record, made: _Made) -> tuple[dict[str, Any], dict[str, Any]]:
    """What the folder of a trial starts from, and the files of its detector k4opt changed."""
    key = str(record.path)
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


def _held(path: Path, sha256: str | None, values: list[Any], made: _Made) -> dict[str, Any]:
    """A file as ``found["files"]`` names it: its text only if it is the one that ran (or, as
    ``unverified``, no checksum says otherwise) and may be shown, and its changed ``values`` only if
    each may be. Else neither: what they are is in both."""
    try:
        for value in values:
            _refuse_private_location(value["name"])
            _refuse_private(value["old"])
            _refuse_private(value["new"])
    except _Withheld:
        return {"text": None, "check": "withheld"}
    check, text = "verified" if sha256 else "unverified", None
    try:
        data = path.read_bytes()
        if sha256 and hashlib.sha256(data).hexdigest() != sha256:
            check = "modified"
        else:
            text = data.decode()
            _refuse_private(text)
    except OSError:
        check = "missing"
    except (UnicodeDecodeError, _Withheld):
        check, text = "withheld", None
    held = {"text": None if text is None else made.keep(text), "check": check}
    return {**held, "values": values} if values else held


def _job(record: _Record, sample: str) -> str | None:
    """The directory whose files the reconstruction ran with, as its problem names it."""
    directory = record.stages(sample)["reconstruction"]["definition"].get("directory")
    if directory is None:
        return None
    if not re.fullmatch(
        r"(?:\$[A-Z][A-Z0-9_]*|\$\{[A-Z][A-Z0-9_]*\}|/cvmfs)(?:/[\w.+-]+)*/?", directory
    ):
        raise _Withheld("job")
    if _UP.search(directory):
        raise _Withheld("job")
    return re.sub(r"^\$\{(\w+)\}", r"$\1", str(directory)).rstrip("/")


def _job_files(record: _Record, sample: str, made: _Made) -> dict[str, Any]:
    """The files of the job's directory k4opt changed, as the reconstruction read them."""
    entry = record.stages(sample)["reconstruction"]
    root = record.directory / entry["directory"] / "attempts" / entry["attempt"] / "job"
    files = {}
    for name, identity in entry.get("edited", {}).items():
        values = [
            _value(edit["xpath"], edit) for edit in entry.get("edits", ()) if edit["file"] == name
        ]
        files[name] = _held(root / name, identity["prepared"]["sha256"], values, made)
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
        raise _Withheld("options") from None
    if count != 1 or (recorded and hashlib.sha256(data).hexdigest() != recorded):
        raise _Withheld("options")
    _refuse_private(text)
    return {"text": made.keep(text), "check": "verified" if recorded else "unverified"}
