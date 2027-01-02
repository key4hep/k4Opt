"""Revisions of code and data, shared by the components that record provenance.

The geometry records the git checkout its files come from, an evaluator's source the checkout
that tracks its file, and a run the k4opt code that made it. Git only labels a revision:
uncommitted edits show as ``dirty``, and a file that no checkout tracks has no revision at all.
A study records the repository its files are of, so that a reader finds them (:class:`Origin`).
k4opt's own code is identified by its content, :func:`code_fingerprint`, which does not depend on
git or on where the package is installed.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.parse
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from k4opt.errors import is_file, is_io_failure
from k4opt.frozen import Json


class GitInfo:
    """Git revision of a checkout."""

    __slots__ = ("commit", "dirty")

    def __init__(self, commit: str, dirty: bool) -> None:
        self.commit = commit
        self.dirty = dirty
        """True when tracked files have uncommitted modifications (untracked files are ignored)."""

    def to_dict(self) -> dict[str, Any]:
        return {"commit": self.commit, "dirty": self.dirty}

    def __repr__(self) -> str:
        return f"GitInfo(commit={self.commit!r}, dirty={self.dirty!r})"


def _git(args: list[str], cwd: Path, timeout: int = 30, index: str | None = None) -> str | None:
    try:
        result = subprocess.run(
            ["git", "--no-optional-locks", "-C", str(cwd), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=None if index is None else {**os.environ, "GIT_INDEX_FILE": index},
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def _changed(commit: str, names: Iterable[str], cwd: Path, *options: str) -> set[str] | None:
    """The files ``names`` that are not as the ``commit`` has them. ``git diff`` locks and updates
    the index whatever it is told: it gets a copy, whose time is the index's, since git reads a
    file changed as late as that again."""
    index = _git(["rev-parse", "--git-path", "index"], cwd)
    if index is None:
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="k4opt-index-") as scratch:
            copy = os.path.join(scratch, "index")
            # a checkout without one: git takes that for an empty one
            with contextlib.suppress(FileNotFoundError):
                shutil.copy2(cwd / index.removesuffix("\n"), copy)
            diff = [*options, "--name-only", "--no-renames", "-z", commit, "--", *names]
            changes = _git(["--literal-pathspecs", "diff", *diff], cwd, index=copy)
    except OSError:
        return None
    return None if changes is None else set(changes.split("\0"))


def detect_git(root: Path) -> GitInfo | None:
    """Return the git revision of ``root`` or ``None`` when unavailable."""
    head = _git(["rev-parse", "HEAD"], root)
    if head is None:
        return None
    status = _git(["status", "--porcelain", "--untracked-files=no"], root, timeout=60)
    if status is None:
        return None
    return GitInfo(commit=head.strip(), dirty=bool(status.strip()))


def git_toplevel(path: Path) -> Path | None:
    """Return the real path of the git work tree containing ``path``, if any."""
    top = _git(["rev-parse", "--show-toplevel"], path)
    if not top or not top.strip():
        return None
    return Path(os.path.realpath(top.strip()))


def unignored(directory: Path) -> list[str]:
    """What git does not ignore in ``directory``, by the names there; none if it ignores all, or is
    not there."""
    listed = _git(["ls-files", "-z", "--cached", "--others", "--exclude-standard"], directory)
    return [name for name in (listed or "").split("\0") if name]


def ignored_in(directory: Path) -> list[str]:
    """What git ignores in ``directory``, by the names there, a directory ending in ``/``."""
    listed = _git(
        ["ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory"], directory
    )
    return [name for name in (listed or "").split("\0") if name]


@dataclass(frozen=True, slots=True)
class Checkout:
    """What git said of a directory before it was copied, for the files of the copy, which is no
    checkout: its :class:`GitInfo`, and the :class:`Origin` of the files that were copied, of which
    ``new`` are the names the commit does not have."""

    git: GitInfo
    origin: Origin
    new: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Json]:
        return {
            "dirty": self.git.dirty,
            "origin": self.origin.to_dict(),
            "new": self.new,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Checkout:
        origin = Origin.from_dict(data["origin"])
        return cls(GitInfo(origin.commit, bool(data["dirty"])), origin, tuple(data["new"]))


_COPIES: dict[Path, Checkout] = {}
_ORIGINALS: dict[str, str] = {}


def copied(copies: Mapping[Path, Checkout], originals: Mapping[str, str] | None = None) -> None:
    """Say that this process runs from ``copies``: what git said of each before it was copied; and
    what its software was copied from (``originals``, by the directory of the copy)."""
    _ORIGINALS.clear()
    _ORIGINALS.update({os.path.realpath(at): path for at, path in (originals or {}).items()})
    _COPIES.clear()
    _COPIES.update({Path(os.path.realpath(copy)): said for copy, said in copies.items()})


def _copy_of(path: Path) -> tuple[Path, Checkout] | None:
    """The copy (:func:`copied`) the file or directory ``path`` lies in, if it does in one."""
    real = Path(os.path.realpath(path))
    found = [(copy, said) for copy, said in _COPIES.items() if real.is_relative_to(copy)]
    return max(found, key=lambda each: len(each[0].parts), default=None)  # a checkout in another


def copied_git(path: Path) -> GitInfo | None:
    """The git revision of what the copy (:func:`copied`) that holds ``path`` was made from,
    ``None`` for no copy."""
    copy = _copy_of(path)
    return None if copy is None else copy[1].git


def original(path: str) -> str:
    """Where the software in the file or directory ``path`` was copied from (:func:`copied`),
    ``path`` itself for no copy: what it is now, which may have changed since."""
    real = os.path.realpath(path)
    for copy, said in _ORIGINALS.items():
        if real == copy or real.startswith(f"{copy}/"):
            return said + real.removeprefix(copy)
    return path


def checkout_of(folder: Path, names: Iterable[str]) -> Checkout | None:
    """What git says of the files ``names`` of the directory ``folder``; ``None`` outside a
    checkout, and if its commit has none of them."""
    if (copy := _copy_of(folder)) is not None:
        return copy[1] if copy[0] == Path(os.path.realpath(folder)) else None
    git, top = detect_git(folder), git_toplevel(folder)
    if git is None or top is None:
        return None
    listing = _git(["ls-tree", "-r", "-z", "--name-only", git.commit, "--", "."], folder)
    changed = _changed(git.commit, ["."], folder, "--relative")
    if listing is None or changed is None:
        return None
    held = set(listing.split("\0"))
    given = sorted(names)
    new = tuple(name for name in given if name not in held)
    if len(new) == len(given):
        return None
    differ = tuple(name for name in given if name not in held or name in changed)
    where = os.path.relpath(os.path.realpath(folder), top)
    return Checkout(git, Origin(_remote(top), git.commit, where, differ), new)


def tracked_revision(path: Path) -> GitInfo | None:
    """The revision of the git checkout that tracks the file ``path``.

    ``None`` outside a checkout, and for a file the checkout around it does not track (an ignored
    or new file): that checkout's commit would not contain it. For a file of a copy
    (:func:`copied`), what git said of the file it was made from.
    """
    if (copy := _copy_of(path)) is not None:
        name = os.path.relpath(os.path.realpath(path), copy[0])
        return None if name in copy[1].new else copy[1].git
    if _git(["ls-files", "--error-unmatch", "--", path.name], path.parent) is None:
        return None
    return detect_git(path.parent)


@dataclass(frozen=True, slots=True)
class Origin:
    """The commit of a git repository some files are of: the web address of the ``repository``
    (:func:`web_address`, ``None`` if it has no public one), the ``commit``, the ``folder`` of the
    repository the names of the files are relative to (``.``: its top) and the names of those that
    are not as the commit has them (``changed``). It does not say whether the commit was
    pushed."""

    repository: str | None
    commit: str
    folder: str
    changed: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Json]:
        return {
            "repository": self.repository,
            "commit": self.commit,
            "folder": self.folder,
            "changed": self.changed,
        }

    @classmethod
    def from_dict(cls, data: object) -> Origin:
        """The origin :meth:`to_dict` wrote, checked, as a reader may follow its address; raises
        :class:`ValueError`."""
        keys = {"repository", "commit", "folder", "changed"}
        if not isinstance(data, Mapping) or set(data) != keys:
            raise ValueError(f"an origin is an object of {sorted(keys)}, got {data!r}")
        repository, commit, folder = data["repository"], data["commit"], data["folder"]
        if repository is not None and (
            not isinstance(repository, str) or not _is_address(repository)
        ):
            raise ValueError(f"an origin's repository is a web address, got {repository!r}")
        if not isinstance(commit, str) or not _COMMIT.fullmatch(commit):
            raise ValueError(f"an origin's commit is one of git, got {commit!r}")
        changed = data["changed"]
        if not isinstance(folder, str) or not isinstance(changed, (list, tuple)):
            raise ValueError(f"an origin names a folder and a list of files, got {data!r}")
        if not all(isinstance(name, str) for name in changed):
            raise ValueError(f"an origin's changed files are names, got {changed!r}")
        return cls(repository, commit, folder, tuple(changed))


_COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_SCP = re.compile(r"(?:([^@/:]+)@)?([^/:]+):(?!//)(.+)")  # git@github.com:key4hep/k4Opt.git


def web_address(remote: str) -> str | None:
    """The web address of the repository a git ``remote`` names, made of its host and path alone, so
    that no user, password, token or port gets into it; ``None`` for a path, a host without a
    domain, and a directory of a machine reached by SSH, which would name its user: whoever hosts
    repositories has everyone log in there as ``git``."""
    if match := _SCP.fullmatch(remote):
        login, host, path = match.groups()
        if login != "git" or path.startswith("/"):
            return None
    else:
        try:
            parts = urllib.parse.urlsplit(remote)
            host, path = parts.hostname or "", parts.path
        except ValueError:
            return None
        if parts.scheme not in ("https", "http", "ssh", "git", "git+ssh", "ssh+git"):
            return None
        if "ssh" in parts.scheme and parts.username != "git":
            return None
    return _address(host, path.strip("/").removesuffix(".git"))


def _is_address(address: str) -> bool:
    """Whether ``address`` is one :func:`web_address` makes, whose repository may itself be called
    ``a.git``."""
    try:
        parts = urllib.parse.urlsplit(address)
        return _address(parts.hostname or "", parts.path.removeprefix("/")) == address
    except ValueError:
        return False


def _address(host: str, path: str) -> str | None:
    named = re.fullmatch(r"([\w-]+\.)+[a-z][\w-]+", host, re.ASCII | re.IGNORECASE)
    parts = path.split("/")
    if not named or not all(re.fullmatch(r"[\w.+-][\w.~+-]*", p, re.ASCII) for p in parts):
        return None
    if "." in parts or ".." in parts:
        return None
    return f"https://{host.lower()}/{path}"


def origin_of(folder: Path, files: Mapping[str, str]) -> Origin | None:
    """The commit the ``files`` are of, each by its name relative to ``folder`` and with its path.
    ``None`` outside a git checkout, and if the commit does not have the first of them: then it is
    not where they come from. A file reached through links is as the commit has it only if these
    are, too. Only these files are looked at, not the rest of the checkout."""
    if (copy := _copy_of(folder)) is not None:
        return _of_copy(*copy, folder, files)
    top = git_toplevel(folder)
    head = None if top is None else _git(["rev-parse", "HEAD"], folder)
    if top is None or head is None:
        return None
    commit = head.strip()  # asked for by its name from here on: another may follow meanwhile
    paths = {
        name: [os.path.relpath(step, top) for step in _way(os.path.join(folder, path), top)]
        for name, path in files.items()
    }
    first = next(iter(paths.values()), [])
    if not first:
        return None
    asked = sorted({path for steps in paths.values() for path in steps})
    known = _git(["ls-tree", "-r", "-z", "--name-only", commit, "--", *asked], top)
    differ = _changed(commit, asked, top)
    if known is None or differ is None:
        return None
    held = set(known.split("\0"))
    if not held.issuperset(first):
        return None
    same = held - differ
    changed = tuple(
        name for name, steps in paths.items() if not steps or not same.issuperset(steps)
    )
    return Origin(_remote(top), commit, os.path.relpath(os.path.realpath(folder), top), changed)


def _remote(top: Path) -> str | None:
    """The web address of the repository the checkout ``top`` is of."""
    remotes = (_git(["remote"], top) or "").split()
    chosen = "origin" if "origin" in remotes else remotes[0] if len(remotes) == 1 else None
    remote = _git(["remote", "get-url", chosen], top) if chosen else None
    return web_address(remote.strip()) if remote else None


def _outside(relative: str) -> bool:
    return relative == ".." or relative.startswith("../")


def _of_copy(copy: Path, said: Checkout, folder: Path, files: Mapping[str, str]) -> Origin | None:
    """:func:`origin_of` files of a ``copy``, from what git ``said`` before it was made."""
    paths = {}
    for name, path in files.items():
        given = os.path.normpath(os.path.join(os.path.realpath(folder), path))
        # as it is named, and the file a link leads to: it is as the commit has it if both are
        paths[name] = {os.path.relpath(each, copy) for each in (given, os.path.realpath(given))}
    first = next(iter(paths.values()), {".."})
    if any(map(_outside, first)) or not first.isdisjoint(said.new):
        return None
    differ = set(said.origin.changed)
    changed = tuple(
        name
        for name, each in paths.items()
        if not each.isdisjoint(differ) or any(map(_outside, each))
    )
    below = os.path.relpath(os.path.realpath(folder), copy)
    where = os.path.normpath(os.path.join(said.origin.folder, below))
    return Origin(said.origin.repository, said.origin.commit, where, changed)


def _way(path: str, top: Path) -> list[str]:
    """What leads to the file ``path``, all of it in the checkout ``top``: each link on the way
    that lies there, then the file itself. Nothing if the file lies outside: no commit has it."""
    links: list[str] = []
    at, rest = "", os.path.abspath(path).split("/")
    while rest:
        part = rest.pop(0)
        if part == "..":
            at = os.path.dirname(at).rstrip("/")
        elif part not in ("", "."):
            here = f"{at}/{part}"
            if os.path.islink(here) and len(links) < 40:  # as many as Linux follows
                links.append(here)
                target = os.readlink(here)
                at = "" if target.startswith("/") else at
                rest = target.split("/") + rest
            else:
                at = here
    if not Path(at).is_relative_to(top):
        return []
    return [*(link for link in links if Path(link).is_relative_to(top)), at]


def source_digest(directory: Path) -> str:
    """SHA-256 over the relative path and the content of every ``.py`` file below ``directory``.

    Equal for two copies of the same files wherever they are; any edit, added or renamed file
    changes it. Raises the :class:`OSError` of a filesystem that fails to list a directory of it,
    or to read a file (:func:`~k4opt.errors.is_io_failure`): left out, they would make another
    digest, read as files that changed (:meth:`pathlib.Path.rglob` leaves a directory out so).
    A directory or a file that went while it is walked is one that changed, as ever.
    """
    return _digest(_sources(directory))


def _digest(files: Mapping[str, str]) -> str:
    canonical = json.dumps(dict(sorted(files.items())), separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


def _sources(directory: Path) -> dict[str, str]:
    """The SHA-256 of every ``.py`` file below ``directory``, by its relative path."""

    def refuse(error: OSError) -> None:
        if is_io_failure(error):
            raise error

    files: dict[str, str] = {}
    for top, directories, names in os.walk(directory, onerror=refuse):
        directories.sort()
        for name in names:
            path = Path(top, name)
            if not name.endswith(".py") or not is_file(path):
                continue
            try:
                data = path.read_bytes()
            except OSError as exc:
                if is_io_failure(exc):
                    raise
                continue  # went as it was found
            files[path.relative_to(directory).as_posix()] = hashlib.sha256(data).hexdigest()
    return files


@functools.cache
def _own_sources() -> Mapping[str, str]:
    """The files of the k4opt package, read once, so that all that is said of them is of one
    moment."""
    return _sources(Path(__file__).parent)


def code_fingerprint() -> str:
    """The :func:`source_digest` of the k4opt package, taken once per process.

    It identifies the files as they are when first asked for, which an evaluation session does
    when it opens, before anything runs. Once per process, because Python runs the modules it
    imported, which a later edit of their files does not change: hashing again would name the
    edited files, not the code that runs. A hash cannot prove which code Python executed; it
    only narrows the gap to the files' state at that moment, and :func:`code_unchanged` tells
    when the files have moved on.
    """
    return _digest(_own_sources())


NO_STAGE_CODE = ("hub", "init", "measurement", "plan", "problem", "run", "strategy", "study")
"""The components that nothing which runs a stage imports (measurement only the modules that bind
and call its classes for evaluations): they read a study, say which candidates are evaluated,
measure them and say what is made of the results, and reach a stage only through what the problem
document says of it, which its signature holds. A new component counts as code of the stages until
it is here."""


def stage_fingerprint() -> str:
    """As :func:`code_fingerprint`, and of the same files as it read, for the part of k4opt that can
    change what a stage makes: a change of the rest (a plot, an export, a strategy) leaves a
    simulation what it was, to be reused."""
    files = _own_sources().items()
    return _digest({name: sha for name, sha in files if name.split("/")[0] not in NO_STAGE_CODE})


def code_unchanged() -> bool:
    """Whether k4opt's files are still those :func:`code_fingerprint` identified.

    If not, the process runs modules imported from files that are gone, while the modules it
    imports from now on come from the new ones, so no single hash identifies its code.
    """
    return source_digest(Path(__file__).parent) == code_fingerprint()


@functools.cache
def _code_revision() -> GitInfo | None:
    return tracked_revision(Path(__file__))


def code_identity() -> dict[str, Json]:
    """``sha256`` (:func:`code_fingerprint`) and ``git`` (the commit and dirty flag of the
    checkout that tracks k4opt, ``None`` if none does) of the running k4opt."""
    git = _code_revision()
    return {"sha256": code_fingerprint(), "git": None if git is None else git.to_dict()}
