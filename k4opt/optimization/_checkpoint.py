"""Internal: the state a strategy keeps of its own, as a study commits and restores it.

A strategy that keeps a state its ledger's events cannot make again (a random number generator,
a model it adapts as it proposes, what an agent remembers) says so by having ``checkpoint`` and
``restore`` (:class:`~k4opt.optimization._proposal.Checkpointing`; :func:`capable`). The study
commits that state through its ledger (:mod:`._ledger`): the state the strategy had when it
decided, with each decision, and the state it has once it took what it was told, by a ``state``
event. Each state is a file of its own, written and synced before the event that names it by its
SHA-256 (:class:`StateFiles`), so that an event never names a state that is not on disk; a file
no event names was never committed, and is removed.

The files are the study's private copy of what the strategy chose to keep: in ``strategy/`` of
the study directory (:data:`DIRECTORY`, reserved for k4opt), readable by their owner alone, named
by their SHA-256, each ``{"schema": ..., "state": ...}`` as compact JSON. Only the one committed
last is kept, and only a resume reads it: reading a study back, its JSON form and a publication
never do.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from k4opt.credentials import suspected
from k4opt.frozen import freeze, thaw
from k4opt.jsonio import replace, sync_directory
from k4opt.optimization._ledger import Ledger
from k4opt.optimization.errors import OptimizationError
from k4opt.usercode import raised

DIRECTORY = "strategy"
"""Where a study keeps the state its strategy committed, relative to the study directory."""

SCHEMA = "k4opt.strategy-state/1"

LIMIT = 16 * 1024 * 1024
"""The most bytes of JSON a strategy's state may take: what it needs to go on, not a log."""

_OURS = re.compile(r"[0-9a-f]{64}\.json|\.[0-9a-f]{64}\.json\.[0-9a-f]{16}\.tmp")
"""What k4opt writes in :data:`DIRECTORY`: a state named by its SHA-256, and the hidden copy
:func:`~k4opt.jsonio.replace` stages it in."""

METHODS = ("checkpoint", "restore")
"""What a strategy that keeps a state of its own has, both."""

_NOTHING = object()


def capable(strategy: object) -> bool:
    """Whether ``strategy`` (a class or one made of it) keeps a state of its own: it has both
    ``checkpoint`` and ``restore``. Raises :class:`OptimizationError` for one that has one of
    them alone, or one that is no method."""
    found = [
        name for name in METHODS if inspect.getattr_static(strategy, name, _NOTHING) is not _NOTHING
    ]
    if not found:
        return False
    broken = [name for name in METHODS if not callable(getattr(strategy, name, None))]
    if broken:
        named = strategy.__name__ if isinstance(strategy, type) else type(strategy).__name__
        raise OptimizationError(
            f"strategy {named} has {' and '.join(f'{n}()' for n in found)} but no "
            f"{' and '.join(f'{n}()' for n in broken)} method: a strategy that keeps a state of "
            "its own has both checkpoint() and restore()"
        )
    return True


def encode(strategy: Any) -> tuple[bytes, str]:
    """The state ``strategy`` keeps (``checkpoint()``) as the bytes of its file, and their
    SHA-256. Raises :class:`OptimizationError` if it cannot be had, or is no plain JSON, takes
    more than :data:`LIMIT` bytes, or looks like it holds a credential."""
    try:
        state = strategy.checkpoint()
    except Exception as exc:
        raise OptimizationError(
            f"the strategy could not checkpoint its state: {raised(exc, type(strategy))}"
        ) from exc
    plain = freeze(state, "its state", OptimizationError)
    try:
        data = json.dumps(
            {"schema": SCHEMA, "state": thaw(plain)}, separators=(",", ":"), allow_nan=False
        ).encode()
    except (ValueError, TypeError, RecursionError) as exc:  # an integer of too many digits
        raise OptimizationError(f"the strategy's state cannot be written as JSON: {exc}") from exc
    if len(data) > LIMIT:
        raise OptimizationError(
            f"the strategy's state takes {len(data)} bytes of JSON, more than a study keeps of it "
            f"({LIMIT}); keep what it needs to go on, and anything larger in files of its own"
        )
    for where, line, what, _ in suspected(plain):
        raise OptimizationError(
            f"the strategy's state at {where or 'its top'} (line {line}) looks like it holds "
            f"{what}, which a study keeps nowhere; let the strategy read it where it runs"
        )
    return data, hashlib.sha256(data).hexdigest()


