"""Whether a study can run here: its detector, its files and its collections are looked at.

:func:`check` opens what the study names and starts no simulation. It raises for what cannot work
for any candidate, and notes what is only known later.
"""

from __future__ import annotations

import ast
import contextlib
import itertools
import json
import math
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path, PurePosixPath
from random import Random

from k4opt import event_files, k4run, xmlio, xrootd
from k4opt.ddsim import DdsimError, output_collections
from k4opt.ddsim.command import PHYSICS_LIST, option_args
from k4opt.ddsim.command import settable_option as settable_in_ddsim
from k4opt.ddsim.steering import PHYSICS_LISTS, options_of
from k4opt.errors import XmlError
from k4opt.event_files import EventFile, EventFilesError
from k4opt.fields import near
from k4opt.geometry import Catalog, GeometryError, GeometrySource, Parameter, TargetError
from k4opt.geometry.dimensions import described, read_in
from k4opt.geometry.numbers import ExpressionError, UnsupportedError, number
from k4opt.hashing import Stat, stat_of
from k4opt.k4run import K4runError
from k4opt.k4run.command import EXECUTOR_KEYS
from k4opt.k4run.command import check_options as check_job
from k4opt.k4run.command import settable_option as settable_in_k4run
from k4opt.measurement import Measurement
from k4opt.measurement.declarations import Collection, Events
from k4opt.plan.candidate import (
    Candidate,
    angle_by_pi,
    candidate_of,
    expression_at,
    geometry_text,
    path_of,
    quantity,
    reference_of,
    refused,
    settings_with,
)
from k4opt.plan.parameters import Domain, Target
from k4opt.plan.plan import MADE_HERE, Measured, Plan, ask, can_ask, files_in, unset
from k4opt.plan.proposals import proposed
from k4opt.plan.search import Own, Search
from k4opt.program import ProgramError
from k4opt.strategy import Stop
from k4opt.study.errors import Code, Place, StudyError
from k4opt.study.reading import List, Map, Raw
from k4opt.study.samples import Sample
from k4opt.study.schema import shown
from k4opt.study.values import NUMBER, UNITS, Interval, Quantity, Value, value_of
from k4opt.workspace import as_given, copied_from

MANY = 1000
"""How many combinations of values are tried at most; more are noted."""

LOOKED_AT = 20_000
"""How many combinations are looked at to find those that a formula does not exclude."""

INSIDE = 2_000
"""How many are looked at inside the ranges, if a formula excludes those of their ends."""

_IN_DDSIM = "|".join(unit for unit in UNITS if unit not in (NUMBER, "%"))
_QUANTITY = re.compile(rf"\s*(\S+)\s+({_IN_DDSIM})\s*")
_QUANTITY_LIKE = re.compile(r"\s*[-+]?\.?[0-9][0-9.eE+-]*\s*[A-Za-z%]+\s*$")


@dataclass(frozen=True, slots=True)
class InputFile:
    """A file of a sample: where it is, how many ``events`` it holds (``None``: not counted), and
    what it was when it was looked at."""

    path: xrootd.Place
    events: int | None
    stat: Stat | None


@dataclass(frozen=True, slots=True)
class Checked:
    """A study that can run: its ``plan``, the ``detector`` with its ``catalog`` (``None`` for a
    study without one), and the ``files`` of each sample that reads some, in the order in which
    they are read and as far as they are needed. These are the files of the study from now on,
    whatever a pattern matches later. ``opened`` are those of them that hold events of EDM4hep, as
    they were found. ``notes`` are what a reader may not expect."""

    plan: Plan
    detector: GeometrySource | None
    catalog: Catalog | None
    files: Mapping[str, tuple[InputFile, ...]]
    opened: Mapping[str, tuple[EventFile, ...]]
    notes: tuple[str, ...]


def check(
    plan: Plan,
    listed: Mapping[str, Sequence[InputFile]] | None = None,
    *,
    trying: Callable[[str], None] | None = None,
) -> Checked:
    """Look at all that ``plan`` needs. Raises :class:`StudyError` for what cannot work. ``listed``
    are the files of a study that was started before, which are still those of its samples. With
    ``trying``, ddsim is asked for its options and each reconstruction job is tried
    (``k4run --dry-run``), last, as each takes seconds; ``trying`` is told first how many jobs
    there are."""
    if plan.unknown:
        name, why = next(iter(plan.unknown.items()))
        place = _section(plan.document.data, "measurements").places[name]
        raise _error("class-invalid", f"{name} cannot be measured here: {why}", place)
    _check_variables(plan)
    _check_files(plan)
    notes: list[str] = []
    source, catalog = _detector(plan)
    if catalog is not None:
        notes += _check_geometry(plan, catalog)
    examples = list(itertools.islice(_examples(plan, _varied(plan)), MANY + 1))
    if len(examples) > MANY:
        examples.pop()
        notes.append(f"options and settings are looked at for the first {MANY:,} candidates only")
    if plan.search is not None:
        example_of(plan, catalog)
    elif not examples:
        notes.append(
            "no candidate within all limits was found, so options and settings that depend on "
            "parameters are not checked"
        )
    candidates = [candidate_of(plan, values) for values in examples]
    _check_options(plan, candidates)
    opened: dict[str, tuple[EventFile, ...]] = {}
    files: dict[str, tuple[InputFile, ...]] = {}
    for name in dict.fromkeys(point.sample for point in plan.jobs):
        sample = plan.samples[name]
        if sample.source == "particle":
            continue
        paths = _listed(plan, sample)
        if listed is not None:
            known = {as_given(str(each.path)) for each in listed[name]}
            new = {as_given(str(each)) for each in paths} - known
            if new and sample.events is None:  # else it never read all of them
                notes.append(f"{name} has {len(new):,} new files, which are not used")
            paths = _unchanged(sample, listed[name], plan.document.root)
        if sample.source == "generated":
            files[name] = _generated(sample, paths, _needed(plan, sample))
        else:
            opened[name] = tuple(_opened(sample, paths, _needed(plan, sample)))
            files[name] = tuple(InputFile(f.path, f.events, f.stat) for f in opened[name])
        _check_enough(plan, sample, files[name])
    notes += _check_apart(plan, files)
    if source is not None:
        notes += _made_with(plan, source, opened)
    for measured in plan.measurements.values():
        notes += _check_collections(plan, measured, catalog, opened)
    for measured in plan.measurements.values():
        notes += _check_class(plan, measured, catalog)
    for search, level in zip(plan.searches, plan.parameters.levels, strict=False):
        if search.own is not None:
            _check_strategy(search, search.own, level)
    if trying is not None:
        notes += _ask_ddsim(plan, candidates)
        notes += _try_jobs(plan, source, trying)
    return Checked(plan, source, catalog, files, opened, tuple(dict.fromkeys(notes)))


