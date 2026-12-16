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
from k4opt.terminal import Style, color, homed, is_tty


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
    if args.keytab is None:
        if not is_tty(err):
            raise AuthError("setup asks for your password: run it in a terminal")
        keys.prepared(making=True)
        style = Style(color(err))
        where = homed(str(kerberos_directory()))
        rows = (
            ("asks for", f"your CERN password, once {style.gray(f'(through {keys.MAKER})')}"),
            ("keeps", f"a key made from it {style.gray(f'(in {where}, readable by you alone)')}"),
        )
        print(f"\n  {style.bold('Keep your Kerberos ticket valid while studies run')}", file=err)
        for label, text in rows:
            print(f"    {style.cyan(f'{label:<10}')}{text}", file=err)
        print(f"    {style.gray('Ctrl-C to cancel')}\n", file=err, flush=True)
    try:
        key = keys.made(None if args.keytab is None else Path(args.keytab).expanduser())
    except KeyboardInterrupt:
        print("\nk4opt: cancelled; nothing was changed", file=err)
        return 1
    _done(
        out,
        f"Key set up for {key.principal}",
        "Every study now renews its Kerberos ticket by itself.",
        ("k4opt auth setup", "again, when your password changes"),
        ("k4opt auth status", "to check the key"),
        ("k4opt auth disable", "to remove it"),
    )
    return 0


def cmd_status(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    key = keys.saved()
    if key is None:
        style = Style(color(out))
        print(f"\n  {style.yellow('!')} {style.bold('No key is set up')}", file=out)
        print(f"    {style.gray('Studies stop when your Kerberos ticket ends.')}\n", file=out)
        print(f"    {_command(style, 'k4opt auth setup', 'to have it renewed')}\n", file=out)
        return 0
    exposed = key.exposed()
    if exposed is not None:
        raise AuthError(exposed)
    refused = key.refused()
    if refused is not None:
        raise AuthError(
            f"Kerberos makes no ticket with the key of {key.principal}: {refused}\n"
            "If your password changed, run:\nk4opt auth setup"
        )
    _done(
        out,
        f"{key.principal}: Kerberos accepts the key",
        "Every study renews its Kerberos ticket by itself.",
    )
    return 0


def cmd_disable(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    key = keys.removed()
    if key is None:
        print("No key is set up", file=out)
        return 0
    _done(
        out,
        f"Key of {key.principal} removed",
        "Studies under way go on until their ticket ends, within about a day.",
    )
    return 0


def _done(out: TextIO, what: str, meaning: str, *commands: tuple[str, str]) -> None:
    """Say ``what`` was done, what it means for the person, and the ``commands`` that go on from
    there, each with what it is for."""
    style = Style(color(out))
    print(f"\n  {style.green('✔')} {style.bold(what)}\n    {style.gray(meaning)}", file=out)
    if commands:
        print(file=out)
    for command, purpose in commands:
        print(f"    {_command(style, command, purpose)}", file=out)
    print(file=out)


def _command(style: Style, command: str, purpose: str) -> str:
    return f"{style.cyan(f'{command:<20}')}{style.gray(purpose)}"
