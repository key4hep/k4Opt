"""Command-line interface of the init component: ``k4opt init [DIR]``.

A thin wrapper over :func:`k4opt.init.create_workspace`; :func:`register` plugs it into the
top-level ``k4opt`` command (:mod:`k4opt.cli`).
"""

from __future__ import annotations

import argparse
import os
import shlex
from pathlib import Path
from typing import TextIO

from k4opt.init import create_workspace
from k4opt.terminal import Style, color, printable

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
        default=".",
        help="the directory to make the workspace in, created if it does not exist (default: "
        "the current directory)",
    )
    parser.set_defaults(func=cmd_init)


def cmd_init(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    directory = Path(args.directory).expanduser()
    create_workspace(directory)
    style = Style(color(out))
    here = os.path.samefile(directory, ".")
    name = "in this directory" if here else printable(directory)
    print(f"\n  {style.green('✔')} {style.bold(f'Created workspace {name}')}\n", file=out)
    for path, what in CONTENTS:
        print(f"    {path:<28}{style.gray(what)}", file=out)
    inspect = [] if here else [f"cd {shlex.quote(str(directory))}"]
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
