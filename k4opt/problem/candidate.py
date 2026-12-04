"""A candidate's values, as the problem defines them.

A candidate maps the name of each parameter to a value. :func:`validate_candidate` checks it
against the parameters' domains and keys it (:data:`~k4opt.evaluation.CandidateKey`),
problem-aware, so that ``True``, ``1`` and ``1.0`` are told apart where the parameter does;
:func:`parse_candidate` reads it from ``NAME=VALUE`` strings (``k4opt evaluate --param``)
exactly. :func:`configure` writes each value wherever its parameter sends it, into a
:class:`Configuration`: the geometry's attributes (as overrides, :func:`geometry_overrides`),
the options of stages, the values in their files (as the stages' ``edits``) and the settings of
evaluators.

A *replicate* of a candidate is the same candidate on other events: replicate ``r > 0`` gives
each stage with a seed the seed :func:`replicate_seed` derives from it, and so new events where
the events come from that seed alone (a particle gun fired by ddsim). Replicate 0 is the
problem's own seeds.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal

from k4opt.evaluation import (
    CandidateKey,
    Scalar,
)
from k4opt.frozen import FrozenMap, Json
from k4opt.geometry import Override
from k4opt.problem.errors import CandidateError
from k4opt.problem.models import (
    Domain,
    EvaluatorSpec,
    FileDestination,
    GeometryDestination,
    Parameter,
    ProblemSpec,
    ResolvedProblem,
    Sample,
    Stage,
    StageDestination,
    fixed_events,
)
from k4opt.problem.stages import executors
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
    :func:`validate_candidate` checks each; :class:`CandidateError` otherwise. A study's search
    domain is checked apart (:func:`in_domain`)."""
    name = parameter.name
    if parameter.kind == "continuous":
        number = _check_number(value, name)
    elif parameter.kind == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise CandidateError(f"{name}: expected an integer, got {value!r}")
        number = value
    else:
        choices = parameter.choices or ()
        if all(isinstance(choice, str) for choice in choices):
            if not isinstance(value, str) or value not in choices:
                raise CandidateError(f"{name}: {value!r} is not one of {list(choices)!r}")
            return "str", value
        if all(isinstance(choice, bool) for choice in choices):
            if not isinstance(value, bool) or value not in choices:
                raise CandidateError(f"{name}: {value!r} is not one of {list(choices)!r}")
            return "bool", "true" if value else "false"
        number = _check_number(value, name)
        if not any(number == choice for choice in choices):
            raise CandidateError(f"{name}: {value!r} is not one of {list(choices)!r}")
        return "num", _canonical_number(number)
    return ("int" if parameter.kind == "integer" else "num"), _canonical_number(number)


def in_domain(parameter: Parameter, domain: Domain, value: object) -> None:
    """Raise :class:`CandidateError` unless ``value``, one ``parameter`` takes, is in the search
    ``domain``: between its bounds, or one of its choices (of the same type: 1, 1.0 and True are
    different values)."""
    tag, canonical = validate_value(parameter, value)
    name = parameter.name
    if domain.bounds is not None:
        low, high = domain.bounds
        assert isinstance(value, (int, float))
        if not low <= value <= high:
            raise CandidateError(f"{name}: {value!r} is outside the bounds [{low}, {high}]")
        return
    assert domain.choices is not None
    # the very values the study gives: 2 is no choice of [1.0, 2.0], nor 2.0 of [1, 2]
    if not any(
        type(choice) is type(value) and validate_value(parameter, choice) == (tag, canonical)
        for choice in domain.choices
    ):
        raise CandidateError(f"{name}: {value!r} is not one of {list(domain.choices)!r}")


