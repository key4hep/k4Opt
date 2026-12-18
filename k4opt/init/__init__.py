"""Start a workspace of one's own: a small, complete study to change (``k4opt init``).

:func:`create_workspace` writes the files of :data:`FILES` from the package's ``template/``, and
the marker of the workspace's root. It needs no Key4hep and no network. The files are written for
somebody's first study: they run as they are, and show next steps as code behind a ``#``, which
the unit tests remove to check that each works. The evaluator is stored as ``.py.txt``, since it is
the user's code, not k4opt's (whose ``.py`` files are its identity,
:func:`k4opt.revision.code_fingerprint`).
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Mapping
from importlib.resources import files
from itertools import takewhile
from pathlib import Path

from k4opt.errors import K4OptError, exists, is_dir, make_dirs, realpath
from k4opt.jsonio import publish
from k4opt.workspace import ROOT_MARKER

__all__ = ["FILES", "InitError", "create_workspace"]

FILES: Mapping[str, str] = {
    "problems/example.yaml": "problem.yaml",
    "studies/example.yaml": "study.yaml",
    "evaluators/example.py": "evaluator.py.txt",
}
"""The files of a new workspace, by their path in it, and the template of each."""

GITIGNORE = """\
# what k4opt writes
/runs/

# Python
__pycache__/
*.py[cod]
"""


class InitError(K4OptError):
    """A workspace cannot be made where it was asked for."""


def create_workspace(directory: Path) -> Path:
    """Make ``directory`` (new, or with files of other names) a workspace that holds one study,
    and return where it really is (links and ``..`` resolved).

    Nothing that exists is replaced; a ``.gitignore`` is kept as it is. Raises
    :class:`InitError` before anything is written for what is in the way, and for a write that
    fails, after which what was written is removed again."""
    written: list[Path] = []
    made: list[Path] = []
    try:
        # one path for what is checked, written and removed: ``new/../w`` leads elsewhere once
        # ``new`` is made
        root = Path(realpath(directory))
        _check(directory, root)
        template = files("k4opt.init") / "template"
        contents = {name: (template / source).read_bytes() for name, source in FILES.items()}
        if not exists(root / ".gitignore", follow=False):
            contents[".gitignore"] = GITIGNORE.encode()
        contents[ROOT_MARKER] = b""  # last: the directory is a workspace once it is complete
        for name, content in contents.items():
            path = root / name
            above = (path.parent, *path.parent.parents)
            made += reversed(list(takewhile(lambda p: not exists(p), above)))
            make_dirs(path.parent)
            publish(path, content)
            written.append(path)
        return root
    except BaseException as exc:
        # only what this call made, and no directory that holds anything else by now
        for path in reversed(written):
            with contextlib.suppress(OSError):
                path.unlink()
        for path in reversed(made):
            with contextlib.suppress(OSError):
                path.rmdir()
        if isinstance(exc, OSError):
            raise InitError(
                f"{_named(directory)}: the workspace cannot be created: {exc.strerror or exc}"
            ) from exc
        raise


def _check(directory: Path, root: Path) -> None:
    """Raise :class:`InitError` for anything in the way of a workspace in ``directory``, which is
    ``root`` with its links followed."""
    for given in (directory, root):  # as given: a link that leads nowhere is not one to follow
        for path in (given, *given.parents):
            if exists(path, follow=False):
                if not is_dir(path):
                    raise InitError(f"{path} is not a directory")
                break
    if exists(root / ROOT_MARKER, follow=False):
        raise InitError(
            f"{_named(directory)} is already a k4opt workspace (it has a {ROOT_MARKER})\n"
            "Add your study to it, or start a workspace in another directory."
        )
    for name in sorted({os.path.dirname(name) for name in FILES}):
        path, shown = root / name, (directory if exists(directory) else root) / name
        # a workspace reads no configuration through a link out of it (k4opt.workspace)
        if path.is_symlink():
            raise InitError(f"{shown} is a link; a workspace needs a directory of its own there")
        if exists(path) and not is_dir(path):
            raise InitError(f"{shown} is a file; a workspace needs a directory there")
        # its files would belong to that workspace, not to this one
        if exists(path / ROOT_MARKER, follow=False):
            raise InitError(
                f"{shown} is a workspace of its own (it has a {ROOT_MARKER})\n"
                "Start the workspace in another directory."
            )
    taken = [name for name in FILES if exists(root / name, follow=False)]
    if taken:
        raise InitError(
            f"{_named(directory)} already has {', '.join(taken)}, which would not be replaced\n"
            "Start the workspace in another directory."
        )


def _named(directory: Path) -> str:
    return "this directory" if directory == Path() else str(directory)