def _error(code: Code, message: str, place: Place, hint: str | None = None) -> StudyError:
    return StudyError(code, message, place, hint)


def _section(data: Raw, *keys: str) -> Map:
    """The mapping that ``keys`` lead to, empty if there is none."""
    for key in keys:
        data = data.get(key) if isinstance(data, Map) else None
    return data if isinstance(data, Map) else Map()


def _varied(plan: Plan) -> list[str]:
    return [name for level in plan.parameters.levels for name in level]


_COUNT = "vary it with step: 1, and compute the rest from it with a formula"


def _is_whole(catalog: Catalog, text: str) -> bool:
    try:
        return catalog.number(text).is_integer()
    except ExpressionError:
        return True  # said elsewhere


def _short(text: str) -> str:
    try:
        return f"{float(text):.4g}"
    except ValueError:
        return text


def example_of(plan: Plan, catalog: Catalog | None) -> Candidate:
    """A candidate of a search that can be measured. Raises :class:`StudyError` if none is found."""
    assert plan.search is not None
    why = "none is within the limits of all formulas"
    for values in _some(plan):
        candidate = candidate_of(plan, values)
        if not (why := refused(plan, candidate, catalog)):
            return candidate
    message = f"no candidate that can be measured was found: {why}"
    raise _error("value-outside", message, plan.search.place)


def _some(plan: Plan) -> Iterator[Mapping[str, Value]]:
    """The values of all parameters for some candidates that can be built, always the same: at the
    ends of the ranges, then inside."""
    yield from _examples(plan, _varied(plan))
    yield from _inside(plan)


def _examples(plan: Plan, names: Iterable[str]) -> Iterator[Mapping[str, Value]]:
    """The values of all parameters for each combination of what ``names`` are varied over, of a
    range its ends, and the others at one of theirs. Only of what can be built: if a formula
    excludes all of these, some from inside the ranges."""
    domains = {name: domain for level in plan.parameters.levels for name, domain in level.items()}
    wanted = set(names)
    tried = [_tried(domain, name in wanted) for name, domain in domains.items()]
    found = False
    for chosen in itertools.islice(itertools.product(*tried), LOOKED_AT):
        values, broken = plan.parameters.values(dict(zip(domains, chosen, strict=True)))
        if not broken:
            found = True
            yield values
    lists = not any(isinstance(domain, Interval) for domain in domains.values())
    if found or (lists and math.prod(map(len, tried)) <= LOOKED_AT and wanted.issuperset(domains)):
        return
    yield from _inside(plan)


def _inside(plan: Plan) -> Iterator[Mapping[str, Value]]:
    """The values of all parameters for ten candidates that can be built, from inside the ranges
    and always the same."""
    random, found = Random(0), 0
    domains = {  # the steps of a range once, not for every try
        name: domain.values() if isinstance(domain, Interval) and domain.step else domain
        for level in plan.parameters.levels
        for name, domain in level.items()
    }
    for _ in range(INSIDE):
        chosen = {name: _drawn(domain, random) for name, domain in domains.items()}
        values, broken = plan.parameters.values(chosen)
        if not broken:
            yield values
            found += 1
            if found == 10:
                return


def _drawn(domain: Domain, random: Random) -> Value:
    if not isinstance(domain, Interval):
        return random.choice(domain)
    low, high = domain.min.value, domain.max.value
    return Quantity(
        low + (high - low) * Decimal(repr(random.random())), domain.unit, domain.min.written
    )


def _tried(domain: Domain, every: bool) -> tuple[Value, ...]:
    values = (domain.min, domain.max) if isinstance(domain, Interval) else domain
    return values if every else values[:1]


# --- files that the study names -------------------------------------------------------------------


def _check_variables(plan: Plan) -> None:
    """Raise if a path has a variable that is not set here."""

    def paths() -> Iterator[tuple[str, Place]]:
        geometry = _section(plan.document.data, "geometry")
        if "use" in geometry and _needs_detector(plan):
            yield str(geometry["use"]), geometry.places["use"]
        for name, stages in _stages(plan).items():
            sample = plan.samples[name]
            yield from ((path, sample.place) for path in sample.files)
            if "simulation" in stages:
                yield from _named(sample.simulation)
            if "reconstruction" in stages:
                how = sample.reconstruction or Map()
                keys = [key for key in ("use", "directory") if key in how]
                yield from ((str(how[key]), how.places[key]) for key in keys)
                yield from _named(_section(how, "with"))
        for measured in plan.measurements.values():
            yield from _named(measured.given)

    for path, place in paths():
        for variable in unset([path]):
            raise _error("file-missing", f"${variable} is not set here, in {path}", place)


def _named(options: Map) -> Iterator[tuple[str, Place]]:
    return ((path, options.places[key]) for key, raw in options.items() for path in files_in(raw))


