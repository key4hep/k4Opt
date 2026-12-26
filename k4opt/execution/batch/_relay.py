"""Internal: the commands of a batch system, run on the machine that started a k4opt in a
container, for that k4opt.

A container brings the software of a study, not the batch system of the machine it runs on: its
commands (``sbatch``), configuration and authentication stay outside. A k4opt that enters a
container (:mod:`k4opt.execution._entry`) therefore stays outside as the parent of the one it
starts there, and runs for it, on request, the commands of the batch system: the *relay*. They
are the same commands, found, given their environment and run as they are on the machine itself
(:func:`k4opt.execution.batch.slurm.answer`); what the k4opt in the container reads of their
answers, it reads as it would read them there.

The two talk over a connected pair of sockets, whose one end the k4opt in the container inherits,
named by :data:`RELAY` (its descriptor): one request at a time, each a line of JSON with an
``id``, answered by a line with the same ``id``. A request names a client (``slurm``) and what it
is asked; nothing in it is an environment, a program to run or shell text. A request that is not
answered in time, or a relay that is gone, is a :class:`~k4opt.execution.batch.SchedulerError`,
as a command that does not answer is: a submission so cut off is uncertain, as any is
(:mod:`k4opt.execution.batch._backend`), never made again. The answer to a request that was no
longer waited for is taken, and dropped, before the next request is made.
"""

from __future__ import annotations

import contextlib
import json
import os
import select
import signal
import socket
import stat
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any

from k4opt.execution.batch import NotSubmittedError, SchedulerError

RELAY = "K4OPT_RELAY"
"""The environment variable that names the descriptor of a k4opt's end of its relay, if it has
one: never compared, never given to a task or a job (:func:`claim`)."""

MARGIN = 30.0
"""How much longer than its command may take a request is waited for, in seconds: what the
machine of the relay needs on top (a busy login node)."""

MAX_LINE = 64 * 1024**2
"""The most a line of the relay may hold, in bytes: an answer of up to 16 MiB of output and
16 MiB of errors, escaped."""

type Handler = Callable[[Mapping[str, Any]], dict[str, Any]]


class Relay:
    """The end of a relay in a container: :meth:`ask` the machine outside to run a command."""

    def __init__(self, connection: socket.socket) -> None:
        self._connection = connection
        self._lock = threading.Lock()
        self._next = 0
        self._due: int | None = None  # the request made last, until its answer came
        self._buffer = b""
        self._broken: str | None = None

    def ask(self, client: str, request: Mapping[str, Any], timeout: float) -> dict[str, Any]:
        """The answer of the relay's machine to ``request`` of ``client``, given within
        ``timeout`` seconds and :data:`MARGIN`; :class:`SchedulerError` if it says it failed, gives
        none, or the relay is gone; :class:`NotSubmittedError` if ``request`` was not even made, as
        the answer to the one before is still due."""
        with self._lock:
            if self._broken is not None:
                raise SchedulerError(self._broken)
            deadline = time.monotonic() + timeout + MARGIN
            self._next = number = self._next + 1
            try:
                if self._due is not None:  # no request waits there behind another
                    self._answer(self._due, deadline)
                line = json.dumps({**request, "id": number, "client": client}) + "\n"
                self._connection.settimeout(max(deadline - time.monotonic(), 1.0))
                self._connection.sendall(line.encode())
                self._due = number
                said = self._answer(number, deadline)
            except (OSError, ValueError) as exc:
                if isinstance(exc, TimeoutError) and self._due is not None:
                    raise (SchedulerError if self._due == number else NotSubmittedError)(
                        "the machine that runs the batch system's commands did not answer within "
                        f"{timeout + MARGIN:g} s"
                    ) from None
                self._broken = (
                    "lost the connection to the machine that runs the batch system's commands "
                    f"({exc}): a submission under way may have been made"
                )
                with contextlib.suppress(OSError):
                    self._connection.close()
                raise SchedulerError(self._broken) from None
            except BaseException:  # interrupted, maybe after the answer was read: not waited for
                self._due = None
                raise
        if "error" in said:
            raise SchedulerError(str(said["error"]))
        return said

    def _answer(self, number: int, deadline: float) -> dict[str, Any]:
        while True:
            line, newline, rest = self._buffer.partition(b"\n")
            if newline:
                self._buffer = rest
                said = json.loads(line)
                if not isinstance(said, dict):
                    raise ValueError("an answer that is no object")
                if said.get("id") == number:
                    self._due = None
                    return said
                continue  # an earlier request's, which no one waits for any more
            if len(self._buffer) > MAX_LINE:
                raise ValueError("an answer that is too long")
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("it did not answer in time")
            self._connection.settimeout(left)
            chunk = self._connection.recv(1024**2)
            if not chunk:
                raise ConnectionError("it is gone")
            self._buffer += chunk


