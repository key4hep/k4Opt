"""The workspace a configuration file belongs to: the root its local references are relative to.

A workspace is a directory whose files reference one another by paths relative to it, from any
of its subdirectories: ``evaluators/pfo_pi0.py``, never ``../evaluators/pfo_pi0.py``. Its root is
marked by an empty file :data:`ROOT_MARKER`; :func:`find_root` finds it from an entry file (a
problem or a study), once per load, and everything that file references is then resolved
against that one root. A file without a marker above it is a workspace of its own directory, so a
problem, a study and an evaluator side by side need no marker at all.

Local references (:func:`check_reference`) are relative and have no ``..`` component; data that
lies elsewhere (a stage's input file, a reconstruction's directory) may also be absolute, or start
with ``~`` or an environment variable, as the problem component documents. Every configuration
file read under a root must belong to it (:func:`check_belongs`): a symlink to a fragment or code
of another workspace is refused, since its references were written for another root. The root is
not a sandbox: data may lie anywhere. Neither the root's location nor its marker is part of any
identity.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from k4opt.errors import ConfigError

ROOT_MARKER = ".k4opt-root"
"""The empty file that marks the root of a workspace."""


_COPIES: dict[str, str] = {}


def copied(copy: Path, origin: Path) -> None:
    """Say that this process reads the directory ``origin`` (a workspace, a local build) from
    ``copy``."""
    _COPIES[str(copy)] = _COPIES[os.path.realpath(copy)] = str(origin)


def as_given(text: str) -> str:
    """``text``, a message for a person, with the files of a workspace named where the person has
    them, not in the copy they were read from; one the copy lacks is said to be ignored by git."""
    # the longest first: one may end with another (/private/tmp/x, which /tmp/x is on macOS)
    for copy, origin in sorted(_COPIES.items(), key=lambda each: -len(each[0])):
        after = [part.split("\n", 1)[0] for part in text.split(f"{copy}/")[1:]]
        ignored = sorted({path for said in after if (path := _left_out(said, copy, origin))})
        text = text.replace(copy, origin)
        if ignored:
            verb = "is" if len(ignored) == 1 else "are"
            text += (
                f"\n{', '.join(ignored)} {verb} left out of the study's copy "
                "(git ignores it, or its name is one of credentials). Name it by its absolute "
                "path, or stop ignoring it"
            )
    return text


def _left_out(said: str, copy: str, origin: str) -> str | None:
    """The path a line goes on with, ``said`` after the directory ``copy``, if it is one of
    ``origin`` that the copy lacks: the longest there is, since a path may hold a space."""
    ends = [found.start() for found in re.finditer(r"[\s:;,'\").]|$", said)]
    for end in reversed(ends):
        path = said[:end]
        if os.path.exists(os.path.join(origin, path)):
            return None if not path or os.path.lexists(os.path.join(copy, path)) else path
    return None


class WorkspaceError(ConfigError):
    """A file belongs to no workspace it is read in, or two files that must share a root do not."""


def find_root(entry: str | os.PathLike[str]) -> Path:
    """The root of the workspace of the entry file ``entry`` (a problem or a study): the nearest
    directory above its real location (symlinks resolved) that holds :data:`ROOT_MARKER`, or its
    real directory if none does. Neither the working directory nor the environment plays a
    part."""
    real = Path(os.path.realpath(Path(entry).expanduser()))
    for directory in real.parents:
        if (directory / ROOT_MARKER).exists():
            return directory
    return real.parent


def check_reference(value: str, *, external: bool) -> str | None:
    """Why ``value`` is no reference this place may hold, ``None`` if it is one: a path relative to
    the workspace root without a ``..`` component, or, if ``external`` (data), also an absolute
    path or one that starts with ``~`` or ``$`` (an environment variable)."""
    if not value:
        return "is empty"
    if value.startswith(("/", "~", "$")):
        if external:
            return None
        return (
            "must be a path relative to the workspace root (the directory of the file, or the "
            f"one marked by {ROOT_MARKER}); an absolute path, ~ or $VARIABLE is not one here"
        )
    if ".." in value.replace("\\", "/").split("/"):
        return (
            "must not go up with '..': paths are relative to the workspace root, so write the "
            f"path from there (and mark a common root with an empty {ROOT_MARKER} if needed)"
        )
    return None


def check_belongs(root: Path, path: Path, what: str) -> None:
    """Raise :class:`WorkspaceError` unless the configuration file ``path`` belongs to the
    workspace of ``root``: by its real path below the real root, with no other root marked in
    between. ``what`` names it in the message."""
    real, base = Path(os.path.realpath(path)), Path(os.path.realpath(root))
    if not real.is_relative_to(base):
        raise WorkspaceError(
            f"{what}: {path} is {real}, outside the workspace {base}; a configuration file is "
            "read only in the workspace it belongs to (reference an external problem by its "
            "absolute path instead)"
        )
    for directory in real.parents:
        if directory == base:
            break
        if (directory / ROOT_MARKER).exists():
            raise WorkspaceError(
                f"{what}: {path} belongs to the workspace {directory} (its {ROOT_MARKER}), not to "
                f"{base}; its references were written for that root"
            )


def same_root(study_root: Path, problem: Path, reference: str) -> Path:
    """The root of the problem file ``problem`` a study of ``study_root`` references by the
    relative path ``reference``: it must be the study's own, so that the problem means the same
    loaded alone and through the study. Raises :class:`WorkspaceError` with what to do."""
    own = find_root(problem)
    if Path(os.path.realpath(own)) != Path(os.path.realpath(study_root)):
        raise WorkspaceError(
            f"problem: {reference}: the problem's workspace is {own}, the study's {study_root}; "
            f"put an empty {ROOT_MARKER} in the directory that holds both, or reference a "
            "problem of another workspace by its absolute path"
        )
    return own