def _check_files(plan: Plan) -> None:
    """Raise for a file that is not there, and for a text that is the path of one: as a text it
    would be no part of what the results are known by."""
    root = plan.document.root
    for name, stages in _stages(plan).items():
        sample, how = plan.samples[name], plan.samples[name].reconstruction or Map()
        used = [sample.simulation] if "simulation" in stages else []
        used += [_section(how, "with")] if "reconstruction" in stages else []
        for options in used:
            for key, raw in options.items():
                _check_file(raw, options.places[key], root)
        if "reconstruction" in stages:
            folder = path_of(how["directory"], root) if "directory" in how else root
            if not folder.is_dir():
                message = f"there is no directory {folder}"
                raise _error("file-missing", message, how.places["directory"])
            if not (folder / os.path.expandvars(str(how["use"]))).is_file():
                message = f"there is no {how['use']} in {folder}"
                raise _error("file-missing", message, how.places["use"])
    for measured in plan.measurements.values():
        for key, raw in measured.given.items():
            if key in measured.cls.k4opt.settings:
                _check_file(raw, measured.given.places[key], root)
    for name, parameter in plan.parameters.each.items():
        if any(target.kind != "geometry" for target in parameter.targets):
            for value in _own(plan, name):
                if isinstance(value, str) and _is_file(value, root):
                    message = f"{value} is a file, and a parameter gives no files"
                    hint = f"write {{file: {value}}} where it is used, in one study for each file"
                    raise _error("value-invalid", message, parameter.place, hint)
    _check_in_files(plan)


def _check_in_files(plan: Plan) -> None:
    """Raise for a value in a file of a job that is not there once: the job runs from no
    directory, the file is not in it or is no XML, or the XPath expression selects no value or
    several. Two places that select the same value are one place given twice."""
    root = plan.document.root
    seen: dict[tuple[Path, str, str, str | None], Target] = {}
    for parameter in plan.parameters.each.values():
        for target in parameter.targets if parameter.known else ():
            if target.file is None:
                continue
            for name, stages in _stages(plan).items():
                if "reconstruction" not in stages or target.of not in (None, name):
                    continue
                how = plan.samples[name].reconstruction or Map()
                if "directory" not in how:
                    message = f"the reconstruction of {name} runs from no directory, so {target} "
                    message += "is in no file that k4Opt can change"
                    hint = "give the job's directory: reconstruction: {use: ..., directory: ...}"
                    raise _error("place-invalid", message, target.place, hint)
                folder = path_of(how["directory"], root)
                path = folder / target.file
                if not path.is_file():
                    message = f"there is no {target.file} in {folder}"
                    raise _error("file-missing", message, target.place)
                try:
                    tree = xmlio.parse(path.read_bytes(), target.file)
                    found = xmlio.locate(tree, target.file, target.option)
                except XmlError as exc:
                    raise _error("place-invalid", str(exc), target.place) from None
                key = folder, target.file, found.location, found.attribute
                if (other := seen.setdefault(key, target)) is not target:
                    message = f"{other} and {target} select the same value, {found.location}"
                    raise _error("place-shared", message, target.place, "give it once")


def _check_file(raw: Raw, place: Place, root: Path) -> None:
    if isinstance(raw, List):
        for item, at in zip(raw, raw.places, strict=True):
            _check_file(item, at, root)
    elif isinstance(raw, Map) and "file" in raw:
        path = path_of(raw["file"], root)
        if not path.exists():
            hint = f"paths start at the workspace, {root}"
            raise _error("file-missing", f"there is no file {raw['file']}", place, hint)
    elif isinstance(raw, str) and _is_file(raw, root):
        message = f"{raw} is a file, and is written as a text"
        raise _error("value-invalid", message, place, f"write {{file: {raw}}}")


def _is_file(text: str, root: Path) -> bool:
    if "/" not in text and not PurePosixPath(text).suffix:
        return False  # a word, which a file may happen to be called
    try:
        return path_of(text, root).is_file()
    except (OSError, ValueError):  # too long for a path, say
        return False


# --- the detector ---------------------------------------------------------------------------------


def _needs_detector(plan: Plan) -> bool:
    return any(plan.jobs.values()) or any(
        each.cls.k4opt.geometry or each.settings.geometry for each in plan.measurements.values()
    )


def _detector(plan: Plan) -> tuple[GeometrySource | None, Catalog | None]:
    given = _section(plan.document.data, "geometry")
    if not _needs_detector(plan) or "use" not in given:
        return None, None
    try:
        source = GeometrySource(str(given["use"]))
        return source, source.discover()
    except GeometryError as exc:
        raise _error("detector-invalid", str(exc), given.places["use"]) from None


def _check_geometry(plan: Plan, catalog: Catalog) -> list[str]:
    """Raise if the detector does not have what the study changes, or not in that unit. Returns
    what may be wrong."""
    notes: dict[str, str | None] = {}
    given = _section(plan.document.data, "geometry", "with")
    seen: dict[tuple[str, str, str], tuple[str, bool]] = {}

    def attribute(option: str, place: Place, varied: bool) -> Parameter:
        found = _attribute(catalog, option, place)
        key = (found.file, found.locator, found.attribute)
        before, was_varied = seen.get(key, (option, not varied))
        # a parameter may vary what the study gives a value
        if reference_of(before) != reference_of(option) or varied == was_varied:
            message = f"geometry.{option} is also given as geometry.{before}"
            raise _error("place-shared", message, place)
        seen[key] = option, varied
        return found

    example = next(_examples(plan, ()), None) or next(_examples(plan, _varied(plan)), {})
    written = candidate_of(plan, example).geometry
    nominal = {reference_of(option): geometry_text(raw) for option, raw in given.items()}
    inside = [candidate_of(plan, values).geometry for values in _inside(plan)]
    for option, raw in given.items():
        place = given.places[option]
        if isinstance(raw, Map | List):
            message = f"geometry.{option} takes a value, got {shown(raw)}"
            raise _error("value-invalid", message, place)
        found, text = attribute(option, place, False), geometry_text(raw)
        _check_value(catalog, option, found, text, written, raw, place)
        notes[option] = _check_dimension(catalog, option, found, text, written, place)
    for name, parameter in plan.parameters.each.items():
        if not parameter.known:
            continue
        now = []
        for target in parameter.targets:
            if target.kind != "geometry":
                continue
            found = attribute(target.option, target.place, True)
            _check_unit_beside(catalog, target, found)
            reference = reference_of(target.option)
            texts = {expression_at(value, target): value for value in _own(plan, name)}
            if reference in written:
                texts.setdefault(written[reference], written[reference])
            for text, value in texts.items():
                raw = value if isinstance(value, str) else text
                _check_value(catalog, target.option, found, text, written, raw, target.place)
                note = _check_dimension(catalog, target.option, found, text, written, target.place)
                notes[target.option] = notes.get(target.option) or note
            now.append((target, nominal.get(reference, found.value)))
            if parameter.unit == NUMBER and re.fullmatch(r"\s*[1-9]\d*\s*", found.value):
                texts = {each[reference]: "" for each in inside if reference in each}
                broken = next((t for t in texts if not _is_whole(catalog, t)), None)
                if broken is not None:
                    notes[target.option] = notes.get(target.option) or (
                        f"geometry.{target.option} is {found.value.strip()} in the detector, and "
                        f"{name} also makes it {_short(broken)}: if it counts something, {_COUNT}"
                    )
        for target, value in now[1:]:
            first = _comes_to(catalog, now[0][1], now[0][0].unit, nominal)
            if _comes_to(catalog, value, target.unit, nominal) != first:
                message = f"{name} gives two places one value, and now they differ: "
                message += f"{now[0][0].option} is {now[0][1]}, {target.option} is {value}"
                hint = "to keep their relation, give the second a parameter with a formula"
                raise _error("place-shared", message, target.place, hint)
    return [note for note in notes.values() if note is not None]