class StateFiles:
    """The state files of the study in ``study``: written before an event names them, read on a
    resume, and removed once no event that counts names them. ``warn`` says once that one could
    not be removed."""

    def __init__(self, study: Path, warn: Callable[[str], None]) -> None:
        self.study = study
        self.directory = study / DIRECTORY
        self._warn = warn
        self._said = False
        self._durable = False  # whether this session made the directory's own entry durable

    def path(self, sha256: str) -> Path:
        return self.directory / f"{sha256}.json"

    def write(self, data: bytes, sha256: str) -> None:
        """Write the state whose bytes are ``data`` and make it durable, before an event names
        it: its directory (readable by its owner alone) and that directory's entry in the study,
        the first time a session writes (a session before may have been killed between making
        the directory and syncing its entry), then the file (staged, synced, renamed) and its
        entry. Raises :class:`OptimizationError` if any of it may not be durable (a full disk,
        an I/O error): no event may then name the state, and the state committed before stays."""
        try:
            if not self._durable:
                self.directory.mkdir(mode=0o700, exist_ok=True)
                sync_directory(self.study)
                self._durable = True
            replace(self.path(sha256), data, private=True)
            sync_directory(self.directory)
        except OSError as exc:
            raise OptimizationError(
                f"cannot keep the strategy's state in {self.directory}: {exc.strerror or exc}"
            ) from exc

    def read(self, sha256: str) -> Any:
        """The state committed as ``sha256``, as plain JSON. Raises :class:`OptimizationError` if
        its file is gone, holds other bytes, or is no state file: the strategy cannot be made as
        it was, and is not made otherwise."""
        path = self.path(sha256)
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            raise OptimizationError(
                f"the state the study's strategy committed last is gone: {path} does not exist; "
                "it cannot be made from the ledger alone, so the study cannot go on without it"
            ) from None
        except OSError as exc:
            raise OptimizationError(f"cannot read {path}: {exc.strerror or exc}") from None
        if hashlib.sha256(data).hexdigest() != sha256:
            raise OptimizationError(
                f"{path} does not hold the state the study's strategy committed (other bytes "
                "than its SHA-256); the study cannot go on without it"
            )
        try:
            held = json.loads(data)
        except ValueError as exc:
            raise OptimizationError(f"{path} is not JSON: {exc}") from None
        if not isinstance(held, dict) or set(held) != {"schema", "state"}:
            raise OptimizationError(f"{path} is no state file of a strategy")
        if held["schema"] != SCHEMA:
            raise OptimizationError(f"{path} is a {held['schema']!r}, not a {SCHEMA}")
        return held["state"]

    def remove(self, sha256: str) -> None:
        """Remove the state ``sha256``, which no event that counts names any more."""
        self._unlink(self.path(sha256))

    def prune(self, keep: str | None) -> None:
        """Remove the files k4opt wrote in the directory but the state ``keep`` (the one
        committed last): states a killed process wrote but committed nothing with, or that it
        committed before, and the staged copies of an interrupted write. A file of any other
        name is left as it is: the directory is k4opt's, but what it does not know it does not
        delete."""
        try:
            names = os.listdir(self.directory)
        except FileNotFoundError:
            return
        except OSError as exc:
            self._say(self.directory, exc)
            return
        for name in names:
            if _OURS.fullmatch(name) and name != f"{keep}.json":
                self._unlink(self.directory / name)

    def _unlink(self, path: Path) -> None:
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            self._say(path, exc)

    def _say(self, path: Path, exc: OSError) -> None:
        if not self._said:
            self._said = True
            self._warn(
                f"cannot remove {path} ({exc.strerror or exc}), a state the strategy no longer "
                "needs; the next session removes it"
            )


def restored(
    strategy: Any, ledger: Ledger, study: Path, warn: Callable[[str], None]
) -> tuple[StateFiles | None, int]:
    """Give ``strategy``, just made, the state the study committed last in ``ledger``, if it
    keeps one: its state files (``None`` for a strategy that keeps none) and the ``seq`` of the
    first event it is still to be told of (:func:`~._trials.replay`). Raises
    :class:`OptimizationError`, before anything is written, for a strategy that keeps a state
    when the ledger says it keeps none or the other way round, a committed state that is gone or
    changed, or one it cannot take."""
    keeps = capable(strategy)
    if keeps != ledger.states:
        said = "keeps a state of its own" if ledger.states else "keeps no state of its own"
        has = "has" if keeps else "has no"
        raise OptimizationError(
            f"the study's ledger says its strategy {said}, but the strategy given {has} "
            "checkpoint() and restore(); a study goes on with the strategy it was made with"
        )
    if not keeps:
        return None, 0
    files = StateFiles(study, warn)
    if ledger.committed is None:  # it decided nothing yet: made as it is, it is as it was
        return files, 0
    seq, sha256 = ledger.committed
    state = files.read(sha256)
    try:
        strategy.restore(state)
    except Exception as exc:
        raise OptimizationError(
            f"the strategy could not restore the state it committed ({sha256[:12]}...): "
            f"{raised(exc, type(strategy))}"
        ) from exc
    return files, seq
