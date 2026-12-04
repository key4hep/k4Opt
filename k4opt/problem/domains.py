"""What a study searches of a problem's parameters: their search domains, read and checked
against the problem.

A parameter of a problem says which values exist (its kind, a categorical parameter's choices);
a study says which it searches (:class:`~k4opt.problem.models.Domain`): ``bounds`` of a continuous
or integer parameter, or ``choices``, a finite set of any kind of parameter (a categorical
parameter's own, or a subset of them; for a number, the representation it is searched through).
:func:`domain_of` reads one, :func:`check_domains` checks that every value a domain holds can be
written where its parameter sends it: as a double exactly where a destination reads one, and as
an option its stage's executor takes, at each end of an interval and at every value of a set;
:func:`check_values` checks the same of the values a study holds.
Nothing here imports user code or reads the geometry.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from k4opt.evaluation import Scalar
from k4opt.problem._fields import _fail, _integer, _is_number, _mapping, _number, _sequence, _show
from k4opt.problem._parameters import _EXACT_INTEGERS, _choices, _double
from k4opt.problem.candidate import stage_value, validate_value
from k4opt.problem.errors import CandidateError, ProblemConfigError
from k4opt.problem.models import (
    Domain,
    GeometryDestination,
    Number,
    Parameter,
    ProblemSpec,
    StageDestination,
)
from k4opt.problem.stages import executors
from k4opt.program import ProgramError


def domain_of(parameter: Parameter, raw: object, path: str) -> Domain:
    """The search domain ``raw`` (at ``path``) of ``parameter``: ``{bounds: [low, high]}`` of a
    continuous or integer one, ``{choices: [...]}`` of any, each a value it takes, or ``{}`` (or
    nothing) for every choice of a categorical one. Raises :class:`ProblemConfigError`."""
    m = _mapping({} if raw is None else raw, path, ("bounds", "choices"))
    if "bounds" in m and "choices" in m:
        raise _fail(path, "needs one of bounds: (an interval) and choices: (a set of values)")
    if "bounds" in m:
        if parameter.kind == "categorical":
            raise _fail(f"{path}.bounds", "a categorical parameter is searched by its choices")
        return Domain(bounds=_bounds(m["bounds"], f"{path}.bounds", parameter.kind))
    if "choices" in m:
        choices = _choices(m["choices"], f"{path}.choices")
        for index, choice in enumerate(choices):
            try:
                validate_value(parameter, choice)
            except CandidateError as exc:
                why = str(exc).partition(": ")[2] or str(exc)
                raise _fail(f"{path}.choices[{index}]", f"not a value it takes: {why}") from None
        return Domain(choices=choices)
    if parameter.choices is None:
        article = "an" if parameter.kind == "integer" else "a"
        raise _fail(
            path,
            f"{article} {parameter.kind} parameter needs bounds: [low, high] or choices: [...]",
        )
    return Domain(choices=parameter.choices)


def _bounds(raw: object, path: str, kind: str) -> tuple[Number, Number]:
    items = _sequence(raw, path)
    if len(items) != 2:
        raise _fail(path, f"must be [low, high], got {len(items)} item(s)")
    low: Number
    high: Number
    if kind == "integer":
        low, high = (_integer(item, f"{path}[{i}]") for i, item in enumerate(items))
    else:
        low, high = (_number(item, f"{path}[{i}]") for i, item in enumerate(items))
    if not low < high:
        raise _fail(path, f"low must be smaller than high, got [{low}, {high}]")
    return (low, high)


def check_values(spec: ProblemSpec, values: Mapping[str, Scalar], where: str) -> None:
    """Raise :class:`ProblemConfigError` (naming ``WHERE.NAME``) unless each of ``values``, one
    value of a parameter by its name that every candidate takes (a study's fixed values and the
    problem's defaults it holds), can be written where its parameter sends it, as each value of a
    search domain must (:func:`check_domains`): held, it is a domain of one value."""
    by_name = {parameter.name: parameter for parameter in spec.parameters}
    for name, value in values.items():
        parameter = by_name[name]
        path = f"{where}.{name}"
        try:
            validate_value(parameter, value)
        except CandidateError as exc:
            raise _fail(path, str(exc).partition(": ")[2] or str(exc)) from None
        domain = Domain(choices=(value,))
        if any(
            isinstance(destination, (GeometryDestination, StageDestination))
            for destination in parameter.targets
        ):
            _check_exact(parameter, domain, path, held=True)
        _check_options(spec, parameter, domain, path, held=True)


def check_domains(spec: ProblemSpec, domains: Mapping[str, Domain]) -> None:
    """Raise :class:`ProblemConfigError` (naming ``parameters.NAME``) unless every value of each
    domain (by parameter name) can be written where its parameter sends it: exactly as a double
    where a destination reads one (the geometry, a stage option), an integer domain within
    2**53, and as an option each stage's executor takes, at both ends of an interval (a settable
    option decides by an interval or a set, so the ends decide every value between) and at
    every value of a set."""
    by_name = {parameter.name: parameter for parameter in spec.parameters}
    for name, domain in domains.items():
        parameter = by_name[name]
        path = f"parameters.{name}"
        reads_double = any(
            isinstance(destination, (GeometryDestination, StageDestination))
            for destination in parameter.targets
        )
        if reads_double:
            _check_exact(parameter, domain, path)
        _check_options(spec, parameter, domain, path)


def _check_exact(parameter: Parameter, domain: Domain, path: str, *, held: bool = False) -> None:
    what = "the value" if held else "the domain"
    reason = "is written as text the destination reads as a double, which cannot hold"
    if parameter.kind == "integer" and domain.bounds is not None:
        if max(abs(bound) for bound in domain.bounds) > _EXACT_INTEGERS:
            raise _fail(path, f"{what} {reason} every integer beyond 2**53")
        return
    for number in (value for value in domain.edges if _is_number(value)):
        if not _double(cast(Any, number)):
            raise _fail(path, f"{what} {reason} {_show(number)} exactly")


def _check_options(
    spec: ProblemSpec, parameter: Parameter, domain: Domain, path: str, *, held: bool = False
) -> None:
    for destination in parameter.targets:
        if not isinstance(destination, StageDestination):
            continue
        for sample in destination.samples:
            stage = spec.samples[sample].stages[destination.stage]
            assert stage.executor is not None  # parse_problem: a parameter sets a stage that runs
            executor = executors(destination.stage)[stage.executor]
            settable = executor.settable(destination.option)
            pending = spec.pending(sample).get(destination.stage, frozenset())
            for edge in domain.edges:
                written = {
                    **stage.options,
                    destination.option: stage_value(settable, parameter, edge),
                }
                try:
                    executor.options(written, pending - {destination.option})
                except ProgramError as exc:
                    end = "bound" if domain.bounds is not None else "choice"
                    at = f"{edge!r}" if held else f"at its {end} {edge!r}"
                    raise ProblemConfigError(f"{path}: {at}, samples.{sample}.{exc}") from exc
