"""Internal: a copy of what a study runs, beside its output.

A study runs from copies of its workspace (its study file, its classes' files) and, unless a profile
sets them up, of k4opt and the Python packages, programs and local builds of its environment. They
are a *snapshot*, made of parts, each a directory named by what it holds (``workspace-<digest>``,
``python-<digest>``), so that the same files are copied once however many studies run them, and a
study keeps running what it was started with whatever is edited meanwhile.

A part holds files and ``.k4opt-snapshot.json`` (the SHA-256 of the part and of each file), and
nothing that names where it is: it can be moved, or sent elsewhere, as it is.

* ``workspace``: the files of a workspace. In a git checkout, the tracked files and those git
  does not ignore; otherwise every file but those of version control, caches, virtual
  environments and what k4opt wrote (a study's or a candidate's directory).
* ``k4opt``, ``python``, ``bin``, ``site`` and ``build``: what makes the environment the study
  was started in, without the machine it was started on (:mod:`k4opt.execution._environment`).
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.machinery
import itertools
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from k4opt.credentials import credentials_named, of_the_account
from k4opt.execution.errors import RunError
from k4opt.hashing import read_sha256
from k4opt.jsonio import replace
from k4opt.workspace import ROOT_MARKER

MANIFEST = ".k4opt-snapshot.json"
"""What a part says of itself, under a name no file it is made of has."""
SCHEMA = "k4opt.snapshot/1"

LIMIT = 1024**3
"""The most a workspace's files may take to be copied, in bytes: data that large belongs outside
the workspace, on a filesystem the batch system's machines see, named by its absolute path."""

MOST = 50_000
"""The most files a workspace without git may hold."""

_SKIPPED = {
    ".git",
    ".hg",
    ".svn",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".cache",
    "node_modules",
    ".k4opt",  # the copies k4opt makes beside an output (k4opt.execution._placement.SNAPSHOTS)
}
_WRITTEN = ("study.json", "summary.json")  # what a directory k4opt wrote holds,
_BEGINS = b'{\n  "schema": "k4opt.'  # and how each of them begins: a user's file may be named so
_MODULE = tuple(importlib.machinery.all_suffixes())
_OF_ROOT = re.compile(r"_(c|cc|cpp|cxx|c\+\+)\.so", re.I)
"""How the library ends that ROOT compiles beside a macro (``.L macro.C+``: ``macro_C.so``)."""


@dataclass(frozen=True, slots=True)
class Part:
    """One part of a snapshot: the ``name`` of its directory, how many ``files`` it holds and
    their ``size`` in bytes, and the SHA-256 of each by its path in the part."""

    name: str
    files: int
    size: int
    hashes: Mapping[str, str]


def workspace_files(root: Path, left: list[str] | None = None) -> dict[str, Path]:
    """The files of the workspace ``root`` a snapshot takes, by path relative to it: never what
    k4opt wrote there (a study's or a candidate's directory, the copies in ``.k4opt``) nor a
    virtual environment, also where git does not ignore them, so that an output inside the
    workspace is not copied into the next copy of it; nor the account's own credentials
    (:func:`~k4opt.credentials.of_the_account`), where a home directory is the workspace; nor a
    file whose name says it holds credentials (``.env``, ``server.pem``:
    :func:`~k4opt.credentials.credentials_named`), each added to ``left``: the copy lies beside the
    output, which others may read."""
    listed = _git_files(root)
    if listed is None:
        if os.path.realpath(root) == os.path.realpath(os.path.expanduser("~")):
            raise RunError(
                "the study is in your home directory, all of which would be copied; move it and "
                "what it uses into a directory of its own"
            )
        listed = list(itertools.islice(walked(root), MOST + 1))
        if len(listed) > MOST:
            raise RunError(
                f"{root} holds more than {MOST:,} files, all of which would be copied with the "
                "study; move the study and what it uses into a directory of its own"
            )
    else:
        none: dict[str, bool] = {}
        listed = [name for name in listed if not _generated(root, name, none)]
    secret, found = of_the_account(), {}
    for name in sorted(listed):
        path = root / name
        if secret(path) or not (path.is_file() or (path.is_symlink() and path.is_dir())):
            continue
        if not credentials_named(name):
            found[name] = path
        elif left is not None:
            left.append(name)
    return found


def _generated(root: Path, name: str, none: dict[str, bool]) -> bool:
    """Whether the file ``name`` of the workspace ``root`` lies in a directory that is none of
    it (:func:`walked` leaves out the same); ``none`` keeps what was found of each directory."""
    parts = name.split("/")[:-1]
    for depth in range(1, len(parts) + 1):
        directory = "/".join(parts[:depth])
        if directory not in none:
            here = root / directory
            none[directory] = (
                parts[depth - 1] in _SKIPPED or (here / "pyvenv.cfg").exists() or _wrote(here)
            )
        if none[directory]:
            return True
    return False


