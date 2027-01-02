"""The software sheet of a published study: what it ran on, whether it can be run again, and the
files published with it (``k4opt publish``).

The sheet is made from what the study keeps of its software (``software/``, :mod:`k4opt.run.keep`)
and the records of its candidates, field by field, never copied whole: no path of the machine it
ran on, no host, no variable is in it. ``k4opt.software/1``::

    key4hep     the build: kind (release, nightly), release, platform, date, label
    system      os, architecture, glibc
    k4opt       version, commit, changed (local changes not committed)
    packages    the Python packages installed beside the stack: [{name, version}]
    local       local builds and code that ran before the stack: [{name, kind, commit, changed}]
    files       the files published with it: [{name, role, sha256, bytes, candidate, measurement}]
    withheld    what was not published because it looks like it holds a secret, by where it is
    rerun       ready, and what a rerun needs that is not published (missing) or may be gone (notes)

The files are those the author approves (:func:`offered`): the study's own (its study file, the
files it names, its measurement classes, its detector unless Key4hep holds it), the files that
measurements write (an ``Artifact``), and any file named. Each is published under its SHA-256,
``studies/<id>/files/<sha256[:16]>``. A file the study did not make is never taken from outside
the study unless it is named.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Any

from k4opt.credentials import credentials_named
from k4opt.errors import K4OptError
from k4opt.execution import RESULT
from k4opt.run.private import KEYED, home_of, is_public, keyed_in, last_part, private_paths, secret
from k4opt.software import SoftwareError
from k4opt.software.identity import Build
from k4opt.software.keep import DIRECTORY, Store

SHEET = "k4opt.software/1"
LARGEST = 10_000_000
"""How many bytes of files are published with a study unless more are allowed."""
ROLES = ("study", "input", "class", "detector", "artifact", "file")


class FilesError(K4OptError):
    """The files asked for cannot be published."""


@dataclass(frozen=True, slots=True)
class Offered:
    """A file to publish: what it is called (``name``), what it is to the study (``role``, one of
    :data:`ROLES`), its bytes or the file they are read from, and of a measurement's file the
    candidate (its number, and those of the candidates inside it) and ``measurement.artifact``.
    :func:`checked` gives its ``sha256`` and ``size``; a file is read from then on only to be
    published, where its SHA-256 is checked again."""

    name: str
    role: str
    data: bytes | Path
    candidate: tuple[int, ...] | None = None
    measurement: str | None = None
    sha256: str | None = None
    size: int | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "role": self.role,
            "sha256": self.sha256,
            "bytes": self.size,
            "candidate": None if self.candidate is None else list(self.candidate),
            "measurement": self.measurement,
        }


# --- the files ------------------------------------------------------------------------------------


def offered(
    directory: Path,
    own: bool,
    artifacts: Sequence[str],
    named: Sequence[Path],
    said: Callable[[str], None],
) -> list[Offered]:
    """The files of the study in ``directory`` to publish: its ``own``, those the measurements
    ``artifacts`` (``NAME`` or ``NAME.ARTIFACT``) wrote, and the ``named`` files. ``said`` is told
    what is left out, and why. Raises :class:`FilesError` for a named file that cannot be read, or
    an artifact that no measurement of the study has."""
    study = json.loads((directory / "study.json").read_text(encoding="utf-8"))
    found: list[Offered] = []
    if own:
        found += _own(directory, study, said)
    if artifacts:
        found += _artifacts(directory, study, artifacts, said)
    for path in named:
        if not path.is_file():
            raise FilesError(f"{path} is no file")
        found.append(Offered(path.name, "file", path))
    return found


def _store(directory: Path) -> Store:
    return Store(directory / DIRECTORY)


def kept_software(directory: Path) -> dict[str, Any]:
    """What the first session of the study kept of its software; a study goes on only with the
    software it was started with. Empty if nothing was kept."""
    for path in sorted((directory / DIRECTORY).glob("software-*.json")):
        try:
            found = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(found, dict):
            return found
    return {}


def _own(directory: Path, study: Mapping[str, Any], said: Callable[[str], None]) -> list[Offered]:
    """The study file, the files it names, its classes, and its detector unless Key4hep holds it."""
    found = [
        Offered(name, "study", text.encode()) for name, text in sorted(study["sources"].items())
    ]
    store, kept = _store(directory), kept_software(directory)

    def take(name: str, role: str, sha256: object) -> None:
        if not isinstance(sha256, str):
            said(f"{name} is not published: it could not be read when the study ran")
            return
        try:
            found.append(Offered(name, role, store.get(sha256)))
        except SoftwareError:
            said(f"{name} is not published: the study did not keep it")

    for code in (study["code"][name] for name in sorted(study["code"])):
        where = str(code["class"]).rpartition(":")[0]
        if not where.endswith(".py"):
            continue  # installed: software
        folder = PurePosixPath(where).parent
        # each file by its own content: two classes may have files of one name in other folders
        helpers = code.get("helpers") or {}
        take(where, "class", code.get("sha256"))
        for file, sha256 in sorted(helpers.items()):
            take(str(folder / file), "class", sha256)
    listed = {each.name for each in found}
    for name, sha256 in sorted(study["contents"].items()):
        if name not in listed:
            take(name, "input", sha256)
    for name, sha256 in _detector(kept).items():
        take(name, "detector", sha256)
    return found


def _detector(kept: Mapping[str, Any]) -> dict[str, object]:
    """The files of the detector a rerun needs, by the names they are published as, and what
    each is kept as: every file of a local detector, and of one in the stack the files outside
    ``/cvmfs`` its external references read (a field map in the home). Such a file, kept by its
    absolute path, is named by its last part, and by its folder's too if another has the same
    (``a/map.root``, ``b/map.root``)."""
    return {name: kept_as for name, (kept_as, _) in _detector_files(kept).items()}


def _detector_files(kept: Mapping[str, Any]) -> dict[str, tuple[object, str | None]]:
    """:func:`_detector`, with the absolute path of each file read from outside the detector."""
    geometry = kept.get("geometry")
    if not isinstance(geometry, Mapping):
        return {}
    found: dict[str, tuple[object, str | None]] = {}
    outside: dict[str, object] = {}
    for name, entry in sorted((geometry.get("files") or {}).items()):
        name, absolute = str(name), str(name).startswith("/")
        if (absolute and is_public(name)) or (geometry.get("stack") and not absolute):
            continue
        kept_as = entry.get("kept") if isinstance(entry, Mapping) else None
        if absolute:
            outside[name] = kept_as
        else:
            found[name] = (kept_as, None)
    names = Counter(PurePosixPath(path).name for path in outside)
    for path, kept_as in outside.items():
        file = PurePosixPath(path)
        name = file.name if names[file.name] == 1 else f"{last_part(str(file.parent))}/{file.name}"
        while name in found:  # in folders of the same name
            name = f"{name.count('/') + 1}/{name}"
        found[name] = (kept_as, path)
    return found


def _in_home(path: str) -> str | None:
    """The absolute ``path`` from the home directory it is in (``~/fields/map.root``,
    :func:`~k4opt.run.private.home_of`), which says where it goes without who ran it; ``None`` if
    it is in none."""
    own = PurePosixPath(os.path.normpath(os.path.expanduser("~")))
    if own != PurePosixPath("/") and PurePosixPath(path).is_relative_to(own):
        return str(PurePosixPath("~", PurePosixPath(path).relative_to(own)))
    parts = PurePosixPath(path).parts
    for end in range(len(parts) - 1, 1, -1):
        if home_of(str(PurePosixPath(*parts[:end]))):
            return str(PurePosixPath("~", *parts[end:]))
    return None


def _artifacts(
    directory: Path, study: Mapping[str, Any], asked: Sequence[str], said: Callable[[str], None]
) -> list[Offered]:
    """The files the measurements ``asked`` for wrote, in every candidate, at every level."""
    measurements = set(study["document"].get("measurements") or {})
    wanted: set[tuple[str, str | None]] = set()
    for each in asked:
        name, dot, artifact = each.partition(".")
        if name not in measurements:
            known = ", ".join(sorted(measurements)) or "none"
            raise FilesError(f"--artifact {each}: the study has no measurement {name} ({known})")
        wanted.add((name, artifact if dot else None))
    found: list[Offered] = []
    unused = set(wanted)
    real = os.path.realpath(directory)
    for path, summary in _summaries(directory):
        for binding, evaluated in (summary.get("evaluations") or {}).items():
            name = binding if binding in measurements else binding.rpartition(".")[0]
            result = (evaluated.get("artifacts") or {}).get(RESULT)
            if not isinstance(result, Mapping):
                continue
            for artifact, file in _files(directory / path, result):
                hit = {(name, artifact), (name, None)} & wanted
                if not hit:
                    continue
                unused -= hit
                where = directory / path / str(result["path"])
                target = (where.parent / file).resolve()
                shown = f"{name}.{artifact} of candidate {'.'.join(map(str, path_of(path)))}"
                if not target.is_relative_to(real):
                    said(
                        f"{shown} is not published: it lies outside the study; name it with --file"
                    )
                    continue
                if not target.is_file():
                    said(f"{shown} is not published: it is gone")
                    continue
                found.append(Offered(file, "artifact", target, path_of(path), f"{name}.{artifact}"))
    for measurement, only in sorted(unused, key=str):
        asked_for = f"{measurement}.{only}" if only else measurement
        said(f"--artifact {asked_for}: no candidate wrote such a file")
    return found


def path_of(path: Path) -> tuple[int, ...]:
    """The numbers of a candidate, and those of the ones inside it, by its directory."""
    return tuple(int(part) for part in path.parts if part.isdigit())


def _summaries(directory: Path) -> Iterator[tuple[Path, Mapping[str, Any]]]:
    """The record of each candidate, at every level, with its directory in the study's."""
    for path in sorted(directory.glob("candidates/*/summary.json")):
        yield from _summary(directory, path)
        inner = path.parent / "inner"
        if inner.is_dir():
            for below, summary in _summaries(inner):
                yield path.parent.relative_to(directory) / "inner" / below, summary