def _attribute(catalog: Catalog, option: str, place: Place) -> Parameter:
    reference = reference_of(option)
    try:
        return catalog.lookup(reference)
    except TargetError as exc:
        if "." in option:
            raise _error("place-invalid", str(exc), place) from None
        there = [
            each.target.removeprefix("constants.")
            for each in catalog
            if each.target.startswith("constants.")
        ]
        if option in there:
            files = " and ".join(p.file for p in catalog if p.target == f"constants.{option}")
            uses = [
                p.target
                for p in catalog
                if p.value == option and not (p.tag == "constant" and p.attribute == "name")
            ]
            message = f"{option} is defined in several files, {files}, and cannot be changed"
            hint = f"change what uses it: {', '.join(uses[:8])}" if uses else None
            if hint and len(uses) > 8:
                hint += f" and {len(uses) - 8} more"
            raise _error("place-invalid", message, place, hint) from None
        message = f"the detector has no constant {option}"
        raise _error("place-invalid", message, place, near(option, there)) from None


def _own(plan: Plan, name: str) -> tuple[Value, ...]:
    """The values that the study gives the parameter ``name``, of a range its ends."""
    for level in plan.parameters.levels:
        if name in level:
            return _tried(level[name], True)
    value = plan.parameters.each[name].value
    return () if value is None else (value,)


def _check_value(
    catalog: Catalog,
    option: str,
    found: Parameter,
    text: str,
    changed: Mapping[str, str],
    raw: Raw,
    place: Place,
) -> None:
    """Raise if the detector has a number there, and ``text``, written as ``raw``, is none."""
    if (later := catalog.defined_later(found.target, text)) is not None:
        message = f"geometry.{option} uses {later}, which the detector defines only after it"
        hint = f"write a value, or a parameter with a formula, in place of {later}"
        raise _error("value-invalid", message, place, hint)
    if found.attribute.lower().endswith("material") or found.target.endswith(".material.name"):
        kinds = ("material", "composite", "element")
        known = [p.value for p in catalog if p.tag in kinds and p.attribute == "name"]
        if text not in known and found.value in known:
            message = f"the detector has no material {text}, which geometry.{option} would be"
            raise _error("value-invalid", message, place, near(text, known))
    try:
        catalog.number(found.value)
    except ExpressionError:
        return
    try:
        catalog.number(text, changed)
    except UnsupportedError:
        return  # DD4hep may know it
    except ExpressionError as exc:
        try:
            value_of(raw, place)
        except StudyError as wrong:
            if not isinstance(raw, str) or _QUANTITY_LIKE.match(raw):
                raise wrong from None
        message = f"geometry.{option} is {found.value} in the detector, and {exc}"
        raise _error("value-invalid", message, place) from None


def _check_dimension(
    catalog: Catalog,
    option: str,
    found: Parameter,
    text: str,
    changed: Mapping[str, str],
    place: Place,
) -> str | None:
    """Raise if ``text`` is no quantity of the kind the detector has there: DD4hep would read a
    bare number as cm, say. Returns what may be wrong where the detector has a bare number."""
    held, given = catalog.dimension(found.value), catalog.dimension(text)
    if held == {} and given and given.keys() != {"angle"}:
        if (unit := catalog.unit_beside(found)) is not None:
            message = f"geometry.{option} is {found.value} in the detector, which says "
            message += f'{unit.attribute}="{unit.value}" beside it, so {text} would be multiplied '
            hint = f"write a number without a unit, or for a parameter {{geometry.{option}: "
            raise _error("unit-wrong", f"{message}by that unit", place, f"{hint}{unit.value}}}")
        if found.value.strip("+-0. "):
            return (
                f"geometry.{option} is {found.value} in the detector, without a unit, and {text} "
                f"is {described(given)}, which is written there in {read_in(given)}"
            )
    if not held or given is None or given == held or not text.strip("+-0. "):
        return None
    if not given and angle_by_pi(catalog, text, changed, held):
        return None
    message = f"geometry.{option} is {described(held)} in the detector, {found.value}, got {text}"
    if not given:
        message += f", which would be read in {read_in(held)}"
    raise _error("unit-wrong", message, place)


def _check_unit_beside(catalog: Catalog, target: Target, found: Parameter) -> None:
    """Raise if a parameter gives ``found`` a number in another unit than the detector says."""
    unit = None if target.unit is None else catalog.unit_beside(found)
    if unit is None or target.unit is None:
        return
    if _comes_to(catalog, "1", target.unit, {}) != _comes_to(catalog, f"1*{unit.value}", None, {}):
        message = f"geometry.{target.option} gets a number in {target.unit}, and the detector says "
        message += f'{unit.attribute}="{unit.value}" beside it'
        hint = f"write {{geometry.{target.option}: {unit.value}}}"
        raise _error("unit-wrong", message, target.place, hint)


def _comes_to(
    catalog: Catalog, text: str, unit: str | None, changed: Mapping[str, str]
) -> float | str:
    """What ``text`` is, a bare number of ``unit`` if there is one."""
    try:
        one = 1.0 if unit is None else catalog.number(expression_at(quantity(unit), None))
        return float(f"{catalog.number(text, changed) * one:.9g}")
    except (ExpressionError, StudyError):  # a text, or a unit that no detector has
        return text.strip()