def _wrote(directory: Path) -> bool:
    """Whether k4opt wrote ``directory``: that of a study or of a candidate."""
    for name in _WRITTEN:
        with contextlib.suppress(OSError), open(directory / name, "rb") as file:
            if file.read(len(_BEGINS)) == _BEGINS:
                return True
    return False


def _git_files(root: Path) -> list[str] | None:
    """What git tracks in ``root`` and what it does not ignore there, with the same of each
    checkout inside (a submodule, a clone), of which git names the directory alone; ``None`` if
    ``root`` lies in no git checkout, or in one that ignores all of it, or is the directory of a
    submodule that was never fetched (or git is not there)."""
    try:
        done = subprocess.run(
            [
                "git",
                "-C",
                str(root),
                "ls-files",
                "-z",
                "--cached",
                "--others",
                "--exclude-standard",
            ],
            capture_output=True,
            check=False,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode != 0:
        return None
    listed = [os.fsdecode(name) for name in done.stdout.split(b"\0") if name]
    if not listed and not (root / ".git").exists():
        return None
    if listed == ["./"]:  # what the checkout around it says of a submodule without files
        return None
    names: list[str] = []
    for name in listed:
        path = root / name
        if path.is_dir() and not path.is_symlink():
            inside = _git_files(path)
            each = walked(path) if inside is None else inside
            names += (f"{name.rstrip('/')}/{below}" for below in each)
        else:
            names.append(name)
    return names


def walked(root: Path) -> Iterator[str]:
    """The files below ``root``, and the links to directories, by path relative to it, but what no
    copy holds: version control, caches, virtual environments and what k4opt wrote."""
    for directory, names, files in os.walk(root):
        here = Path(directory)
        if here != root and ((here / "pyvenv.cfg").exists() or _wrote(here)):
            names[:] = []  # a virtual environment, or what k4opt wrote: none of the workspace
            continue
        names[:] = sorted(name for name in names if name not in _SKIPPED)
        links = [name for name in names if (here / name).is_symlink()]  # walked where they lead
        files = [name for name in files if name != MANIFEST]  # of a copy, copied in turn
        yield from ((here / name).relative_to(root).as_posix() for name in (*links, *files))


def links_of(files: Mapping[str, Path]) -> dict[str, str]:
    """Where each of ``files`` that is a link leads, by its path in the part: the path in the part
    of the file or directory it leads to, where that one is among ``files`` too, else its real path
    (absolute): what a link of the part is, whatever it was written as."""
    links = {name: path for name, path in files.items() if path.is_symlink()}
    named = {os.path.realpath(path): name for name, path in files.items() if name not in links}
    if any(path.is_dir() for path in links.values()):
        folders = {
            directory: str(below)
            for name, path in files.items()
            if name not in links and path.as_posix().endswith(f"/{name}")
            for below, directory in zip(PurePosixPath(name).parents, path.parents, strict=False)
        }
        named |= {os.path.realpath(directory): below for directory, below in folders.items()}
    leads = {name: os.path.realpath(path) for name, path in links.items()}
    return {name: named.get(at, at) for name, at in leads.items()}


def digest_of(
    files: Mapping[str, Path], links: Mapping[str, str] | None = None
) -> tuple[str, dict[str, str], int]:
    """What names the part that holds ``files``: the SHA-256 over each file's path in the part,
    what it is (a file that can be executed or not, or a link and where it leads,
    :func:`links_of`) and the SHA-256 of what it holds; with those, by path, and the files'
    size. ``links`` are :func:`links_of` ``files``, if already found."""
    links = links_of(files) if links is None else links

    def read(name: str) -> tuple[str, int, bool]:
        if name in links:  # where it leads, never what (data on EOS: gigabytes, none copied)
            return _sha256_of(f"link {links[name]}"), 0, False
        status = files[name].stat()
        return read_sha256(files[name]), status.st_size, bool(status.st_mode & 0o100)

    with ThreadPoolExecutor(COPIERS) as pool:  # on a shared filesystem, one at a time is slow
        read_ = dict(zip(files, pool.map(read, files), strict=True))
    hashes: dict[str, str] = {}
    whole, size = hashlib.sha256(), 0
    for name in sorted(files):
        hashes[name], bytes_, executable = read_[name]
        size += bytes_
        kind = f"link {links[name]}" if name in links else ("x" if executable else "-")
        whole.update(f"{name}\0{kind}\0{hashes[name]}\n".encode())
    return whole.hexdigest(), hashes, size


def _sha256_of(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


COPIERS = 16
"""How many files are copied at once: a shared filesystem (EOS) answers each file after a round
trip, so copying one after another is bound by its latency, not its bandwidth."""


def make(
    kind: str,
    files: Mapping[str, Path],
    into: Path,
    limit: int | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> Part:
    """The part of ``kind`` (``workspace``, ``python``) that holds ``files``, in the directory
    ``into``: made now, or the one already there under its name. It appears whole or not at all
    (written aside, then renamed), also when two processes make it at once. ``progress`` is told
    how many of the files were copied, and of how many, as they are. Raises
    :class:`~k4opt.execution.RunError` if ``files`` take more than ``limit`` bytes, or the part
    cannot be written. Files written meanwhile are copied again, a few times: k4opt's own output
    may go to a file of the workspace (``> run.log``, ``| tee run.log``)."""
    for _ in range(TRIES - 1):
        with contextlib.suppress(_WrittenError):
            return _make(kind, files, into, limit, progress)
    return _make(kind, files, into, limit, progress)


TRIES = 3
"""How often files that are written while they are copied are copied, before that is an error."""


class _WrittenError(RunError):
    """A file changed while it was copied."""


def _make(
    kind: str,
    files: Mapping[str, Path],
    into: Path,
    limit: int | None,
    progress: Callable[[int, int], None] | None,
) -> Part:
    links = links_of(files)  # once: what is named and what is copied are the same links
    try:
        if limit is not None:  # before any is read
            size = sum(path.stat().st_size for name, path in files.items() if name not in links)
            if size > limit:
                raise RunError(_too_large(files, size, limit))
        digest, hashes, size = digest_of(files, links)
    except OSError as exc:  # a file that went, or cannot be read: said, no traceback
        raise RunError(
            f"{exc.filename or 'a file'} cannot be read to be copied: {exc.strerror or exc}"
        ) from None
    name = f"{kind}-{digest[:16]}"
    part = Part(name, len(files), size, hashes)
    target = into / name
    if _is(target, digest):
        return part
    aside = into / f".{name}.{secrets.token_hex(4)}"
    try:
        aside.mkdir(parents=True)  # also for a part of no files
        for directory in sorted({(aside / relative).parent for relative in files}):
            directory.mkdir(parents=True, exist_ok=True)  # first, one by one: no two at once
        done = 0
        with ThreadPoolExecutor(COPIERS) as pool:
            copies = {
                pool.submit(_copy, path, aside / relative, _written(relative, links)): (
                    relative,
                    path,
                )
                for relative, path in files.items()
            }
            for copied in as_completed(copies):
                relative, path = copies[copied]
                written = copied.result()  # the first error stops the copy
                if relative not in links and written != hashes[relative]:
                    raise _WrittenError(
                        f"{path} changed while it was copied; start again once nothing writes it"
                    )
                done += 1
                if progress is not None:
                    progress(done, len(files))
        manifest = {"schema": SCHEMA, "kind": kind, "sha256": digest, "files": hashes}
        replace(aside / MANIFEST, json.dumps(manifest, sort_keys=True) + "\n")
        try:
            os.rename(aside, target)
        except OSError:
            if not _is(target, digest):  # not another's copy of the same files: a real failure
                raise
    except OSError as exc:
        raise RunError(
            f"what the study runs cannot be copied to {into}: {exc.strerror or exc}"
            + (f" ({exc.filename})" if exc.filename else "")
        ) from None
    finally:
        shutil.rmtree(aside, ignore_errors=True)
    return part


def _written(relative: str, links: Mapping[str, str]) -> str | None:
    """What the link at ``relative`` in the part is written as (:func:`links_of`): relative to
    its directory where it leads to a file of the part (so that the part holds what it reads,
    wherever it is), the real path of the file outside it otherwise; ``None`` for no link."""
    if relative not in links:
        return None
    leads = links[relative]
    return (
        leads if os.path.isabs(leads) else os.path.relpath(leads, os.path.dirname(relative) or ".")
    )


def _copy(path: Path, copy: Path, link: str | None = None) -> str:
    """Copy the file ``path`` to ``copy``, with its permissions (a private file stays private);
    the SHA-256 of what was copied, as it was read. A link stays a link, written as ``link``
    (:func:`_written`): to the copy of a file of the part, never to the original, which may be
    edited; to the very file it leads to outside the part, which is then read where it is, as
    it is without the copy (a configuration file outside the workspace is refused as it is
    there, :func:`k4opt.workspace.check_belongs`)."""
    if link is not None:
        os.symlink(link, copy)
        return ""  # what it is, where it leads, is what it was written as: nothing was read
    digest = hashlib.sha256()
    # its permissions from the start, never wider, never a set-id or sticky bit: on EOS, setting
    # them afterwards took as long as the copy
    mode = stat.S_IMODE(path.stat().st_mode) & 0o777
    handle = os.open(copy, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with path.open("rb") as source, os.fdopen(handle, "wb") as target_:
        for block in iter(lambda: source.read(1 << 20), b""):
            digest.update(block)
            target_.write(block)
    return digest.hexdigest()


def _is(target: Path, digest: str) -> bool:
    """Whether ``target`` is the part ``digest`` names, whole and as it was made."""
    try:
        if json.loads((target / MANIFEST).read_text(encoding="utf-8"))["sha256"] != digest:
            return False
    except (OSError, ValueError, KeyError, TypeError):
        return False
    verified(target)  # another's part, or one changed since: not taken
    return True


def _manifest(part: Path) -> tuple[str, dict[str, str]]:
    try:
        manifest = json.loads((part / MANIFEST).read_text(encoding="utf-8"))
        files, digest = manifest["files"], manifest["sha256"]
        if manifest["schema"] != SCHEMA or not isinstance(files, dict):
            raise ValueError(manifest.get("schema"))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RunError(
            f"{part} is not the copy of the code a study was started with: {exc}"
        ) from None
    return str(digest), {str(name): str(sha256) for name, sha256 in files.items()}


def recorded(part: Path) -> dict[str, str]:
    """The SHA-256 of each file of the part in the directory ``part``, by its path there, as its
    manifest says. Raises :class:`~k4opt.execution.RunError` if it is no part (gone, or never
    whole)."""
    return _manifest(part)[1]


def verified(part: Path) -> dict[str, str]:
    """:func:`recorded`, once the files of the part in ``part`` were found to be those its
    manifest names, with their content and whether they can be executed: no file changed or gone
    since it was made, and no module added, which could be imported in place of another. Other files
    may be there, the libraries of ROOT macros too: a measurement may write beside its code. Raises
    :class:`~k4opt.execution.RunError` otherwise."""
    digest, then = _manifest(part)
    there: dict[str, Path] = {}
    try:
        for directory, names, files in os.walk(part, onerror=_raise):
            names[:] = [name for name in names if name != "__pycache__"]
            here = Path(directory)
            for name in (*files, *(name for name in names if (here / name).is_symlink())):
                relative = (here / name).relative_to(part).as_posix()
                module = name.endswith(_MODULE) and _OF_ROOT.search(name) is None
                if relative != MANIFEST and (relative in then or module):
                    there[relative] = here / name
        found, now, _ = digest_of(there)
    except OSError as exc:
        raise RunError(f"{part} cannot be read: {exc.strerror or exc}") from None
    if found != digest:
        differ = sorted(name for name in {*then, *now} if then.get(name) != now.get(name))
        named = ", ".join(differ[:3]) or "whether files can be executed"
        raise RunError(
            f"{part} was changed since it was made ({named}{', ...' if len(differ) > 3 else ''})"
            ": undo that, or remove the copy and start again with another --output (a study that "
            "runs from it can then not go on)"
        )
    return then


def _raise(error: OSError) -> None:
    raise error


def changed(part: Path, workspace: Path) -> list[Path]:
    """The files of the ``workspace`` as it is now that differ from the ``part`` made from it: other
    bytes, added or gone."""
    then, files = recorded(part), workspace_files(workspace)
    for name in then:  # one the command named is copied though git ignores it
        if (workspace / name).is_file():
            files.setdefault(name, workspace / name)
    if ROOT_MARKER not in files:  # every copy has one
        then.pop(ROOT_MARKER, None)
    _, now, _ = digest_of(files)
    return [workspace / name for name in {*then, *now} if then.get(name) != now.get(name)]


def _too_large(files: Mapping[str, Path], size: int, limit: int) -> str:
    by_top: dict[str, int] = {}
    for name, path in files.items():
        top = name.split("/", 1)[0]
        with contextlib.suppress(OSError):
            if not path.is_symlink():  # a link copies none of what it leads to
                by_top[top] = by_top.get(top, 0) + path.stat().st_size
    largest = sorted(by_top.items(), key=lambda each: -each[1])[:3]
    named = ", ".join(f"{name} ({size_ / 1024**2:.0f} MB)" for name, size_ in largest)
    return (
        f"the workspace holds {size / 1024**3:.1f} GB, more than the {limit / 1024**3:.0f} GB "
        f"k4opt copies (the largest: {named}); keep data outside the workspace and name it by its "
        "absolute path"
    )
