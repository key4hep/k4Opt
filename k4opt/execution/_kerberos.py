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

* It passes the signals it gets on to its command, which a terminal's Ctrl-C reaches already: the
  command would be interrupted twice, the second time as it cleans up. So ``k5start`` is started
  with Ctrl-C blocked, which it leaves as it is, and the command unblocks it
  (:mod:`k4opt.execution._start_kept`).
* It complains every minute for as long as it makes no ticket. So its standard error, and none of
  its command's, is read here, and an outage is said once.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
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
"""The variables ``k5start`` is started without, and its command with: a software stack's, whose
Kerberos libraries it would take for the system's."""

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
    :class:`RunError` where Kerberos makes no ticket from the key: never run on one that ends."""
    if managed() or any(name in os.environ for name in (*AGAIN, *IN_A_JOB)):
        return
    given = getattr(args, "argv", None)
    key = saved()
    if key is None or given is None:
        return
    program = k5start()
    if program is None:  # in a container's shell, say, which sees the home and not the program
        Steps(err).warn(
            "k5start, which keeps your Kerberos ticket valid, is not installed here: this runs "
            "on the ticket you have, for as long as it lasts"
        )
        return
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
    try:
        if subprocess.run(["klist", "-s"], timeout=60, check=False).returncode != 0:
            return None
        done = subprocess.run(
            ["klist"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
            env={**os.environ, "LC_ALL": "C"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in done.stdout.splitlines():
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


def _run(program: str, key: Key, command: Sequence[str], err: TextIO) -> int:
    """Run ``command`` under ``k5start`` (``program``), and say on ``err`` what that complains of:
    the exit status of the command. :class:`RunError` if Kerberos makes no ticket."""
    aside = {name: os.environ[name] for name in ASIDE if name in os.environ}
    read, write = os.pipe()
    errors = os.dup(2)
    told = json.dumps({"errors": errors, "environment": aside})
    started = False

    def interrupted(signum: int, frame: object) -> None:
        if not started:  # the command, once there is one, is interrupted by the terminal itself
            child.terminate()

    first = (SYSTEM_PYTHON, "-I", "-S", _start_kept.__file__)
    before = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT, signal.SIGQUIT})
    try:
        child = subprocess.Popen(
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
        signal.signal(signal.SIGINT, interrupted)
        signal.signal(signal.SIGQUIT, interrupted)
        signal.pthread_sigmask(signal.SIG_SETMASK, before)
    for signum in (signal.SIGTERM, signal.SIGHUP):  # sent to this process alone: k5start passes it
        signal.signal(signum, lambda signum, _: child.send_signal(signum))
    said: list[str] = []  # before the command started
    last: dict[str, float] = {}  # when each program (k5start, the aklog it runs) last complained

    def complained(line: str) -> None:
        who, now = line.partition(":")[0], time.monotonic()
        if now - last.get(who, float("-inf")) > OUTAGE:
            _said_failing(who, line, err)
        last[who] = now

    with os.fdopen(read, encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if line.encode() == _start_kept.STARTED:
                started = True
                _said_kept(key, err)
                for early in said:  # a ticket was made, and no AFS token from it, say
                    complained(early)
            elif started:
                complained(line.strip())
            else:
                said.append(line.strip())
    code = child.wait()
    if started:
        return 128 - code if code < 0 else code
    if code < 0:  # told to stop before it began
        print("k4opt: interrupted before it started", file=err)
        return 1
    raise RunError(
        f"Kerberos makes no ticket with the key of {key.principal}: "
        f"{said[-1] if said else f'k5start ended with status {code}'}\n"
        "If your password changed, run k4opt auth setup"
    )


def _said_kept(key: Key, err: TextIO) -> None:
    style = Style(color(err))
    if interactive(err):
        shown = "  " + style.cyan("Kerberos".ljust(11)) + f"{key.principal}, renewed automatically"
    else:
        shown = f"k4opt: Kerberos: {key.principal}, renewed automatically"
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