def _summary(directory: Path, path: Path) -> Iterator[tuple[Path, Mapping[str, Any]]]:
    try:
        summary = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(summary, Mapping):
        yield path.parent.relative_to(directory), summary


def _files(candidate: Path, result: Mapping[str, Any]) -> Iterator[tuple[str, str]]:
    """The files a measurement wrote, by the name of its artifact, as its result says them; the
    result is read only if it is the one its record names."""
    path = candidate / str(result.get("path"))
    try:
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != result.get("sha256"):
            return
        files = json.loads(data).get("files") or {}
    except (OSError, ValueError, AttributeError):
        return
    for name, file in files.items():
        if isinstance(file, str):
            yield str(name), file


def _samples_of(study: Mapping[str, Any]) -> list[Any]:
    """The samples of the study as its file gives them."""
    samples = study["document"].get("samples")
    return list(samples.values()) if isinstance(samples, Mapping) else []


def checked(
    files: Sequence[Offered],
    most: int | None,
    said: Callable[[str], None],
    held: Callable[[str], None] | None = None,
) -> tuple[list[Offered], list[str]]:
    """Which of ``files`` are published, each with its SHA-256 and size (a file on disk is read
    again to be published, not kept in memory), and the names of those withheld: none that looks
    like it holds a secret or is named like a file with credentials, ``held`` so (``said`` if not
    given), and ``said`` the paths of this machine in the others. Raises :class:`FilesError` if
    they come to more than ``most`` bytes, before any is read, or if one cannot be read."""
    held = held or said
    try:
        sizes: dict[Path | bytes, int] = {}
        for each in files:  # each file once, also if it is offered twice
            if isinstance(each.data, Path):
                sizes[each.data.resolve()] = each.data.stat().st_size
            else:
                sizes[each.data] = len(each.data)
        size = sum(sizes.values())
        if most is not None and size > most:
            raise FilesError(
                f"the files of the study come to {size / 1e6:.1f} MB, more than {most / 1e6:g} MB: "
                "publish fewer, or give --include-large"
            )
        kept: list[Offered] = []
        withheld: list[str] = []
        for file in files:
            if credentials_named(file.name):
                withheld.append(file.name)
                held(f"{file.name} is not published: it looks like it holds credentials")
                continue
            # read here to be checked, not kept: it is read again to be published
            data = file.data.read_bytes() if isinstance(file.data, Path) else file.data
            what = secret(data) or (KEYED if keyed_in(file.name, data) else None)
            if what is None:
                kept.append(replace(file, sha256=hashlib.sha256(data).hexdigest(), size=len(data)))
                if paths := private_paths(data):
                    shown = ", ".join(paths[:3]) + (", ..." if len(paths) > 3 else "")
                    said(f"{file.name} is published as it is, with paths of this machine: {shown}")
            else:
                withheld.append(file.name)
                held(f"{file.name} is not published: it looks like it holds {what}")
    except OSError as exc:
        raise FilesError(f"{exc.filename or 'a file'} cannot be read: {exc.strerror}") from None
    return kept, withheld


