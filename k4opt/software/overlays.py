"""Local builds, by content: what a variable that decides what programs load leads to outside the
stack and the system.

A local build (``k4_local_repo``, a helper directory, a virtual environment, the user's
site-packages) is put in front of the stack through variables such as ``LD_LIBRARY_PATH`` and
``PYTHONPATH``. Their text says where it is, not what it is: a library rebuilt in place keeps the
text, and the same build at another prefix changes it. So each entry of such a variable that is a
local file or directory is replaced by the SHA-256 of what can be loaded through it, as its
variable uses it (its *role*, :data:`ROLES`); the rest of the value stays as it is. Entries under
``/cvmfs`` and the system's directories stay as text: the build and the system identify them, but
``/usr/local``, where software is installed by hand. A relative entry is what it leads to from the
directory k4opt runs in, where k4opt's process and its workers resolve it.

What can be loaded through an entry, by role:

- ``libraries``: the libraries directly in the directory, which the loader looks up by name, and
  the registries and dictionaries ROOT, DD4hep and Gaudi read there (``.rootmap``, ``.components``,
  ``.pcm``);
- ``headers``: every file below the directory, which an ``#include`` may name relative to it,
  with any extension or none;
- ``python``: what Python can import from the directory: its modules (``.py``, ``.pyc``, ``.so``)
  and ``.pth`` files, every file of a regular package (one with an ``__init__``), with its data,
  the modules of a namespace package (a directory whose name is an identifier), and the package
  metadata (``*.dist-info``, ``*.egg-info``) that ``importlib.metadata`` reads, and the native
  libraries a wheel bundles (``*.libs``); never ``__pycache__``, which Python writes as it imports;
- ``package``: every file of the package the entry is, or the one file it is;
- ``project``: every module below the directory, in whatever directory, and every file of a
  package; of both, nothing in a hidden directory, a virtual environment or an output of k4opt;
- ``files``: each entry is a file (``MARLIN_DLL``, ``LD_PRELOAD``).

An empty entry of ``headers`` or ``python`` (the trailing ``:`` ``k4_local_repo`` leaves) stays as
it is: it would name the working directory, where any script beside a study would change what the
study ran on. An entry ``.`` names it on purpose.

Two directories on ``PYTHONPATH`` with the same modules may differ in the data beside them (a table
a module reads), so each of them is identified by where it is too: which comes first counts.

An entry that is a file is its content, whatever its role (a ``.zip`` on ``PYTHONPATH``). An entry
with more than :data:`MAX_FILES` files or :data:`MAX_BYTES` bytes is identified by each file's
size and mtime rather than by its content, which would be read on every session; :class:`Local`
says so. Links are followed, as a lookup through them is; one back up the tree is not.

Python also imports from the interpreter's site directories, which no variable names: those of a
virtual environment and the user's (``pip install --user``), and the directories their ``.pth``
files add. They are identified as one more variable of role ``python``, :data:`SITE`. A package
installed in place (``pip install -e``) may be on no path at all: an import hook leads to it. It is
found by its metadata (:func:`in_place`) and identified by the places its hook names, as a variable
:data:`IN_PLACE`, or by the modules of its project (:data:`PROJECT`).
"""

from __future__ import annotations

import csv
import hashlib
import importlib.machinery
import json
import os
import re
import site
import stat
import sys
import time
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal, NamedTuple
from urllib.parse import unquote, urlsplit

from k4opt.errors import is_io_failure
from k4opt.hashing import Stat, read_sha256, sha256_of, stat_of

type Role = Literal["libraries", "headers", "python", "package", "project", "files"]

ROLES: dict[str, Role] = {
    "LD_LIBRARY_PATH": "libraries",
    "ROOT_LIBRARY_PATH": "libraries",
    "GAUDI_PLUGIN_PATH": "libraries",
    "ROOT_INCLUDE_PATH": "headers",
    "PYTHONPATH": "python",
    "MARLIN_DLL": "files",
    "LD_PRELOAD": "files",
}
"""The variables whose local entries are identified by content, with what is loaded through them."""

