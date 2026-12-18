"""Command-line interface of the init component: ``k4opt init [DIR]``.

A thin wrapper over :func:`k4opt.init.create_workspace`; :func:`register` plugs it into the
top-level ``k4opt`` command (:mod:`k4opt.cli`).
"""

from __future__ import annotations

import argparse
import os
import shlex
import sys
from pathlib import Path
from typing import TextIO

from k4opt.init import InitError, create_workspace
from k4opt.terminal import Style, color, is_tty, printable

SUGGESTED = "my-study"
"""The name of a workspace whose maker gives none."""

CONTENTS = (
    ("problems/example.yaml", "Detector and parameters"),
    ("studies/example.yaml", "Optimization study"),
    ("evaluators/example.py", "Physics measurements"),
)


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the ``init`` command to the top-level parser."""
    parser = commands.add_parser(
        "init",
        help="start a workspace of your own, with a small study to change",
        description=(
            "Start a workspace of your own: a directory with one small study that runs as it is "
            "(a problem, a study and an evaluator in Python), with ideas for changing it into "
            "yours. Existing files are never replaced. Needs no Key4hep; running the study does."
        ),
    )
    parser.add_argument(
        "directory",
        metavar="DIR",
        nargs="?",
        help="the directory to make the workspace in, created if it does not exist; . is the "
        "current one. Asked for at the terminal if left out",
    )
    parser.set_defaults(func=cmd_init)


def cmd_init(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    style = Style(color(out))
    name = _asked(out, style) if args.directory is None else args.directory
    if name is None:
        print("\nk4opt: cancelled; nothing was created", file=err)
        return 1
    if not name.strip():  # "$UNSET", say: never this directory unasked
        raise InitError(f"the workspace needs a name:\nk4opt init {SUGGESTED}")
    try:
        # only as typed: Path takes the ./ off ./~name, a directory here
        directory = Path(name).expanduser() if name.startswith("~") else Path(name)
    except RuntimeError:  # ~somebody
        raise InitError(f"{name}: there is no such home directory") from None
    root = create_workspace(directory)
    if ".." in directory.parts:  # which a shell's cd takes back by name, not through a link
        directory = root
    here = os.path.samefile(root, ".")
    where = "in this directory" if here else printable(directory)
    print(f"\n  {style.green('✔')} {style.bold(f'Created workspace {where}')}\n", file=out)
    for path, what in CONTENTS:
        print(f"    {path:<28}{style.gray(what)}", file=out)
    to = f"./{directory}" if str(directory).startswith("-") else str(directory)  # no option of cd
    inspect = [] if here else [f"cd {shlex.quote(to)}"]
    inspect.append("k4opt explain studies/example.yaml")
    run = [
        "k4opt optimize studies/example.yaml --workers 2 --output runs/example",
        "k4opt study show runs/example",
    ]
    for title, lines in (("Inspect your study", inspect), ("Run with Key4hep", run)):
        print(f"\n  {style.bold(title)}\n", file=out)
        for line in lines:
            print(f"    {style.cyan(line)}", file=out)
    print(file=out)
    return 0


def _asked(out: TextIO, style: Style) -> str | None:
    """The name typed at the terminal, :data:`SUGGESTED` for an empty one, ``None`` if the
    question was left (Ctrl-C, Ctrl-D); refuses when there is no one to ask."""
    if not (is_tty(sys.stdin) and is_tty(out)):  # a question in a file is one nobody sees
        raise InitError(f"the workspace needs a name:\nk4opt init {SUGGESTED}")
    print(f"\n  {style.bold('Name your workspace')}", file=out)
    print(f"    {style.gray('A directory of this name is created; . uses this one.')}\n", file=out)
    question = f"    {style.cyan('Name')} {style.gray(f'[{SUGGESTED}]')} "
    print(question, end="", file=out, flush=True)
    try:
        line = sys.stdin.readline()
    except KeyboardInterrupt:
        return None
    return (line.strip() or SUGGESTED) if line else None
