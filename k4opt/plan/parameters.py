"""The parameters of a study: what they change, their units and limits, and what is varied.

A parameter that nothing varies and that has no value changes nothing: what stands at its places
stays. So does one whose formula uses only such parameters.
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field, replace
from decimal import Context, Decimal
from typing import Literal, cast, get_args

from k4opt.ddsim import DdsimError
from k4opt.ddsim.command import option_args, settable_option
from k4opt.errors import XmlError
from k4opt.fields import near
from k4opt.frozen import Json
from k4opt.plan.formula import Formula, FormulaError, formula_of
from k4opt.study.document import ANOTHER_QUESTION, Document
from k4opt.study.errors import Code, Place, StudyError
from k4opt.study.reading import List, Map, Raw
from k4opt.study.samples import BEAM, check_free
from k4opt.study.schema import shown
from k4opt.study.values import NUMBER, UNITS, Interval, Quantity, Value, value_of
from k4opt.xmlio import check_file, check_xpath

type Domain = tuple[Value, ...] | Interval
"""What a parameter is varied over: these values, or all in an interval, with or without a step."""

type Kind = Literal["geometry", "simulation", "reconstruction", "measurements"]

_KINDS = get_args(Kind.__value__)
_OF_JOBS = ("directory", "geometry_option", "input_option")
_COMPARED = Context(prec=20)
"""What a formula gives is compared with fewer digits than it is computed with."""
_PI = Decimal("3.141592653589793238462643383279502884")


@dataclass(frozen=True, slots=True)
class Target:
    """A place that a parameter sets: the ``option`` of the geometry, of a stage (for all samples
    or for ``of`` alone) or of the measurement ``of``. ``unit``: it takes a bare number in it.
    With a ``file``, the place is the value that the XPath expression ``option`` selects in that
    file of the job's directory."""

    kind: Kind
    of: str | None
    option: str
    unit: str | None
    place: Place = field(compare=False)
    file: str | None = None

    def __str__(self) -> str:
        if self.kind == "measurements":
            return f"measurements.{self.of}.{self.option}"
        stage = f"{f'samples.{self.of}.' if self.of else ''}{self.kind}"
        return (
            f"{stage}.file {self.file} at {self.option}" if self.file else f"{stage}.{self.option}"
        )

    def holds_for(self, other: Target) -> bool:
        """Whether ``other`` is the same place, or that of one sample."""
        same = (self.kind, self.option, self.file) == (other.kind, other.option, other.file)
        return same and (self.of == other.of or (self.of is None and self.kind != "measurements"))

    def meets(self, other: Target) -> bool:
        """Whether both set the same thing: an entry of a map property is part of it."""
        same = (self.kind, self.of, self.file) == (other.kind, other.of, other.file)
        if self.file is not None:
            return same and self.option == other.option
        return same and _overlap(self.option, other.option)


@dataclass(frozen=True, slots=True)
class Parameter:
    """One parameter. ``unit`` is the base unit of its quantities, ``None`` if it has texts or
    booleans. ``varied`` if a scan or a search gives its values, and ``moves`` if they differ from
    one candidate to the next, which a formula can cause as well. ``known`` if every candidate has
    a value of it; otherwise what stands at its places stays."""

    name: str
    place: Place
    title: str
    unit: str | None
    targets: tuple[Target, ...]
    min: Quantity | None
    max: Quantity | None
    value: Value | None
    formula: Formula | None
    varied: bool = False
    moves: bool = False
    known: bool = False

    def beyond(self, value: Value) -> str | None:
        """The limit that ``value`` does not keep, in words."""
        if isinstance(value, Quantity):
            number = _COMPARED.plus(value.value)
            if self.min is not None and number < _COMPARED.plus(self.min.value):
                return f"below its min, {self.min}"
            if self.max is not None and number > _COMPARED.plus(self.max.value):
                return f"above its max, {self.max}"
        return None


