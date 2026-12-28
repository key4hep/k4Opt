"""The ``k4opt`` command: dispatches to the command groups of each component.

Each component contributes one command group by exposing ``register(commands)``
in its own ``cli`` module (``k4opt geometry ...``, ``k4opt evaluate``). Exit codes: 0 success,
1 expected k4opt error (message on stderr), 2 usage error.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import select
import sys
from collections.abc import Sequence
from typing import TextIO

from k4opt import __version__
from k4opt.auth import cli as auth_cli
from k4opt.errors import K4OptError
from k4opt.evaluation import cli as evaluation_cli
from k4opt.geometry import cli as geometry_cli
from k4opt.hub import cli as hub_cli
from k4opt.init import cli as init_cli
from k4opt.optimization import cli as optimization_cli
from k4opt.problem import cli as problem_cli
from k4opt.publication import cli as publication_cli
from k4opt.software import cli as software_cli
from k4opt.terminal import Steps, error_text, say_notes


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="k4opt",
        description="Detector optimization framework for Key4hep.",
    )
    parser.add_argument("--version", action="version", version=f"k4opt {__version__}")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    init_cli.register(commands)
    geometry_cli.register(commands)
    software_cli.register(commands)
    problem_cli.register(commands)
    evaluation_cli.register(commands)
    optimization_cli.register(commands)
    publication_cli.register(commands)
    auth_cli.register(commands)
    hub_cli.register(commands)
    return parser


def shadowing_install() -> str | None:
    """What to say where this k4opt is installed for the account (``~/.local``, ``pip install
    --user``) while a virtual environment is active: that copy is used in place of the
    environment's, whatever the environment holds, and stays as it was installed."""
    import os
    import site

    import k4opt

    if sys.prefix == sys.base_prefix:
        return None
    here = os.path.realpath(k4opt.__file__)
    user = os.path.realpath(site.getusersitepackages())
    if not here.startswith(user + os.sep):
        return None
    return (
        f"this k4opt is {os.path.dirname(here)}, installed for your account, not the one of the "
        f"environment you activated ({sys.prefix}), and it is used in its place; remove it: "
        "deactivate, then pip uninstall k4opt"
    )


def _writable(stream: TextIO) -> None:
    """Have ``stream`` write a character that it cannot (a mark in ASCII, a file name that is no
    text) as a ``?``, where it would end the command instead, after what that did."""
    if not isinstance(stream, io.TextIOWrapper):
        return
    try:
        "\u2714\udcff".encode(stream.encoding, stream.errors or "strict")
    except UnicodeEncodeError:
        with contextlib.suppress(OSError, ValueError):  # as it is, then
            stream.reconfigure(errors="replace")


def main(
    argv: Sequence[str] | None = None, *, stdout: TextIO | None = None, stderr: TextIO | None = None
) -> int:
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    for stream in (out, err):
        _writable(stream)
    args = build_parser().parse_args(argv)
    # as it was given: what a command that starts itself again elsewhere runs again
    args.argv = list(sys.argv[1:] if argv is None else argv)
    shadowed = shadowing_install()
    if shadowed is not None:
        Steps(err).warn(shadowed)
    try:
        code = int(args.func(args, out, err))
        out.flush()  # now, not as Python exits, where nothing could be said of it
        return code
    except K4OptError as exc:
        print(error_text(str(exc), err), file=err)
        say_notes(exc, err)
        return 1
    except KeyboardInterrupt as stopped:  # while a study is copied, say
        print("k4opt: interrupted", file=err)
        say_notes(stopped, err)
        return 1
    except BrokenPipeError:
        if not _unread(out):
            raise
        return 1


def _unread(stream: TextIO) -> bool:
    """Whether what reads ``stream`` ended (``k4opt ... | head``), as the system says of the pipe:
    the output that failed may be gone from Python's buffers, so that writing again would say
    nothing. If so, what Python still writes to it as it exits goes nowhere."""
    try:
        pipe = stream.fileno()
        ask = select.poll()
        ask.register(pipe, select.POLLOUT)
        ended = any(said & (select.POLLERR | select.POLLHUP) for _, said in ask.poll(0))
    except (OSError, ValueError):  # no file at all
        return False
    if ended:
        with contextlib.suppress(OSError):
            nowhere = os.open(os.devnull, os.O_WRONLY)
            os.dup2(nowhere, pipe)
            os.close(nowhere)
    return ended


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
