"""A candidate's values, as the problem defines them.

A candidate maps the name of each parameter to a value. :func:`validate_candidate` checks it
against the parameters' domains and keys it (:data:`~k4opt.execution.results.CandidateKey`),
problem-aware, so that ``True``, ``1`` and ``1.0`` are told apart where the parameter does.
:func:`configure` writes each value wherever its parameter sends it, into a
:class:`Configuration`: the geometry's attributes (as overrides, :func:`geometry_overrides`),
the options of stages, the values in their files (as the stages' ``edits``) and the settings of
evaluators.

What a candidate is evaluated with, how many events of each sample and from which seed, is not
the problem's but a study's (:class:`~k4opt.execution.statistics.Statistics`): :func:`configure`
gives each stage the events and the seed they make it, each stage its own seed
(:func:`~k4opt.execution.statistics.stage_seed`).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, replace
from decimal import Decimal

from k4opt.execution.errors import CandidateError, ProblemConfigError
from k4opt.execution.results import CandidateKey, Scalar
from k4opt.execution.spec import (
    EvaluatorSpec,
    FileDestination,
    GeometryDestination,
    Parameter,
    ProblemSpec,
    ResolvedProblem,
    Sample,
    Stage,
    StageDestination,
)
from k4opt.execution.stages import executors
from k4opt.execution.statistics import (
    Statistics,
    check_statistics,
    realize,
)
from k4opt.frozen import FrozenMap, Json
from k4opt.geometry import Override
from k4opt.program import Settable
from k4opt.xmlio import Edit, xml_text


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _canonical_number(value: int | float) -> str:
    """A stable text for a number, equal for ``1``, ``1.0`` and ``1e0``; exact for any value."""
    # Both conversions are exact, so equal text means equal numerical value (10**23 differs
    # from 1e23, which is rounded). normalize() is avoided because it rounds to the context
    # precision.
    number = Decimal(value) if isinstance(value, int) else Decimal.from_float(value)
    sign, digits, exponent = number.as_tuple()
    assert isinstance(exponent, int)
    text = "".join(map(str, digits)).lstrip("0")
    if not text:
        return "0"  # also -0.0
    stripped = text.rstrip("0")
    exponent += len(text) - len(stripped)
    return f"{'-' if sign else ''}{stripped}e{exponent}"


def _check_number(value: object, name: str) -> int | float:
    if not _is_number(value):
        raise CandidateError(f"{name}: expected a number, got {value!r}")
    assert isinstance(value, (int, float))
    if isinstance(value, float) and not math.isfinite(value):
        raise CandidateError(f"{name}: value must be finite, got {value!r}")
    return value


def validate_value(parameter: Parameter, value: object) -> tuple[str, str]:
    """Return ``(tag, canonical value)`` of ``value`` for ``parameter``: whether the parameter
    takes it (its kind, and for a categorical parameter its choices), as
    :func:`validate_candidate` checks each; :class:`CandidateError` otherwise."""
    name = parameter.name
    if parameter.kind == "continuous":
        number = _check_number(value, name)
    elif parameter.kind == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise CandidateError(f"{name}: expected an integer, got {value!r}")
        number = value
    else:
        choices = parameter.choices or ()
        first = choices[0] if choices else ""  # they are all of one kind
        if isinstance(first, str):
            if not isinstance(value, str) or not parameter.offers(value):
                raise CandidateError(f"{name}: {value!r} is not one of {list(choices)!r}")
            return "str", value
        if isinstance(first, bool):
            if not isinstance(value, bool) or not parameter.offers(value):
                raise CandidateError(f"{name}: {value!r} is not one of {list(choices)!r}")
            return "bool", "true" if value else "false"
        number = _check_number(value, name)
        if not parameter.offers(number):
            raise CandidateError(f"{name}: {value!r} is not one of {list(choices)!r}")
        return "num", _canonical_number(number)
    return ("int" if parameter.kind == "integer" else "num"), _canonical_number(number)


def validate_candidate(
    spec: ProblemSpec, candidate: Mapping[str, Scalar]
) -> tuple[dict[str, Scalar], CandidateKey]:
    """Check ``candidate`` against every parameter; return it in problem order with its key."""
    if not isinstance(candidate, Mapping):
        raise CandidateError(f"candidate must be a mapping, got {type(candidate).__name__}")
    declared = [parameter.name for parameter in spec.parameters]
    bad_keys = [key for key in candidate if not isinstance(key, str)]
    if bad_keys:
        raise CandidateError(f"candidate keys must be strings, got {bad_keys!r}")
    unknown = [key for key in candidate if key not in declared]
    if unknown:
        raise CandidateError(f"candidate has unknown parameter(s): {', '.join(unknown)}")
    missing = [name for name in declared if name not in candidate]
    if missing:
        raise CandidateError(f"candidate is missing parameter(s): {', '.join(missing)}")
    values: dict[str, Scalar] = {}
    key: list[tuple[str, str, str, str]] = []
    for parameter, name in zip(spec.parameters, declared, strict=True):
        value = candidate[name]
        tag, canonical = validate_value(parameter, value)
        values[name] = value
        key.append((name, parameter.kind, tag, canonical))
    return values, tuple(key)


EXPRESSION_UNITS = (
    *("um", "mm", "cm", "m"),
    *("mrad", "rad", "deg"),
    *("MeV", "GeV", "TeV"),
    *("ns", "ms", "s"),
    "tesla",
)
"""The units a value is written with into a DD4hep expression (``6.0*mm``), in the geometry and
in a ddsim option; a parameter with another unit is refused when the problem is read."""


def expression(value: Scalar, unit: str | None) -> str:
    """``value`` as a DD4hep expression: ``6.0*mm`` with a unit, the number alone without one,
    ``true`` or ``false`` for a boolean, a string as it is."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value
    return repr(value) if unit is None else f"{value!r}*{unit}"