def with_defaults(
    spec: ProblemSpec,
    candidate: Mapping[str, Scalar],
    defaults: Mapping[str, Scalar] | None = None,
    unsettled: Mapping[str, str] | None = None,
) -> dict[str, Scalar]:
    """``candidate`` with the reference value of each parameter it gives no value: from
    ``defaults`` (:attr:`~k4opt.problem.models.ResolvedProblem.defaults`, which holds those the
    geometry gives too), else its ``default``; a parameter without either stays missing, which
    :func:`validate_candidate` refuses. Raises :class:`CandidateError` for a missing parameter
    whose default is the geometry's when the geometry gives it none, with why (``unsettled``:
    :attr:`~k4opt.problem.models.ResolvedProblem.unsettled`)."""
    if not isinstance(candidate, Mapping):  # validate_candidate says so
        return candidate
    found = dict(candidate)
    for parameter in spec.parameters:
        if parameter.name in found:
            continue
        if defaults is not None and parameter.name in defaults:
            found[parameter.name] = defaults[parameter.name]
        elif unsettled is not None and parameter.name in unsettled:
            raise CandidateError(
                f"{parameter.name}: given no value, and its default is not known: "
                f"{unsettled[parameter.name]}, or give the parameter a value"
            )
        elif parameter.default is not None:
            found[parameter.name] = parameter.default
    return found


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
        raise CandidateError(
            f"candidate is missing parameter(s): {', '.join(missing)}, which have no default "
            "(give them a value, or the problem a default)"
        )
    values: dict[str, Scalar] = {}
    key: list[tuple[str, str, str, str]] = []
    for parameter, name in zip(spec.parameters, declared, strict=True):
        value = candidate[name]
        tag, canonical = validate_value(parameter, value)
        values[name] = value
        key.append((name, parameter.kind, tag, canonical))
    return values, tuple(key)


_INTEGER = re.compile(r"[+-]?[0-9]+")
_DECIMAL = re.compile(r"[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)?")


def _int(name: str, text: str) -> int:
    """``int(text)`` for a text that matches ``_INTEGER``."""
    try:
        return int(text)
    except ValueError:  # more digits than Python converts (sys.get_int_max_str_digits())
        raise CandidateError(f"{name}: {text[:20]}... has too many digits") from None


def _parse_value(parameter: Parameter, text: str) -> Scalar:
    """The value ``text`` stands for, read according to the kind of ``parameter``."""
    name = parameter.name
    choices = parameter.choices or ()
    if parameter.kind == "categorical" and all(isinstance(c, str) for c in choices):
        return text
    if parameter.kind == "categorical" and all(isinstance(c, bool) for c in choices):
        if text not in ("true", "false"):
            raise CandidateError(f"{name}: expected true or false, got {text!r}")
        return text == "true"
    if parameter.kind == "integer":
        if not _INTEGER.fullmatch(text):
            raise CandidateError(f"{name}: expected an integer, got {text!r}")
        return _int(name, text)
    if not _DECIMAL.fullmatch(text):
        raise CandidateError(f"{name}: expected a number, got {text!r}")
    if parameter.kind == "categorical":
        # Compare with the declared choices exactly (Decimal vs int or float is exact), and
        # return the choice itself: float(text) would merge 2**53 and 2**53+1.
        exact = Decimal(text)
        numeric = [c for c in choices if not isinstance(c, bool)]
        for choice in numeric:
            if exact == choice:
                return choice
        for choice in numeric:  # a float choice such as 1e23 is not the decimal 10**23 ...
            # ... so also accept its shortest decimal spelling, never a rounded neighbor
            if (
                isinstance(choice, float)
                and math.isfinite(choice)
                and exact == Decimal(repr(choice))
            ):
                return choice
        # never round an unmatched value into a neighboring choice
        raise CandidateError(f"{name}: {text!r} is not one of {list(choices)!r}")
    if _INTEGER.fullmatch(text):
        # an integer literal stays exact where float would change it (above 2**53) or overflow
        number = _int(name, text)
        try:
            return float(number) if float(number) == number else number
        except OverflowError:
            return number
    return float(text)


def parse_candidate(
    spec: ProblemSpec, assignments: Sequence[str], option: str = "--param"
) -> dict[str, Scalar]:
    """The candidate ``NAME=VALUE`` strings give, each value read as its parameter's kind; an
    error names them as given by ``option``."""
    by_name = {p.name: p for p in spec.parameters}
    candidate: dict[str, Scalar] = {}
    for assignment in assignments:
        name, equals, text = assignment.partition("=")  # a name holds no "=", a value may
        if not equals:
            raise CandidateError(f"{option} {assignment!r}: expected NAME=VALUE")
        if name in candidate:
            raise CandidateError(f"{option} {name} is given more than once")
        parameter = by_name.get(name)
        # an unknown name is reported by the candidate validation, with the known ones
        candidate[name] = text if parameter is None else _parse_value(parameter, text)
    return candidate


EXPRESSION_UNITS = ("um", "mm", "cm", "m", "mrad", "rad", "deg", "MeV", "GeV", "TeV")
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
    :attr:`~k4opt.problem.ProblemSpec.geometry_destinations`), every sample with each of its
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


