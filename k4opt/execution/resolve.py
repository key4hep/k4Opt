"""A problem's geometry, resolved once: the geometry it starts from discovered, and the attribute
every value it writes there for every candidate (each checked to hold a quantity of the kind
written there) and every geometry destination of its parameters sets."""

from __future__ import annotations

import re
from pathlib import Path

from k4opt.execution.errors import ProblemConfigError
from k4opt.execution.spec import (
    ProblemSpec,
    ResolvedProblem,
    canonical_reference,
)
from k4opt.geometry import (
    AmbiguousTargetError,
    Catalog,
    GeometrySource,
    TargetError,
)
from k4opt.geometry import Parameter as GeometryParameter
from k4opt.geometry.dimensions import described, read_in


def resolve(spec: ProblemSpec, root: Path) -> ResolvedProblem:
    """``spec``, whose relative paths start at ``root``, with its geometry discovered once, every
    value it writes there and every geometry destination resolved, each to an attribute of its own:
    an attribute is either fixed for every candidate or set by one parameter. Raises
    :class:`ProblemConfigError` for a destination that does not resolve and
    :class:`~k4opt.geometry.GeometryError` when the geometry itself cannot be located or read."""
    source = GeometrySource(spec.geometry, spec.geometry_root)
    catalog = source.discover()
    fixed: dict[tuple[str, str, str], str] = {}  # each attribute: where the problem writes it
    set_targets: list[GeometryParameter] = []
    for reference, text in spec.geometry_set.items():
        where = f"geometry.set: {reference!r}"
        target = _lookup(catalog, source, canonical_reference(reference), where)
        attribute = (target.file, target.locator, target.attribute)
        if attribute in fixed:
            raise ProblemConfigError(
                f"{where} selects attribute {target.attribute!r} of {target.locator} in "
                f"{target.file}, which {fixed[attribute]} sets already; "
                "keep one of them"
            )
        fixed[attribute] = f"geometry.set {reference!r}"
        _check_unit(catalog, target, text, where)
        set_targets.append(target)
    owner: dict[tuple[str, str, str], str] = {}  # each attribute: the parameter that sets it
    targets: list[GeometryParameter] = []
    for parameter, destination in spec.geometry_destinations:
        reference = destination.canonical_target
        where = f"parameters.{parameter.name}.targets.geometry: {reference!r}"
        target = _lookup(catalog, source, reference, where)
        attribute = (target.file, target.locator, target.attribute)
        if attribute in fixed:
            raise ProblemConfigError(
                f"{where} selects attribute {target.attribute!r} of {target.locator} in "
                f"{target.file}, which {fixed[attribute]} writes for every candidate: an "
                "attribute is either written for every candidate or varied by a parameter; "
                "remove it from one of them"
            )
        if attribute in owner:
            by = owner[attribute]
            whom = "this parameter" if by == parameter.name else f"parameters.{by}"
            raise ProblemConfigError(
                f"{where} selects attribute {target.attribute!r} of {target.locator} in "
                f"{target.file}, which {whom} sets already"
            )
        owner[attribute] = parameter.name
        targets.append(target)
    return ResolvedProblem(spec, root, source, catalog, tuple(targets), tuple(set_targets))


_UNITS = (
    "um",
    "mm",
    "cm",
    "m",
    "mrad",
    "rad",
    "deg",
    "MeV",
    "GeV",
    "TeV",
    "ns",
    "ms",
    "s",
    "tesla",
)
"""The units a fix may suggest."""


def _check_unit(catalog: Catalog, target: GeometryParameter, text: str, where: str) -> None:
    """Raise :class:`ProblemConfigError` if the expression ``text`` the problem writes at
    ``target`` is no quantity of the kind the geometry holds there: a number without a unit for
    ``5.1*mm``, which DD4hep would read as cm, or an energy for a length."""
    held = catalog.dimension(target.value)
    if not held:  # not known, or a number, which may stand for anything
        return
    dimension = catalog.dimension(text)
    if dimension is None or dimension == held or not text.strip("+-0. "):  # 0 is 0 in any unit
        return
    named = [*re.findall(r"[A-Za-z]+", target.value), "mm", "GeV", "deg", "ns", "tesla"]
    unit = next((u for u in named if u in _UNITS and catalog.dimension(u) == held), None)
    if not dimension:
        what = f"{text!r} has no unit, so DD4hep would read it in {read_in(held)}"
    else:
        what = f"{text!r} is {described(dimension)}"
    fix = "" if unit is None else f"; write e.g. '5*{unit}'"
    raise ProblemConfigError(
        f"{where} is {target.value!r} in {target.file}, {described(held)}, but {what}" + fix
    )


def _lookup(
    catalog: Catalog, source: GeometrySource, reference: str, where: str
) -> GeometryParameter:
    """The one attribute of the geometry ``reference`` selects; ``where`` begins an error."""
    try:
        return catalog.lookup(reference)
    except AmbiguousTargetError as exc:
        listing = "\n".join(f"  - {c.file}:{c.line} (value {c.value!r})" for c in exc.candidates)
        raise ProblemConfigError(
            f"{where} matches {len(exc.candidates)} attributes in different files and "
            "cannot currently be selected unambiguously from the problem "
            f"specification:\n{listing}"
        ) from exc
    except TargetError as exc:
        raise ProblemConfigError(f"{where} cannot be resolved in {source.compact}: {exc}") from exc