@dataclass(frozen=True, slots=True)
class Parameters:
    """All parameters by name, each after those its formula uses, and what is varied: one mapping
    for a scan or a search, a second for the search inside each candidate."""

    each: Mapping[str, Parameter]
    levels: tuple[Mapping[str, Domain], ...]

    def reached(self, name: str) -> tuple[Target, ...]:
        """The places that change with ``name``, also through formulas."""
        return tuple(_reached(name, self.each))

    def values(self, chosen: Mapping[str, Value]) -> tuple[dict[str, Value], dict[str, str]]:
        """What each parameter is if those that are varied are ``chosen``, and why a candidate with
        these values cannot be built, by the parameter that says so."""
        values: dict[str, Value] = {}
        broken: dict[str, str] = {}
        for name, parameter in self.each.items():
            value = chosen.get(name, None if parameter.varied else parameter.value)
            if (formula := parameter.formula) is not None:
                used = {n: v for n in formula.names if isinstance(v := values.get(n), Quantity)}
                if len(used) < len(formula.names):
                    continue
                assert parameter.unit is not None
                try:
                    value = formula.value(used, parameter.unit)
                except FormulaError as exc:
                    broken[name] = str(exc)
                    continue
            if value is None:
                continue
            values[name] = value
            if limit := parameter.beyond(value):
                shown = value.rounded() if isinstance(value, Quantity) else value
                broken[name] = f"{name} is {shown}, {limit}"
        return values, broken


def parameters_of(document: Document) -> Parameters:
    """The parameters of ``document``."""
    data = document.data
    given = _section(data, "parameters")
    blocks = _blocks(data)
    levels = _levels(blocks, given, "scan" in data)
    reading = _Reading(given, levels, blocks, document.name)
    each = {name: reading.parameter(name) for name in reading.order()}
    _check_used(each, blocks)
    _check_places(data, each)
    each = {name: _limited(parameter, each) for name, parameter in each.items()}
    for name, parameter in each.items():
        for value, at in reading.values(name):
            if limit := parameter.beyond(value):
                raise _error("value-outside", f"{name}: {value} is {limit}", at)
            for target in parameter.targets:
                if target.kind == "simulation":
                    _check_option(target, value, at)
    if document.problem is not None:
        _check_problem(document.problem, each, blocks)
    result = Parameters(each, levels)
    for name, message in result.values({})[1].items():
        raise _error("value-outside", message, each[name].place)
    return result


def _error(code: Code, message: str, place: Place, hint: str | None = None) -> StudyError:
    return StudyError(code, message, place, hint)


def _section(data: Raw, *keys: str) -> Map:
    """The mapping that ``keys`` lead to, empty if there is none."""
    for key in keys:
        data = data.get(key) if isinstance(data, Map) else None
    return data if isinstance(data, Map) else Map()


# --- what is varied -------------------------------------------------------------------------------


def _blocks(data: Map) -> list[Map]:
    """Where a study varies parameters: its scan, or its search and the one inside."""
    if "scan" in data:
        return [_section(data, "scan")]
    search = _section(data, "optimize")
    inner = [_section(search, "inner")] if "inner" in search else []
    return [_section(level, "parameters") for level in (search, *inner) if level]


def _levels(blocks: list[Map], given: Map, scan: bool) -> tuple[dict[str, Domain], ...]:
    levels: list[dict[str, Domain]] = []
    for block in blocks:
        level: dict[str, Domain] = {}
        for name, raw in block.items():
            place = block.places[name]
            if name not in given:
                hint = (
                    near(name, given)
                    if given
                    else "give it under parameters:, or include: a file that has it"
                )
                raise _error("parameter-invalid", f"there is no parameter {name}", place, hint)
            if any(name in other for other in levels):
                message = f"{name} is varied in the search and in the one inside it"
                raise _error("parameter-invalid", message, place)
            domain = _domain(raw, place)
            if scan and isinstance(domain, Interval):
                if domain.step is None:
                    message = f"a scan needs values of {name}, got {domain}"
                    raise _error("parameter-invalid", message, place, "give a list, or add step:")
                domain = domain.values()
            level[name] = domain
        levels.append(level)
    return tuple(levels)


def _domain(raw: Raw, place: Place) -> Domain:
    if not isinstance(raw, List):
        value = value_of(raw, place)
        assert isinstance(value, Interval)  # by the shape of the file
        return value
    values: dict[Value, None] = {}
    for item, at in zip(raw, raw.places, strict=True):
        value = value_of(item, at)
        if value in values:
            raise _error("value-invalid", f"{shown(item)} is given twice", at)
        values[value] = None
    return tuple(values)


# --- the parameters themselves --------------------------------------------------------------------


