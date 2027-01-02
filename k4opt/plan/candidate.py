"""What one candidate is made with: the values of its parameters, as the detector, ddsim, k4run and
the classes take them."""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from k4opt.frozen import Json
from k4opt.geometry import Catalog
from k4opt.geometry.dimensions import described
from k4opt.geometry.numbers import ExpressionError
from k4opt.k4run.command import is_map_key
from k4opt.measurement.values import NOWHERE
from k4opt.plan.parameters import Target
from k4opt.plan.plan import Measured, Plan
from k4opt.plan.settings import written
from k4opt.study.errors import Place, StudyError
from k4opt.study.reading import List, Map, Raw
from k4opt.study.samples import Sample
from k4opt.study.values import NUMBER, UNITS, Quantity, Value, value_of

_IN_DD4HEP = {NUMBER: "1", "T": "tesla"} | {
    unit: unit for unit in ("mm", "GeV", "ns", "deg", "rad")
}
"""The base units that a detector description knows, as it writes them."""


@dataclass(frozen=True, slots=True)
class Candidate:
    """What is changed for one set of ``values``: the attributes of the ``geometry``, by reference,
    each with its new text, the options of ddsim and k4run by sample, the settings of
    measurements that parameters give, and the values in files of the reconstruction by sample,
    each by its file and XPath expression."""

    values: Mapping[str, Value]
    geometry: Mapping[str, str]
    simulation: Mapping[str, Mapping[str, Json]]
    reconstruction: Mapping[str, Mapping[str, Json]]
    settings: Mapping[str, Mapping[str, Raw]]
    files: Mapping[str, Mapping[tuple[str, str], bool | str | int | float]]


def candidate_of(plan: Plan, values: Mapping[str, Value]) -> Candidate:
    """The candidate with ``values``, one for each parameter that has one
    (:meth:`~k4opt.plan.parameters.Parameters.values`)."""
    options = _options(plan, "geometry")
    geometry = {
        reference_of(key): geometry_text(raw, options.places[key]) for key, raw in options.items()
    }
    samples = dict.fromkeys(point.sample for point in plan.jobs)
    root = plan.document.root
    simulation = {name: _given(plan.samples[name].simulation, root) for name in samples}
    reconstruction = {name: _job(plan.samples[name], root) for name in samples}
    settings: dict[str, dict[str, Raw]] = {name: {} for name in plan.measurements}
    files: dict[str, dict[tuple[str, str], bool | str | int | float]] = {n: {} for n in samples}
    for name, parameter in plan.parameters.each.items():
        if name not in values:
            continue
        for target in parameter.targets:
            value = values[name]
            if target.kind == "geometry":
                geometry[reference_of(target.option)] = expression_at(value, target)
            elif target.kind == "measurements":
                if target.of in settings:
                    settings[target.of][target.option] = written(value)
            elif target.file is not None:
                for sample in samples if target.of is None else (target.of,):
                    if sample in files:
                        files[sample][target.file, target.option] = _bare(value, target)
            else:
                simulated = target.kind == "simulation"
                jobs = simulation if simulated else reconstruction
                for sample in samples if target.of is None else (target.of,):
                    if sample in jobs:
                        jobs[sample][target.option] = (
                            expression_at(value, target) if simulated else _bare(value, target)
                        )
    return Candidate(values, geometry, simulation, reconstruction, settings, files)


def reference_of(option: str) -> str:
    """The attribute of the detector that ``option`` of the geometry names: a constant, or a
    reference as ``k4opt geometry`` lists them."""
    return option if "." in option else f"constants.{option}"


def geometry_text(raw: Raw, place: Place = NOWHERE) -> str:
    """What a study writes for an attribute of the detector, as the detector is written: ``5 mm``
    is ``5*mm``, and an expression stays as it is."""
    try:
        value = value_of(raw, place)
    except StudyError:
        return str(raw)  # 5*mm + 2*gap
    return str(raw) if isinstance(value, str) else expression(value, place)


def quantity(unit: str) -> Value:
    """One ``unit``."""
    return value_of(f"1 {unit}", NOWHERE) if unit != NUMBER else value_of(1, NOWHERE)