SITE = "site"
"""What the local entries of the site directories of k4opt's interpreter (:func:`sites`) name as
their variable, of role ``python``; the software holds their digest apart from the variables, so
that no variable can stand for it: what a Python program of the same interpreter imports besides
``PYTHONPATH``. ddsim and k4run run in the first ``python3`` on ``PATH``, k4opt's own in an
environment set up as documented."""

IN_PLACE = "in place"
"""What the packages an import hook leads to (:func:`in_place`) name as their variable, of role
``package``."""
PROJECT = "project"
"""What the project directories of those whose hook does not say where they are name as their
variable, of role ``project``."""
_OWN: dict[str, Role] = {SITE: "python", IN_PLACE: "package", PROJECT: "project"}
_APART = ("pyvenv.cfg", "study.json", "k4opt.opts.py")
"""What a directory of a project holds that is none of its code: a virtual environment, a study, an
attempt of a reconstruction (whose options file is a ``.py``)."""

SHARED = ("/cvmfs", "/usr", "/lib", "/lib64", "/bin", "/sbin", "/etc")
"""Where entries are identified by their text: the stack (by its build) and the system."""
INSTALLED = ("/usr/local",)
"""Where in :data:`SHARED` software is installed by hand or by ``pip``, not by the system: local."""

MAX_FILES = 50_000
MAX_BYTES = 4 << 30

_MODULES = (".py", ".pyc", ".so", ".pth")
_LIBRARY = re.compile(r"\.so(\.[\w.]*)?$|\.(rootmap|components|pcm)$")
"""What is loaded from a library directory: libraries (``libX.so``, ``libX.so.1.2``), and the
registries a plugin is looked up in and the dictionaries ROOT reads (``.rootmap``, ``.components``,
``.pcm``); never what else lies there (build files, a log being written)."""
_BESIDE = (".dist-info", ".egg-info", ".libs")
"""Directories beside the packages of a site directory that no import names but Python reads:
package metadata, and the native libraries a wheel bundles (``numpy.libs``), which its extension
modules load through their run path."""
_TOKEN = "<{}>"

type _Read = list[tuple[str, Stat | None]]
"""The directories a walk scanned, with their stat when it scanned them."""

type Listed = Iterator[tuple[str, str, Stat | None]]
"""Files that can be loaded through an entry: each one's name relative to it, its path and its
stat (``None`` for one that cannot be read)."""


@dataclass(frozen=True, slots=True)
class Local:
    """A local entry of ``variable``: where it is (``path``), the SHA-256 of what can be loaded
    through it, and how many ``files`` and ``bytes`` that is; by their ``content``, or, for an entry
    too large to read on every session, by each file's size and mtime (``content`` false): a
    rebuild still changes it, a copy that keeps mtimes does not."""

    variable: str
    path: str
    sha256: str
    files: int
    bytes: int
    content: bool = True

    def to_dict(self) -> dict[str, object]:
        return {
            "variable": self.variable,
            "path": self.path,
            "sha256": self.sha256,
            "files": self.files,
            "bytes": self.bytes,
            "content": self.content,
        }


type Seen = dict[tuple[Role, str], Local]
"""What one look at the environment already identified, by role and entry: a directory on both
``PYTHONPATH`` and among the site directories is read once."""


def role_of(variable: str) -> Role | None:
    """The role of an entry whose variable is ``variable``, those that are no environment variable
    included; ``None`` for a variable of no role."""
    return _OWN.get(variable) or ROLES.get(variable)


def identified(
    variable: str, value: str, seen: Seen | None = None
) -> tuple[str, tuple[Local, ...]]:
    """``value`` of ``variable`` with each local entry replaced by its content, and those entries;
    ``value`` as it is for a variable of no role."""
    role = ROLES.get(variable)
    if role is None:
        return value, ()
    split = re.split(r"[:\s]+", value) if variable == "LD_PRELOAD" else value.split(os.pathsep)
    return _replaced(variable, role, split, {} if seen is None else seen)


