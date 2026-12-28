"""Command-line interface of the evaluation component: ``k4opt evaluator``.

    k4opt evaluator show FILE.py:Class [--json]

A thin wrapper over :func:`k4opt.evaluation.define`; :func:`register` plugs it into the
top-level ``k4opt`` command (:mod:`k4opt.cli`). It loads the evaluator, which runs its file and what
that imports, but measures nothing. Exits 0 once it has printed it, 1 for one that does not load.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import textwrap
from collections.abc import Iterable, Iterator, Mapping
from typing import Any, TextIO

from k4opt.evaluation.definition import define
from k4opt.evaluation.description import DescriptionError, description_of
from k4opt.evaluation.loader import load_evaluator
from k4opt.evaluation.settings import LIMITS
from k4opt.terminal import Steps, Style, color, flush_output, width


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the ``evaluator`` command to the top-level parser."""
    group = commands.add_parser(
        "evaluator",
        help="say what an evaluator reads, can be set to and measures",
        description="Look at an evaluator before a problem uses it. Nothing is simulated.",
    )
    actions = group.add_subparsers(dest="action", required=True, metavar="ACTION")
    show = actions.add_parser(
        "show",
        help="its inputs, settings and metrics, with what its Markdown file says of them",
        description=(
            "Print what an evaluator offers: the inputs and collections it reads, its settings "
            "with their units, limits and defaults, and its metrics. The words are those of the "
            "Markdown file beside it; a name in that file that the evaluator does not have is "
            "warned of. This runs the evaluator's file, so it needs what that imports."
        ),
    )
    show.add_argument(
        "evaluator", metavar="FILE.py:Class", help="as implementation: in a problem names it"
    )
    show.add_argument("--json", action="store_true", help="print it as JSON instead")
    show.set_defaults(func=cmd_show)


def cmd_show(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    with _aside(err):
        cls = load_evaluator(args.evaluator)
    try:
        words = description_of(cls)
        found = define(cls, words)  # first what is wrong with the class, then with its words
        mistakes = [] if words is None else words.mistakes(cls)
    except DescriptionError as exc:  # the evaluator works all the same
        found, mistakes = define(cls), [str(exc)]
    for mistake in mistakes:
        Steps(err).warn(mistake)
    if args.json:
        print(json.dumps(found, indent=2, ensure_ascii=False, allow_nan=False), file=out)
    else:
        _print(found, Style(color(out)), min(width(out) or 100, 100), out)
    return 0


@contextlib.contextmanager
def _aside(err: TextIO) -> Iterator[None]:
    """What an evaluator's file prints as it is loaded, and what a library like ROOT does, goes to
    ``err``: standard output holds only what was asked for."""
    flush_output()
    saved = os.dup(1)
    try:
        os.dup2(2, 1)
        with contextlib.redirect_stdout(err):
            yield
    finally:
        flush_output()
        os.dup2(saved, 1)
        os.close(saved)


type _Row = tuple[str, str, str | None]
"""A name, what it is, and what it means in words."""


def _print(found: Mapping[str, Any], style: Style, columns: int, out: TextIO) -> None:
    print(style.bold(found["title"]), file=out)
    if found["summary"]:
        print(textwrap.fill(found["summary"], columns), file=out)
    if found["required"]:
        print("A problem should say required: true for it.", file=out)
    metrics = [(each["name"], f"[{each['unit']}]", each["about"]) for each in found["metrics"]]
    sections = {
        "Reads": list(_reads(found)),
        "Settings": [(each["name"], _setting(each), each["about"]) for each in found["settings"]],
        "Measures": metrics + (_named_by_settings(found) if found["namesMetrics"] else []),
        "Diagnostics": [(each["name"], "", each["about"]) for each in found["diagnostics"]],
        "Artifacts": [(each["name"], "", each["about"]) for each in found["artifacts"]],
    }
    rows = [row for section in sections.values() for row in section]
    first = max((len(name) for name, _, _ in rows), default=0)
    for section, held in sections.items():
        if not held:
            continue
        print(f"\n{style.bold(section)}", file=out)
        for name, what, about in held:
            indent = " " * (first + 4)
            said = textwrap.wrap(about or "", max(columns - len(indent), 30))
            lines = [what, *map(style.dim, said)] if what else said
            print(f"  {name.ljust(first)}  {f'\n{indent}'.join(lines)}".rstrip(), file=out)
    if found["applies"]:
        print(f"\n{style.bold('Applicability')}", file=out)
        print(textwrap.indent(found["applies"], "  "), file=out)


def _reads(found: Mapping[str, Any]) -> Iterable[_Row]:
    for each in found["given"]:
        stage = each["stage"]
        what = "the candidate's geometry" if stage is None else f"{stage} of one sample"
        yield each["name"], what, each["about"]
    for role in found["roles"]:
        many = role["many"]
        if role["stage"] is not None:
            what = f"{role['stage']} of {'one or more samples' if many else 'a sample'}"
        else:
            wanted = [f"{each['name']} [{each['unit']}]" for each in role["metrics"]]
            wanted += [f"file {name}" for name in role["artifacts"]]
            what = "other evaluations" if many else "another evaluation"
            what += f": {', '.join(wanted)}" if wanted else ""
        yield role["name"], what, role["about"]
    for each in found["collections"]:
        default = f", {each['default']} unless named" if each["default"] else ""
        what = f"collection of {each['type']} in {each['input']}{default}"
        yield each["name"], what, each["about"]


def _setting(each: Mapping[str, Any]) -> str:
    said = [each["type"] + (f" in {each['unit']}" if each["unit"] else "")]
    said += [f"{LIMITS[name][0]} {limit}" for name, limit in each["limits"].items()]
    default = "" if each["required"] else json.dumps(each["default"], ensure_ascii=False)
    said.append("required" if each["required"] else f"default {default}")
    return ", ".join(said)


def _named_by_settings(found: Mapping[str, Any]) -> list[_Row]:
    """The metrics whose names the settings make, by the lines of the Markdown file for them."""
    made = [
        (each["name"], "named by its settings", each["about"]) for each in found["metricPatterns"]
    ]
    return made or [("...", "and more, named by its settings", None)]
