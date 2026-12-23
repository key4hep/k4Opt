"""Internal: a copy of what a study runs, where the jobs of a batch system see it.

A job reads the study's workspace (its problem, its evaluators' files) and runs k4opt and the
Python packages of its environment at the same paths as the coordinator. Where those lie on a
disk of the machine a study is started on, they are copied first: a *snapshot*, made of parts,
each a directory named by what it holds (``workspace-<digest>``, ``python-<digest>``), so that
the same files are copied once however many studies run them, and a study keeps running what it
was started with whatever is edited meanwhile.

A part holds files and ``snapshot.json`` (the SHA-256 of the part and of each file), and nothing
that names where it is: it can be moved, or sent elsewhere, as it is. Whoever uses one says where
it is found (:func:`environment` takes the directory): today a directory beside a study's
output, on a filesystem the batch system's machines share.

* ``workspace``: the files of a workspace. In a git checkout, the tracked files and those git
  does not ignore; otherwise every file but those of version control, caches, virtual
  environments and what k4opt wrote (a study's or a candidate's directory).
* ``python``: the packages of a virtual environment (its ``site-packages``), and k4opt itself
  from wherever this process imported it, so that a k4opt installed for development (in place)
  is the one that runs. Its directory goes on ``PYTHONPATH``, before the stack's own packages.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import secrets
import shlex
import shutil
import site
import stat
import subprocess
import sys
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

import k4opt
from k4opt.credentials import credentials_named, of_the_account
from k4opt.execution.errors import RunError
from k4opt.hashing import read_sha256
from k4opt.jsonio import replace

MANIFEST = "snapshot.json"
SCHEMA = "k4opt.snapshot/1"

LIMIT = 1024**3
"""The most a workspace's files may take to be copied, in bytes: data that large belongs outside
the workspace, on a filesystem the batch system's machines see, named by its absolute path."""

_SKIPPED = {
    ".git",
    ".hg",
    ".svn",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".k4opt",  # the copies k4opt makes beside an output (k4opt.execution._placement.SNAPSHOTS)
}
_WRITTEN = ("study.json", "summary.json")  # what a directory k4opt wrote holds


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
        listed = _walked(root)
    else:
        none: dict[str, bool] = {}
        listed = [name for name in listed if not _generated(root, name, none)]
    secret, found = of_the_account(), {}
    for name in sorted(listed):
        path = root / name
        if secret(path) or not path.is_file():
            continue
        if not credentials_named(name):
            found[name] = path
        elif left is not None:
            left.append(name)
    return found


def _generated(root: Path, name: str, none: dict[str, bool]) -> bool:
    """Whether the file ``name`` of the workspace ``root`` lies in a directory that is none of
    it (:func:`_walked` leaves out the same); ``none`` keeps what was found of each directory."""
    parts = name.split("/")[:-1]
    for depth in range(1, len(parts) + 1):
        directory = "/".join(parts[:depth])
        if directory not in none:
            here = root / directory
            none[directory] = (
                parts[depth - 1] in _SKIPPED
                or (here / "pyvenv.cfg").exists()
                or any((here / written).exists() for written in _WRITTEN)
            )
        if none[directory]:
            return True
    return False


def _git_files(root: Path) -> list[str] | None:
    """What git tracks in ``root`` and what it does not ignore there, ``None`` if ``root`` is no
    git checkout of its own (or git is not there)."""
    if not (root / ".git").exists():
        return None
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
    return [os.fsdecode(name) for name in done.stdout.split(b"\0") if name]


def _walked(root: Path) -> list[str]:
    found: list[str] = []
    for directory, names, files in os.walk(root):
        here = Path(directory)
        if here != root and (
            (here / "pyvenv.cfg").exists() or any((here / name).exists() for name in _WRITTEN)
        ):
            names[:] = []  # a virtual environment, or what k4opt wrote: none of the workspace
            continue
        names[:] = sorted(name for name in names if name not in _SKIPPED)
        found += [(here / name).relative_to(root).as_posix() for name in files]
    return found


PACKAGES = "site-packages"
"""Where in the ``python`` part the packages are: named as an environment's own, so that what
keeps a study's software records them as the installed distributions they are (name and
version: public), not file by file."""


PAYLOAD_MARKER = ".k4opt-payload"
"""The file that marks a directory on ``sys.path`` as a payload of k4opt
(:mod:`k4opt.execution._entry`): the packages the stack lacks, which ``setup.sh --host`` made."""


def _payloads() -> list[Path]:
    """The payloads of k4opt on this process's ``sys.path``."""
    return [
        Path(entry)
        for entry in dict.fromkeys(sys.path)
        if entry and os.path.isfile(os.path.join(entry, PAYLOAD_MARKER))
    ]