def sites() -> list[str]:
    """The site directories of this interpreter, the user's included where Python reads it, each
    followed by the directories its ``.pth`` files add, in the order Python reads them. Raises the
    :class:`OSError` of a filesystem that cannot list one now (:func:`~k4opt.errors.is_io_failure`):
    without its ``.pth`` files, it would read as other software."""
    found: list[str] = []
    user = [site.getusersitepackages()] if site.ENABLE_USER_SITE else []
    for directory in [*site.getsitepackages(), *user]:
        found.append(directory)
        for name in _listed(directory, ".pth"):
            found += _added(directory, name)
    return list(dict.fromkeys(found))


def _added(directory: str, name: str) -> list[str]:
    """The directories the ``.pth`` file ``name`` in ``directory`` adds, as :mod:`site` reads it:
    one per line but comments, ``import`` lines and directories that do not exist."""
    paths = (
        os.path.normpath(os.path.join(directory, line))
        for line in map(str.rstrip, _text(directory, name).splitlines())
        if line and not line.startswith(("#", "import ", "import\t"))
    )
    return [path for path in paths if os.path.isdir(path)]


class InPlace(NamedTuple):
    """The packages installed in place that only an import hook leads to: the directories and files
    their hook names (``packages``), and the project directory of each whose hook names none."""

    packages: tuple[str, ...]
    projects: tuple[str, ...]


class Editable(NamedTuple):
    """A package installed in place: the site ``directory`` its metadata is in, and its directory
    there (``info``); its ``project`` directory; what its installation wrote beside the packages of
    ``directory`` (``files``: ``.pth`` files and modules); the directories it adds to the path
    (``paths``); and where its import hook says each package and module is, by the name it is
    imported by (``places``), and the directories of its ``namespaces``: ``None`` and empty where
    no hook says it."""

    directory: str
    info: str
    project: str
    files: tuple[str, ...]
    paths: tuple[str, ...]
    places: Mapping[str, str] | None
    namespaces: tuple[str, ...]

    @property
    def hooks(self) -> list[str]:
        """The names of its modules beside the packages, one of which may be an import hook."""
        return [file.removesuffix(".py") for file in self.files if file.endswith(".py")]


def editables(directories: Sequence[str]) -> list[Editable]:
    """The packages whose metadata in the site ``directories`` says they are installed in place;
    never k4opt, whose code is identified apart. Raises the :class:`OSError` of a filesystem that
    cannot give the metadata now (:func:`~k4opt.errors.is_io_failure`): what is installed is then
    not known."""
    found: list[Editable] = []
    for directory in dict.fromkeys(entry for entry in directories if is_local(entry)):
        for name in _listed(directory, ".dist-info"):
            if name.removesuffix(".dist-info").rpartition("-")[0].lower() == "k4opt":
                continue
            project = _project(_text(directory, name, "direct_url.json"))
            if project is None:
                continue
            files = [f for f in recorded_files(directory, name) if f.endswith((".pth", ".py"))]
            paths = [p for f in files if f.endswith(".pth") for p in _added(directory, f)]
            made = Editable(directory, name, project, tuple(files), tuple(paths), None, ())
            if (named := _named(made.hooks)) is not None:
                made = made._replace(places=named[0], namespaces=named[1])
            found.append(made)
    return found


def recorded_files(directory: str, info: str) -> list[str]:
    """What the installation whose metadata is ``info`` in the site ``directory`` wrote, by its
    path there (``RECORD``)."""
    lines = csv.reader(_text(directory, info, "RECORD").splitlines())
    return [line[0] for line in lines if line]


def in_place(directories: Sequence[str]) -> InPlace:
    """The packages installed in place (:func:`editables`) that no path their installation added
    leads to: one it adds is one of the site directories, or below one, and identified there."""
    packages: list[str] = []
    projects: list[str] = []
    for each in editables(directories):
        if each.paths:
            continue
        if each.places is None:
            projects.append(each.project)
        else:
            places = (*each.places.values(), *each.namespaces)
            packages += [file for file in places if not _under(os.path.dirname(file), places)]
    return InPlace(tuple(dict.fromkeys(packages)), tuple(dict.fromkeys(projects)))