# --- options of ddsim and k4run -------------------------------------------------------------------


_INSTEAD = {
    "geometry": "the argument of the job that takes the detector is geometry_option:",
    "input": "the argument of the job that takes the events is input_option:",
    "options": "the options file is use:",
    "directory": "directory: stands beside use:",
}


def _check_options(plan: Plan, candidates: Iterable[Candidate]) -> None:
    """Raise if ddsim or k4run cannot be given what the study and its parameters say."""
    for parameter in plan.parameters.each.values():
        for target in parameter.targets if parameter.known else ():
            try:
                if target.kind == "simulation":
                    settable_in_ddsim(target.option)
                elif target.kind == "reconstruction" and target.file is None:
                    settable_in_k4run(target.option)
            except ProgramError as exc:
                raise _error("place-invalid", str(exc), target.place) from None
    for name in dict.fromkeys(point.sample for point in plan.jobs):
        options = plan.samples[name].simulation
        for key, raw in options.items():
            if isinstance(raw, str) and (found := _QUANTITY.fullmatch(raw)):
                hint = f"write {found[1]}*{found[2]}" if _known(found[2]) else None
                message = f"simulation.{key}: ddsim cannot read {raw}"
                raise _error("option-refused", message, options.places[key], hint)
        how = _section(plan.samples[name].reconstruction or Map(), "with")
        for key in EXECUTOR_KEYS:
            if key in how:
                message = f"{key} is a name of k4Opt's own, so no option of the job can have it"
                raise _error("option-refused", message, how.places[key], _INSTEAD.get(key))
    done = set[str]()
    for candidate in candidates:
        for name, stages in _stages(plan).items():
            simulated, job = candidate.simulation[name], candidate.reconstruction[name]
            if (text := repr((name, simulated, job))) in done:
                continue
            done.add(text)
            try:
                if "simulation" in stages:
                    option_args(simulated)
                if "reconstruction" in stages:
                    check_job(job)
            except (DdsimError, K4runError) as exc:
                raise _error("option-refused", str(exc), plan.samples[name].place) from None


def _ask_ddsim(plan: Plan, candidates: Sequence[Candidate]) -> list[str]:
    """Raise if the study gives ddsim an option it does not have, as ``ddsim --dumpSteeringFile``
    lists them. Returns what could not be asked, and a note for each physics list k4opt does not
    know."""
    names = [name for name, stages in _stages(plan).items() if "simulation" in stages]
    if not names:
        return []
    ddsim = shutil.which("ddsim")
    if ddsim is None:
        return ["ddsim is not found here, so the names of its options are not checked"]
    known, why = options_of(ddsim)
    if known is None:
        return [f"{why}, so the names of its options are not checked"]
    given = []  # each option: the path it is written at, its name and its place
    for name in names:
        own = _section(plan.document.data, "samples", name, "simulation", "with")
        for key, place in plan.samples[name].simulation.places.items():
            where = f"samples.{name}.simulation.with" if key in own else "simulation.with"
            given.append((f"{where}.{key}", key, place))
    given += [
        (f"parameters.{parameter.name}.sets", target.option, target.place)
        for parameter in plan.parameters.each.values()
        for target in parameter.targets
        if parameter.known and target.kind == "simulation" and target.of in (None, *names)
    ]
    for where, key, place in given:
        if key not in known:
            message = f"{where}: ddsim has no option {key}"
            raise _error("option-refused", message, place, near(key, sorted(known)))
    # the list of k4opt is not Geant4's: a name it does not know is said, and ddsim decides
    noted: dict[str, str] = {}
    for candidate in candidates:
        for name in names:
            chosen = candidate.simulation[name].get(PHYSICS_LIST)
            if isinstance(chosen, str) and chosen not in PHYSICS_LISTS and chosen not in noted:
                close = near(chosen, PHYSICS_LISTS)
                hint = f" ({close})" if close else ""
                noted[chosen] = (
                    f"the physics list {chosen} is none that k4opt knows{hint}: "
                    "the simulation says if Geant4 has it"
                )
    return list(noted.values())


def _try_jobs(
    plan: Plan, source: GeometrySource | None, trying: Callable[[str], None]
) -> list[str]:
    """Raise if a reconstruction job does not take what the study gives it: ``k4run --dry-run``
    on the detector as it is, once for each distinct job, of the first candidate and of each
    other value of a parameter that changes the job, one parameter at a time. ``trying`` is told
    how many first. Returns what could not be tried."""
    names = [name for name, stages in _stages(plan).items() if "reconstruction" in stages]
    if not names or source is None:
        return []
    if shutil.which("k4run") is None:
        return ["k4run is not found here, so the reconstruction jobs are not tried"]
    reaching = [
        name
        for name in _varied(plan)
        if any(target.kind == "reconstruction" for target in plan.parameters.reached(name))
    ]
    variants: list[tuple[str | None, Mapping[str, Value]]]
    variants = [(None, values) for values in itertools.islice(_examples(plan, ()), 1)]
    variants += [(name, values) for name in reaching for values in _examples(plan, [name])]
    jobs: dict[str, tuple[str | None, Candidate, str, list[xmlio.Edit]]] = {}
    for changed, values in variants:
        candidate = candidate_of(plan, values)
        for name in names:
            edits = [
                xmlio.Edit(file, xpath, xmlio.xml_text(value))
                for (file, xpath), value in candidate.files[name].items()
            ]
            job = candidate.reconstruction[name]
            key = json.dumps([job, [edit.to_dict() for edit in edits]], sort_keys=True)
            jobs.setdefault(key, (changed, candidate, name, edits))
    many = f"{len(jobs)} reconstruction jobs" if len(jobs) > 1 else "the reconstruction job"
    trying(f"trying {many} (k4run --dry-run)")
    with tempfile.TemporaryDirectory(prefix="k4opt-dry-run-") as scratch:
        for index, (changed, candidate, name, edits) in enumerate(jobs.values()):
            job = candidate.reconstruction[name]
            directory = Path(str(job["directory"])) if "directory" in job else None
            files = [(directory or Path()) / each for each in k4run.options_files(job)]
            try:
                reason = k4run.dry_run(
                    files=files,
                    directory=directory,
                    compact=source.compact_path,
                    workdir=Path(scratch) / f"dry-run-{index + 1}",
                    options=job,
                    data=k4run.data_arguments(job),
                    seed=1,  # a job is tried seeded, as it runs
                    edits=edits,
                    placeholder=Path(scratch) / "placeholder.edm4hep.root",
                )
            except OSError as exc:
                note = f"the reconstruction job of {name} could not be tried: {exc}"
                if rest := len(jobs) - index - 1:
                    note += f"; {rest} more {'is' if rest == 1 else 'are'} not tried"
                return [note]
            except K4runError as exc:
                raise _error("option-refused", str(exc), plan.samples[name].place) from None
            if reason is not None:
                raise _refused_job(plan, name, reason, changed, candidate)
    return []


