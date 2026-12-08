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
import subprocess
import sys
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

import k4opt
from k4opt.execution.errors import RunError
from k4opt.hashing import read_sha256
from k4opt.jsonio import replace

MANIFEST = "snapshot.json"
SCHEMA = "k4opt.snapshot/1"

LIMIT = 1024**3
"""The most a workspace's files may take to be copied, in bytes: data that large belongs outside
the workspace, on a filesystem the batch system's machines see, named by its absolute path."""

_SKIPPED = {".git", ".hg", ".svn", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
_WRITTEN = ("study.json", "summary.json")  # what a directory k4opt wrote holds


@dataclass(frozen=True, slots=True)
class Part:
    """One part of a snapshot: the ``name`` of its directory, how many ``files`` it holds and
    their ``size`` in bytes, and the SHA-256 of each by its path in the part."""

    name: str
    files: int
    size: int
    hashes: Mapping[str, str]


def workspace_files(root: Path) -> dict[str, Path]:
    """The files of the workspace ``root`` a snapshot takes, by path relative to it."""
    listed = _git_files(root)
    if listed is None:
        listed = _walked(root)
    return {name: root / name for name in sorted(listed) if (root / name).is_file()}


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


def python_files() -> dict[str, Path]:
    """The Python packages this process runs with that a stack does not bring: those of its
    virtual environment, if it runs in one, and k4opt from where it was imported; by path below
    the directory that goes on ``PYTHONPATH``. Raises :class:`~k4opt.execution.RunError` for
    another package installed in place (for development): it would be left behind."""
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
                found[f"{PACKAGES}/{name}"] = root / name
    package = Path(k4opt.__file__).resolve().parent
    for name in _walked(package):
        if not name.endswith(".pyc"):
            found[f"{PACKAGES}/k4opt/{name}"] = package / name
    return dict(sorted(found.items()))


UNUSED = ("pip", "setuptools", "wheel", "_distutils_hack", "distutils-precedence.pth")
"""What a virtual environment holds to install packages, which nothing a study runs imports:
never copied (a third of an environment's files)."""


def _installer(top: str) -> bool:
    """Whether ``top``, an entry of ``site-packages``, is one of :data:`UNUSED` or its metadata."""
    name = top.split("-", 1)[0] if top.endswith(".dist-info") else top
    return name in UNUSED


def digest_of(files: Mapping[str, Path]) -> tuple[str, dict[str, str], int]:
    """What names the part that holds ``files``: the SHA-256 over each file's path in the part,
    whether it can be executed and its own SHA-256; with those, by path, and the files' size."""
    hashes: dict[str, str] = {}
    whole, size = hashlib.sha256(), 0
    for name, path in sorted(files.items()):
        status = path.stat()
        hashes[name] = read_sha256(path)
        size += status.st_size
        mode = "x" if status.st_mode & 0o100 else "-"
        whole.update(f"{name}\0{mode}\0{hashes[name]}\n".encode())
    return whole.hexdigest(), hashes, size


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
    digest, hashes, size = digest_of(files)
    if limit is not None and size > limit:
        raise RunError(_too_large(files, size, limit))
    name = f"{kind}-{digest[:16]}"
    part = Part(name, len(files), size, hashes)
    target = into / name
    if _is(target, digest):
        return part
    aside = into / f".{name}.{secrets.token_hex(4)}"
    try:
        for directory in sorted({(aside / relative).parent for relative in files}):
            directory.mkdir(parents=True, exist_ok=True)  # first, one by one: no two at once
        done = 0
        with ThreadPoolExecutor(COPIERS) as pool:
            copies = [
                pool.submit(_copy, path, aside / relative) for relative, path in files.items()
            ]
            for copied in as_completed(copies):
                copied.result()  # the first error stops the copy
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


def _copy(path: Path, copy: Path) -> None:
    shutil.copyfile(path, copy)
    if path.stat().st_mode & 0o100:
        copy.chmod(copy.stat().st_mode | 0o111)


def _is(target: Path, digest: str) -> bool:
    """Whether ``target`` is the part ``digest`` names, whole."""
    try:
        return bool(json.loads((target / MANIFEST).read_text(encoding="utf-8"))["sha256"] == digest)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def recorded(part: Path) -> dict[str, str]:
    """The SHA-256 of each file of the part in the directory ``part``, by its path there. Raises
    :class:`~k4opt.execution.RunError` if it is no part (gone, or never whole)."""
    try:
        manifest = json.loads((part / MANIFEST).read_text(encoding="utf-8"))
        files = manifest["files"]
        if manifest["schema"] != SCHEMA or not isinstance(files, dict):
            raise ValueError(manifest.get("schema"))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RunError(
            f"{part} is not the copy of the code a study was started with: {exc}"
        ) from None
    return {str(name): str(sha256) for name, sha256 in files.items()}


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
            by_top[top] = by_top.get(top, 0) + path.stat().st_size
    largest = sorted(by_top.items(), key=lambda each: -each[1])[:3]
    named = ", ".join(f"{name} ({size_ / 1024**2:.0f} MB)" for name, size_ in largest)
    return (
        f"the workspace holds {size / 1024**3:.1f} GB, more than the {limit / 1024**3:.0f} GB "
        f"k4opt copies for the batch system's machines (the largest: {named}); keep data outside "
        "the workspace, on a filesystem they see, and name it by its absolute path"
    )