def _listed(directory: str, suffix: str) -> list[str]:
    """The names in ``directory`` that end with ``suffix``; none if it is not there."""
    try:
        return sorted(name for name in os.listdir(directory) if name.endswith(suffix))
    except OSError as exc:
        if is_io_failure(exc):
            raise
        return []


def _text(*parts: str) -> str:
    try:
        with open(os.path.join(*parts), encoding="utf-8", errors="replace") as file:
            return file.read()
    except OSError as exc:
        if is_io_failure(exc):
            raise
        return ""


def _project(direct_url: str) -> str | None:
    """The project directory of a package installed in place, by its ``direct_url.json`` (PEP 610);
    ``None`` for any other package."""
    try:
        said = json.loads(direct_url)
        url = urlsplit(said["url"])
        if not said["dir_info"]["editable"] or url.scheme != "file" or not url.path:
            return None
        return os.path.normpath(os.path.join(unquote(url.path), said.get("subdirectory") or ""))
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def _named(hooks: Sequence[str]) -> tuple[dict[str, str], tuple[str, ...]] | None:
    """The directory or file of each package and module the import hook of an installation leads
    to, by name, and the directories of its namespaces, if one of its modules ``hooks`` holds the
    maps setuptools writes (``MAPPING``, ``NAMESPACES``); ``None`` for another build tool's. Python
    is not asked where a package is: that depends on the working directory, which may hold one of
    its name."""
    for hook in hooks:
        module = sys.modules.get(hook)
        mapped, spaces = getattr(module, "MAPPING", None), getattr(module, "NAMESPACES", None)
        if not isinstance(mapped, dict) or not isinstance(spaces, dict):
            continue
        places = {str(name): _imported(str(place)) for name, place in mapped.items()}
        return places, tuple(str(place) for several in spaces.values() for place in several)
    return None


def _imported(place: str) -> str:
    """What setuptools' hook imports for ``place`` of its map, which names a module without its
    suffix: the package there, else the first file of a module, in the order the hook looks."""
    if not os.path.exists(os.path.join(place, "__init__.py")):
        for suffix in importlib.machinery.all_suffixes():
            file = os.path.splitext(place)[0] + suffix
            if os.path.exists(file):
                return file
    return place


def site_identified(
    directories: Sequence[str], found: InPlace, seen: Seen | None = None
) -> tuple[str, tuple[Local, ...]]:
    """The site ``directories`` (:func:`sites`) as :data:`SITE` is identified, each local one by
    what Python can import from it; and the packages and projects ``found`` installed in place
    (:func:`in_place`)."""
    seen = {} if seen is None else seen
    text, local = _replaced(SITE, "python", list(directories), seen)
    for variable, entries in ((IN_PLACE, found.packages), (PROJECT, found.projects)):
        if entries:
            more, whole = _replaced(variable, _OWN[variable], list(entries), seen)
            text, local = f"{text}\n{variable}:{more}", (*local, *whole)
    return text, local


def _replaced(
    variable: str, role: Role, entries: list[str], seen: Seen
) -> tuple[str, tuple[Local, ...]]:
    kept: list[str] = []
    local: list[Local] = []
    # directories of the same modules may hold other data beside them, which no content here says:
    # which of them comes first then counts, so each is named by its place too
    places: dict[str, dict[int, str]] = {}
    for given in entries:
        entry = given
        if not os.path.isabs(given) and (role != "files" or "/" in given):
            # "" and "." are the current directory, as "./libpatch.so" is a file in it; a bare
            # library name (LD_PRELOAD=libpatch.so) is looked up on the library path instead
            entry = os.path.normpath(os.path.join(os.getcwd(), given))
        if role in ("headers", "python") and not given:
            # a trailing ":" (k4_local_repo leaves one) is no choice of the working directory,
            # where a study's plots and notes are written too. ROOT skips an empty entry; Python
            # does search it, and a module a measurement imports from there is one of the files it
            # read (k4opt.software.reads). "." is a choice: identified as any other
            kept.append(given)
            continue
        if not is_local(entry):  # a relative one that leads nowhere: as written, wherever it is
            kept.append(entry if os.path.exists(entry) else given)
            continue
        if (role, entry) not in seen:
            seen[(role, entry)] = _identify(variable, role, entry)
        found = replace(seen[(role, entry)], variable=variable)
        local.append(found)
        kept.append(_TOKEN.format(found.sha256))
        if variable == "PYTHONPATH":
            places.setdefault(found.sha256, {})[len(kept) - 1] = entry
    for alike in places.values():
        if len({os.path.realpath(entry) for entry in alike.values()}) > 1:
            for at, entry in alike.items():
                kept[at] += f"={entry}"
    return os.pathsep.join(kept), tuple(local)