def _refused_job(
    plan: Plan, sample: str, reason: str, changed: str | None, candidate: Candidate
) -> StudyError:
    """The error of the reconstruction job of ``sample`` that its dry run refused for ``reason``,
    at the option the job names most closely (the study's own ``with:`` first, unless a parameter
    was ``changed``), else at the parameter ``changed``, else at the job. It names the value of
    ``changed``, or of the parameter that sets the option the reason names."""
    lines = [line.strip() for line in reason.splitlines() if line.strip()]
    said = next((line.split("k4opt: ", 1)[1] for line in lines if "k4opt: " in line), None)
    if said is None:  # the first line, without the logs of a dry run that is gone
        said = re.sub(r" \(logs in [^)]*\)", "", lines[0]).rstrip(":")
        if len(lines) > 1:
            said += f": {lines[-1]}"
    said, _, close = said.partition("; close: ")
    hint = None
    with contextlib.suppress(ValueError, SyntaxError):
        if close and (names := ast.literal_eval(close)):
            hint = "close: " + ", ".join(map(str, names))
    how = plan.samples[sample].reconstruction or Map()
    given = _section(how, "with")
    setting = [  # the parameters that set an option of the job, and the target
        (name, target)
        for name in ([changed] if changed is not None else []) + list(plan.parameters.each)
        for target in plan.parameters.reached(name)
        if target.kind == "reconstruction" and target.of in (None, sample)
    ]
    places: list[tuple[str, Place, tuple[str, ...]]]
    places = [(t.option, t.place, (name,)) for name, t in setting if not t.file]
    own: list[tuple[str, Place, tuple[str, ...]]] = [(key, given.places[key], ()) for key in given]
    places = places + own if changed is not None else own + places
    found = max(places, key=lambda each: _mentions(said, each[0]), default=None)  # the first
    if found is not None and _mentions(said, found[0]):
        _, place, named = found
    else:
        ones = [t.place for name, t in setting if name == changed]
        place = ones[0] if ones else how.places["use"]
        named = ()  # the first candidate fails for no parameter the reason names
    if changed is not None:
        named = (changed,)
    message = f"the reconstruction of {sample} fails its dry run: {said}"
    if named:
        message += f" (with {', '.join(f'{n} = {candidate.values[n]}' for n in named)})"
    return _error("option-refused", message, place, hint)


def _mentions(text: str, option: str) -> int:
    """How closely ``text`` names the option ``option`` of a job: 0 if not its component or
    argument, else how many of its component, property and key it names."""
    name, *rest = (part for part in re.split(r"[.\[\]]", option) if part)
    if re.search(rf"(?<![\w.]){re.escape(name)}\b", text) is None:
        return 0
    return 1 + sum(re.search(rf"(?<!\w){re.escape(part)}(?!\w)", text) is not None for part in rest)


def _known(unit: str) -> bool:
    """Whether DD4hep, and so ddsim, knows ``unit``."""
    try:
        return number(unit, lambda name: ()) > 0
    except ExpressionError:
        return False


def _stages(plan: Plan) -> dict[str, set[str]]:
    stages: dict[str, set[str]] = {}
    for point, needed in plan.jobs.items():
        stages.setdefault(point.sample, set()).update(needed)
    return stages


# --- files of events ------------------------------------------------------------------------------


def _listed(plan: Plan, sample: Sample) -> list[xrootd.Place]:
    """The files of ``sample``, in the order in which they are read."""
    written = tuple(os.path.expandvars(path) for path in sample.files)
    try:
        if sample.source != "generated":
            event_files.check_files(written, f"samples.{sample.name}.{sample.source}")
        found = _in_workspace(written, plan.document.root)
    except (EventFilesError, ProgramError) as exc:
        raise _error("file-missing", str(exc), sample.place) from None
    real: dict[str, xrootd.Place] = {}
    for path in found:
        first = real.setdefault(_real(path), path)
        if first is not path:
            message = f"{sample.name} would read one file twice: {first} and {path} are the same"
            raise _error("events-shared", message, sample.place)
    return found


def _in_workspace(written: tuple[str, ...], root: Path) -> list[xrootd.Place]:
    """The files that ``written`` stand for. A study runs from a copy of its workspace without
    what git ignores, as data often is: if the workspace itself has others, they are read there."""
    found, problem = [], None
    try:
        found = event_files.listed(written, lambda path: root / path)
    except EventFilesError as exc:
        problem = exc
    if (origin := copied_from(root)) is not None:
        with contextlib.suppress(EventFilesError):
            there = event_files.listed(written, lambda path: origin / path)
            if len(there) != len(found):
                return there
    if problem is not None:
        raise problem
    return found


def _unchanged(sample: Sample, files: Sequence[InputFile], root: Path) -> list[xrootd.Place]:
    """The paths of ``files``. Raises file-changed for a file whose size or modification time
    changed, named from the workspace ``root`` if it is in it, as written or through links."""
    for file in files:
        there = None if xrootd.is_url(str(file.path)) else stat_of(file.path)
        if there is not None and file.stat is not None and there[:2] != tuple(file.stat[:2]):
            message = f"{_from(file.path, root)}, a file of {sample.name}, was edited"
            raise _error("file-changed", message, sample.place)
    return [file.path for file in files]


