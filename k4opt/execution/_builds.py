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

What the copies load is then compared with what the originals do (:func:`loading_otherwise`). A
build that is not copied (:class:`StaysError` says why) stays where it is, and a change to it stops
the study.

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
_CODE = re.compile(rb"\.(c|cc|cpp|cxx|c\+\+|h|hh|hpp|hxx|icc|ipp|inl|tcc|def|o|d|gch|pch)$", re.I)
"""What a library names of the source it was compiled from (``__FILE__``, for a debugger), and never
opens."""
_OTHER = ("pyvenv.cfg", "conda-meta")  # what is no installation of one package holds


TOO_LARGE = f"it holds more than {overlays.MAX_FILES:,} files or {_snapshot.LIMIT // 1024**3} GB"


class StaysError(Exception):
    """A build or checkout is not copied; the message is why, for a person."""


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
    for given in variables.get("CMAKE_PREFIX_PATH", "").split(os.pathsep):
        prefix = os.path.normpath(given) if given else ""
        if not overlays.is_local(prefix) or not os.path.isdir(prefix):
            continue
        if any(os.path.exists(os.path.join(prefix, name)) for name in _OTHER):
            continue
        inside = (f"{prefix}/", f"{os.path.realpath(prefix)}/")
        if any(entry.startswith(inside) and os.path.exists(entry) for entry in entries):
            found.append(prefix)
    return list({os.path.realpath(each): each for each in reversed(found)}.values())[::-1]


def installation(prefix: str, scratch: Path) -> dict[str, Path]:
    """The files to copy of the build installed in ``prefix``, by their path in it; those that
    differ from the original's are written into ``scratch``. Raises :class:`StaysError` if its
    copy might not do what it does."""
    root, real = Path(prefix), os.path.realpath(prefix)
    written = Path(tempfile.mkdtemp(dir=scratch))
    files: dict[str, Path] = {}
    links: dict[str, str] = {}
    for name in _files(root, _snapshot.walked(root)):
        path = root / name
        if not path.is_symlink():
            files[name] = path
            if (content := _relocated(path, prefix, name)) is not None:
                files[name] = _written(written / name, path, content)
            continue
        leads = os.path.realpath(path)
        if leads == real or leads.startswith(f"{real}/"):
            links[name] = os.path.relpath(leads, real)
        elif overlays.is_local(leads):  # into a build tree
            raise StaysError(f"{name} links to {leads}")
        else:
            files[name] = path
    held = {name: path for name, path in files.items() if not path.is_symlink()}
    for name, leads in links.items():  # one file by two names is loaded once: it stays one
        found = files.get(leads)
        if found is None:  # a directory: where one of its files is
            below = "" if leads == "." else f"{leads}/"
            inside = next((each for each in held if each.startswith(below)), None)
            if inside is None:
                raise StaysError(f"{name} links to {leads}, which is not copied")
            found = Path(str(held[inside]).removesuffix(inside.removeprefix(below)))
        link = Path(tempfile.mkdtemp(dir=scratch)) / "link"
        link.symlink_to(found)
        files[name] = link
    return files


def checkout(root: str, without: Sequence[str]) -> dict[str, Path]:
    """The files to copy of ``root``, to which one of :data:`CHECKOUTS` leads, by their path in it:
    those git does not ignore, where it is a checkout (all, where git ignores it whole: it was
    installed there), but no build tree, nor what is below one of ``without``. Raises
    :class:`StaysError` if it cannot be copied, or holds nothing to copy."""
    top, real = Path(root), os.path.realpath(root)
    left = {os.path.realpath(each) for each in without}
    listed = _snapshot._git_files(top) if (top / ".git").exists() else None
    names = sorted(listed) if listed else list(_snapshot.walked(top))
    none: dict[str, bool] = {}  # nor what k4opt wrote there: the output of a study, these copies
    names = [name for name in names if not _snapshot._generated(top, name, none)]
    build: dict[str, bool] = {}

    def of_a_build(directory: str) -> bool:
        if directory not in build:
            here = os.path.join(real, directory) if directory else real
            build[directory] = (
                here in left
                or os.path.exists(os.path.join(here, "CMakeCache.txt"))
                or (directory != "" and of_a_build(os.path.dirname(directory)))
            )
        return build[directory]

    kept = _files(top, (name for name in names if not of_a_build(os.path.dirname(name))))
    if not kept:
        raise StaysError("it holds no file to copy")
    files = {name: top / name for name in kept}
    for name, leads in _snapshot.links_of(files).items():
        if os.path.isabs(leads) and overlays.is_local(leads):  # the original would be read
            raise StaysError(f"{name} links to {leads}, which is not copied with it")
    return files