class _Reading:
    """Reads the parameters, each after those that its formula uses."""

    def __init__(
        self, given: Map, levels: tuple[dict[str, Domain], ...], blocks: list[Map], study: str
    ) -> None:
        self.given, self.blocks, self.study = given, blocks, study
        self.domains = {name: domain for level in levels for name, domain in level.items()}
        self.done: dict[str, Parameter] = {}
        self.unsure = set[str]()  # those without a value, a limit or a unit: nothing says which
        self.formulas: dict[str, Formula] = {}
        for name, entry in given.items():
            text = _section(given, name).get("formula")
            if isinstance(text, str):
                assert isinstance(entry, Map)
                self.formulas[name] = formula_of(text, entry.places["formula"])
        if "sqrt" in given:
            message = "sqrt is the root in a formula: give the parameter another name"
            raise _error("name-invalid", message, given.places["sqrt"])

    def order(self) -> Iterator[str]:
        """All names, those that a formula uses before the parameter that it gives."""
        done = set[str]()

        def visit(name: str, chain: tuple[str, ...]) -> Iterator[str]:
            if name in chain:
                loop = " > ".join([*chain[chain.index(name) :], name])
                message = f"parameters follow from each other: {loop}"
                raise _error("formula-invalid", message, self.formulas[name].place)
            if name in done:
                return
            for used in self.formulas[name].names if name in self.formulas else ():
                if used not in self.given:
                    at, hint = self.formulas[name].place, near(used, self.given)
                    message = f"the formula of {name} uses {used}, which is no parameter"
                    raise _error("formula-invalid", message, at, hint)
                yield from visit(used, (*chain, name))
            done.add(name)
            yield name

        for name in self.given:
            yield from visit(name, ())

    def parameter(self, name: str) -> Parameter:
        entry, place = _section(self.given, name), self.given.places[name]
        formula, varied = self.formulas.get(name), name in self.domains
        given = {
            key: (value_of(entry[key], entry.places[key]), entry.places[key])
            for key in ("value", "min", "max")
            if key in entry
        }
        if formula is not None:
            self._check_formula(name, formula, entry, varied)
        unit, written, where = self._unit(name, formula, given)
        ends = {key: value for key, (value, _) in given.items()}
        for key in ("min", "max"):
            if key in ends and not isinstance(ends[key], Quantity):
                message = f"{name} has a {key}, but its values are no quantities"
                raise _error("value-invalid", message, given[key][1])
        low, high = (cast(Quantity | None, ends.get(key)) for key in ("min", "max"))
        if low is not None and high is not None and low.value > high.value:
            message = f"max of {name}, {high}, is below its min, {low}"
            raise _error("value-outside", message, given["max"][1])
        used = [self.done[each] for each in formula.names] if formula else []
        said_by = where if where is not None and where.file == self.study else None
        targets = tuple(_targets(name, entry, unit, written, said_by))
        if name not in self.unsure:
            _check_units(name, targets, unit, written, formula is not None, said_by)
        parameter = Parameter(
            name=name,
            place=place,
            title=str(entry.get("title", name)),
            unit=unit,
            targets=targets,
            min=low,
            max=high,
            value=ends.get("value"),
            formula=formula,
            varied=varied,
            moves=varied or any(each.moves for each in used),
            known=varied or "value" in ends or any(each.known for each in used),
        )
        self.done[name] = parameter
        return parameter

    def values(self, name: str) -> Iterator[tuple[Value, Place]]:
        """The values that the study gives ``name``: its own, and those it is varied over."""
        entry = _section(self.given, name)
        if "value" in entry:
            yield value_of(entry["value"], entry.places["value"]), entry.places["value"]
        for block in self.blocks:
            if name in block:
                domain = self.domains[name]
                ends = (domain.min, domain.max) if isinstance(domain, Interval) else domain
                yield from ((value, block.places[name]) for value in ends)

    def _unit(
        self,
        name: str,
        formula: Formula | None,
        given: Mapping[str, tuple[Value, Place]],
    ) -> tuple[str | None, str, Place | None]:
        """The base unit of ``name``, the first unit it is written in, and where that is."""
        found = list(self.values(name))
        found += [each for key, each in given.items() if key != "value"]
        # what another file offers is taken as right, and the study's own is compared with it
        found.sort(key=lambda each: each[1].file == self.study)
        if formula is not None and not self.unsure.intersection(formula.names):
            units = {}
            for used in formula.names:
                if (unit := self.done[used].unit) is None:
                    message = f"{used} is no quantity, so no formula can use it"
                    raise _error("formula-invalid", message, formula.place)
                units[used] = unit
            unit = formula.unit(units)
            for value, at in found:
                if not isinstance(value, Quantity) or value.unit != unit:
                    of = "has no unit" if unit == NUMBER else f"is in {unit}"
                    raise _error("unit-wrong", f"{name} {of} by its formula, got {value}", at)
            return unit, unit, None
        if not found:
            self.unsure.add(name)
            return NUMBER, NUMBER, None
        first, where = found[0]
        for value, at in found:
            if _kind(value) != _kind(first):
                there = f"{where.file}:{where.line}"
                message = f"{name} is {_kind(first)} at {there}, and {_kind(value)} here"
                seen = {each.written for each, _ in found if isinstance(each, Quantity)}
                bare = isinstance(value, Quantity) and value.written == NUMBER
                others = seen - {NUMBER}
                hint = f"write {value} {others.pop()}" if bare and len(others) == 1 else None
                if hint and hint.endswith("%") and 0 < abs(cast(Quantity, value).value) <= 1:
                    hint += (
                        f", or {replace(cast(Quantity, value), written='%')} if it is a share of 1"
                    )
                raise _error("unit-wrong", f"{message}: {_plain(value)}", at, hint)
        if isinstance(first, Quantity):
            return first.unit, first.written, where
        return None, NUMBER, where

    def _check_formula(self, name: str, formula: Formula, entry: Map, varied: bool) -> None:
        if not formula.names:
            hint = "write what it comes to as value:"
            message = f"the formula of {name} uses no parameter"
            raise _error("formula-invalid", message, formula.place, hint)
        if "value" in entry:
            message = f"{name} has a value and a formula"
            raise _error("parameter-invalid", message, entry.places["value"])
        if varied:
            block = next(block for block in self.blocks if name in block)
            message = f"{name} follows from its formula"
            hint = f"vary {', '.join(formula.names)}"
            raise _error("parameter-invalid", message, block.places[name], hint)
        known = {each: self.done[each].known for each in formula.names}
        if any(known.values()) and not all(known.values()):
            missing = next(each for each in formula.names if not known[each])
            message = f"the formula of {name} uses {missing}, which has no value here"
            at = self.done[missing].place
            raise _error("parameter-invalid", message, at, f"give {missing} a value:, or vary it")


