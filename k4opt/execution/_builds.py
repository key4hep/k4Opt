"""Internal: the local builds of Key4hep packages a study is started with, copied, so that they
can be rebuilt while it runs.

``k4_local_repo`` puts a package built from a checkout in front of the stack: its installation,
below one directory (``<checkout>/install``), which ``CMAKE_PREFIX_PATH`` names and the other
variables lead into. That directory is copied whole, and every variable leads into the copy.

A library can lead back to the original, and a study would then mix two builds:

* it holds the directory it was installed in as its ``RPATH``, where the loader looks before
  ``LD_LIBRARY_PATH``. In the copy it is a ``RUNPATH``, where the loader looks after: one number of
  the file is another (:func:`_elf`);
* it may name a file of the original by a fixed path. Such a build is not copied
  (:func:`_names_a_file`).

What the copies load is then compared with what the originals do (:func:`load_the_same`). A build
that is not copied stays where it is, and a change to it stops the study.

A k4geo or CLDConfig of one's own, to which a variable leads (:data:`CHECKOUTS`), is copied too
(:func:`checkout`).
"""

from __future__ import annotations

import os
import re
import struct
import subprocess
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from k4opt.credentials import credentials_named, of_the_account
from k4opt.execution import _snapshot
from k4opt.software import overlays

CHECKOUTS = ("K4GEO", "CLDCONFIG")
"""The variables that lead to a directory whose files, not libraries, a stage reads."""
SETUP = (".sh", ".csh", ".fish", ".cmake", ".pc", ".a", ".la", ".o")
"""What an installation holds that nothing reads as a program runs: files that set it up, or that
another build uses."""
_CODE = re.compile(
    rb"\.(c|cc|cpp|cxx|c\+\+|h|hh|hpp|hxx|icc|ipp|inl|tcc|def|o|d|so|gch|pch)$", re.I
)
"""What a library names of the source it was compiled from (``__FILE__``, for a debugger), and never
opens."""
_OTHER = ("pyvenv.cfg", "conda-meta")  # what is no installation of one package holds


def prefixes(variables: Mapping[str, str]) -> list[str]:
    """The installations of local builds, as ``CMAKE_PREFIX_PATH`` names them, into which one of
    ``variables`` leads."""
    entries = {
        entry
        for name, value in variables.items()
        if name == "PATH" or overlays.role_of(name) is not None
        for entry in re.split(r"[:\s]+", value)
    }
    found = []
    for given in os.environ.get("CMAKE_PREFIX_PATH", "").split(os.pathsep):
        prefix = os.path.normpath(given) if given else ""
        if not overlays.is_local(prefix) or not os.path.isdir(prefix):
            continue
        if any(os.path.exists(os.path.join(prefix, name)) for name in _OTHER):
            continue
        if any(entry.startswith(f"{prefix}/") and os.path.exists(entry) for entry in entries):
            found.append(prefix)
    return list(dict.fromkeys(found))


def installation(prefix: str, scratch: Path) -> dict[str, Path] | None:
    """The files to copy of the build installed in ``prefix``, by their path in it; those that
    differ from the original's are written into ``scratch``. ``None`` if its copy might not do
    what it does."""
    root, real = Path(prefix), os.path.realpath(prefix)
    names = _files(root, _snapshot.walked(root))
    if names is None or any((root / name).is_dir() for name in names):
        return None
    files: dict[str, Path] = {}
    links: dict[str, str] = {}
    for name in names:
        path = root / name
        if path.is_symlink():
            leads = os.path.realpath(path)
            if leads.startswith(f"{real}/"):
                links[name] = os.path.relpath(leads, real)
            elif overlays.is_local(leads):  # into a build tree
                return None
            else:
                files[name] = path
            continue
        try:
            content = _relocated(path, prefix)
        except _FixedPathError:
            return None
        files[name] = path if content is None else _written(scratch, path, content)
    for name, leads in links.items():  # one file by two names is loaded once: it stays one
        if leads not in files:
            return None
        link = Path(tempfile.mkdtemp(dir=scratch)) / "link"
        link.symlink_to(files[leads])
        files[name] = link
    return files


