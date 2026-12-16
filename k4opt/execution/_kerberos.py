"""Internal: run a study under ``k5start``, which keeps its Kerberos ticket valid while it runs.

Where the user set up a key (``k4opt auth setup``, :mod:`k4opt.auth`), the k4opt a person starts
runs the same command again below ``k5start``::

    k4opt optimize ...        the one the person started: waits, and says what k5start complains of
      k5start                 makes a new ticket from the key every hour, and an AFS token from it
        k4opt optimize ...    the study, which is what it is without a key

``k5start`` starts its command only once Kerberos made a ticket, in a cache of the study's own,
which it removes at the end. Nothing here renews a ticket, reads one or says why Kerberos refused
one: what ``k5start`` says is shown.

Two things of ``k5start`` are seen to:

* It passes the signals it gets on to its command, which those sent to their process group (a
  terminal's Ctrl-C, ``timeout``, ``kill %1``) reach already: the command would be stopped again
  as it cleans up. So ``k5start`` is started with them blocked, which it leaves as they are, and
  the command unblocks them (:mod:`k4opt.execution._start_kept`). One sent to the process the
  person started, and to no other, is passed on from here (:class:`_Study`).
* It complains every minute for as long as it makes no ticket. So its standard error, and none of
  its command's, is read here, and an outage is said once.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import select
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from k4opt.auth import Key, saved
from k4opt.auth.key import k5start
from k4opt.execution import _start_kept
from k4opt.execution.errors import RunError
from k4opt.software.recipe import PYTHON as SYSTEM_PYTHON
from k4opt.terminal import Steps, Style, color, interactive

MANAGED = _start_kept.MANAGED
"""The environment variable that names the ticket cache ``k5start`` keeps valid, for the study
below it and what that starts. No job is given it."""

AGAIN = ("K4OPT_UNDER_RECIPE", "K4OPT_ENTRY")
"""What a k4opt that another one started has in its environment
(:mod:`k4opt.execution._restart`, :mod:`k4opt.execution._entry`): that one saw to its ticket."""

IN_A_JOB = ("_CONDOR_JOB_AD", "SLURM_JOB_ID")
"""What a job of a batch system has in its environment: its ticket is the batch system's to give,
and the user's key, which it may see in their home, is never used there."""

ASIDE = ("LD_LIBRARY_PATH", "LD_PRELOAD")
"""The variables ``k5start`` and ``klist`` are started without, and the study with: a software
stack's, whose Kerberos libraries they would take for the system's."""

OUTAGE = 600.0
"""Seconds without a complaint of ``k5start`` (one a minute while it makes no ticket) after which
the next one is another outage's."""

AFS = (Path("/proc/fs/openafs/afs_ioctl"), Path("/proc/fs/afs"))
"""What there is of a machine that has AFS."""


def managed() -> bool:
    """Whether the ticket this process uses is kept valid by a ``k5start`` above it."""
    return bool(os.environ.get(MANAGED)) and os.environ[MANAGED] == os.environ.get("KRB5CCNAME")


def keep(args: argparse.Namespace, err: TextIO) -> None:
    """Run the command ``args`` was read for under ``k5start`` and end with its exit status, if a
    key was set up; return where there is none, where it runs so already, or in a job. Raises
    :class:`RunError` where Kerberos makes no ticket from the key, where ``k5start`` is missing
    (but for one candidate, ``k4opt evaluate``), or where others can read the key: a study is never
    run on a ticket that ends in its place."""
    if managed() or any(name in os.environ for name in (*AGAIN, *IN_A_JOB)):
        return
    given = getattr(args, "argv", None)
    key = saved()
    if key is None or given is None:
        return
    program = k5start()
    if program is None:  # in a container's shell, say, which sees the home and not the program
        if getattr(args, "command", None) != "evaluate":
            raise RunError(
                "you set up a key to keep your Kerberos ticket valid, and k5start, which does "
                "that, is not installed here: the study would stop when your ticket ends. Start "
                "it on a machine that has k5start (at CERN: lxplus, outside a container; a "
                "profile's container is fine), or run k4opt auth disable to use your own ticket"
            )
        Steps(err).warn(  # one candidate: done long before
            "k5start, which keeps your Kerberos ticket valid, is not installed here: this runs "
            "on the ticket you have, for as long as it lasts"
        )
        return
    exposed = key.exposed()
    if exposed is not None:
        raise RunError(exposed)
    others = _principal()
    if others is not None and others != key.principal:
        raise RunError(
            f"your Kerberos ticket is that of {others}, and studies run as {key.principal}, "
            f"whose key you set up: run kinit {key.principal}, or k4opt auth disable to run "
            "them on the ticket you have"
        )
    for stream in (sys.stdout, err):
        stream.flush()
    sys.exit(_run(program, key, _command(given), err))