def _kind(value: Value) -> str:
    match value:
        case bool():
            return "true or false"
        case str():
            return "a text"
        case Quantity(unit=unit, written=written):
            if unit == NUMBER:
                return "in %" if written == "%" else "without a unit"
            return f"in {unit}"
    raise AssertionError(value)  # an interval is no value of a parameter


def _plain(value: Value) -> str:
    return str(value).lower() if isinstance(value, bool) else str(value)


# --- where they go --------------------------------------------------------------------------------


def _targets(
    name: str, entry: Map, of_unit: str | None, written: str, said_by: Place | None
) -> Iterator[Target]:
    """The places that the parameter ``name`` sets. ``said_by``: where the study says its unit."""
    if "sets" not in entry:
        return
    raw, at = entry["sets"], entry.places["sets"]
    for item, place in zip(raw, raw.places, strict=True) if isinstance(raw, List) else [(raw, at)]:
        if isinstance(item, Map) and "xpath" in item:
            yield _in_file(item, of_unit is not None and written != NUMBER, written, said_by)
            continue
        for text, unit, where in (
            [(key, str(unit), item.places[key]) for key, unit in item.items()]
            if isinstance(item, Map)
            else [(str(item), None, place)]
        ):
            target = _target(name, text, unit, where)
            has_unit = of_unit is not None and written != NUMBER
            if target.kind == "reconstruction" and unit is None and has_unit:
                message = f"{text} takes a bare number, so say in which unit"
                inside = f"{_quoted(text)}: {_quoted(written)}"
                hint = f"sets: {{{inside}}}, if the algorithm expects {written}"
                raise _error("unit-missing", message, _nearer(where, said_by), hint)
            yield target


