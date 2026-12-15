"""Internal: a command this process runs to its end as its parent, with whatever the command
starts (:mod:`k4opt.execution._entry`: the command of a container, which may be a script of the
user's that starts the container's runtime and waits for it).

Told to stop, such a script may end at once and leave what it started running: a study that goes
on, holding its lock, after its terminal says it ended. So what runs the command adopts what it
leaves behind (Linux's *child subreaper*: an orphan below it becomes its child, whatever its
process group or session), and ends only once none of it is left.

That is a process of its own, this file run as a script (the *reaper*), with nothing of k4opt:
an adopted orphan is waited for by whoever adopted it, and a process that does anything else
would wait for its other children too (the commands of the batch system it runs for the
container: :mod:`k4opt.execution.batch._relay`), and take their exit status before they could.
The reaper has no other child than the command and what it leaves.
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import signal
import socket
import subprocess
import time
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import TextIO

PR_SET_CHILD_SUBREAPER = 36  # prctl(2): orphans below this process become its children

STOP_WAIT = 30.0
"""How long a command told to stop (``SIGTERM``) has to end, in seconds, before it is killed."""

SETTLE = 10.0
"""How long what a stopped command left running has to end by itself, in seconds, before it is
told to stop: the command may have passed the signal on before it ended, and k4opt told to stop
a second time would stop giving back what it holds (its lock, its jobs)."""

KILL_WAIT = 10.0
"""How long killed processes may take to go, in seconds, before they are said to be left."""

_TICK = 0.1


HANDLED = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


def supervise(
    command: Sequence[str],
    err: TextIO,
    wait: float = STOP_WAIT,
    settle: float = SETTLE,
    given: socket.socket | None = None,
) -> int:
    """Run ``command`` to its end, through the reaper: its exit status (``128 + N`` for a signal
    ``N``).

    It shares this process's group, so that a terminal's Ctrl-C reaches it as it reaches any
    command. A ``SIGTERM`` or ``SIGHUP`` sent to this process alone is passed on to it once.
    Asked again to stop (a second signal), it is told to stop (``SIGTERM``); a third time, or
    ``wait`` seconds later, it is killed. Once it ended, stopped or killed, so is what it left
    running: given ``settle`` seconds to end by itself, then told to stop, then killed. What a
    command that ended by itself leaves is its own. No signal is ignored here: what the command
    inherits is never told to ignore one. ``given`` is a socket the command inherits, closed here
    once it started: its other end then sees it gone when the command is."""
    import sys

    fds = () if given is None else (given.fileno(),)
    reaper = [sys.executable, "-I", "-S", __file__, str(wait), str(settle)]
    reaper += [",".join(map(str, fds)), "--", *command]
    asked: list[int] = []  # each signal as it came; passed on by the loop, once there is a reaper
    before = {
        signum: signal.signal(signum, lambda signum, _: asked.append(signum)) for signum in HANDLED
    }
    try:
        child = subprocess.Popen(reaper, pass_fds=fds)
        if given is not None:
            given.close()
        passed = 0
        while True:
            for signum in asked[passed:]:
                passed += 1
                if signum != signal.SIGINT:  # a terminal's Ctrl-C reached the reaper already
                    with contextlib.suppress(ProcessLookupError):
                        child.send_signal(signum)
            with contextlib.suppress(subprocess.TimeoutExpired):
                return _status(child.wait(timeout=_TICK))
    finally:
        for signum, handler in before.items():
            signal.signal(signum, handler)


def _status(code: int) -> int:
    return 128 - code if code < 0 else code


def _reap(
    command: Sequence[str], fds: Sequence[int], err: TextIO, wait: float, settle: float
) -> int:
    """What the reaper does: run ``command`` (which inherits ``fds``), adopt what it leaves, and
    end once none of what must not outlive it is left."""
    _adopt_orphans(True)
    asked: list[int] = []
    for signum in HANDLED:
        signal.signal(signum, lambda signum, _: asked.append(signum))
    child = subprocess.Popen(list(command), pass_fds=tuple(fds))
    for descriptor in fds:
        os.close(descriptor)
    return _ended(child, asked, set(), err, wait, settle)


def _ended(
    child: subprocess.Popen[bytes],
    asked: list[int],
    others: set[int],
    err: TextIO,
    wait: float,
    settle: float,
) -> int:
    """The exit status of ``child``, once nothing of it is left that must not be: ``asked`` holds
    the signals this process was sent, as they come, ``others`` the children it had before."""
    status: int | None = None
    # when the child ended, and what is left of the command was told to stop, then killed
    ended: float | None = None
    stopping: float | None = None
    killing: float | None = None
    told: set[int] = set()
    passed = False
    while True:
        if status is None:
            _reap_adopted({child.pid, *others})
            with contextlib.suppress(subprocess.TimeoutExpired):
                status = child.wait(timeout=_TICK)
        else:
            time.sleep(_TICK)
        now = time.monotonic()
        roots = {child.pid}
        if status is not None:
            ended = now if ended is None else ended
            if not asked and status >= 0:
                return status  # by itself
            roots = _reaped(set(_children()) - others)
            if not roots:
                return _status(status)
        if asked and not passed:
            passed = True
            if asked[0] != signal.SIGINT:  # a terminal's Ctrl-C reached the command already
                _send({child.pid} if status is None else set(), asked[0])
        settled = ended is not None and now > ended + settle
        overdue = stopping is not None and now > stopping + wait
        if killing is not None or len(asked) > 2 or overdue:
            if killing is None:
                killing = now
                _say("the container did not stop: killed", err)
            _send(roots | _below(roots), signal.SIGKILL)
            if now > killing + KILL_WAIT:
                status = -signal.SIGKILL if status is None else status
                left = ", ".join(str(pid) for pid in sorted(roots))
                _say(f"processes of the container are left, which do not end: {left}", err)
                return _status(status)
        elif stopping is not None or len(asked) > 1 or settled:
            if stopping is None:
                stopping = now
                _say("stopping the container", err)
            _send(roots - told, signal.SIGTERM)  # each once, also one orphaned since
            told |= roots


def _say(message: str, err: TextIO) -> None:
    with contextlib.suppress(OSError, ValueError):  # its terminal may be gone
        print(f"k4opt: {message}", file=err, flush=True)


def _send(pids: Iterable[int], signum: int) -> None:
    for pid in pids:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(pid, signum)


def _adopt_orphans(on: bool) -> None:
    """Have orphans below this process become its children, or no longer (Linux; elsewhere,
    what a command leaves is not known)."""
    with contextlib.suppress(OSError, AttributeError):
        ctypes.CDLL(None).prctl(PR_SET_CHILD_SUBREAPER, int(on), 0, 0, 0)


def _parents() -> dict[int, int]:
    """The parent of each process of this machine that can be seen, by its id."""
    found = {}
    with contextlib.suppress(OSError):
        for name in os.listdir("/proc"):
            if name.isdigit():
                with contextlib.suppress(OSError, ValueError, IndexError):
                    stat = Path("/proc", name, "stat").read_text(errors="replace")
                    # after the name, which is in parentheses and may hold anything
                    found[int(name)] = int(stat.rpartition(")")[2].split()[1])
    return found


def _children() -> list[int]:
    here = os.getpid()
    return [pid for pid, parent in _parents().items() if parent == here]


def _below(roots: Iterable[int]) -> set[int]:
    """Every process below ``roots``."""
    children: dict[int, list[int]] = {}
    for pid, parent in _parents().items():
        children.setdefault(parent, []).append(pid)
    found: set[int] = set()
    todo = list(roots)
    while todo:
        for pid in children.get(todo.pop(), []):
            if pid not in found:
                found.add(pid)
                todo.append(pid)
    return found


def _reap_adopted(kept: set[int]) -> None:
    """Wait for the adopted children that ended, as only their parent can: each would stay a
    zombie for as long as the command runs. Those of ``kept`` are another's to wait for: one
    that ended is looked at, and left."""
    with contextlib.suppress(ChildProcessError):
        while True:
            ended = os.waitid(os.P_ALL, 0, os.WEXITED | os.WNOHANG | os.WNOWAIT)
            if ended is None or ended.si_pid in kept:
                return
            os.waitpid(ended.si_pid, os.WNOHANG)


def _reaped(adopted: set[int]) -> set[int]:
    """Those of the children ``adopted`` that still run; the others are waited for, as only
    their parent can."""
    running = set()
    for pid in adopted:
        try:
            if os.waitpid(pid, os.WNOHANG)[0] == 0:
                running.add(pid)
        except ChildProcessError:
            pass
    return running


if __name__ == "__main__":  # the reaper: WAIT SETTLE FDS -- COMMAND...
    import sys

    wait_, settle_, given_ = sys.argv[1:4]
    fds_ = [int(each) for each in given_.split(",") if each]
    sys.exit(_reap(sys.argv[5:], fds_, sys.stderr, float(wait_), float(settle_)))