def expression(value: Value, place: Place = NOWHERE) -> str:
    """``value``, written at ``place``, as DD4hep reads it, in its base unit: equal quantities have
    one text."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if not isinstance(value, Quantity):
        return str(value)
    number = str(_number(value.value))
    if value.unit not in _IN_DD4HEP:
        message = f"{value} is in no unit that a detector or a simulation has"
        raise StudyError("unit-wrong", message, place)
    return number if value.unit == NUMBER else f"{number}*{_IN_DD4HEP[value.unit]}"


def expression_at(value: Value, target: Target | None) -> str:
    """``value`` as DD4hep reads it at ``target``: without its unit, if that names one."""
    if target is None or target.unit is None:
        return expression(value, NOWHERE if target is None else target.place)
    return str(_bare(value, target))


def angle_by_pi(
    catalog: Catalog, text: str, changed: Mapping[str, str], held: Mapping[str, object]
) -> bool:
    """Whether ``text``, which is a bare number, gives an angle: ``pi/4``."""
    return set(held) == {"angle"} and catalog.names_pi(text, changed)


def _bare(value: Value, target: Target) -> bool | str | int | float:
    """``value`` as a number without its unit, the one that ``target`` names."""
    if not isinstance(value, Quantity):
        assert isinstance(value, bool | str)  # an interval is no value of a parameter
        return value
    return _number(value.value if target.unit is None else Decimal(repr(value.to(target.unit))))


def _number(value: Decimal) -> int | float:
    return int(value) if value == value.to_integral_value() and abs(value) < 1e15 else float(value)


def _options(plan: Plan, section: str) -> Map:
    given = plan.document.data.get(section)
    options = given.get("with") if isinstance(given, Map) else None
    return options if isinstance(options, Map) else Map()


def path_of(written: Raw, root: Path) -> Path:
    """The file that a study names, which starts at the workspace ``root``."""
    return root / os.path.expandvars(str(written))


def _given(options: Mapping[str, Raw], root: Path) -> dict[str, Json]:
    """``options`` as they are passed on: a file by its path."""

    def given(raw: Raw) -> Json:
        if isinstance(raw, Map):
            return str(path_of(raw["file"], root))
        return tuple(map(given, raw)) if isinstance(raw, List) else raw

    return {key: given(raw) for key, raw in options.items()}


def _job(sample: Sample, root: Path) -> dict[str, Json]:
    """The options of :mod:`k4opt.k4run` for the reconstruction of ``sample``."""
    how = sample.reconstruction
    if how is None or "use" not in how:
        return {}
    job: dict[str, Json] = {}
    if "directory" in how:
        job["directory"] = str(path_of(how["directory"], root))
        job["options"] = os.path.expandvars(str(how["use"]))  # a file of that directory
    else:
        job["options"] = str(path_of(how["use"], root))
    for key in ("geometry", "input"):
        if f"{key}_option" in how:
            job[key] = str(how[f"{key}_option"])
    options = how.get("with")
    options = options if isinstance(options, Map) else Map()
    if files := {k: r for k, r in options.items() if isinstance(r, Map) and not is_map_key(k)}:
        job["data"] = _given(files, root)
    return job | _given({key: raw for key, raw in options.items() if key not in files}, root)


# --- dimensions of the detector -------------------------------------------------------------------


def settings_with(
    measured: Measured, candidate: Candidate, catalog: Catalog | None
) -> dict[str, Raw]:
    """All settings of ``measured`` for ``candidate``: those that its parameters give, and the
    dimensions of the detector ``catalog``. Raises :class:`StudyError` for one that the detector
    does not have, or not in the unit the class takes."""
    found = {**measured.settings.known, **candidate.settings[measured.name]}
    for key in measured.settings.open:
        if key not in found:
            assert catalog is not None  # a study that reads the detector names it
            part = measured.cls.k4opt.settings[key]
            raw = measured.given[key]
            found[key] = _filled(raw, part.unit, key, catalog, candidate.geometry)
    return found


def refused(plan: Plan, candidate: Candidate, catalog: Catalog | None) -> str:
    """Why a class of ``plan`` does not take what ``candidate`` gives it, empty if all do."""
    for measured in plan.measurements.values():
        try:
            for key, raw in settings_with(measured, candidate, catalog).items():
                if (part := measured.cls.k4opt.settings.get(key)) is not None:
                    part.convert(raw, measured.given.places.get(key, measured.place))
        except StudyError as exc:
            return f"{measured.name}: {exc.message}"
    return ""


def _held(catalog: Catalog, reference: str, name: str, place: Place) -> str:
    """The text of ``reference`` in the detector, also of a constant that several files define."""
    found = {each.value: each.file for each in catalog if each.target == reference}
    if len(found) > 1:
        (first, there), (second, elsewhere), *_ = found.items()
        message = f"{name} is {first} in {there} and {second} in {elsewhere}"
        hint = "read what uses it, an attribute of the detector"
        raise StudyError("place-invalid", message, place, hint)
    return next(iter(found), None) or catalog.lookup(reference).value


def _filled(raw: Raw, unit: str, key: str, catalog: Catalog, changed: Mapping[str, str]) -> Raw:
    """``raw`` with the numbers in place of the dimensions of the detector."""
    if isinstance(raw, List):
        result = List()
        for item, at in zip(raw, raw.places, strict=True):
            result.put(_filled(item, unit, key, catalog, changed), at)
        return result
    if not isinstance(raw, Map) or "geometry" not in raw:
        return raw
    name, place = str(raw["geometry"]), raw.places["geometry"]
    reference = reference_of(name)
    text = changed.get(reference) or _held(catalog, reference, name, place)
    base = UNITS[unit][0]
    if base != NUMBER and not text.strip("+-0. "):
        return f"0 {base}"  # of any unit
    if base not in _IN_DD4HEP:
        message = f"{key} takes a value in {unit}, and no dimension of a detector has that unit"
        raise StudyError("unit-wrong", message, place)
    dimension, wanted = catalog.dimension(text), catalog.dimension(_IN_DD4HEP.get(base, ""))
    by_pi = not dimension and angle_by_pi(catalog, text, changed, wanted or {})
    if dimension is not None and dimension != wanted and not by_pi:
        takes = "a bare number" if base == NUMBER else f"a value in {unit}"
        message = f"{key} takes {takes}, and {name} of the detector is {described(dimension)}"
        raise StudyError("unit-wrong", message, place)
    try:
        number = catalog.number(text, changed) / catalog.number(_IN_DD4HEP[base])
    except ExpressionError as exc:
        raise StudyError("value-invalid", f"{name} of the detector: {exc}", place) from None
    if unit == "%":
        number *= 100
    rounded = float(f"{number:.12g}")  # 60*mm is 6.000000000000001 of 10*mm
    if not math.isclose(rounded, number, rel_tol=1e-9):
        rounded = number
    plain = int(rounded) if rounded.is_integer() and abs(rounded) < 1e15 else rounded
    if unit == "%":
        return f"{plain} %"
    return plain if base == NUMBER else f"{plain} {base}"