def _files(root: Path, names: Iterable[str]) -> list[str]:
    """Those of ``names`` below ``root`` that are there, but credentials. Raises
    :class:`StaysError` if they are too many or too large to copy."""
    secret, found, size = of_the_account(), [], 0
    for name in names:
        path = root / name
        if credentials_named(name) or secret(path) or not path.exists():
            continue
        found.append(name)
        size += 0 if path.is_symlink() else path.stat().st_size
        if len(found) > overlays.MAX_FILES or size > _snapshot.LIMIT:
            raise StaysError(TOO_LARGE)
        if not os.access(path, os.R_OK):
            raise StaysError(f"{name} cannot be read")
    return found


def searched(variable: str) -> bool:
    """Whether programs look for files in the directories ``variable`` names."""
    if variable in ("PATH", "CMAKE_PREFIX_PATH", "PKG_CONFIG_PATH"):
        return True
    return overlays.role_of(variable) is not None


def moved(value: str, places: Mapping[str, str], made_later: bool = True) -> str:
    """The ``value`` of a variable with each path into one of ``places`` as the path into its copy,
    but one that only the original has. One that neither has leads into the copy where that is
    ``made_later`` by a build of the original, which the study does not use; else it stays: a
    program of the study may write there."""
    if not places:
        return value

    def there(found: re.Match[str]) -> str:
        path = f"{places[found[1]]}{found[2]}"
        if os.path.exists(path) or (made_later and not os.path.exists(found[0])):
            return path
        return found[0]

    # a variable may name one where its links lead
    places = {os.path.realpath(at): copy for at, copy in places.items()} | dict(places)
    # at once: a copy may lie below an original (the output of a study in a checkout)
    originals = "|".join(re.escape(each) for each in sorted(places, key=len, reverse=True))
    return re.sub(rf"(?<![^:;,\s=])({originals})((?:/[^:;,\s]*)?)(?![^:;,\s])", there, value)


def loading_otherwise(places: Mapping[str, str], before: str, now: str) -> dict[str, set[str]]:
    """The builds of ``places`` (where each is, and where it is copied: itself if it stays) of
    which a library or program loads, with ``now`` as ``LD_LIBRARY_PATH``, anything but the copies
    of what the original loads with ``before``; with each, the builds whose files it loads
    otherwise."""
    # what is preloaded is itself of a build, or none's: its path says nothing of the others
    variables = {name: value for name, value in os.environ.items() if name != "LD_PRELOAD"}
    compiled = [
        (original, os.path.relpath(path, original))
        for original, copy in places.items()
        for directory, _, names in os.walk(original)
        for path in (os.path.join(directory, name) for name in names)
        if not os.path.islink(path)
        and _is_elf(path)
        and os.path.isfile(os.path.join(copy, os.path.relpath(path, original)))
    ]

    def loaded(asked: tuple[str, str, Mapping[str, str]]) -> tuple[int, list[tuple[str, str]]]:
        """What the file loads, by name: where it is, or its path in the build it is of."""
        path, library_path, builds = asked

        def of(at: str) -> str:
            real = os.path.realpath(at)
            for root, build in sorted(builds.items(), key=lambda each: -len(each[0])):
                if real.startswith(f"{root}/"):
                    return build + real.removeprefix(root)
            return real

        done = subprocess.run(
            ["ldd", path],
            env={**variables, "LD_LIBRARY_PATH": library_path},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=300,
            check=False,
        )
        # "name => where (0x...)", "name => not found", and one named by its path alone
        found = re.findall(r"^\s+(?:(\S+) => )?(not found|/.*?)(?: \(0x|$)", done.stdout, re.M)
        return done.returncode, [(name, of(at) if at != "not found" else at) for name, at in found]

    originals = {os.path.realpath(path): f"<{path}>" for path in places}
    copies = {os.path.realpath(copy): f"<{path}>" for path, copy in places.items()}
    asked = [(os.path.join(original, name), before, originals) for original, name in compiled]
    asked += [(os.path.join(places[path], name), now, copies) for path, name in compiled]
    try:
        with ThreadPoolExecutor(16) as pool:
            found = list(pool.map(loaded, asked))
    except (OSError, subprocess.SubprocessError):
        return {path: set() for path in places}
    differ: dict[str, set[str]] = {}
    for (path, _), then, after in zip(compiled, found, found[len(compiled) :], strict=False):
        if then != after:
            others = {at for _, at in {*then[1]} - {*after[1]}}
            named = {each for each in places if any(at.startswith(f"<{each}>/") for at in others)}
            differ.setdefault(path, set()).update(named)
    return differ