def _in_file(item: Map, has_unit: bool, written: str, said_by: Place | None) -> Target:
    """The value in an XML file of a job that ``item`` names: ``{reconstruction.file: FILE,
    xpath: EXPRESSION}``, with ``unit:`` for a parameter with one."""
    key = next(key for key in item if key not in ("xpath", "unit"))
    file, xpath, unit = str(item[key]), str(item["xpath"]), item.get("unit")
    stage = key.removesuffix(".file")
    kind, of = stage, None
    if stage.startswith("samples."):
        _, of, kind = stage.split(".", 2)
    place = item.places[key]
    if kind == "simulation":
        message = f"{key}: ddsim runs from no directory of its own, so no parameter sets its files"
        raise _error(
            "place-invalid", message, place, "write the options of ddsim: simulation.OPTION"
        )
    if kind != "reconstruction":
        hint = "reconstruction.file, or samples.NAME.reconstruction.file"
        raise _error("place-invalid", f"{key} is no place that a parameter can set", place, hint)
    try:
        check_file(file)
    except XmlError as exc:
        raise _error("place-invalid", str(exc), place) from None
    try:
        check_xpath(xpath)
    except XmlError as exc:
        raise _error("place-invalid", str(exc), item.places["xpath"]) from None
    if unit is None and has_unit:
        message = f"{file} takes a bare number, so say in which unit"
        hint = f"add unit: {written}, if the job expects {written}"
        raise _error("unit-missing", message, _nearer(place, said_by), hint)
    target_unit = None if unit is None else str(unit)
    return Target("reconstruction", of, xpath, target_unit, place, file)


def _check_units(
    name: str,
    targets: tuple[Target, ...],
    unit: str | None,
    written: str,
    formula: bool,
    said_by: Place | None,
) -> None:
    """Raise for a place that is given ``name`` in a unit it cannot be converted to."""
    for target in targets:
        if target.unit is None:
            continue
        base = UNITS[target.unit][0]
        bare = target.unit == "%" and written == NUMBER and not formula
        if (unit == base and not bare) or {unit, base} == {"deg", "rad"}:
            continue
        what = "has no unit" if unit == NUMBER else f"is in {unit}" if unit else "is no quantity"
        message = f"{target} is given in {target.unit}, and {name} {what}"
        raise _error("unit-wrong", message, _nearer(target.place, said_by))


def _nearer(place: Place, said_by: Place | None) -> Place:
    """Where a mistake is: at ``place``, or where the study says the unit, if ``place`` is in
    another file."""
    return said_by if said_by is not None and said_by.file != place.file else place


def _target(name: str, text: str, unit: str | None, place: Place) -> Target:
    kind, _, option = text.partition(".")
    of = None
    if kind in ("samples", "measurements"):
        of, _, option = option.partition(".")
    if kind == "samples":
        kind, _, option = option.partition(".")
        if kind and kind not in ("simulation", "reconstruction"):
            message = f"{name} would change which events are asked for: {text}"
            raise _error("place-invalid", message, place, f"list the values in the sample {of}")
    if kind not in _KINDS or option in ("", "with") or of == "":
        hint = (
            "geometry.CONSTANT, simulation.OPTION, reconstruction.ALGORITHM.PROPERTY, "
            "samples.NAME.simulation.OPTION or measurements.NAME.SETTING"
        )
        if kind == "constants" and option:
            hint = f"write geometry.{option}"
        raise _error("place-invalid", f"{text} is no place that a parameter can set", place, hint)
    if option.startswith("with."):
        hint = f"write {text.replace('.with.', '.', 1)}"
        raise _error("place-invalid", f"{text}: with is not part of a place", place, hint)
    if option == "use" or (kind == "reconstruction" and option in _OF_JOBS):
        message = f"{text} is no option, so no parameter can change it"
        raise _error("place-invalid", message, place, "write a study for each, and compare them")
    if kind == "simulation":
        if option in BEAM:
            message = f"{name} would change which events are asked for: {text}"
            raise _error("place-invalid", message, place)
        check_free(option, place)
        try:
            settable_option(option)
        except DdsimError as exc:
            raise _error("option-refused", str(exc), place) from None
    return Target(cast(Kind, kind), of, option, unit, place)


def _check_option(target: Target, value: Value, at: Place) -> None:
    """Raise if ddsim cannot be given ``value`` for its option ``target``."""
    given: Json = value if isinstance(value, bool | str) else str(value)
    if isinstance(value, Quantity) and (target.unit is not None or value.unit == NUMBER):
        given = value.to(target.unit or NUMBER)
    try:
        option_args({target.option: given})
    except DdsimError as exc:
        raise _error("option-refused", str(exc), at) from None