def checkout(root: str, without: Sequence[str]) -> dict[str, Path] | None:
    """The files to copy of ``root``, to which one of :data:`CHECKOUTS` leads, by their path in it:
    those git does not ignore, where it is a checkout (all, where git ignores it whole: it was
    installed there), but no build tree, nor what is below one of ``without``.
    ``None`` if it cannot be copied, or holds nothing to copy."""
    top = Path(root)
    listed = _snapshot._git_files(top)
    names = sorted(listed) if listed else _snapshot.walked(top)
    build: dict[str, bool] = {}

    def of_a_build(directory: str) -> bool:
        if directory not in build:
            here = os.path.join(root, directory)
            build[directory] = (
                here in without
                or os.path.exists(os.path.join(here, "CMakeCache.txt"))
                or (directory != "" and of_a_build(os.path.dirname(directory)))
            )
        return build[directory]

    kept = _files(top, (name for name in names if not of_a_build(os.path.dirname(name))))
    if not kept:
        return None
    files = {name: top / name for name in kept}
    leads = _snapshot.links_of(files).values()
    # a link to what the copy lacks: the original would be read
    return None if any(os.path.isabs(at) and overlays.is_local(at) for at in leads) else files


def _files(root: Path, names: Iterable[str]) -> list[str] | None:
    """Those of ``names`` below ``root`` that are there, but credentials; ``None`` if they are too
    many or too large to copy."""
    secret, found, size = of_the_account(), [], 0
    for name in names:
        path = root / name
        if credentials_named(name) or secret(path) or not path.exists():
            continue
        if path.is_dir() and not path.is_symlink():  # a git submodule
            return None
        found.append(name)
        size += 0 if path.is_symlink() else path.stat().st_size
        if len(found) > overlays.MAX_FILES or size > _snapshot.LIMIT:
            return None
    return found


def moved(value: str, places: Mapping[str, str]) -> str:
    """The ``value`` of a variable with each path into one of ``places`` as the path into its copy,
    but one that only the original has."""
    for original in sorted(places, key=len, reverse=True):
        copy = places[original]

        def there(found: re.Match[str], copy: str = copy) -> str:
            path = f"{copy}{found[1]}"
            return found[0] if os.path.exists(found[0]) and not os.path.exists(path) else path

        value = re.sub(
            rf"(?<![^:;,\s=]){re.escape(original)}((?:/[^:;,\s]*)?)(?![^:;,\s])", there, value
        )
    return value


def load_the_same(places: Mapping[str, str], before: str, now: str) -> bool:
    """Whether the libraries and programs of each copy in ``places`` load, with ``now`` as
    ``LD_LIBRARY_PATH``, the copies of what the originals load with ``before``, and nothing else."""
    compiled = [
        (original, os.path.relpath(os.path.join(directory, name), original))
        for original in places
        for directory, _, names in os.walk(original)
        for name in names
        if _is_elf(os.path.join(directory, name))
    ]

    def loaded(asked: tuple[str, str, Mapping[str, str]]) -> dict[str, str]:
        """What the file loads, by name: where it is, or its path in the build it is of."""
        path, library_path, builds = asked

        def of(at: str) -> str:
            real = os.path.realpath(at)
            for root, build in builds.items():
                if real.startswith(f"{root}/"):
                    return build + real.removeprefix(root)
            return real

        done = subprocess.run(
            ["ldd", path],
            env={**os.environ, "LD_LIBRARY_PATH": library_path},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=300,
            check=False,
        )
        found = re.findall(r"^\s+(\S+) => (not found|/.*?)(?: \(0x|$)", done.stdout, re.M)
        return {name: of(at) if at != "not found" else at for name, at in found}

    originals = {os.path.realpath(path): f"<{path}>" for path in places}
    copies = {os.path.realpath(copy): f"<{path}>" for path, copy in places.items()}
    asked = [(os.path.join(original, name), before, originals) for original, name in compiled]
    asked += [(os.path.join(places[path], name), now, copies) for path, name in compiled]
    try:
        with ThreadPoolExecutor(16) as pool:
            found = list(pool.map(loaded, asked))
    except (OSError, subprocess.SubprocessError):
        return False
    return found[: len(compiled)] == found[len(compiled) :]


