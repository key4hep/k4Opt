"""Command-line interface of the hub component (``k4opt hub ...``).

    k4opt hub export [DIRECTORY] [--output FILE]

A thin wrapper over the library; :func:`register` plugs it into the top-level ``k4opt`` command
(:mod:`k4opt.cli`).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import TextIO

from k4opt.hub.catalog import inventory
from k4opt.hub.checkout import HubError, open_hub
from k4opt.terminal import Steps


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the ``hub`` command and its actions to the top-level parser."""
    hub = commands.add_parser(
        "hub",
        help="describe a k4OptHub checkout for k4opt Studio",
        description="Work on a checkout of k4OptHub, the shared studies and evaluators.",
    )
    actions = hub.add_subparsers(dest="action", required=True)
    export = actions.add_parser(
        "export",
        help="write its studies, problems, samples and evaluators to one file",
        description=(
            "Write what a k4OptHub checkout holds to one JSON file, which k4opt Studio and the "
            "documentation show. Evaluators are loaded, which runs their files; nothing is "
            "simulated. Only files that git tracks are read. k4OptHub's CI runs this for every "
            "change; run it yourself to check a contribution."
        ),
    )
    export.add_argument(
        "directory",
        nargs="?",
        default=".",
        metavar="DIRECTORY",
        help="the k4OptHub checkout (default: the current directory)",
    )
    export.add_argument(
        "--output", "-o", default="hub.json", metavar="FILE", help="default: %(default)s"
    )
    export.set_defaults(func=cmd_export)


def cmd_export(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    hub = open_hub(Path(args.directory))
    try:
        catalog = inventory(hub)
    finally:  # they may say why it failed
        for warning in hub.warnings:
            Steps(err).warn(warning)
    text = json.dumps(catalog, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"
    output = Path(args.output)
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text, encoding="utf-8")
    except OSError as exc:
        raise HubError(f"{output} cannot be written: {exc.strerror}") from exc
    counts = ", ".join(
        f"{len(catalog[kind])} {kind}" for kind in ("studies", "problems", "samples", "evaluators")
    )
    print(f"{output}: {counts} ({len(text.encode()) / 1000:.0f} kB)", file=out)
    return 0