def _quoted(text: str) -> str:
    return f"'{text}'" if re.search(r"[\[\]{},%]", text) else text


def _overlap(one: str, other: str) -> bool:
    return one == other or one.startswith(f"{other}[") or other.startswith(f"{one}[")


def _limited(parameter: Parameter, each: Mapping[str, Parameter]) -> Parameter:
    """``parameter`` within the limits of the others that name a place it sets, too: they hold for
    the place, also where those others have no value."""
    for other in each.values():
        if not parameter.known or other.known or (other.min is other.max is None):
            continue
        for target, its in itertools.product(parameter.targets, other.targets):
            if not its.holds_for(target):
                continue
            ends: dict[str, Quantity | None] = {}
            for key, pick in (("min", max), ("max", min)):
                own, limit = getattr(parameter, key), getattr(other, key)
                if limit is not None:
                    limit = _as_given(limit, its, target, parameter.unit)
                    if limit is None:
                        message = f"{parameter.name} sets {target} as {other.name} does, which has "
                        message += f"the {key} {getattr(other, key)}: they do not fit together"
                        raise _error("unit-wrong", message, target.place)
                found = [end for end in (own, limit) if end is not None]
                ends[key] = pick(found, key=lambda end: end.value, default=None)
            parameter = replace(parameter, min=ends["min"], max=ends["max"])
    return parameter


def _as_given(limit: Quantity, by: Target, to: Target, unit: str | None) -> Quantity | None:
    """The value in ``unit`` with which ``to`` receives what ``by`` does for ``limit``."""

    def number(unit: str) -> Decimal:
        base, exponent = UNITS[unit]
        value = limit.value
        if base != limit.unit:
            value = value * _PI / 180 if base == "rad" else value * 180 / _PI
        return value.scaleb(-exponent)

    if by.unit is not None:
        limit = Quantity(number(by.unit), NUMBER, NUMBER)
    if to.unit is not None:
        if limit.unit != NUMBER:
            return None
        base, exponent = UNITS[to.unit]
        limit = Quantity(limit.value.scaleb(exponent), base, to.unit)
    if {limit.unit, unit} == {"deg", "rad"}:
        assert unit is not None
        limit = Quantity(number(unit), unit, unit)
    limit = replace(limit, value=_COMPARED.plus(limit.value))  # there and back, 30 deg stay 30 deg
    return limit if limit.unit == unit else None


def _reached(name: str, each: Mapping[str, Parameter]) -> Iterator[Target]:
    """The places that change with ``name``: its own, and those of the formulas that use it."""
    reached = {name}
    for other in each.values():  # those that a formula uses come first
        if other.formula is not None and reached & set(other.formula.names):
            reached.add(other.name)
        if other.name in reached:
            yield from other.targets


def _check_used(each: Mapping[str, Parameter], blocks: list[Map]) -> None:
    """Raise for a parameter that is varied and changes nothing."""
    for name, parameter in each.items():
        if not parameter.varied:
            continue
        if not any(True for _ in _reached(name, each)):
            place = next(block.places[name] for block in blocks if name in block)
            message = f"{name} is varied, but sets nothing, and no formula uses it for what is set"
            raise _error("parameter-invalid", message, place, f"add sets: to {name}")