def python_files() -> dict[str, Path]:
    """The Python packages this process runs with that a stack does not bring: those of its
    virtual environment, if it runs in one, those of a payload of k4opt on its path (a k4opt
    that entered a profile's software: :mod:`k4opt.execution._entry`), and k4opt from where it was
    imported (through a payload's link: its files); by path below the directory that goes on
    ``PYTHONPATH``. Raises :class:`~k4opt.execution.RunError` for another package installed in
    place (for development): it would be left behind."""
    found: dict[str, Path] = {}
    if sys.prefix != sys.base_prefix:
        for directory in site.getsitepackages():
            if not os.path.realpath(directory).startswith(os.path.realpath(sys.prefix) + os.sep):
                continue
            root = Path(directory)
            for name in _walked(root):
                top = name.split("/", 1)[0]
                if top.endswith(".pyc") or top == "k4opt" or _installer(top):
                    continue
                if top.startswith("__editable__") or top.endswith(".egg-link"):
                    if "k4opt" in top:
                        continue  # taken below, from where it is
                    raise RunError(
                        f"{root / top}: a package installed in place (pip install -e) cannot be "
                        "copied for the batch system's machines; install it normally, or put "
                        "its checkout and this environment on a filesystem they see"
                    )
                if top.endswith(".pth"):
                    raise RunError(
                        f"{root / top}: Python reads a .pth file only in a site directory, and "
                        "the copy for the batch system's machines goes on PYTHONPATH, where it "
                        "would be ignored; install the package that made it without one, or put "
                        "this environment on a filesystem they see"
                    )
                found[f"{PACKAGES}/{name}"] = root / name
    for root in _payloads():
        for name in _walked(root):
            top = name.split("/", 1)[0]
            if top.endswith(".pyc") or top in ("k4opt", PAYLOAD_MARKER) or _installer(top):
                continue
            if top.endswith(".pth"):
                raise RunError(f"{root / top}: a payload of k4opt holds no .pth file")
            found[f"{PACKAGES}/{name}"] = root / name
    package = Path(k4opt.__file__).resolve().parent  # through a payload's link: its files
    for name in _walked(package):
        if not name.endswith(".pyc"):
            found[f"{PACKAGES}/k4opt/{name}"] = package / name
    # a link that leads nowhere is nothing Python can import: left out
    return dict(sorted((name, path) for name, path in found.items() if path.exists()))


UNUSED = (
    "pip",
    "setuptools",
    "wheel",
    "_distutils_hack",
    "distutils-precedence.pth",
    "_virtualenv.py",
    "_virtualenv.pth",
)
"""What a virtual environment holds to install packages, which nothing a study runs imports:
never copied (a third of an environment's files). Its scripts (``bin``) are not copied either:
a job runs Python modules, from its interpreter."""


def _installer(top: str) -> bool:
    """Whether ``top``, an entry of ``site-packages``, is one of :data:`UNUSED` or its metadata."""
    name = top.split("-", 1)[0] if top.endswith(".dist-info") else top
    return name in UNUSED


def links_of(files: Mapping[str, Path]) -> dict[str, str]:
    """Where each of ``files`` that is a link leads, by its path in the part: the path in the part
    of the file it leads to, where that one is among ``files`` too, else that file's real path
    (absolute): what a link of the part is, whatever it was written as."""
    named = {os.path.realpath(path): name for name, path in files.items() if not path.is_symlink()}
    return {
        name: named.get(os.path.realpath(path), os.path.realpath(path))
        for name, path in files.items()
        if path.is_symlink()
    }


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
    cannot be written."""
    links = links_of(files)  # once: what is named and what is copied are the same links
    try:
        digest, hashes, size = digest_of(files, links)
    except OSError as exc:  # a file that went, or cannot be read: said, no traceback
        raise RunError(
            f"{exc.filename or 'a file'} cannot be read to be copied for the batch system's "
            f"machines: {exc.strerror or exc}"
        ) from None
    if limit is not None and size > limit:
        raise RunError(_too_large(files, size, limit))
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
                    raise RunError(
                        f"{path} changed while it was copied for the batch system's machines; "
                        "start again once nothing writes it"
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
            f"the files the jobs run cannot be copied to {into}: {exc.strerror or exc}"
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
    # made private: readable by none but its owner while it is written, then as the original
    handle = os.open(copy, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with path.open("rb") as source, os.fdopen(handle, "wb") as target_:
        for block in iter(lambda: source.read(1 << 20), b""):
            digest.update(block)
            target_.write(block)
    copy.chmod(
        stat.S_IMODE(path.stat().st_mode) & 0o777
    )  # never a set-id or sticky bit  # never wider than the original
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
    manifest names, with their content and whether they can be executed: no file changed, gone
    or added since it was made (but ``__pycache__``, which Python writes as it imports). Raises
    :class:`~k4opt.execution.RunError` otherwise."""
    digest, then = _manifest(part)
    there: dict[str, Path] = {}
    try:
        for directory, names, files in os.walk(part, onerror=_raise):
            names[:] = [name for name in names if name != "__pycache__"]
            here = Path(directory)
            for name in files:
                relative = (here / name).relative_to(part).as_posix()
                if relative != MANIFEST:
                    there[relative] = here / name
        found, now, _ = digest_of(there)
    except OSError as exc:
        raise RunError(f"{part} cannot be read: {exc.strerror or exc}") from None
    if found != digest:
        differ = sorted(name for name in {*then, *now} if then.get(name) != now.get(name))
        named = ", ".join(differ[:3]) or "whether files can be executed"
        raise RunError(
            f"{part} was changed since it was made ({named}{', ...' if len(differ) > 3 else ''})"
            ": remove it, and start the study again"
        )
    return then


def _raise(error: OSError) -> None:
    raise error


def changed(part: Path, files: Mapping[str, Path]) -> int:
    """How many files differ between the part in ``part`` and ``files`` as they are now: other
    bytes, added or gone."""
    then = recorded(part)
    _, now, _ = digest_of(files)
    return sum(1 for name in {*then, *now} if then.get(name) != now.get(name))


def environment(root: Path | str, python: str | None) -> list[str]:
    """The lines of a recipe that make the software of a snapshot found in the directory
    ``root``, after those that set up the stack: its ``python`` part before the stack's own
    packages. None for a snapshot without one."""
    if python is None:
        return []
    path = shlex.quote(os.path.join(os.fspath(root), python, PACKAGES))
    return [f'export PYTHONPATH={path}"${{PYTHONPATH:+:$PYTHONPATH}}"']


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
        f"k4opt copies for the batch system's machines (the largest: {named}); keep data outside "
        "the workspace, on a filesystem they see, and name it by its absolute path"
    )
