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
- ``files``: each entry is a file (``MARLIN_DLL``, ``LD_PRELOAD``).

An empty entry of ``headers`` or ``python`` (the trailing ``:`` ``k4_local_repo`` leaves) stays as
it is: it would name the working directory, where any script beside a study would change what the
study ran on. An entry ``.`` names it on purpose.

An entry that is a file is its content, whatever its role (a ``.zip`` on ``PYTHONPATH``). An entry
with more than :data:`MAX_FILES` files or :data:`MAX_BYTES` bytes is identified by each file's
size and mtime rather than by its content, which would be read on every session; :class:`Local`
says so. Links are followed, as a lookup through them is; one back up the tree is not.

Python also imports from the interpreter's site directories, which no variable names: those of a
virtual environment and the user's (``pip install --user``), and the directories their ``.pth``
files add. They are identified as one more variable of role ``python``, :data:`SITE`. A package
installed in place (``pip install -e``) may be on no path at all: an import hook leads to it. It is
found by its metadata (:func:`in_place`) and identified whole, as a variable :data:`IN_PLACE`.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import site
import stat
import sys
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from typing import Literal, NamedTuple
from urllib.parse import unquote, urlsplit

from k4opt.hashing import Stat, read_sha256, sha256_of, stat_of

type Role = Literal["libraries", "headers", "python", "package", "files"]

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
``package``: every file of the package's directory, or its one file."""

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
    """The role of an entry whose variable is ``variable``, :data:`SITE` and :data:`IN_PLACE`
    included; ``None`` for a variable of no role."""
    if variable == SITE:
        return "python"
    return "package" if variable == IN_PLACE else ROLES.get(variable)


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
    followed by the directories its ``.pth`` files add, in the order Python reads them."""
    found: list[str] = []
    user = [site.getusersitepackages()] if site.ENABLE_USER_SITE else []
    for directory in [*site.getsitepackages(), *user]:
        found.append(directory)
        for name in sorted(_names(directory)):
            if name.endswith(".pth"):
                found += _added(directory, name)
    return list(dict.fromkeys(found))


def _added(directory: str, name: str) -> list[str]:
    """The directories the ``.pth`` file ``name`` in ``directory`` adds, as :mod:`site` reads it:
    one per line but comments, ``import`` lines and directories that do not exist."""
    try:
        with open(os.path.join(directory, name), encoding="utf-8", errors="replace") as pth:
            lines = [line.rstrip() for line in pth]
    except OSError:
        return []
    paths = (
        os.path.normpath(os.path.join(directory, line))
        for line in lines
        if line and not line.startswith(("#", "import ", "import\t"))
    )
    return [path for path in paths if os.path.isdir(path)]


class InPlace(NamedTuple):
    """The packages installed in place that only an import hook leads to: the directory or the file
    of each whose place is known (``packages``), and the project directory of each other."""

    packages: tuple[str, ...]
    projects: tuple[str, ...]


def in_place(directories: Sequence[str]) -> InPlace:
    """The packages whose metadata in ``directories`` says they are installed in place, and that no
    path their installation added leads to; never k4opt, whose code is identified apart. The
    metadata are read again only once a directory changed."""
    local = tuple(dict.fromkeys(entry for entry in directories if _is_local(entry)))
    now = time.time_ns()
    stats = tuple(stat_of(directory) for directory in local)
    kept = _IN_PLACE.get(local)
    if kept is not None and kept[0] == stats:
        return kept[1]
    packages: list[str] = []
    projects: list[str] = []
    for directory in local:
        for name in sorted(_names(directory)):
            if not name.endswith(".dist-info") or name.startswith("k4opt-"):
                continue
            project = _project(_text(directory, name, "direct_url.json"))
            if project is None:
                continue
            record = _text(directory, name, "RECORD").splitlines()
            installed = [line.split(",")[0] for line in record]
            if any(_added(directory, file) for file in installed if file.endswith(".pth")):
                continue  # one of the site directories, or below one: identified there
            hooks = {file.removesuffix(".py") for file in installed if file.endswith(".py")}
            modules = _text(directory, name, "top_level.txt").split()
            places = [_place(module, hooks, project) for module in modules]
            known = [place for place in places if place is not None]
            if known and len(known) == len(places):
                packages += known
            else:
                projects.append(project)
    found = InPlace(tuple(dict.fromkeys(packages)), tuple(dict.fromkeys(projects)))
    if not any(_recent(status, now) for status in stats):
        _IN_PLACE[local] = stats, found
    return found


_IN_PLACE: dict[tuple[str, ...], tuple[tuple[Stat | None, ...], InPlace]] = {}
"""What :func:`in_place` found last in some directories, with their stat then."""


def _text(*parts: str) -> str:
    try:
        with open(os.path.join(*parts), encoding="utf-8", errors="replace") as file:
            return file.read()
    except OSError:
        return ""


def _project(direct_url: str) -> str | None:
    """The project directory of a package installed in place, by its ``direct_url.json`` (PEP 610);
    ``None`` for any other package."""
    try:
        said = json.loads(direct_url)
        return unquote(urlsplit(said["url"]).path) if said["dir_info"]["editable"] else None
    except (ValueError, KeyError, TypeError):
        return None


def _place(module: str, hooks: set[str], project: str) -> str | None:
    """The directory of the package ``module``, or its file, as the import hook of its installation
    says (one the modules ``hooks`` define); ``None`` unless that is one place in ``project``. Only
    the hook is asked: what Python finds depends on the working directory, which may hold a
    directory of that name."""
    for finder in sys.meta_path:
        if (finder if isinstance(finder, type) else type(finder)).__module__ not in hooks:
            continue
        try:
            spec = finder.find_spec(module, None)
        except Exception:  # another's code: what it cannot say is not known
            return None
        if spec is not None:
            places = list(spec.submodule_search_locations or [spec.origin or ""])
            inside = os.path.join(os.path.realpath(project), "")
            if len(places) == 1 and os.path.realpath(places[0]).startswith(inside):
                return places[0]
    return None


def site_identified(
    directories: Sequence[str], found: InPlace, seen: Seen | None = None
) -> tuple[str, tuple[Local, ...]]:
    """The site ``directories`` (:func:`sites`) as :data:`SITE` is identified, each local one by
    what Python can import from it, as are the projects of ``found`` (:func:`in_place`); and its
    packages, each whole."""
    seen = {} if seen is None else seen
    text, local = _replaced(SITE, "python", [*directories, *found.projects], seen)
    if found.packages:
        packages, whole = _replaced(IN_PLACE, "package", list(found.packages), seen)
        text, local = f"{text}\n{packages}", (*local, *whole)
    return text, local


def _replaced(
    variable: str, role: Role, entries: list[str], seen: Seen
) -> tuple[str, tuple[Local, ...]]:
    kept: list[str] = []
    local: list[Local] = []
    for given in entries:
        entry = given
        if not os.path.isabs(given) and (role != "files" or "/" in given):
            # "" and "." are the current directory, as "./libpatch.so" is a file in it; a bare
            # library name (LD_PRELOAD=libpatch.so) is looked up on the library path instead
            entry = os.path.normpath(os.path.join(os.getcwd(), given))
        if role in ("headers", "python") and not given:
            # a trailing ":" (k4_local_repo leaves one) is no choice of the working directory,
            # where a study's plots and notes are written too. ROOT skips an empty entry; Python
            # does search it, and a module an evaluator imports from there is one of the files it
            # read (k4opt.software.reads). "." is a choice: identified as any other
            kept.append(given)
            continue
        if not _is_local(entry):  # a relative one that leads nowhere: as written, wherever it is
            kept.append(entry if os.path.exists(entry) else given)
            continue
        if (role, entry) not in seen:
            seen[(role, entry)] = _identify(variable, role, entry)
        found = replace(seen[(role, entry)], variable=variable)
        local.append(found)
        kept.append(_TOKEN.format(found.sha256))
    return os.pathsep.join(kept), tuple(local)


def _is_local(entry: str) -> bool:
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


def _nothing(directory: str, prefix: str, ancestors: frozenset[str], read: _Read) -> Listed:
    """What a variable of files loads through a directory on it: nothing."""
    return iter(())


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
    "package": _package,
    "files": _nothing,
}