def _from(path: xrootd.Place, root: Path) -> xrootd.Place:
    """``path`` from the workspace ``root`` if it is in it: as written, else with links followed."""
    for absolute in (os.path.abspath, os.path.realpath):
        there, workspace = absolute(path), absolute(root)
        if Path(there).is_relative_to(workspace):
            return os.path.relpath(there, workspace)
    return path


def _real(path: xrootd.Place) -> str:
    return path if isinstance(path, str) else os.path.realpath(path)


def _generated(sample: Sample, paths: Iterable[xrootd.Place], left: float) -> tuple[InputFile, ...]:
    """Files of a generator, as many as hold the events ``left`` to find. Only those of HepMC are
    counted."""
    files: list[InputFile] = []
    for path in paths:
        if left <= 0:
            break
        if isinstance(path, Path) and path.is_dir():
            raise _error("file-missing", f"{path} is a directory", sample.place)
        there = event_files.held(path, sys.maxsize) if isinstance(path, Path) else None
        files.append(InputFile(path, there, stat_of(path)))
        left -= there or 0
    if len(files) > 1:
        message = f"{sample.name} needs {len(files)} files, and ddsim reads one"
        hint = "give each file a sample of its own, or put their events into one file"
        raise _error("sample-invalid", message, sample.place, hint)
    if sample.events is None and any(file.events is None for file in files):
        message = f"nothing says how many events of {sample.name} are simulated"
        hint = "events_per_point:, at the top or in the sample; only HepMC text files are counted"
        raise _error("key-missing", message, sample.place, hint)
    return tuple(files)


def _opened(sample: Sample, paths: Sequence[xrootd.Place], needed: float) -> list[EventFile]:
    try:
        return event_files.find(paths, int(min(needed, sys.maxsize)))
    except EventFilesError as exc:
        raise _error("file-missing", str(exc), sample.place) from None


def _needed(plan: Plan, sample: Sample) -> float:
    """The number of the last event of ``sample`` that the study can read."""
    return math.inf if sample.events is None else sample.skip + sample.events * plan.blocks


def _check_enough(plan: Plan, sample: Sample, files: Sequence[InputFile]) -> None:
    """Raise if ``files`` hold fewer events than the study or a class needs."""
    counts = [file.events for file in files if file.events is not None]
    if len(counts) < len(files):
        return
    total = sum(counts)
    after = f" after the first {sample.skip:,}" if sample.skip else ""
    least = {
        name: part.min_events
        for name, measured in plan.measurements.items()
        for key, part in measured.cls.k4opt.inputs.items()
        if isinstance(part, Events)
        and any(point.sample == sample.name for run in measured.runs for point in run.inputs[key])
    }
    name = max(least, key=lambda name: least[name])  # something reads each sample of a job
    wanted, who = (
        (least[name] or 1, name)
        if sample.events is None
        else (sample.events * plan.blocks, "the study")
    )
    if total - sample.skip < wanted:
        there = max(0, total - sample.skip)
        message = f"the files of {sample.name} hold {there:,} events{after}, "
        message += f"and {who} needs {wanted:,}"
        if plan.blocks > 1 and sample.events:
            message += f": {plan.blocks} times {sample.events:,}, as the best are measured again"
        raise _error("events-few", message, sample.place)


def _check_apart(plan: Plan, files: Mapping[str, Sequence[InputFile]]) -> Iterator[str]:
    """Raise if two samples read the same events of a file and do not say so."""
    for one, other in itertools.combinations(files, 2):
        first, second = plan.samples[one], plan.samples[other]
        if first.stream is not None and first.stream == second.stream:
            continue
        mine, theirs = _read(plan, first, files[one]), _read(plan, second, files[other])
        for path in mine.keys() & theirs.keys():
            a, b = mine[path], theirs[path]
            if a is None or b is None:
                yield f"whether {one} and {other} read the same events of {path} is not checked"
            elif max(a[0], b[0]) < min(a[1], b[1]):
                message = f"{one} and {other} read the same events of {path}"
                hint = (
                    f"independent events: give {other} other files, or a skip: beyond those of "
                    f"{one}\n    the same events on purpose: give both the same stream"
                )
                raise _error("events-shared", message, second.place, hint)


def _read(
    plan: Plan, sample: Sample, files: Sequence[InputFile]
) -> dict[str, tuple[float, float] | None]:
    """The events of each file that ``sample`` reads, from the first to the one after the last;
    ``None`` where it is not known."""
    low, high = sample.skip, _needed(plan, sample)
    found: dict[str, tuple[float, float] | None] = {}
    start: float | None = 0
    for file in files:
        path = _real(file.path)
        if low == 0 and high == math.inf:
            found[path] = (0, math.inf)
        elif start is None or (file.events is None and len(files) > 1):
            found[path] = start = None
        else:
            there = math.inf if file.events is None else file.events
            found[path] = (max(0, low - start), min(there, high - start))
            start += there
    return found


def _made_with(
    plan: Plan, source: GeometrySource, opened: Mapping[str, Sequence[EventFile]]
) -> Iterator[str]:
    """Compare the detector that the files name with that of the study. Raises if they are
    reconstructed here with another."""
    ours = PurePosixPath(source.compact).name
    for name, files in opened.items():
        said = dict.fromkeys(
            None if compact is None else PurePosixPath(compact).name
            for file in files
            for compact in file.compacts or (None,)
        )
        if other := next((each for each in said if each not in (None, ours)), None):
            message = f"{name} was simulated with {other}, and the detector of the study is {ours}"
            if "reconstruction" in _stages(plan)[name]:
                raise _error("sample-invalid", message, plan.samples[name].place)
            yield message
        elif None in said:
            yield f"the files of {name} do not say with which detector they were simulated"


# --- collections ----------------------------------------------------------------------------------