_CURRENT: list[Relay | None] = []
_CLAIMED: list[bool] = []  # claim() did what it does, once


def current() -> Relay | None:
    """The relay of this process (:data:`RELAY`), if it has one; the same one each time."""
    if not _CURRENT:
        named = os.environ.get(RELAY)
        relay = None
        if named is not None:
            try:
                descriptor = int(named)
                if not stat.S_ISSOCK(os.fstat(descriptor).st_mode):
                    raise OSError(f"descriptor {descriptor} is no socket")
            except (ValueError, OSError) as exc:
                raise SchedulerError(
                    f"the relay to the machine that runs the batch system's commands is not "
                    f"there ({exc}): a line of the software's setup may have closed it"
                ) from None
            relay = Relay(socket.socket(fileno=descriptor))
        _CURRENT.append(relay)
    return _CURRENT[0]


def claim() -> None:
    """Keep this process's relay to itself: its descriptor is no longer inherited and its
    variable is gone, so that no worker, program or job of a study is given either. For the
    k4opt that runs a study, which is started again no more.

    And end with the machine that started it: a host that is gone (killed, its node lost)
    leaves no one to submit or remove a job, nor to tell this process to stop, which would go on
    blind, holding its study, until its patience ran out. It is told to stop (``SIGTERM``) as it
    is gone, and stops as it does when interrupted; its jobs, which it cannot remove any more,
    are removed by a resume (``schedulers.json``)."""
    relay = current()
    os.environ.pop(RELAY, None)
    if relay is not None and not _CLAIMED:
        _CLAIMED.append(True)
        os.set_inheritable(relay._connection.fileno(), False)
        # its own descriptor of the socket: one the relay closes (a connection that was lost)
        # may be reused for another file, which it would watch instead
        watched = os.dup(relay._connection.fileno())
        threading.Thread(
            target=_watch, args=(watched,), name="k4opt-relay-watch", daemon=True
        ).start()


def _watch(descriptor: int) -> None:
    """Tell this process to stop once the other end of ``descriptor`` is gone, which it watches
    without reading from it (what comes is an answer, read by who asked)."""
    hung = select.POLLHUP | select.POLLERR | select.POLLNVAL | getattr(select, "POLLRDHUP", 0)
    watched = select.poll()
    watched.register(descriptor, hung)
    while True:
        try:
            events = watched.poll()
        except InterruptedError:
            continue
        if any(event & hung for _, event in events):
            os.kill(os.getpid(), signal.SIGTERM)
            return


# --- the machine outside


def serve(connection: socket.socket, handlers: Mapping[str, Handler]) -> threading.Thread:
    """Answer, in a thread of its own, each request that comes through ``connection`` with the
    handler of its client, one at a time, until the other end is gone; a malformed request ends
    the relay (the other end then sees it gone)."""

    def answered(request: Mapping[str, Any]) -> dict[str, Any]:
        handler = handlers.get(str(request.get("client")))
        if handler is None:
            return {"error": f"the relay runs no commands of {request.get('client')!r}"}
        try:
            return handler(request)
        except Exception as exc:  # what goes wrong here is said there, as one failed command
            return {"error": f"the machine outside the container failed: {exc!r}"}

    def run() -> None:
        buffer = b""
        with connection:
            while True:
                line, newline, rest = buffer.partition(b"\n")
                if not newline:
                    if len(buffer) > MAX_LINE:
                        return
                    try:
                        chunk = connection.recv(1024**2)
                    except OSError:
                        return
                    if not chunk:
                        return
                    buffer += chunk
                    continue
                buffer = rest
                try:
                    request = json.loads(line)
                    number = request["id"]
                except (ValueError, TypeError, KeyError):
                    return
                said = {**answered(request), "id": number}
                try:
                    connection.sendall(json.dumps(said).encode() + b"\n")
                except OSError:
                    return

    thread = threading.Thread(target=run, name="k4opt-relay", daemon=True)
    thread.start()
    return thread
