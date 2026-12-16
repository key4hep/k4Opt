"""Command-line interface of the auth component: ``k4opt auth``.

    k4opt auth setup [--keytab FILE]
    k4opt auth status
    k4opt auth disable

A thin wrapper over :mod:`k4opt.auth.key`; :func:`register` plugs it into the top-level ``k4opt``
command (:mod:`k4opt.cli`).
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import TextIO

from k4opt.auth import key as keys
from k4opt.auth.errors import AuthError
from k4opt.credentials import kerberos_directory
from k4opt.terminal import homed, is_tty


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the ``auth`` command to the top-level parser."""
    group = commands.add_parser(
        "auth",
        help="keep your Kerberos ticket valid for as long as studies run",
        description="Keep your Kerberos ticket valid for as long as studies run.",
    )
    actions = group.add_subparsers(dest="action", required=True, metavar="ACTION")
    setup = actions.add_parser(
        "setup",
        help="keep a key that new tickets are made from (once, and when your password changes)",
        description=(
            "Keep a key, readable by you alone, that new Kerberos tickets are made from while a "
            "study runs. CERN's cern-get-keytab asks for your password and makes it. Needed "
            "once, and again when your password changes."
        ),
    )
    setup.add_argument(
        "--keytab", metavar="FILE", help="keep a copy of this keytab instead of making one"
    )
    setup.set_defaults(func=cmd_setup)
    status = actions.add_parser(
        "status",
        help="say whether a key is set up and Kerberos accepts it",
        description="Say whether a key is set up, whose it is, and whether Kerberos accepts it.",
    )
    status.set_defaults(func=cmd_status)
    disable = actions.add_parser(
        "disable",
        help="remove the key",
        description="Remove the key. A study under way goes on until its ticket ends.",
    )
    disable.set_defaults(func=cmd_disable)


def cmd_setup(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    where = homed(str(kerberos_directory()))
    if args.keytab is None:
        if not is_tty(err):
            raise AuthError("setup asks for your password: run it in a terminal")
        keys.prepared(making=True)
        print(
            "\n  Studies can keep their Kerberos ticket valid for as long as they run.\n"
            f"  CERN's {keys.MAKER} asks for your password and makes a key from it, kept in\n"
            f"  {where}, readable by you alone. Ctrl-C to cancel.\n",
            file=err,
            flush=True,
        )
    try:
        key = keys.made(None if args.keytab is None else Path(args.keytab).expanduser())
    except KeyboardInterrupt:
        print("\nk4opt: cancelled; nothing was changed", file=err)
        return 1
    print(
        f"Done: a ticket for {key.principal} was made with the key.\n"
        "Your studies now renew it by themselves. Run this again when your password changes;\n"
        "k4opt auth disable removes the key.",
        file=out,
    )
    return 0


def cmd_status(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    key = keys.saved()
    if key is None:
        print("No key is set up: studies use your own Kerberos ticket (k4opt auth setup)", file=out)
        return 0
    exposed = key.exposed()
    if exposed is not None:
        raise AuthError(exposed)
    refused = key.refused()
    if refused is not None:
        raise AuthError(
            f"Kerberos makes no ticket with the key of {key.principal}: {refused}\n"
            "If your password changed, run k4opt auth setup"
        )
    print(
        f"Studies renew the Kerberos ticket of {key.principal} by themselves\n"
        f"({homed(str(key.path))}, which Kerberos accepts)",
        file=out,
    )
    return 0


def cmd_disable(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    key = keys.removed()
    if key is None:
        print("No key is set up", file=out)
        return 0
    print(
        f"The key of {key.principal} is removed. Studies under way go on until their ticket ends,\n"
        "within about a day; new ones use your own ticket.",
        file=out,
    )
    return 0