# --- the software ---------------------------------------------------------------------------------

_KINDS = {"lcg": "nightly"}
_BUILT = re.compile(r"\w{3} (\w{3}) +(\d{1,2}) .*\b(\d{4})")  # Sat Nov  7 04:17:32 2026
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _environment(directory: Path) -> Mapping[str, Any]:
    """What the record of a candidate observed of the software it ran on."""
    for _, summary in _summaries(directory):
        observed = (summary.get("environment") or {}).get("observed")
        if isinstance(observed, Mapping) and observed.get("software"):
            return observed
    return {}


def key4hep(directory: Path) -> dict[str, object]:
    """The build of Key4hep the study in ``directory`` ran on, as the records of its candidates
    say it: ``kind`` (release, nightly), ``release``, ``date``, ``platform``, ``label``."""
    build = Build("unrecognized", None, None, None, {})
    held = (_environment(directory).get("software") or {}).get("build")
    if isinstance(held, Mapping):
        with contextlib.suppress(KeyError):
            build = Build(held["kind"], held["release"], held["platform"], held["built"], {})
    date = build.release if build.kind == "release" else None
    if build.built is not None:
        found = _BUILT.fullmatch(build.built.strip())
        if found is not None and found[1] in _MONTHS:
            date = f"{found[3]}-{_MONTHS.index(found[1]) + 1:02}-{int(found[2]):02}"
    return {
        "kind": _KINDS.get(build.kind, build.kind),
        "release": build.release,
        "date": date,
        "platform": build.platform,
        "label": build.label,
    }


