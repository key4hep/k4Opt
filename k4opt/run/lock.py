"""What a process holds while it works on a study: the lock of its directory, given back also when
the process is told to end."""

from __future__ import annotations

import contextlib
import json
import os
import signal
import socket
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import FrameType, TracebackType

from k4opt.execution import RunError
from k4opt.jsonio import publish

LOCK_NAME = ".lock"


class Lock:
    """``.lock`` in a study directory while a process works on the study.

    It is created exclusively, holds the host, process and start time of its owner and is
    removed when the owner ends. A lock that a killed process left behind is never taken over:
    the error says whose it is and which file to remove once nothing works on the study; removing
    it is a person's word that nothing does. Held, it is the authority over the candidates'
    directories (:class:`~k4opt.execution._attempts.Authority`): a run directory there that a
    process that no longer runs left owned is taken over, whatever machine it ran on, and the
    study's batch jobs that such a process left are removed before anything is submitted.
    """

    def __init__(self, directory: Path) -> None:
        self.path = directory / LOCK_NAME
        self._directory = directory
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
            raise RunError(_in_use(self.path)) from None
        except OSError as exc:
            raise RunError(f"cannot create {self.path}: {exc}") from exc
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


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # it runs, as another user
        return True
    return True


def alive(host: object, pid: object) -> bool | None:
    """Whether the process ``pid`` on ``host`` still runs; ``None`` where that cannot be told:
    on another machine, or by an id that is not one."""
    if host != socket.gethostname() or not isinstance(pid, int) or isinstance(pid, bool):
        return None
    return pid != os.getpid() and _running(pid)


def holder(path: Path) -> str:
    """Who the lock ``path`` names, and on this machine whether it still runs."""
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
    return who + state


def _in_use(path: Path) -> str:
    return (
        f"the study is in use: {path} names {holder(path)}. Once nothing works on the study any "
        f"more, remove {path} and start again (the batch jobs the study "
        "still has are then removed before any is submitted)"
    )


@contextlib.contextmanager
def terminate_as_interrupt() -> Iterator[None]:
    """SIGTERM (a batch system ending the job) and SIGHUP (a terminal or a connection that closed)
    stop what runs as Ctrl-C does, so that what it holds is given back (a study's lock, the jobs
    it submitted); in the main thread only, where signals are handled. A SIGHUP that whoever
    started this process has it ignore (``nohup``) stays ignored."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def interrupt(signum: int, frame: FrameType | None) -> None:
        if signum == signal.SIGHUP:  # the shell and the kernel may each send one: stopped once
            signal.signal(signum, signal.SIG_IGN)
        raise KeyboardInterrupt(f"signal {signum}")

    previous = {
        signum: signal.signal(signum, interrupt)
        for signum in (signal.SIGTERM, signal.SIGHUP)
        if signal.getsignal(signum) is not signal.SIG_IGN
    }
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