def check_fixed(spec: ProblemSpec, fixed: Mapping[str, Scalar]) -> None:
    """Raise :class:`CandidateError` unless each of ``fixed`` is a parameter of ``spec`` with a
    value in its domain (which parameters a study may fix is the study's to say)."""
    by_name = {parameter.name: parameter for parameter in spec.parameters}
    for name, value in fixed.items():
        if name not in by_name:
            raise CandidateError(
                f"fixed: {name} is no parameter of the problem; its parameters are "
                f"{', '.join(by_name)}"
            )
        try:
            validate_value(by_name[name], value)
        except CandidateError as exc:
            raise CandidateError(f"fixed: {exc}") from None


REPLICATES = 2**31
"""How many replicates a candidate has (0 to ``REPLICATES - 1``): as many as there are seeds of
31 bits, which every program takes, so that each has seeds of its own."""

_STRIDE = 0x9E3779B1  # odd, so that replicate -> seed is one-to-one modulo 2**31


def replicate_seed(seed: int, replicate: int) -> int:
    """The seed of replicate ``replicate`` of a stage whose problem seed is ``seed``: ``seed``
    itself for replicate 0, otherwise ``seed + replicate * K`` modulo 2**31 for an odd ``K``, the
    same on every machine. Two replicates below :data:`REPLICATES` never share a seed: the stride
    is odd, so ``replicate * K`` takes each value modulo 2**31 once."""
    if replicate == 0:
        return seed
    return (seed + replicate * _STRIDE) % REPLICATES


def check_replicate(spec: ProblemSpec, replicate: object) -> int:
    """``replicate`` as a replicate of the candidates of ``spec``: an integer from 0 to
    :data:`REPLICATES` - 1, and above 0 only if the problem makes events from seeds (a stage with
    a seed: a simulation by ddsim) and every sample makes its events from its seeds, its
    generation fired by the particle gun inside ddsim and no stage given as a file: a new seed of
    events read from a file is not new events, and without a seed no replicate differs. Raises
    :class:`CandidateError`."""
    if (
        isinstance(replicate, bool)
        or not isinstance(replicate, int)
        or not 0 <= replicate < REPLICATES
    ):
        raise CandidateError(
            f"replicate must be an integer from 0 to {REPLICATES - 1}, got {replicate!r}"
        )
    if replicate == 0:
        return 0
    reason = fixed_events(spec.samples)
    if reason is not None:
        raise CandidateError(f"replicate {replicate}: {reason}, so it has no replicates")
    return replicate


def configure(spec: ProblemSpec, values: Mapping[str, Scalar], replicate: int = 0) -> Configuration:
    """The configuration of the candidate ``values`` (valid: :func:`validate_candidate`): each
    value written into every destination of its parameter, in the form the destination reads,
    and, for ``replicate`` above 0 (checked: :func:`check_replicate`), each stage's seed replaced
    by the one :func:`replicate_seed` derives from it.

    A value in a file of a stage becomes one of its ``edits``: the text :func:`k4opt.xmlio.xml_text`
    writes, which is the text the candidate's copy of the file then holds.

    Nothing of ``spec`` changes; the stages and entries the candidate completes are new.
    Raises :class:`CandidateError` for a number no double holds exactly where a destination
    reads it as text that is evaluated as a double (the geometry, a stage option), so that no
    record says a value the tool never used, and for a replicate the problem cannot have.
    """
    replicate = check_replicate(spec, replicate)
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
                assert stage.executor is not None  # parse_problem: a stage that runs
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
                stage_name: _replicated(
                    _set(stage, options.get((name, stage_name)), edits.get((name, stage_name))),
                    replicate,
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


def _replicated(stage: Stage, replicate: int) -> Stage:
    """``stage`` with the seed of ``replicate``."""
    if replicate == 0 or stage.seed is None:
        return stage
    return replace(stage, seed=replicate_seed(stage.seed, replicate))


def geometry_overrides(problem: ResolvedProblem, configuration: Configuration) -> list[Override]:
    """The override of each attribute of the geometry the candidate of ``configuration`` sets,
    in the order of the problem's geometry destinations."""
    return [
        Override(target=target.target, value=text, file=target.file)
        for target, text in zip(problem.targets, configuration.geometry, strict=True)
    ]