def _command(given: Sequence[str]) -> list[str]:
    """This process's command, whose arguments are ``given``, to be run again as it was."""
    original = sys.orig_argv[1:]
    if original[len(original) - len(given) :] == list(given):
        return [sys.executable, *original]
    return [sys.executable, "-P", "-m", "k4opt", *given]


def _principal() -> str | None:
    """Whose valid ticket the user has, if ``klist`` says."""
    env = {name: value for name, value in os.environ.items() if name not in ASIDE}

    def klist(*options: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["klist", *options],
            env={**env, "LC_ALL": "C"},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    try:
        if klist("-s").returncode != 0:
            return None
        said = klist().stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in said.splitlines():
        if line.startswith("Default principal:"):
            return line.split(":", 1)[1].strip()
    return None


def _options(key: Key) -> list[str]:
    """The options of ``k5start``, and why each:

    * ``-a``: a new ticket at each hour, not only as the last one ends;
    * ``-l``: one that lasts as long as Kerberos gives them (CERN: 25 h; ``k5start`` asks for 10),
      which is how long Kerberos may be out of reach;
    * ``-m``: each put in place of the last in one step, never a cache without one;
    * ``-t``: an AFS token with each, in a group of the study's own.

    Not ``-K``, with which it would try a key that Kerberos refuses forever as it starts; nor
    ``-x``, with which it would end, and take the study's ticket along, at the first one it
    does not get."""
    afs = ["-t"] if any(path.exists() for path in AFS) and shutil.which("aklog") else []
    return ["-q", "-a", *afs, "-l", "25h", "-m", "600", "-f", str(key.path), key.principal]


class _Study:
    """The command ``k5start`` (``keeper``) runs, as this process, which the person started, stops
    it: by a signal that came to this process alone, once. One sent to their process group reached
    the command too. ``k5start``, in that group, has it blocked, and so pending, which says which
    it was: from then on, one sent to this process alone is not passed on either, as the command
    is stopping already.

    An interrupt is passed on as ``SIGTERM``: to k4opt it is the same request, and where the
    command is the host of a container, that one takes any ``SIGINT`` for a terminal's, which the
    container got as well (:mod:`k4opt.execution._supervise`)."""

    def __init__(self) -> None:
        self.keeper: subprocess.Popen[bytes] | None = None
        self.process: int | None = None  # a descriptor of the command's process, once it runs
        self.asked: int | None = None  # the signal that came before that

    def started(self, pid: int) -> None:
        with contextlib.suppress(ProcessLookupError):  # ended already
            self.process = os.pidfd_open(pid)
        if self.asked is not None:  # as it started: k5start was killed, and it was not
            self._send(self.asked)

    def stopped(self, signum: int, frame: object) -> None:
        """The handler of the signals :data:`~k4opt.execution._start_kept.STOPPING`."""
        if self.keeper is None:
            return
        if self.process is None:  # Kerberos has not answered: nothing runs yet
            self.asked = signum
            self.keeper.kill()
            return
        time.sleep(0.05)  # one sent to the group reaches its processes one after another
        if self.keeper.returncode is not None:  # gone (killed): no longer there to say which
            if signum != signal.SIGINT:  # taken for a terminal's, which the command got as well
                self._send(signum)
        elif not _pending(self.keeper.pid, signum):
            self._send(signum)

    def ended(self) -> None:
        """Wait for the command, left running by a ``k5start`` that was killed."""
        if self.process is not None:
            select.select([self.process], [], [])

    def _send(self, signum: int) -> None:
        if self.process is not None:
            with contextlib.suppress(ProcessLookupError):
                passed = signal.SIGTERM if signum == signal.SIGINT else signum
                signal.pidfd_send_signal(self.process, passed)


def _pending(pid: int, signum: int) -> bool:
    """Whether ``signum`` was sent to the process ``pid``, which blocks it."""
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("ShdPnd:"):
                return bool(int(line.split()[1], 16) >> (signum - 1) & 1)
    except (OSError, ValueError, IndexError):
        pass
    return False


def _run(program: str, key: Key, command: Sequence[str], err: TextIO) -> int:
    """Run ``command`` under ``k5start`` (``program``), and say on ``err`` what that complains of:
    the exit status of the command. :class:`RunError` if Kerberos makes no ticket."""
    aside = {name: os.environ[name] for name in ASIDE if name in os.environ}
    read, write = os.pipe()
    errors = os.dup(2)
    told = json.dumps({"errors": errors, "environment": aside})
    first = (SYSTEM_PYTHON, "-I", "-S", _start_kept.__file__)
    study = _Study()
    before = signal.pthread_sigmask(signal.SIG_BLOCK, _start_kept.STOPPING)
    try:
        child = study.keeper = subprocess.Popen(
            [program, *_options(key), "--", *first, told, *command],
            env={name: value for name, value in os.environ.items() if name not in aside},
            stderr=write,
            pass_fds=(errors,),
        )
    except OSError as exc:
        os.close(read)
        raise RunError(f"{program} does not run: {exc.strerror or exc}") from None
    finally:
        os.close(write)
        os.close(errors)
        if study.keeper is not None:
            for signum in _start_kept.STOPPING:
                signal.signal(signum, study.stopped)
        signal.pthread_sigmask(signal.SIG_SETMASK, before)
    started = False
    said: list[str] = []  # before the command started
    last: dict[str, float] = {}  # when each program (k5start, the aklog it runs) last complained

    def complained(line: str) -> None:
        who, now = line.partition(":")[0], time.monotonic()
        if now - last.get(who, float("-inf")) > OUTAGE:
            _said_failing(who, line, err)
        last[who] = now

    with os.fdopen(read, encoding="utf-8", errors="replace") as lines:
        for line in filter(str.strip, lines):
            if not started and line.startswith(_start_kept.STARTED):
                started = True
                study.started(int(line.split()[1]))
                _said_kept(key, err)
                for early in said:  # a ticket was made, and no AFS token from it, say
                    complained(early)
            elif started:
                complained(line.strip())
            else:
                said.append(line.strip())
    code = child.wait()
    if started and code < 0:  # k5start itself: what its command ends with is never negative
        if study.asked is None:
            _shown("\nk4opt: warning: k5start was killed: your ticket is renewed no more", err)
        study.ended()
        return 128 - code
    if started:
        return code
    if study.asked is not None:
        _shown("k4opt: interrupted before it started", err)
        return 128 + study.asked
    raise RunError(
        f"Kerberos makes no ticket with the key of {key.principal}: "
        f"{said[-1] if said else f'k5start ended with status {code}'}\n"
        "If your password changed, run:\nk4opt auth setup"
    )


def _said_kept(key: Key, err: TextIO) -> None:
    style = Style(color(err))
    if interactive(err):
        shown = f"  {style.green('✔')} Kerberos ticket of {style.bold(key.principal)}"
        shown += style.gray(", renewed automatically")
    else:
        shown = f"k4opt: Kerberos ticket of {key.principal}, renewed automatically"
    _shown(shown, err)


def _said_failing(who: str, said: str, err: TextIO) -> None:
    """Say that a ticket was not made, or (``aklog``'s complaint) no AFS token from it."""
    if who == "k5start":
        message = (
            f"your Kerberos ticket could not be renewed ({said}); it is tried again every minute, "
            "and the study goes on with the ticket it has, for about a day. If your password "
            "changed, run k4opt auth setup: the study need not be started again"
        )
    else:
        message = f"no new AFS token ({said}): what the study reads or writes on AFS may fail"
    _shown(f"\nk4opt: warning: {message}", err)


def _shown(text: str, err: TextIO) -> None:
    """Print ``text``, unless the terminal is gone: ``k5start`` is listened to all the same, as it
    would end at a complaint that no one reads."""
    with contextlib.suppress(OSError, ValueError):
        print(text, file=err, flush=True)
