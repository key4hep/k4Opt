"""Human-readable rendering of a catalog.

Parameters are grouped under the file they live in; names are never shortened
(they must stay copy-pastable), long values are shortened only when a terminal
``width`` is given. Color is applied only when ``color`` is true.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import TextIO

from k4opt.geometry.discovery import Catalog, Parameter
from k4opt.terminal import Style

ELLIPSIS = "…"
INDENT = 2
GUTTER = 2  # width of the flag column ("A", "O", "U" or two of them)
MIN_VALUE_WIDTH = 16
MAX_EXTERNALS_SHOWN = 5
TIP_THRESHOLD = 40

LEGEND = {
    "A": "ambiguous: also defined in another file; the name alone does not select one",
    "O": "order-sensitive: positional [index] in the name, breaks if siblings are reordered",
    "U": "unused: no XML file uses this constant; only detector code could",
}


def fit(text: str, width: int | None) -> str:
    """Shorten ``text`` to ``width`` characters with an ellipsis; ``None`` keeps it whole."""
    if width is None or len(text) <= width:
        return text
    return text[: max(width - 1, 0)] + ELLIPSIS


def display_value(value: str) -> str:
    """Raw value for display; empty or space-padded values are quoted so they stay visible."""
    return f'"{value}"' if value == "" or value != value.strip() else value


def place_of(parameter: Parameter) -> str:
    """What the ``sets:`` of a study calls ``parameter``."""
    return f"geometry.{parameter.target.removeprefix('constants.')}"


def _flags(parameter: Parameter, unused: Collection[str]) -> str:
    return (
        ("A" if parameter.ambiguous else "")
        + ("O" if parameter.order_sensitive else "")
        + ("U" if parameter.target in unused else "")
    )


def _group_by_file(
    parameters: Sequence[Parameter], file_order: Sequence[str]
) -> list[tuple[str, list[Parameter]]]:
    groups: dict[str, list[Parameter]] = {}
    for parameter in parameters:
        groups.setdefault(parameter.file, []).append(parameter)
    ordered = [f for f in file_order if f in groups] + [f for f in groups if f not in file_order]
    return [(f, groups[f]) for f in ordered]


def render_parameters(
    parameters: Sequence[Parameter],
    catalog: Catalog,
    out: TextIO,
    *,
    filter_text: str | None = None,
    width: int | None = None,
    color: bool = False,
) -> None:
    """Print ``parameters`` (a subset of ``catalog``) grouped by file with a header and legend."""
    style = Style(color)
    shown = f"{len(parameters)} of {len(catalog)} parameters in {len(catalog.files)} files"
    if filter_text:
        shown += f", matching {filter_text!r}"
    print(f"{style.dim('geometry')}  {style.bold(catalog.compact)}", file=out)
    print(f"{style.dim('root    ')}  {catalog.root}", file=out)
    print(f"{style.dim('showing ')}  {shown}", file=out)

    if not parameters:
        print(file=out)
        print("No parameters match. Try a shorter --filter text.", file=out)
        return

    unused = catalog.unused()
    present = {flag for p in parameters for flag in _flags(p, unused)}
    legend = [(flag, text) for flag, text in LEGEND.items() if flag in present]
    if legend:
        print(file=out)
        print(style.yellow("Flags in the first column:"), file=out)
        for flag, text in legend:
            print(style.yellow(f"  {flag}  {text}"), file=out)

    longest = max(len(place_of(p)) for p in parameters)
    target_width = longest if width is None else min(longest, max(24, int(width * 0.5)))
    value_start = INDENT + GUTTER + 1 + target_width + 2
    value_width = None if width is None else max(width - value_start, MIN_VALUE_WIDTH)

    for file, group in _group_by_file(parameters, catalog.files):
        print(file=out)
        print(style.bold(file) + "  " + style.dim(f"({len(group)})"), file=out)
        for p in group:
            # `X.name` rows only echo an element's own name: keep them, but quiet
            quiet = p.attribute == "name"
            flags = style.yellow(_flags(p, unused).ljust(GUTTER))
            value = fit(display_value(p.value), value_width)
            value = style.dim(value) if quiet else style.cyan(value)
            head = " " * INDENT + flags + " "
            target = place_of(p)
            if len(target) <= target_width:
                target = target.ljust(target_width)
                print(f"{head}{style.dim(target) if quiet else target}  {value}", file=out)
            else:  # never truncate a name: put the value on a continuation line
                print(f"{head}{style.dim(target) if quiet else target}", file=out)
                print(" " * value_start + value, file=out)

    if catalog.externals:
        print(file=out)
        print(style.dim("Not followed (external, left untouched):"), file=out)
        for external in catalog.externals[:MAX_EXTERNALS_SHOWN]:
            print(style.dim(f"  {external.file}:{external.line}  {external.ref}"), file=out)
        hidden = len(catalog.externals) - MAX_EXTERNALS_SHOWN
        if hidden > 0:
            print(style.dim(f"  … and {hidden} more"), file=out)
    if not filter_text and len(parameters) > TIP_THRESHOLD:
        print(file=out)
        print(
            style.dim("Tip: narrow the list with --filter TEXT (matches name, value and file)."),
            file=out,
        )
