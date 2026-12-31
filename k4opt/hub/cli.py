"""The command ``k4opt hub export [DIRECTORY] [--output FILE]``."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import TextIO

from k4opt.hub.checkout import HubError, open_hub
from k4opt.hub.export import inventory
from k4opt.terminal import Steps

KINDS = ("studies", "problems", "samples", "measurements")


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the ``hub`` command and its actions to the top-level parser."""
    hub = commands.add_parser(
        "hub",
        help="describe a k4OptHub checkout for k4Opt Studio",
        description="Work on a checkout of k4OptHub, the shared studies and measurements.",
    )
    actions = hub.add_subparsers(dest="action", required=True, metavar="ACTION")
    export = actions.add_parser(
        "export",
        help="write its studies, problems, samples and measurements to one file",
        description=(
            "Write what a k4OptHub checkout holds to one JSON file, which k4Opt Studio shows. The "
            "classes of measurements are loaded, which runs their files, and every study is "
            "checked as k4opt check does; nothing is simulated. Only files that git tracks are "
            "read."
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
        found = inventory(hub)
    finally:  # they may say why it failed
        for warning in hub.warnings:
            Steps(err).warn(warning)
    text = json.dumps(found, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"
    output = Path(args.output)
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text, encoding="utf-8")
    except OSError as exc:
        raise HubError(f"{output} cannot be written: {exc.strerror}") from exc
    counts = ", ".join(f"{len(found[kind])} {kind}" for kind in KINDS)
    print(f"{output}: {counts} ({len(text.encode()) / 1000:.0f} kB)", file=out)
    return 0