def public_name(path: str) -> str:
    """What a directory of local code is called in public: its last part, ``home`` for the home
    of an account, whose last part is the account's name (:func:`~k4opt.run.private.last_part`)."""
    return last_part(os.path.normpath(path))


def software(
    directory: Path, files: Sequence[Offered], withheld: Sequence[str]
) -> dict[str, object]:
    """The sheet of the study in ``directory``, but for ``format``, ``study`` and ``snapshot``:
    see the module. ``files`` are those published, ``withheld`` where something was not."""
    study = json.loads((directory / "study.json").read_text(encoding="utf-8"))
    kept, observed = kept_software(directory), _environment(directory)
    system = (observed.get("software") or {}).get("system") or {}
    source = observed.get("k4opt_source") or {}
    git = source.get("git") or {}
    k4opt = {
        "version": observed.get("k4opt"),
        "commit": git.get("commit"),
        "changed": git.get("dirty"),
    }
    packages: dict[tuple[str, str], None] = {}
    local = []
    own = kept.get("k4opt")
    for origin in kept.get("origins") or []:
        if not isinstance(origin, Mapping):
            continue
        if origin.get("kind") == "environment":
            for each in origin.get("distributions") or []:
                name, _, version = str(each).partition("==")
                packages[name, version] = None
            continue
        if origin.get("prefix") == own:
            continue
        checkout = origin.get("git") or {}
        local.append(
            {
                "name": str(origin.get("package") or public_name(str(origin.get("prefix")))),
                "kind": "build" if origin.get("package") else "code",
                "commit": checkout.get("head"),
                "changed": bool(checkout.get("uncommitted")) if checkout else None,
            }
        )
    build = key4hep(directory)
    missing = []
    if build["kind"] not in ("release", "nightly"):
        missing.append("the Key4hep build, which was not recognized")
    if k4opt["changed"]:
        missing.append("the local changes of k4opt")
    missing += [
        f"the local {'build of' if each['kind'] == 'build' else 'code in'} {each['name']}"
        for each in local
    ]
    published = {(each.role, each.name) for each in files}
    if ("study", study["study"]) not in published:
        missing.append("the study file")
    missing += [
        name
        for name in study["contents"]
        if ("study", name) not in published and ("input", name) not in published
    ]
    classes = []
    for code in study["code"].values():
        where = str(code["class"]).rpartition(":")[0]
        if where.endswith(".py"):  # else installed: software
            folder = PurePosixPath(where).parent
            classes += [where, *(str(folder / h) for h in code.get("helpers") or {})]
    if any(("class", name) not in published for name in classes):
        missing.append("the measurement classes of the study")
    geometry = kept.get("geometry")
    unread = isinstance(geometry, Mapping) and not (geometry.get("stack") or geometry.get("files"))
    if unread or any(("detector", name) not in published for name in _detector(kept)):
        missing.append("the detector files")
    notes = []
    read = ("generated", "simulated", "reconstructed")
    if any(isinstance(each, Mapping) and set(read) & set(each) for each in _samples_of(study)):
        notes.append("Its samples read event files: they must still be where the study read them.")
    if build["kind"] == "nightly":
        notes.append("Key4hep replaces a nightly build after a week.")
    homed: list[str] = []
    placed: list[str] = []
    for name, (_, path) in _detector_files(kept).items():
        if path is not None:
            home = _in_home(path)
            (placed if home is None else homed).append(f"{name} at {home or path}")
    if homed:
        notes.append(f"The detector reads files of the home: put {', '.join(homed)}.")
    if placed:  # each path is cut as any in the sheet
        told = ", ".join(placed)
        notes.append(f"The detector reads files from where they were when it ran: put {told}.")
    return {
        "key4hep": build,
        "system": {key: system.get(key) for key in ("os", "architecture", "glibc")},
        "k4opt": k4opt,
        "packages": [
            {"name": name, "version": version}
            for name, version in sorted(packages, key=lambda each: (each[0].lower(), each[1]))
        ],
        "local": local,
        "files": [each.to_dict() for each in files],
        "withheld": list(dict.fromkeys(withheld)),
        "rerun": {"ready": not missing, "missing": missing, "notes": notes},
    }


__all__: Sequence[str] = (
    "LARGEST",
    "SHEET",
    "FilesError",
    "Offered",
    "checked",
    "kept_software",
    "key4hep",
    "offered",
    "software",
)