# --- a file of a build


def _written(at: Path, path: Path, content: bytes) -> Path:
    at.parent.mkdir(parents=True, exist_ok=True)
    at.write_bytes(content)
    at.chmod(path.stat().st_mode & 0o777)
    return at


def _relocated(path: Path, prefix: str, name: str) -> bytes | None:
    """What the copy of the file ``path``, ``name`` in the build in ``prefix``, holds, ``None`` if
    it is what the file does. Raises :class:`StaysError` if it names a file of the build, or of
    the checkout it is of, or cannot be read as the program or library it is."""
    runs = path.name.endswith(".sh") and os.access(path, os.X_OK)  # a program, not sourced
    if path.name.endswith(SETUP) and not runs:
        return None
    content = bytearray(path.read_bytes())
    names = f"{name} contains the path of the build"
    try:
        found = _elf(content) if content[:4] == b"\x7fELF" else None
    except (struct.error, StopIteration, ValueError):
        raise StaysError(f"{name} is not a library or program k4opt can read") from None
    if found is None:
        if _names_a_file(content, prefix):
            raise StaysError(names)
        return None
    tag, (start, end) = found
    run_path = content[start:end]
    content[start:end] = bytes(end - start)
    if _names_a_file(content, prefix):
        raise StaysError(names)
    content[start:end] = leads = _run_path(bytes(run_path), prefix, name)
    if tag is None:
        return None if leads == run_path else bytes(content)
    struct.pack_into("<q", content, tag, _RUNPATH)
    return bytes(content)


def _run_path(given: bytes, prefix: str, name: str) -> bytes:
    """The run path ``given`` of the file ``name`` with each directory of the build in ``prefix`` as
    it is seen from the file, so that the copy leads into itself; as long as before, padded with
    ``/``, for the linker may have written another name into its end. Raises :class:`StaysError` if
    one has no room for that, or is of the checkout beside the build (its build tree)."""
    entries = given.split(b":")
    for index, entry in enumerate(entries):
        path = os.fsdecode(entry)
        if os.path.isdir(path) and _in(path, _around(prefix)) and not _in(path, prefix):
            raise StaysError(f"{name} looks for libraries in {path}, which is not copied")
        for at in (prefix, os.path.realpath(prefix)):
            if path == at or path.startswith(f"{at}/"):
                inside = path.removeprefix(at).strip("/")
                up = "../" * name.count("/")
                room = len(entry) - len(os.fsencode(f"$ORIGIN/{up}{inside}"))
                if room < 0:
                    raise StaysError(f"{name} looks for libraries in {path}, too short to replace")
                entries[index] = os.fsencode(f"$ORIGIN/{'/' * room}{up}{inside}")
                break
    return b":".join(entries)


def _around(prefix: str) -> str:
    """The checkout the build in ``prefix`` is installed in, else ``prefix``."""
    parent = os.path.dirname(prefix)
    return parent if os.path.exists(os.path.join(parent, ".git")) else prefix


def _in(path: str, prefix: str) -> bool:
    return f"{os.path.realpath(path)}/".startswith(f"{os.path.realpath(prefix)}/")


def _names_a_file(content: bytes | bytearray, prefix: str) -> bool:
    """Whether ``content`` names, by a fixed path, anything of the build in ``prefix`` or a file of
    the checkout it is installed in, but source code."""
    for at in {prefix, os.path.realpath(prefix)}:
        around = _around(at)
        for found in re.finditer(
            re.escape(os.fsencode(around)) + rb"(?![\w.+-])[^\0-\x20\"'`:;,<>()]*", content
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