def _check_places(data: Map, each: Mapping[str, Parameter]) -> None:
    """Raise for a place that is given twice, does not exist, or is hidden by a sample's own."""
    samples = _section(data, "samples")
    seen: list[tuple[Target, str]] = []
    for name, parameter in each.items():
        for target in parameter.targets:
            if target.of is not None:
                section = "measurements" if target.kind == "measurements" else "samples"
                if parameter.known and target.of not in (there := _section(data, section)):
                    what = f"there is no {section.removesuffix('s')} {target.of}"
                    raise _error("reference-unknown", what, target.place, near(target.of, there))
            for other, owner in seen:
                used = owner == name or (parameter.known and each[owner].known)
                if used and target.meets(other):
                    both = f"{owner} and {name} both set {target}"
                    message = both if owner != name else f"{name} sets {target} twice"
                    raise _error("place-shared", message, target.place)
            seen.append((target, name))
            options = _options(data, target) if target.file is None else Map()
            if parameter.known and not parameter.moves and target.option in options:
                message = f"{target} is given here, and by the parameter {name}"
                at = options.places[target.option]
                raise _error("place-shared", message, at, "give it once")
    for target, name in seen:
        if target.of is not None or target.kind == "geometry" or not each[name].known:
            continue
        for sample in samples:
            own = _section(samples, sample, target.kind)
            message = f"{name} does not reach the sample {sample}"
            for option in _section(own, "with") if target.file is None else ():
                if _overlap(option, target.option):
                    at = _section(own, "with").places[option]
                    raise _error("place-shared", f"{message}, which sets {target} itself", at)
            for other, owner in seen:
                same = other.of == sample and other.kind == target.kind
                if same and target.meets(replace(other, of=None)) and each[owner].known:
                    raise _error("place-shared", f"{message}, where {owner} sets it", other.place)
            use = own.get("use")
            if use is not None and use != _section(data, target.kind).get("use"):
                hint = f"name the samples it is for: samples.NAME.{target}"
                message += ", which has a reconstruction of its own"
                raise _error("place-invalid", message, target.place, hint)


def _options(data: Map, target: Target) -> Map:
    """What the study writes itself where ``target`` is."""
    if target.kind == "measurements":
        return _section(data, "measurements", str(target.of), "with")
    if target.of is not None:
        return _section(data, "samples", target.of, target.kind, "with")
    return _section(data, target.kind, "with")


# --- a study of a problem -------------------------------------------------------------------------


def _check_problem(problem: Map, each: Mapping[str, Parameter], blocks: list[Map]) -> None:
    """Raise if a parameter of the study changes what the problem says, or changes the detector or
    its reconstruction for every candidate alike: that would be another problem."""
    theirs, varied = _section(problem, "parameters"), {n for b in _blocks(problem) for n in b}
    for name, parameter in each.items():
        if name in theirs:
            if parameter.varied and name not in varied:
                place = next(block.places[name] for block in blocks if name in block)
                offered = {other: each[other] for other in each if other in theirs}
                _check_offered(problem, parameter, offered, place)
            continue
        if not parameter.known:
            continue
        for target in parameter.targets:
            if _is_own(problem, target):
                continue
            hint = ANOTHER_QUESTION
            if target.of is not None:
                message = f"{target} belongs to the problem"
            elif target.kind == "simulation":
                message = f"{target} changes the samples of the problem"
                hint = f"for a sample of the study itself: samples.NAME.{target}"
            elif _says(problem, target):
                message = f"{target} is fixed by the problem"
            elif not parameter.moves:
                message = f"{name} changes {target} in every candidate, which changes the problem"
                which = parameter.formula.names[0] if parameter.formula else name
                hint = f"to judge a changed {target.kind}, scan it: scan: {{{which}: [...]}}"
            else:
                continue
            raise _error("problem-fixed", message, target.place, hint)


def _check_offered(
    problem: Map, parameter: Parameter, each: Mapping[str, Parameter], place: Place
) -> None:
    """Raise if a study varies ``parameter``, one of ``each`` of the problem, at ``place``, and
    changes with it what the problem says: an option it writes, or a value that is not of the
    detector or of the reconstruction, but only of its events and measurements."""
    reached = [target for target in _reached(parameter.name, each) if not _is_own(problem, target)]
    stated = "value" in _section(problem, "parameters", parameter.name)
    stated &= all(target.kind in ("simulation", "measurements") for target in reached)
    for target in reached:
        if stated or _says(problem, target):
            message = f"{parameter.name} changes {target}, which the problem says"
            raise _error("problem-fixed", message, place, ANOTHER_QUESTION)


def _is_own(problem: Map, target: Target) -> bool:
    """Whether ``target`` is of a sample or a measurement that ``problem`` does not have."""
    section = "measurements" if target.kind == "measurements" else "samples"
    return target.of is not None and target.of not in _section(problem, section)


def _says(problem: Map, target: Target) -> bool:
    """Whether ``problem`` writes itself what ``target`` changes, for one sample or for all."""
    if target.file is not None:
        return False
    given = [_options(problem, target)]
    if target.kind != "measurements":
        given.append(_section(problem, target.kind, "with"))
    return any(_overlap(target.option, key) for options in given for key in options)