def is_local(entry: str) -> bool:
    """Whether ``entry`` (absolute) is there and part of neither the stack nor the system, which
    are identified as a whole."""
    if not os.path.isabs(entry) or not os.path.exists(entry):
        return False
    if _under(entry, INSTALLED):
        return True
    return not _under(entry, SHARED)


def _under(entry: str, roots: tuple[str, ...]) -> bool:
    return any(entry == root or entry.startswith(f"{root}/") for root in roots)


@dataclass(frozen=True, slots=True)
class _Taken:
    """What a look at an entry found, and the stat of every file and directory it read: while
    none of them changed, neither did what can be loaded through the entry."""

    local: Local
    stats: tuple[tuple[str, Stat | None], ...]

    def unchanged(self) -> bool:
        return all(stat_of(path) == status for path, status in self.stats)


_TAKEN: dict[tuple[Role, str], _Taken] = {}
"""The last look at each entry in this process: a later look stats what it read (tens of
milliseconds for a virtual environment) and walks and hashes again only if something changed."""

RECENT_NS = 2_000_000_000
"""How recent a change may be for a stat not to vouch for what it is: a file or directory changed
twice within one tick of the kernel's coarse clock (milliseconds, a second on some network
filesystems) keeps its stat. What changed more recently is read again on every look, as git
treats a "racily clean" file."""


def _recent(status: Stat | None, now: int) -> bool:
    return status is not None and max(status[1], status[2]) > now - RECENT_NS


def _identify(variable: str, role: Role, entry: str) -> Local:
    taken = _TAKEN.get((role, entry))
    if taken is not None and taken.unchanged():
        return taken.local
    now = time.time_ns()
    local, stats = _walk(variable, role, entry, now)
    if not any(_recent(status, now) for _, status in stats):
        _TAKEN[(role, entry)] = _Taken(local, tuple(stats))
    else:
        _TAKEN.pop((role, entry), None)
    return local


def _walk(
    variable: str, role: Role, entry: str, now: int
) -> tuple[Local, list[tuple[str, Stat | None]]]:
    """What can be loaded through ``entry``, and the stat of each file of it: by content up to
    :data:`MAX_FILES` files and :data:`MAX_BYTES` bytes, by each file's size and mtime beyond."""
    read: list[tuple[str, Stat | None]] = []  # the directories scanned, whose names it lists
    if os.path.isfile(entry):
        listed = list(_file(entry))
    else:
        listed = list(_LISTED[role](entry, "", frozenset(), read))
    size = sum(status[0] for _, _, status in listed if status is not None)
    content = len(listed) <= MAX_FILES and size <= MAX_BYTES
    files: list[tuple[str, object]] = []
    for relative, path, status in listed:
        if status is None:  # a link that leads nowhere, or a file gone meanwhile
            files.append((relative, "unreadable"))
        elif not content:  # these very files: any write changes its ctime, which nothing sets back
            files.append((relative, list(status)))
        else:
            try:
                recent = _recent(status, now)
                files.append((relative, read_sha256(path) if recent else sha256_of(path, status)))
            except OSError:
                files.append((relative, "unreadable"))
    text = json.dumps(sorted(files), separators=(",", ":"))
    digest = hashlib.sha256(text.encode()).hexdigest()
    stats = [*read, *((path, status) for _, path, status in listed)]
    return Local(variable, entry, digest, len(listed), size, content), stats


TOGETHER_NS = 60_000_000_000
"""How far apart the writes of one installation may be."""


