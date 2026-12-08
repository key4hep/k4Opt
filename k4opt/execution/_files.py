"""Internal: the files of a candidate, as its records identify them and its tasks watch them.

A file is identified by its size and SHA-256 (:func:`k4opt.hashing.file_identity`), hashed once
per version of it, and told apart from a rewritten one by its ``stat``
(:data:`k4opt.hashing.Stat`).

The files a task makes in its own directory are :class:`Made`: what the record says of each (an
:class:`~k4opt.evaluation.Artifact`, hashed once, when the task ends: an evaluator's artifact
and the output of a stage alike), and the file's ``stat`` when it was made. A file whose stat
changed is no longer what the record says (:meth:`Made.changed`), so the tasks that read it check it
before and after they run, and the candidate checks all of them at its end. The files of the
geometry, which the record identifies together by their fingerprint and every simulation of
every sample reads, are watched as one :class:`Tree`. :func:`artifacts` checks and hashes what
an evaluator returned.

A file a task made is named relative to its candidate's workspace (:func:`portable`), so that a
task description stays true wherever the workspace is; :func:`local` names it where the
workspace is on this machine.
"""

from __future__ import annotations

import os
import stat as modes
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from k4opt.errors import is_dir, is_io_failure, realpath
from k4opt.evaluation import (
    Artifact,
    EvaluationContractError,
    EvaluationFailed,
    EvaluationResult,
    FileUnread,
    ReaderUnavailable,
)
from k4opt.execution.errors import EnvironmentLossError, InfrastructureLossError
from k4opt.frozen import FrozenMap, Json
from k4opt.hashing import Stat, read_sha256, sha256_of

if TYPE_CHECKING:  # pragma: no cover - typing only
    from k4opt.problem.plan import TaskId


_NOT_THERE = (FileNotFoundError, NotADirectoryError)
"""What looking at a path raises when nothing is there: a file that went, which is what changed.
Any other :class:`OSError` is the filesystem failing to say, which says nothing about the file."""


def _stat(path: Path) -> Stat | None:
    """The :data:`~k4opt.hashing.Stat` of the file at ``path`` (links followed), ``None`` if
    nothing is there; raises :class:`OSError` if the filesystem cannot say
    (:func:`~k4opt.hashing.stat_of` would answer that nothing is there)."""
    try:
        status = os.stat(path)
    except _NOT_THERE:
        return None
    return (status.st_size, status.st_mtime_ns, status.st_ctime_ns, status.st_ino)


type Look = Literal["same", "gone", "changed"]
"""What one look at a file a task made says of it: ``gone`` is not ``changed``. Where a task
runs on another machine than the one that made the file, a file that machine does not see says
nothing of the file; one it sees with other bytes does."""


def _held(path: Path, now: Stat, sha256: str) -> Look:
    """Whether the file at ``path``, whose stat is ``now``, holds the bytes ``sha256`` names:
    what decides where the stats do not agree (they hold only where they were taken: another
    machine's view of a shared filesystem may give other times or another inode for the same
    bytes), or whether it went as it was read. Hashed once per version of the file. Raises
    :class:`OSError` if it cannot be read."""
    try:
        return "same" if sha256_of(path, now) == sha256 else "changed"
    except _NOT_THERE:
        return "gone"


def snapshot(path: Path) -> tuple[Stat, dict[str, Json]]:
    """The stat of the file at ``path`` and its :func:`file_identity` at that stat: one version
    of it, so that a later equal stat vouches for its hash. Raises :class:`OSError`: the
    filesystem's own if it cannot be read, one without an ``errno`` if nothing is there, or if
    it changes while it is hashed (a size and a hash of other versions)."""
    stat = _stat(path)
    if stat is None:
        raise OSError(f"{path} is no file")
    identity: dict[str, Json] = {"bytes": stat[0], "sha256": sha256_of(path, stat)}
    if _stat(path) != stat:
        raise OSError(f"{path} changed while it was hashed")
    return stat, identity