# --- a file of a build


class _FixedPathError(Exception):
    """A file names the installation it is of by a fixed path."""


def _written(scratch: Path, path: Path, content: bytes) -> Path:
    handle, name = tempfile.mkstemp(dir=scratch)
    with os.fdopen(handle, "wb") as file:
        file.write(content)
    os.chmod(name, path.stat().st_mode & 0o777)
    return Path(name)


def _relocated(path: Path, prefix: str) -> bytes | None:
    """What the copy of the file ``path`` of the build in ``prefix`` holds, ``None`` if it is what
    the file does. Raises :class:`_FixedPathError` if it names a file of the build, or of the
    checkout it is of."""
    if path.name.endswith(SETUP):
        return None
    content = bytearray(path.read_bytes())
    found = _elf(content) if content[:4] == b"\x7fELF" else None
    if found is None:
        if _names_a_file(content, prefix):
            raise _FixedPathError
        return None
    tag, (start, end) = found
    run_path = content[start:end]
    content[start:end] = bytes(end - start)
    if _names_a_file(content, prefix):
        raise _FixedPathError
    content[start:end] = run_path
    if tag is None:
        return None
    struct.pack_into("<q", content, tag, _RUNPATH)
    return bytes(content)


def _names_a_file(content: bytes | bytearray, prefix: str) -> bool:
    """Whether ``content`` names, by a fixed path, anything of the build in ``prefix`` or a file of
    the checkout around it, but source code."""
    for at in {prefix, os.path.realpath(prefix)}:
        around = os.path.dirname(at)
        for found in re.finditer(
            re.escape(os.fsencode(around)) + rb"/[^\0-\x20\"'`:;,<>()]*", content
        ):
            path = found[0]
            if _CODE.search(path):
                continue
            named = os.fsdecode(path)
            if named == at or named.startswith(f"{at}/") or os.path.isfile(named):
                return True
    return False


_STRTAB, _RPATH, _RUNPATH = 5, 15, 29


def _is_elf(path: str) -> bool:
    try:
        with open(path, "rb") as file:
            return file.read(4) == b"\x7fELF" and not path.endswith(SETUP)
    except OSError:
        return False


def _elf(content: bytes | bytearray) -> tuple[int | None, tuple[int, int]] | None:
    """Of the program or library ``content``: where it says that its run path is an ``RPATH``
    (``None`` if it is none), and where that path is written. ``None`` for a file of another kind of
    machine than Key4hep runs on (64 bits, little endian)."""
    if content[4:6] != b"\x02\x01":
        return None
    (table,), (size, count) = (
        struct.unpack_from("<Q", content, 32),
        struct.unpack_from("<HH", content, 54),
    )
    loaded: list[tuple[int, int, int]] = []
    dynamic: dict[int, tuple[int, int]] = {}  # by tag: where it is, and its value
    for index in range(count):
        kind, _, offset, address, _, length = struct.unpack_from(
            "<IIQQQQ", content, table + index * size
        )
        if kind == 1:
            loaded.append((address, offset, length))
        elif kind == 2:
            for at in range(offset, offset + length, 16):
                tag, value = struct.unpack_from("<qQ", content, at)
                if tag == 0:
                    break
                dynamic[tag] = (at, value)
    given = dynamic.get(_RUNPATH) or dynamic.get(_RPATH)
    if given is None or _STRTAB not in dynamic:
        return None, (0, 0)
    strings = dynamic[_STRTAB][1]
    start = next(o + strings - a for a, o, n in loaded if a <= strings < a + n) + given[1]
    end = content.index(b"\0", start)
    return (None if _RUNPATH in dynamic else given[0]), (start, end)