def last_written(entry: Local, before: Local) -> str | None:
    """What changed in the directory of ``entry`` since it was ``before``, for a person who asks:
    how many files fewer it holds, and what was written last there, the newest first, and when;
    ``None`` if ``entry`` is a file, or is not there. Which files it held before is not known, so
    this is where to look, not a comparison."""
    if not os.path.isdir(entry.path):
        return None
    role = role_of(entry.variable) or "files"
    written: dict[str, int] = {}
    read: _Read = []
    for relative, _, status in _LISTED[role](entry.path, "", frozenset(), read):
        if status is not None:
            name = relative.split("/", 1)[0]
            written[name] = max(written.get(name, 0), status[2])  # nothing sets a ctime back
    said = []
    if (fewer := before.files - entry.files) > 0:
        said.append(f"{fewer} {'file' if fewer == 1 else 'files'} fewer")
    newest = max(written.values(), default=0)
    removed = max((status[2] for _, status in read if status is not None), default=0)
    if newest and not (said and removed > newest + TOGETHER_NS):  # else removing was the last
        names = [name for name, at in written.items() if at >= newest - TOGETHER_NS]
        # "rich" says what "rich-14.3.dist-info" beside it does
        names = [name for name in names if not name.endswith(_BESIDE)] or names
        names.sort(key=lambda name: (-written[name], name))
        more = f" and {len(names) - 3} more" if len(names) > 3 else ""
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(newest / 1e9))
        said.append(f"written last: {', '.join(names[:3])}{more}, at {when}")
    return "; ".join(said) or None


def _stat(entry: os.DirEntry[str]) -> Stat | None:
    try:
        status = entry.stat()  # links followed, as a program that opens it does
    except OSError:
        return None
    if not stat.S_ISREG(status.st_mode):
        return None
    return (status.st_size, status.st_mtime_ns, status.st_ctime_ns, status.st_ino)


def _scan(directory: str, read: _Read | None = None) -> list[os.DirEntry[str]]:
    if read is not None:  # what it holds by name changes only with its own stat
        read.append((directory, stat_of(directory)))
    try:
        with os.scandir(directory) as found:
            return list(found)
    except OSError:
        return []


def _names(directory: str) -> list[str]:
    return [entry.name for entry in _scan(directory)]


def _within(directory: str, ancestors: frozenset[str]) -> frozenset[str] | None:
    """``ancestors`` with ``directory`` where its links lead; ``None`` if it is one of them (a
    link back up the tree), which would never end."""
    real = os.path.realpath(directory)
    return None if real in ancestors else ancestors | {real}


def _is_dir(entry: os.DirEntry[str]) -> bool:
    try:
        return entry.is_dir()  # links followed, as a lookup through it does
    except OSError:
        return False


def _is_file(entry: os.DirEntry[str]) -> bool:
    """A file to load: a regular one, or a link that leads nowhere (recorded as unreadable)."""
    try:
        return entry.is_file() or (entry.is_symlink() and not os.path.exists(entry.path))
    except OSError:
        return False


def _file(path: str) -> Listed:
    try:
        status = os.stat(path)
    except OSError:
        yield "", path, None
        return
    yield "", path, (status.st_size, status.st_mtime_ns, status.st_ctime_ns, status.st_ino)


def _libraries(directory: str, prefix: str, ancestors: frozenset[str], read: _Read) -> Listed:
    for entry in _scan(directory, read):
        if _is_file(entry) and _LIBRARY.search(entry.name):
            yield f"{prefix}{entry.name}", entry.path, _stat(entry)


def _headers(directory: str, prefix: str, ancestors: frozenset[str], read: _Read) -> Listed:
    inside = _within(directory, ancestors)
    if inside is None:
        return
    for entry in _scan(directory, read):
        if _is_dir(entry):
            yield from _headers(entry.path, f"{prefix}{entry.name}/", inside, read)
        elif _is_file(entry):  # an #include may name any file: "TrackerConstants", "Hit.C"
            yield f"{prefix}{entry.name}", entry.path, _stat(entry)