@dataclass(frozen=True, slots=True)
class Made:
    """A file a task made in its own directory: its ``artifact`` as the record names it, and its
    ``stat`` when it was made."""

    artifact: Artifact
    stat: Stat

    @classmethod
    def file(cls, task: TaskId, name: str, path: Path, *, hashed: bool) -> Made:
        """The file ``path`` that ``task`` made as ``name``, with its SHA-256 if ``hashed``;
        raises :class:`OSError`: a :class:`FileNotFoundError` if it is not there, one without
        an ``errno`` if it is no file or changes while it is hashed (its size and its hash would
        describe other versions of it), and the filesystem's own if it cannot be read."""
        status = os.stat(path)
        if not modes.S_ISREG(status.st_mode):
            raise OSError(f"{path} is no file")
        stat: Stat = (status.st_size, status.st_mtime_ns, status.st_ctime_ns, status.st_ino)
        sha256: str | None = None
        if hashed:
            stat, identity = snapshot(path)
            digest = identity["sha256"]
            assert isinstance(digest, str)
            sha256 = digest
        return cls(Artifact(f"{task.label}#{name}", path, stat[0], sha256), stat)

    def changed(self) -> bool:
        """Whether the file is no longer what the record says: it is gone, or its stat changed
        and it is not hashed, or hashed again it has other bytes. Equal stats are trusted.
        Raises :class:`OSError` if the filesystem cannot say: that is no change of the file."""
        return self.look() != "same"

    def look(self) -> Look:
        """The file as one look finds it: ``gone``, the ``same`` (an equal stat, or the same
        bytes hashed again), or ``changed``. Raises :class:`OSError` if the filesystem cannot
        say."""
        now = _stat(self.artifact.path)
        if now is None:
            return "gone"
        if now == self.stat:
            return "same"
        if self.artifact.sha256 is None:
            return "changed"
        return _held(self.artifact.path, now, self.artifact.sha256)


def _tree_stats(root: Path) -> dict[str, Stat]:
    """The stat of every file below the directory ``root``, by its path relative to it (none
    for a directory that is not there). Raises :class:`OSError` if a directory of it cannot be
    listed, or a file not looked at: a file left out would read as one that went."""

    def refuse(error: OSError) -> None:
        if not isinstance(error, _NOT_THERE):
            raise error

    stats: dict[str, Stat] = {}
    for directory, _, names in os.walk(root, onerror=refuse):
        for name in names:
            path = Path(directory, name)
            stat = _stat(path)  # none for a link to nothing
            if stat is not None and not is_dir(path):
                stats[path.relative_to(root).as_posix()] = stat
    return dict(sorted(stats.items()))


@dataclass(frozen=True, slots=True)
class Tree:
    """Every file below ``root``, a directory a task made, by its path relative to ``root``, with
    its stat when the task was done: a tree the record identifies as a whole (the geometry, by
    its fingerprint), so any file in it that changes, goes or is added changes it. ``hashes``
    holds the SHA-256 of each file then (``None`` for a tree that was not hashed): a file whose
    stat is another is still the same if it holds the same bytes, as :meth:`Made.changed` has it,
    so that a machine which sees the directory with other times or inodes reads the same tree."""

    root: Path
    stats: Mapping[str, Stat]
    hashes: Mapping[str, str] | None = None

    @classmethod
    def of(cls, root: Path) -> Tree:
        """The tree below ``root`` as it is now, each file hashed once. Raises :class:`OSError`
        if a file of it cannot be read."""
        stats = _tree_stats(root)
        hashes = {name: sha256_of(root / name, stat) for name, stat in stats.items()}
        return cls(root, FrozenMap(stats), FrozenMap(hashes))

    def changed(self) -> list[str]:
        """The files of the tree, by relative path, that are not as they were: gone, added, or
        with another stat and, hashed again, other bytes (any other stat, for a tree that was
        not hashed). Raises :class:`OSError` if the filesystem cannot say."""
        return list(self.looks())

    def looks(self) -> dict[str, Look]:
        """The files of the tree that are not as they were, by relative path, each as one look
        finds it: ``gone``, or ``changed`` (added, or with another stat and, hashed again, other
        bytes). Raises :class:`OSError` if the filesystem cannot say."""
        now = _tree_stats(self.root)
        hashes = self.hashes or {}
        found: dict[str, Look] = {}
        for name in dict.fromkeys([*self.stats, *now]):
            then, held, sha256 = self.stats.get(name), now.get(name), hashes.get(name)
            if then == held:
                continue
            if held is None:
                found[name] = "gone"
            elif then is None or sha256 is None:
                found[name] = "changed"
            else:
                look = _held(self.root / name, held, sha256)
                if look != "same":
                    found[name] = look
        return found