def stage_value(settable: Settable, parameter: Parameter, value: Scalar) -> Json:
    """``value`` of ``parameter`` as the option of a stage it sets holds it: ``{value, unit}``
    for a quantity, a DD4hep expression for a number with a unit that ddsim reads as text, the
    value itself otherwise."""
    if settable.form == "quantity":
        return {"value": value, "unit": parameter.unit}
    if settable.form == "expression" and parameter.unit is not None:
        return expression(value, parameter.unit)
    return value


def setting_value(parameter: Parameter, value: Scalar) -> Json:
    """``value`` of ``parameter`` as a setting it sets holds it: ``{value, unit}`` with a unit,
    as a problem writes a quantity, the value itself without one."""
    return value if parameter.unit is None else {"value": value, "unit": parameter.unit}


def _exact(parameter: Parameter, value: Scalar, where: str) -> None:
    """Refuse a number that a destination which reads it as a double would round."""
    if not _is_number(value):
        return
    try:
        exact = float(value) == value
    except OverflowError:
        exact = False
    if not exact:
        raise CandidateError(
            f"{parameter.name}: {value!r} is written into {where} as text that is read as a "
            "double, which cannot hold it exactly"
        )


@dataclass(frozen=True, slots=True)
class Configuration:
    """What one candidate sets wherever its parameters go: the text of each attribute of the
    geometry they set (``geometry``, in the order of
    :attr:`~k4opt.execution.spec.ProblemSpec.geometry_destinations`), every sample with each of its
    stages complete (``samples``) and every evaluator entry with its settings complete
    (``evaluators``, in problem order). Made from the problem and the candidate alone
    (:func:`configure`), so a record is checked against it without anything that ran."""

    geometry: tuple[str, ...]
    samples: Mapping[str, Sample]
    evaluators: tuple[EvaluatorSpec, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "geometry", tuple(self.geometry))
        object.__setattr__(self, "samples", FrozenMap(self.samples))
        object.__setattr__(self, "evaluators", tuple(self.evaluators))