def _python(
    directory: str, prefix: str, ancestors: frozenset[str], read: _Read, top: bool = True
) -> Listed:
    inside = _within(directory, ancestors)
    if inside is None:
        return
    for entry in _scan(directory, read):
        if entry.name == "__pycache__":
            continue
        if _is_dir(entry):
            if top and entry.name.endswith(_BESIDE):
                yield from _package(entry.path, f"{entry.name}/", inside, read)
            elif entry.name.isidentifier():
                scanned = _scan(entry.path, read)
                if any(item.name.startswith("__init__.") for item in scanned):
                    yield from _package(entry.path, f"{prefix}{entry.name}/", inside, read, scanned)
                else:
                    yield from _python(
                        entry.path, f"{prefix}{entry.name}/", inside, read, top=False
                    )
        elif _is_file(entry) and entry.name.endswith(_MODULES):
            yield f"{prefix}{entry.name}", entry.path, _stat(entry)


def _package(
    directory: str,
    prefix: str,
    ancestors: frozenset[str],
    read: _Read,
    scanned: list[os.DirEntry[str]] | None = None,
) -> Listed:
    inside = _within(directory, ancestors)
    if inside is None:
        return
    for entry in _scan(directory, read) if scanned is None else scanned:
        if entry.name == "__pycache__":
            continue
        if _is_dir(entry):
            yield from _package(entry.path, f"{prefix}{entry.name}/", inside, read)
        elif _is_file(entry):
            yield f"{prefix}{entry.name}", entry.path, _stat(entry)


def _own_package(directory: str, prefix: str, ancestors: frozenset[str], read: _Read) -> Listed:
    return _sources(directory, prefix, ancestors, read, True)


def _project_modules(directory: str, prefix: str, ancestors: frozenset[str], read: _Read) -> Listed:
    return _sources(directory, prefix, ancestors, read, False)


def _sources(
    directory: str, prefix: str, ancestors: frozenset[str], read: _Read, package: bool
) -> Listed:
    """The modules below ``directory``, and every file of a package, which it is one of itself if
    ``package``; nothing in a directory that is none of the code (:func:`apart`)."""
    inside = _within(directory, ancestors)
    if inside is None:
        return
    scanned = _scan(directory, read)
    if prefix and apart(directory, (entry.name for entry in scanned)):
        return
    package = package or any(entry.name.startswith("__init__.") for entry in scanned)
    for entry in scanned:
        if _is_dir(entry):
            if entry.name != "__pycache__":
                yield from _sources(entry.path, f"{prefix}{entry.name}/", inside, read, package)
        elif _is_file(entry) and (package or entry.name.endswith(_MODULES)):
            yield f"{prefix}{entry.name}", entry.path, _stat(entry)


def apart(directory: str, names: Iterable[str]) -> bool:
    """Whether the ``directory`` of a project or package in place, which holds ``names``, is none
    of its code: a hidden one, or one that holds one of :data:`_APART`."""
    hidden = os.path.basename(directory).startswith(".")
    return hidden or not set(_APART).isdisjoint(names)


def _nothing(directory: str, prefix: str, ancestors: frozenset[str], read: _Read) -> Listed:
    """What a variable of files loads through a directory on it: nothing."""
    return iter(())


def importable(entry: str) -> dict[str, str] | None:
    """The files Python can import from the directory ``entry``, as it is identified: each one's
    path by its name there; ``None`` for one too large to be identified by content."""
    if not _identify("PYTHONPATH", "python", entry).content:
        return None
    listed = _python(entry, "", frozenset(), [])
    return {name: path for name, path, status in listed if status is not None}


def packaged(place: str) -> dict[str, str]:
    """The files of the package in the directory ``place``: each one's path by its name there."""
    listed = _own_package(place, "", frozenset(), [])
    return {name: path for name, path, status in listed if status is not None}


def listed_files(root: str) -> Iterator[tuple[str, str]]:
    """Every file below ``root``, by its path relative to it and its path: the walk of an include
    directory, which follows links but never back up the tree."""
    for relative, path, status in _headers(root, "", frozenset(), []):
        if status is not None:
            yield relative, path


_LISTED = {
    "libraries": _libraries,
    "headers": _headers,
    "python": _python,
    "package": _own_package,
    "project": _project_modules,
    "files": _nothing,
}