@dataclass(frozen=True, slots=True)
class Observed:
    """What the coordinator watches of the files one task made, until its candidate ends: each
    file with its stat where it was made (``made``, by name) and the geometry it made
    (``tree``). As machine-specific as the stats it holds, so never part of a record."""

    made: Mapping[str, Made] = field(default_factory=lambda: FrozenMap({}))
    tree: Tree | None = None


NOTHING = Observed()
"""What is watched of a task that made no file, or never ran."""


def changed_files(observed: Mapping[TaskId, Observed]) -> list[str]:
    """The files the tasks ``observed`` made that changed since, or went: the reference of each,
    or for a tree its path below the task (``geometry/compact/ECalBarrel.xml``)."""
    return list(file_looks(observed))


def file_looks(observed: Mapping[TaskId, Observed]) -> dict[str, Look]:
    """The files the tasks ``observed`` made that are not as they were, named as
    :func:`changed_files` names them, each as one look finds it: ``gone`` or ``changed``. Raises
    :class:`OSError` if the filesystem cannot say."""
    found: dict[str, Look] = {}
    for task, watched in observed.items():
        if watched.tree is not None:
            found |= {f"{task.label}/{name}": look for name, look in watched.tree.looks().items()}
        for made in watched.made.values():
            look = made.look()
            if look != "same":
                found[made.artifact.ref] = look
    return found


GONE_LOOKS = (0.0, 0.1, 0.5, 2.0)
"""How long before each look at the files a candidate's tasks made, while one of them is not
there, in seconds: a file another machine made may not be seen at once where its record is
written."""


def settled_looks(observed: Mapping[TaskId, Observed]) -> dict[str, Look]:
    """As :func:`file_looks`, looked at again (:data:`GONE_LOOKS`) while a file is ``gone`` and
    none ``changed``: a file that changed did, wherever it is looked at, and one that is not
    there may only not be seen yet."""
    found: dict[str, Look] = {}
    for pause in GONE_LOOKS:
        time.sleep(pause)
        found = file_looks(observed)
        if "gone" not in found.values() or "changed" in found.values():
            break
    return found


def portable(path: Path, root: Path | None) -> Path:
    """``path`` relative to the workspace ``root`` if it lies in it, else absolute. It lies in it
    as written (lexically), or where its links lead: an artifact is named by its resolved path,
    and the workspace may be below a symlinked directory (``/eos/user/...`` through a link in
    one's home)."""
    absolute = Path(os.path.abspath(path))
    if root is None:
        return absolute
    try:
        return absolute.relative_to(Path(os.path.abspath(root)))
    except ValueError:
        pass
    try:
        # a filesystem that cannot say where a link leads raises: never an absolute path for one
        return Path(realpath(path)).relative_to(realpath(root))
    except ValueError:
        return absolute


def local(path: Path, root: Path | None) -> Path:
    """The file ``path`` names in the workspace whose directory is ``root`` here."""
    if path.is_absolute():
        return path
    assert root is not None  # only a workspace's files are named relative to it
    return root / path


def portable_artifact(artifact: Artifact, root: Path | None) -> Artifact:
    return replace(artifact, path=portable(artifact.path, root))


def local_artifact(artifact: Artifact, root: Path | None) -> Artifact:
    return replace(artifact, path=local(artifact.path, root))