def configure(
    spec: ProblemSpec,
    values: Mapping[str, Scalar],
    statistics: Statistics,
) -> Configuration:
    """The configuration of the candidate ``values`` (valid: :func:`validate_candidate`) evaluated
    with ``statistics``: each value written into every destination of its parameter, in the form
    the destination reads, each stage that makes events given the sample's number of them, and
    each stage that draws random numbers its own seed
    (:func:`~k4opt.execution.statistics.stage_seed`).

    A value in a file of a stage becomes one of its ``edits``: the text :func:`k4opt.xmlio.xml_text`
    writes, which is the text the candidate's copy of the file then holds.

    Nothing of ``spec`` changes; the stages and entries the candidate completes are new.
    Raises :class:`CandidateError` for statistics that do not fit the problem
    (:func:`~k4opt.execution.statistics.check_statistics`), for a number no double holds exactly
    where a destination reads it as text that is evaluated as a double (the geometry, a stage
    option), so that no record says a value the tool never used.
    """
    try:
        check_statistics(spec, statistics)
    except ProblemConfigError as exc:
        raise CandidateError(str(exc)) from None
    geometry: list[str] = []
    options: dict[tuple[str, str], dict[str, Json]] = {}
    edits: dict[tuple[str, str], list[Edit]] = {}
    settings: dict[str, dict[str, Json]] = {}
    for parameter, destination in spec.destinations:
        value = values[parameter.name]
        if isinstance(destination, GeometryDestination):
            _exact(parameter, value, destination.label)
            geometry.append(expression(value, parameter.unit))
        elif isinstance(destination, StageDestination):
            for sample in destination.samples:
                stage = spec.samples[sample].stages[destination.stage]
                assert stage.executor is not None  # a parameter sets options of stages that run
                settable = executors(destination.stage)[stage.executor].settable(destination.option)
                if settable.form != "text":
                    _exact(parameter, value, f"samples.{sample}.{destination.label}")
                written = stage_value(settable, parameter, value)
                options.setdefault((sample, destination.stage), {})[destination.option] = written
        elif isinstance(destination, FileDestination):
            for sample in destination.samples:  # its text is the value exactly
                edit = Edit(destination.file, destination.xpath, xml_text(value))
                edits.setdefault((sample, destination.stage), []).append(edit)
        else:
            written = setting_value(parameter, value)
            settings.setdefault(destination.evaluator, {})[destination.setting] = written
    samples = {
        name: replace(
            sample,
            stages={
                stage_name: realize(
                    _set(stage, options.get((name, stage_name)), edits.get((name, stage_name))),
                    spec,
                    name,
                    statistics,
                )
                for stage_name, stage in sample.stages.items()
            },
        )
        for name, sample in spec.samples.items()
    }
    evaluators = tuple(
        replace(entry, settings={**entry.settings, **settings[entry.binding]})
        if entry.binding in settings
        else entry
        for entry in spec.evaluators
    )
    return Configuration(tuple(geometry), samples, evaluators)


def _set(stage: Stage, options: Mapping[str, Json] | None, edits: list[Edit] | None) -> Stage:
    """``stage`` with the ``options`` and ``edits`` a candidate sets in it, if it sets any."""
    if options:
        stage = replace(stage, options={**stage.options, **options})
    if edits:
        stage = replace(stage, edits=tuple(edits))
    return stage


def geometry_overrides(problem: ResolvedProblem, configuration: Configuration) -> list[Override]:
    """The override of each attribute of the geometry the candidate of ``configuration`` is made
    with: first what the problem's ``geometry.set`` writes for every candidate, then what the
    candidate's parameters set, in the order of the problem's geometry destinations."""
    fixed = [
        Override(target=target.target, value=text, file=target.file)
        for target, text in zip(
            problem.set_targets, problem.spec.geometry_set.values(), strict=True
        )
    ]
    return fixed + [
        Override(target=target.target, value=text, file=target.file)
        for target, text in zip(problem.targets, configuration.geometry, strict=True)
    ]
