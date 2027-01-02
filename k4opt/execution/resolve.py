"""The geometry of the engine's model, resolved once: the geometry it starts from discovered, and
the attribute that every value written there for every candidate and every geometry destination of
its parameters sets. Whether each value is a quantity of the kind the detector holds there is the
study check's (:mod:`k4opt.plan.check`)."""

from __future__ import annotations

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
    for reference in spec.geometry_set:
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