def artifacts(task: TaskId, result: EvaluationResult, workdir: Path | None) -> dict[str, Made]:
    """The artifacts of the result of the evaluation ``task``, each hashed once, now.

    Each must be a file in the evaluation's own directory ``workdir``, its links resolved (which
    names it may return is the problem's to say, :func:`~k4opt.problem.contract.check_result`).
    Raises :class:`EvaluationContractError`.
    """
    where = f"evaluator {task.label!r}"
    made: dict[str, Made] = {}
    for name, path in result.artifacts.items():
        if workdir is None:
            raise EvaluationContractError(
                f"{where}: artifact {name!r}: the evaluation has no directory of its own to "
                "write it in"
            )
        try:
            # where it leads, strictly: a link that leads nowhere is no file it made, and a
            # filesystem that fails to say where it leads fails k4opt's work after the evaluator
            # returned, as reading the file would (resolved leniently, the failure said nothing)
            own, resolved = workdir.resolve(strict=True), path.resolve(strict=True)
            if resolved == own or not resolved.is_relative_to(own):
                raise EvaluationContractError(
                    f"{where}: artifact {name!r} ({path}) is not in its own directory "
                    f"{workdir}; write it in request.workdir"
                )
            made[name] = Made.file(task, name, resolved, hashed=True)
        except OSError as exc:
            if exc.errno is not None and is_io_failure(exc):
                # there, and not read: the filesystem's failure, after the evaluator returned
                raise InfrastructureLossError(
                    f"{where}: artifact {name!r} ({path}) cannot be read: {exc.strerror or exc}"
                ) from None
            raise EvaluationContractError(
                f"{where}: artifact {name!r} ({path}) is no file it can read: {exc}"
            ) from None
    return made


def inspected[T](
    path: Path, read: Callable[[Path], T], sha256: str | None = None, given: bool = False
) -> T:
    """What k4opt's own look into the EDM4hep file ``path`` gives (``read``: its events counted,
    its collections listed), before any evaluator is called.

    A reader that fails (:class:`~k4opt.evaluation.EvaluationFailed`) says the file is unusable
    only if neither the machine nor its software failed: a reader that cannot be loaded here
    (:class:`~k4opt.evaluation.ReaderUnavailable`) is an
    :class:`~k4opt.execution.errors.EnvironmentLossError`, and one the filesystem failed (what it
    raised from is an :class:`OSError` of the filesystem's) an
    :class:`~k4opt.execution.errors.InfrastructureLossError`, at either look. A reader that fails
    otherwise (a C++ exception, which says no more) has the file read whole, as bytes: where the
    filesystem cannot give them, or gives other bytes than ``sha256`` (those its task made), the
    filesystem failed; where it does, the file is looked into once more, classified alike, and a
    reader that fails again says the file is unusable. A file that is not there is its stage's,
    as ever."""
    known = sha256 is not None or given  # a task made it, or it was given to read
    try:
        return read(path)
    except EvaluationFailed as failed:
        _unless_lost(path, failed, known)
        try:
            held = read_sha256(path)
        except _NOT_THERE:
            # a task made it, or it was given to read (``given``): gone since, which is no
            # verdict, whether or not it is seen again a moment later
            if known:
                raise InfrastructureLossError(f"{path} is not there where it is read") from None
            raise failed from None
        except OSError as exc:
            raise InfrastructureLossError(f"{path} cannot be read: {exc.strerror or exc}") from None
        if sha256 is not None and held != sha256:
            raise InfrastructureLossError(
                f"{path} reads as other bytes than its task made (SHA-256 {held[:12]}…, not "
                f"{sha256[:12]}…)"
            ) from None
    try:
        return read(path)
    except EvaluationFailed as failed:
        _unless_lost(path, failed, known)
        raise