def _check_collections(
    plan: Plan,
    measured: Measured,
    catalog: Catalog | None,
    opened: Mapping[str, Sequence[EventFile]],
) -> Iterator[str]:
    """Raise if the events do not have what ``measured`` reads."""
    declared = measured.cls.k4opt
    for key, part in declared.inputs.items():
        if not isinstance(part, Events):
            continue
        for name in dict.fromkeys(p.sample for run in measured.runs for p in run.inputs[key]):
            sample = plan.samples[name]
            made = part.stage == "reconstruction" and sample.source != "reconstructed"
            if made:
                names = ", ".join(_names(measured, part))
                yield (
                    f"{measured.name}: whether the reconstruction of {name} writes {names} is not "
                    "checked: only its first event shows it"
                )
                continue
            if sample.source in MADE_HERE:
                assert catalog is not None  # what is simulated has a detector
                expected = output_collections(catalog.readouts)
                there: Mapping[str, str | None] = dict.fromkeys(sorted(expected))
            else:
                there = opened[name][0].collections
            for collection in part.collections:
                yield from _check_collection(
                    measured, declared.collections[collection], sample, there
                )


def _names(measured: Measured, part: Events[object]) -> list[str]:
    names: list[str] = []
    for key in part.collections:
        given = measured.settings.known.get(key, measured.cls.k4opt.collections[key].default)
        names += map(str, given) if isinstance(given, list) else [str(given)]
    return names


def _check_collection(
    measured: Measured, collection: Collection, sample: Sample, there: Mapping[str, str | None]
) -> Iterator[str]:
    key = collection.name
    place = measured.given.places.get(key, measured.place)
    given = measured.settings.known.get(key, collection.default)
    for name in map(str, given) if isinstance(given, list) else [str(given)]:
        if name not in there:
            message = f"{measured.name} reads {name}, which is not in the events of {sample.name}"
            if any(option.startswith("action.") for option in sample.simulation):
                yield f"{message}, unless an action of its simulation writes it"
                continue
            names = [each for each in there if not each.endswith("Contributions")]
            raise _error("collection-missing", message, place, near(name, names))
        kind = there[name]
        if kind is not None and kind != event_files.podio_type(collection.type):
            message = f"{measured.name} reads {name} as {collection.type}, and in the events of "
            message += f"{sample.name} it is a {kind.replace('edm4hep::', '')}"
            raise _error("collection-missing", message, place)


# --- the classes ----------------------------------------------------------------------------------


def _check_strategy(search: Search, own: Own, level: Mapping[str, Domain]) -> None:
    """Ask the strategy for its first candidate."""
    try:
        proposed(search, own.cls, level)
    except Stop:
        message = f"{own.cls.__name__} raised Stop before it proposed anything"
        raise _error("check-failed", message, own.place) from None


def _check_class(plan: Plan, measured: Measured, catalog: Catalog | None) -> Iterator[str]:
    """Convert the settings of ``measured`` for the values that its parameters take, and ask the
    class. Raises if it refuses all of them, and says so if it refuses some."""
    if not measured.settings.open:
        return
    names = [
        name
        for name in _varied(plan)
        if any(
            (target.kind == "measurements" and target.of == measured.name)
            or (target.kind == "geometry" and measured.settings.geometry)
            for target in plan.parameters.reached(name)
        )
    ]
    asked = _ask(plan, measured, catalog, names)
    if not asked.works and asked.excluded:  # by a formula, at the first value of another parameter
        asked = _ask(plan, measured, catalog, _varied(plan))
    yield from asked.notes
    if asked.works and names:
        _check_whole(plan, measured, catalog)
    if asked.errors and not asked.works:
        if asked.every:
            raise asked.errors[0]
        yield f"{measured.name} refuses all candidates that were tried: {asked.errors[0].message}"
    elif asked.errors:
        yield f"{measured.name} refuses some candidates: {asked.errors[0].message}"


def _check_whole(plan: Plan, measured: Measured, catalog: Catalog | None) -> None:
    """Raise if a setting that takes whole numbers also gets others, between those of a range."""
    settings = {k: s for k, s in measured.cls.k4opt.settings.items() if s.type in (int, list[int])}
    for values in _inside(plan) if settings else ():
        given = settings_with(measured, candidate_of(plan, values), catalog)
        for key in settings.keys() & given.keys():
            raw, place = given[key], measured.given.places.get(key, measured.place)
            for each in raw if isinstance(raw, List) else (raw,):
                found = value_of(each, place)
                if not isinstance(found, Quantity):
                    continue
                if not (number := found.to(settings[key].unit)).is_integer():
                    message = f"{measured.name}.{key} takes whole numbers, and also gets "
                    message += f"{number:.4g} from what is varied"
                    raise _error("value-invalid", message, place, _COUNT)


@dataclass(slots=True)
class _Asked:
    """What a class said of the candidates it was asked about: whether these were ``every`` one that
    there is, and whether a formula ``excluded`` some."""

    every: bool
    excluded: bool = False
    works: bool = False
    errors: list[StudyError] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _ask(plan: Plan, measured: Measured, catalog: Catalog | None, names: Sequence[str]) -> _Asked:
    asks = measured.cls.check is not Measurement.check and can_ask(measured)
    domains = [d for level in plan.parameters.levels for n, d in level.items() if n in names]
    combinations = math.prod(len(_tried(domain, True)) for domain in domains)
    lists = not any(isinstance(domain, Interval) for domain in domains)
    result = _Asked(every=lists and combinations <= MANY)
    seen, count = set[str](), 0
    for values in itertools.islice(_examples(plan, names), MANY):
        count += 1
        candidate = candidate_of(plan, values)
        try:
            try:
                settings = settings_with(measured, candidate, catalog)
            except StudyError:
                result.every = True  # the detector does not have it, whatever the candidate
                raise
            if (text := repr(settings)) in seen:
                continue
            seen.add(text)
            _convert(measured, settings)
            if asks:
                result.notes += ask(measured, settings)
            result.works = True
        except TargetError as exc:
            raise _error("place-invalid", str(exc), measured.place) from None
        except StudyError as exc:
            if exc.code == "unit-wrong":
                raise  # whatever the value
            result.errors.append(exc)
    result.excluded = count < min(combinations, MANY)
    return result


def _convert(measured: Measured, settings: Mapping[str, Raw]) -> None:
    for key, raw in settings.items():
        if (part := measured.cls.k4opt.settings.get(key)) is not None:
            part.convert(raw, measured.given.places.get(key, measured.place))
