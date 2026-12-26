"""Internal: the lock of a study directory, held while a process works on the study."""

from __future__ import annotations

import json
import os
import socket
from pathlib import Path
from types import TracebackType

from k4opt.jsonio import publish
from k4opt.optimization._study import LOCK_NAME, now
from k4opt.optimization.errors import OptimizationError


class Lock:
    """``.lock`` in a study directory while a process works on the study.

    It is created exclusively, holds the host, process and start time of its owner and is
    removed when the owner ends. A lock that a killed process left behind is never taken over:
    the error says whose it is and which file to remove once nothing works on the study; removing
    it is a person's word that nothing does. Held, it is the authority over the study's trial
    directories (:class:`~k4opt.execution._attempts.Authority`): a run directory there that a
    process that no longer runs left owned is taken over, whatever machine it ran on, and the
    study's batch jobs that such a process left are removed before anything is submitted.
    """

    def __init__(self, directory: Path, name: str = LOCK_NAME, subject: str | None = None) -> None:
        """The lock ``name`` in ``directory``; ``subject`` names what it keeps to one process
        where it is in use (``None``: the study, whose resume removes the jobs it left)."""
        self.path = directory / name
        self._directory = directory
        self._subject = subject
        self._held = False

    @property
    def directory(self) -> Path:
        return self._directory

    @property
    def held(self) -> bool:
        return self._held

    def acquire(self) -> None:
        owner = {"host": socket.gethostname(), "pid": os.getpid(), "started": now()}
        try:
            # whole, and exclusive across machines (O_EXCL is not, on AFS)
            publish(self.path, json.dumps(owner) + "\n")
        except FileExistsError:
            raise OptimizationError(_in_use(self.path, self._subject)) from None
        except OSError as exc:
            raise OptimizationError(f"cannot create {self.path}: {exc}") from exc
        self._held = True

    def release(self) -> None:
        if self._held:
            self._held = False
            self.path.unlink(missing_ok=True)

    def __enter__(self) -> Lock:
        self.acquire()
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.release()


def _running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # it runs, as another user
        return True
    return True


def _in_use(path: Path, subject: str | None = None) -> str:
    try:
        owner = json.loads(path.read_text(encoding="utf-8"))
        host, pid, started = owner["host"], owner["pid"], owner["started"]
    except (OSError, ValueError, KeyError, TypeError):
        who, state = "an unknown process (the file cannot be read)", ""
    else:
        who, state = f"process {pid} on {host}, since {started}", ""
        if host == socket.gethostname() and isinstance(pid, int) and not isinstance(pid, bool):
            if pid == os.getpid():  # opened twice here, or by one that is gone (a container's ids)
                state = ", which is also the id of this process"
            else:
                state = ", which is still running" if _running(pid) else ", which no longer runs"
    if subject is not None:
        return (
            f"{subject} is in use: {path} names {who}{state}. Once nothing works on it any "
            f"more, remove {path} and start again"
        )
    return (
        f"the study is in use: {path} names {who}{state}. Once nothing works on the study any "
        f"more, remove {path} and start again (a resume removes the batch jobs the study still "
        "has before it submits any)"
    )
