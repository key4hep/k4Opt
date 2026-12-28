"""Command-line interface of the problem component: ``k4opt problem``.

    k4opt problem resolve PROBLEM

A thin wrapper over :func:`k4opt.problem.read_problem`; :func:`register` plugs it into the
top-level ``k4opt`` command (:mod:`k4opt.cli`). It reads the problem file alone, not its geometry,
so it needs no Key4hep: nothing runs and nothing is written. Exits 0 once it has printed the
problem, 1 for a problem that does not load.
"""

from __future__ import annotations

import argparse
from typing import Any, TextIO

from k4opt.problem.config import read_problem
from k4opt.yamlio import dump


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the ``problem`` command to the top-level parser."""
    group = commands.add_parser(
        "problem",
        help="say what a problem means, before anything of it runs",
        description="Read a problem and say what it asks for. Nothing runs or is written.",
    )
    actions = group.add_subparsers(dest="action", required=True, metavar="ACTION")
    resolve = actions.add_parser(
        "resolve",
        help="the problem as k4opt reads it, one YAML document",
        description=(
            "Print the problem composed of its files (!include, !join) and completed as k4opt "
            "reads it: every sample with each of its stages in full. Its paths are still relative "
            "to the problem's workspace root: it is the configuration resolved, not a bundle of "
            "the data and code it names. Reads the problem and the text of its evaluators, "
            "without running them: it does not check the geometry, and needs no Key4hep."
        ),
    )
    resolve.add_argument("problem", help="path to a k4opt problem YAML file")
    resolve.set_defaults(func=cmd_resolve)


def cmd_resolve(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    spec = read_problem(args.problem)
    resolved: dict[str, Any] = spec.to_dict()
    for entry in resolved["evaluators"].values():
        if "inputs" not in entry:
            entry.setdefault("stage", None)  # said, so that it need not be looked for again
    out.write(dump(resolved))
    return 0