def unless_read_lost(error: BaseException, where: str, made_as: Mapping[Path, str | None]) -> None:
    """Raise the loss that ``error``, a verdict an evaluator's ``evaluate()`` ended with (an
    :class:`~k4opt.evaluation.EvaluationFailed` or an
    :class:`~k4opt.evaluation.EvaluationInvalid`), stands for where k4opt's EDM4hep reader, which
    the evaluator read with, failed it: the verdict itself, or what it was raised from or while
    handling (an evaluator that caught the reader's error and raised its own).

    A reader that cannot be loaded here (:class:`~k4opt.evaluation.ReaderUnavailable`) is an
    :class:`~k4opt.execution.errors.EnvironmentLossError`. A file the reader could not read
    (:class:`~k4opt.evaluation.FileUnread`) is asked of the filesystem, as k4opt's own look
    (:func:`inspected`) is: where what the reader raised from is the filesystem's
    :class:`OSError`, the file's bytes cannot be read now, or they are other bytes than its task
    made (``made_as``: every file the evaluation was given to read, by its path, with the
    SHA-256 of each a task made; a directory it was given stands for the files below it), or a
    file it was given is not there, the filesystem failed
    the reader, an :class:`~k4opt.execution.errors.InfrastructureLossError`. Where the bytes are
    those its task made, the reader's failure is the file's, and the verdict stands: so does one
    an evaluator reached otherwise. ``where`` says whose evaluation it was."""
    for link in _chain(error):
        if isinstance(link, ReaderUnavailable):
            raise EnvironmentLossError(f"{where}: {link}") from None
        if not isinstance(link, FileUnread) or link.path is None:
            continue
        path = link.path
        cause = link.__cause__
        if isinstance(cause, OSError) and is_io_failure(cause):
            raise InfrastructureLossError(
                f"{where}: {path} cannot be read: {cause.strerror or cause}"
            ) from None
        given = path in made_as or any(parent in made_as for parent in path.parents)
        if given and isinstance(cause, _NOT_THERE):
            # the reader itself found none: there before it ran, so gone where it read, even
            # if it is seen again now
            raise InfrastructureLossError(
                f"{where}: {path} is not there where it was read"
            ) from None
        try:
            held = read_sha256(path)
        except _NOT_THERE:
            if not given:
                return  # a file of the evaluator's own choosing: its verdict is its own
            # a file it was given went as it was read (where it ran, at least): the reader's
            # failure is no verdict, whether or not the file is seen again afterwards
            raise InfrastructureLossError(
                f"{where}: {path} is not there where it was read"
            ) from None
        except OSError as exc:
            raise InfrastructureLossError(
                f"{where}: {path} cannot be read: {exc.strerror or exc}"
            ) from None
        sha256 = made_as.get(path)
        if sha256 is not None and held != sha256:
            raise InfrastructureLossError(
                f"{where}: {path} reads as other bytes than its task made (SHA-256 "
                f"{held[:12]}…, not {sha256[:12]}…)"
            ) from None
        return


def _chain(error: BaseException) -> list[BaseException]:
    """``error`` and what it was raised from or while handling, in turn, each once."""
    found: list[BaseException] = []
    pending: list[BaseException | None] = [error]
    while pending:
        link = pending.pop(0)
        if link is None or any(link is seen for seen in found) or len(found) >= _CHAIN:
            continue
        found.append(link)
        pending += [link.__cause__, link.__context__]
    return found


_CHAIN = 32  # links of an exception's chain looked at: far more than any evaluator makes


def _unless_lost(path: Path, failed: EvaluationFailed, known: bool) -> None:
    """Raise the loss that ``failed``, raised by a reader of ``path``, stands for, if it stands
    for one: the reader cannot be loaded here, the filesystem failed it, or it found none of a
    file ``known`` to be there (a task made it, or it was given to read)."""
    if isinstance(failed, ReaderUnavailable):
        raise EnvironmentLossError(f"{path.name} cannot be looked into here: {failed}") from None
    cause = failed.__cause__
    if isinstance(cause, OSError) and is_io_failure(cause):
        raise InfrastructureLossError(f"{path} cannot be read: {cause.strerror or cause}") from None
    if known and isinstance(cause, _NOT_THERE):
        raise InfrastructureLossError(f"{path} is not there where it is read") from None
