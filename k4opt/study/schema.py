"""Every key of a study file, once: :func:`read` checks a file against the table at the end of this
module, and :func:`json_schema` makes the JSON Schema for editors of the same table.

A file may be a part of a study, so a key that is needed is asked for only when all files are
joined (``whole``). ``null`` stands for a key to remove, wherever files are joined key by key.
"""

from __future__ import annotations

import difflib
import re
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any, cast

from k4opt.study.errors import Place, StudyError
from k4opt.study.reading import List, Map, Raw
from k4opt.study.values import NUMBER, NUMBER_PATTERN, UNITS, Interval, value_of
from k4opt.terminal import TIME_UNITS

NAME = r"[A-Za-z_][A-Za-z0-9_]*"
"""The name of an entry (a sample, a parameter, a measurement): it has no dots, so that
``shower.residual`` can only mean one thing."""

Json = dict[str, Any]


class Shape(ABC):
    """What may stand at a place of the file."""

    @abstractmethod
    def read(self, raw: Raw, place: Place, where: str, whole: bool) -> Raw:
        """``raw``, written at ``place`` as the value of ``where``, with short forms written out;
        raises :class:`StudyError` if it does not belong there. ``whole``: nothing is joined to it
        any more."""

    @abstractmethod
    def json(self, whole: bool) -> Json:
        """The JSON Schema of it."""

    def inner(self, key: str) -> Shape | None:
        """The shape of the value of ``key`` if this is joined key by key, else ``None``."""
        return None


SHOWN = 20
"""How many names a hint lists."""


def near(name: str, known: Iterable[str]) -> str:
    """A hint for ``name``, which is none of ``known``."""
    names = list(known)
    longer = [each for each in names if each.startswith(f"{name}_")]
    match = longer or difflib.get_close_matches(name, names, 1)
    if len(match) == 1:
        return f"did you mean {match[0]}?"
    more = f", ... ({len(names):,} in all)" if len(names) > SHOWN else ""
    return f"known: {', '.join(names[:SHOWN])}{more}" if names else "there is none"


def shown(raw: Raw) -> str:
    """``raw`` in a message."""
    if raw is None:
        return "null"
    if isinstance(raw, bool):
        return str(raw).lower()
    if isinstance(raw, Map):
        return f"{{{', '.join(f'{key}: {shown(item)}' for key, item in raw.items())}}}"
    if isinstance(raw, List):
        return f"[{', '.join(map(shown, raw))}]"
    return str(raw)


def nothing_to_remove(where: str, place: Place) -> StudyError:
    """``null`` at ``place``, as the value of ``where``, where no other file says anything."""
    message = f"{where}: null removes something, and there is nothing to remove"
    return StudyError("removal-empty", message, place, "leave out the key, or give it a value")


def _wrong(where: str, wanted: str, raw: Raw, place: Place, hint: str | None = None) -> StudyError:
    return StudyError("value-invalid", f"{where} takes {wanted}, got {shown(raw)}", place, hint)


@dataclass(frozen=True)
class Text(Shape):
    """A text, one of ``choices`` if there are any."""

    choices: tuple[str, ...] = ()
    pattern: str = ""
    wanted: str = "a text"

    def read(self, raw: Raw, place: Place, where: str, whole: bool) -> Raw:
        if self.choices and raw not in self.choices:
            wanted = f"one of {', '.join(self.choices)}"
            meant = shown(raw)  # maybe the number 1, where the text "1" is one of them
            advice = f'write "{meant}"' if meant in self.choices else near(meant, self.choices)
            raise _wrong(where, wanted, raw, place, advice)
        if not isinstance(raw, str):
            hint = None if isinstance(raw, Map | List) or raw is None else f'write "{shown(raw)}"'
            raise _wrong(where, self.wanted, raw, place, hint)
        if not raw or (self.pattern and not re.fullmatch(self.pattern, raw)):
            raise _wrong(where, self.wanted, raw or '""', place)
        return raw

    def json(self, whole: bool) -> Json:
        if self.choices:
            return {"enum": list(self.choices)}
        return {
            "type": "string",
            **({"pattern": f"^(?:{self.pattern})$"} if self.pattern else {"minLength": 1}),
        }


@dataclass(frozen=True)
class Whole(Shape):
    """A whole number, at least ``least``."""

    least: int

    def read(self, raw: Raw, place: Place, where: str, whole: bool) -> Raw:
        if isinstance(raw, float) and raw.is_integer():
            raw = int(raw)  # 1e4, which JSON Schema calls an integer too
        if isinstance(raw, bool) or not isinstance(raw, int) or raw < self.least:
            raise _wrong(where, f"a whole number, at least {self.least}", raw, place)
        return raw

    def json(self, whole: bool) -> Json:
        return {"type": "integer", "minimum": self.least}


@dataclass(frozen=True)
class One(Shape):
    """One value: a quantity, a boolean or a text."""

    def read(self, raw: Raw, place: Place, where: str, whole: bool) -> Raw:
        if isinstance(value_of(raw, place), Interval):
            raise _wrong(where, "one value", raw, place)
        return raw

    def json(self, whole: bool) -> Json:
        return {"$ref": "#/$defs/value"}


@dataclass(frozen=True)
class Span(Shape):
    """An interval, ``{min: ..., max: ...}``, with or without a ``step``."""

    def read(self, raw: Raw, place: Place, where: str, whole: bool) -> Raw:
        if not isinstance(value_of(raw, place), Interval):
            raise _wrong(where, "{min: ..., max: ...}", raw, place)
        return raw

    def json(self, whole: bool) -> Json:
        return {"$ref": "#/$defs/interval"}


def _values() -> Json:
    """What the JSON Schemas of :class:`One` and :class:`Span` refer to."""
    units = "|".join(re.escape(unit) for unit in UNITS if unit != NUMBER)
    quantity = {"type": "string", "pattern": rf"^{NUMBER_PATTERN} +(?:{units}) *$"}
    text = {"type": "string", "pattern": r"^(?![-+]?\.?[0-9])"}
    end = {"anyOf": [{"type": "number"}, quantity]}
    interval = {
        "type": "object",
        "properties": {"min": end, "max": end, "step": end},
        "required": ["min", "max"],
        "additionalProperties": False,
    }
    value = {"anyOf": [{"type": ["number", "boolean"]}, quantity, text]}
    return {"value": value, "interval": interval}


@dataclass(frozen=True)
class Some(Shape):
    """A list of ``item``, or, if ``single``, one ``item`` without the brackets. ``count``: exactly
    as many; at least one otherwise. ``example``: one, for a message."""

    item: Shape
    single: bool = False
    count: int | None = None
    example: str = ""

    def read(self, raw: Raw, place: Place, where: str, whole: bool) -> Raw:
        if not isinstance(raw, List):
            if self.single:
                return self.item.read(raw, place, where, True)
            raise _wrong(where, "a list", raw, place, f"write {self.example or f'[{shown(raw)}]'}")
        if len(raw) != (self.count or len(raw)) or not raw:
            wanted = f"a list of {self.count}" if self.count else "at least one"
            raise _wrong(where, wanted, raw, place)
        result = List()
        for item, at in zip(raw, raw.places, strict=True):
            result.put(self.item.read(item, at, where, True), at)
        return result

    def json(self, whole: bool) -> Json:
        item = self.item.json(True)
        several: Json = {"type": "array", "items": item, "minItems": self.count or 1}
        if self.count:
            several["maxItems"] = self.count
        return {"anyOf": [item, several]} if self.single else several


_TIME = re.compile(rf"({NUMBER_PATTERN}) +({'|'.join(TIME_UNITS)}) *")


def seconds(raw: Raw) -> float | None:
    """The seconds of a time limit as :class:`Duration` reads it, ``None`` if there is none."""
    found = _TIME.fullmatch(raw) if isinstance(raw, str) else None
    return float(found[1]) * TIME_UNITS[found[2]] if found else None


@dataclass(frozen=True)
class Duration(Shape):
    """A time limit: a positive number with a unit of :data:`~k4opt.terminal.TIME_UNITS`, such
    as ``2 h``."""

    def read(self, raw: Raw, place: Place, where: str, whole: bool) -> Raw:
        if not (seconds(raw) or 0) > 0:
            raise _wrong(where, "a time such as 30 min or 2 h", raw, place)
        return raw

    def json(self, whole: bool) -> Json:
        units = "|".join(TIME_UNITS)
        return {"type": "string", "pattern": rf"^{NUMBER_PATTERN} +(?:{units}) *$"}


@dataclass(frozen=True)
class Limit(Shape):
    """A number, with a unit that only the class of the metric knows."""

    def read(self, raw: Raw, place: Place, where: str, whole: bool) -> Raw:
        number = isinstance(raw, int | float) and not isinstance(raw, bool)
        if not number and not (isinstance(raw, str) and re.match(NUMBER_PATTERN, raw)):
            raise _wrong(where, "a number in the unit of the metric", raw, place)
        return raw

    def json(self, whole: bool) -> Json:
        return {"anyOf": [{"type": "number"}, {"type": "string", "pattern": f"^{NUMBER_PATTERN}"}]}


@dataclass(frozen=True)
class Either(Shape):
    """What ``mapping`` says for a mapping, and ``other`` for anything else."""

    mapping: Shape
    other: Shape

    def read(self, raw: Raw, place: Place, where: str, whole: bool) -> Raw:
        shape = self.mapping if isinstance(raw, Map) else self.other
        return shape.read(raw, place, where, whole)

    def json(self, whole: bool) -> Json:
        return {"anyOf": [self.mapping.json(whole), self.other.json(whole)]}


@dataclass(frozen=True)
class Setting(Shape):
    """What an option or a setting is given: a plain value or a list, passed on as it is, or a
    mapping that ``mapping`` allows."""

    mapping: Shape

    def read(self, raw: Raw, place: Place, where: str, whole: bool) -> Raw:
        if raw is None:
            raise _wrong(where, "a value", raw, place)
        if isinstance(raw, List):
            result = List()
            for item, at in zip(raw, raw.places, strict=True):
                result.put(self.read(item, at, where, True), at)
            return result
        return self.mapping.read(raw, place, where, True) if isinstance(raw, Map) else raw

    def json(self, whole: bool) -> Json:
        name = "option" if self.mapping is FILE else "setting"
        return {"$ref": f"#/$defs/{name}"}

    def definition(self) -> Json:
        """What :meth:`json` refers to: a list may hold lists."""
        return {
            "anyOf": [
                {"type": ["number", "string", "boolean"]},
                {"type": "array", "items": self.json(True)},
                self.mapping.json(True),
            ]
        }


@dataclass(frozen=True)
class Entries(Shape):
    """A mapping of names to ``item`` each, joined key by key. ``name`` is a pattern the names
    match, ``called`` what one is called in a message. ``null``: a value may also be ``null`` when
    all files are joined. ``least``: with fewer names it says nothing. ``hint``: for a message."""

    item: Shape
    name: str = NAME
    called: str = "a name of letters, digits and _"
    null: bool = False
    least: int = 0
    hint: str | None = None

    def read(self, raw: Raw, place: Place, where: str, whole: bool) -> Raw:
        if not isinstance(raw, Map) or len(raw) < self.least:
            raise _wrong(where, "names, each with a value", raw, place, self.hint)
        result = Map()
        for key, item in raw.items():
            at = raw.places[key]
            if not re.fullmatch(self.name, key):
                hint = None
                if where.rpartition(".")[2] in ("scan", "parameters") and "." in key:
                    hint = f"give it a name first: parameters: {{NAME: {{sets: {key}}}}}"
                raise StudyError("name-invalid", f"{where}: {key!r} is not {self.called}", at, hint)
            if item is None and whole and not self.null:
                raise nothing_to_remove(f"{where}.{key}", at)
            read = None if item is None else self.item.read(item, at, f"{where}.{key}", whole)
            result.put(key, read, at)
        return result

    def json(self, whole: bool) -> Json:
        item = self.item.json(whole)
        return {
            "type": "object",
            **({"minProperties": self.least} if self.least else {}),
            "propertyNames": {"pattern": f"^(?:{self.name})$"},
            "additionalProperties": item
            if whole and not self.null
            else {"anyOf": [item, {"type": "null"}]},
        }

    def inner(self, key: str) -> Shape | None:
        return self.item


@dataclass(frozen=True)
class Key:
    """One key of a :class:`Section`: its value, what it is for, and whether it is needed."""

    shape: Shape
    about: str
    needed: bool = False


@dataclass(frozen=True)
class Section(Shape):
    """A mapping of known keys, joined key by key.

    ``short``: a text alone stands for this key. ``one_of``: at most one of these keys is given,
    and one is needed if ``needs_one``. ``choice``: the keys that say what the entry is; if a file
    changes what they say, nothing given for the old choice is kept. ``example``: one, for a
    message.
    """

    keys: Mapping[str, Key]
    short: str | None = None
    one_of: tuple[str, ...] = ()
    needs_one: bool = False
    choice: tuple[str, ...] = ()
    example: str = ""

    def read(self, raw: Raw, place: Place, where: str, whole: bool) -> Raw:
        if self.short is not None and isinstance(raw, str):
            short, raw = raw, Map()
            raw.put(self.short, short, place)
        if not isinstance(raw, Map):
            hint = f"write {self.example}" if self.example else None
            wanted = f"the keys {', '.join(self.keys)}"
            raise _wrong(where or "the file", wanted, raw, place, hint)
        result = Map()
        for key, item in raw.items():
            at, path = raw.places[key], f"{where}.{key}" if where else key
            if key not in self.keys:
                raise StudyError("key-unknown", f"unknown key {path}", at, self._hint(key))
            if item is None and whole:
                raise nothing_to_remove(path, at)
            shape = self.keys[key].shape
            result.put(key, None if item is None else shape.read(item, at, path, whole), at)
        given = [key for key in self.one_of if result.get(key) is not None]
        if len(given) > 1:
            message = f"{where or 'a study'} has {' or '.join(given)}, not both"
            taken = [key for key in given if result.places[key].file != place.file]
            at = next((result.places[key] for key in given[::-1] if key not in taken), place)
            hint = f"{taken[0]}: null leaves out what an included file says" if taken else None
            raise StudyError("keys-exclusive", message, at, hint)
        if whole:
            for key, about in self.keys.items():
                if about.needed and not result.get(key):
                    message = f"{where or 'the study'} needs {key}"
                    raise StudyError("key-missing", message, place, about.about)
            if self.needs_one and not given:
                message = f"{where} needs one of {', '.join(self.one_of)}"
                raise StudyError("key-missing", message, place)
        return result

    def _hint(self, key: str) -> str:
        hint = near(key, self.keys)
        if "with" in self.keys and hint.startswith("known"):
            return f"options and settings go under with: {{{key}: ...}}"
        return hint

    def json(self, whole: bool) -> Json:
        properties = {}
        for key, about in self.keys.items():
            shape = about.shape.json(whole)
            removable = {"anyOf": [shape, {"type": "null"}]}
            properties[key] = {"description": about.about, **(shape if whole else removable)}
        result: Json = {"type": "object", "properties": properties, "additionalProperties": False}
        required = [key for key, about in self.keys.items() if about.needed and whole]
        if required:
            result.update(required=required)
        if self.needs_one and whole:
            result["oneOf"] = [{"required": [key]} for key in self.one_of]
        elif self.one_of:
            pairs = [(a, b) for i, a in enumerate(self.one_of) for b in self.one_of[i + 1 :]]
            said: Json = {"not": {"type": "null"}}
            result["allOf"] = [
                {"not": {"required": [a, b], "properties": {a: said, b: said}}} for a, b in pairs
            ]
        return {"anyOf": [{"type": "string", "minLength": 1}, result]} if self.short else result

    def inner(self, key: str) -> Shape | None:
        return self.keys[key].shape if key in self.keys else None


# --- the table -------------------------------------------------------------------------------

TEXT = Text()
PATH = Text(pattern=r"[^\x00-\x1f\x7f]+", wanted="a path")
PATHS = Some(PATH, single=True)
VALUE = One()
VALUE_OR_SPAN = Either(Span(), VALUE)
AXIS = Some(VALUE_OR_SPAN, single=True)
AXES = Some(Text(pattern=NAME, wanted="the name of an axis"), single=True)
AT = Entries(VALUE_OR_SPAN, called="the name of an axis")
CONDITIONS = Entries(VALUE)

FILE = Section({"file": Key(PATH, "a file that is read, such as a trained model", needed=True)})
REFERENCE = Section(
    {
        "sample": Key(TEXT, "the events of this sample"),
        "metric": Key(TEXT, "what another measurement found, as measurement.metric"),
        "geometry": Key(TEXT, "a dimension of the detector"),
        "file": Key(PATH, "a file that is read, such as a trained model"),
        "at": Key(AT, "only the points with these values"),
        "every": Key(AXES, "the axes for all of whose values these events are used"),
    },
    one_of=("sample", "metric", "geometry", "file"),
    needs_one=True,
)


@dataclass(frozen=True)
class _IntervalOrReference(Shape):
    """An interval, or a reference, by the keys it has."""

    def read(self, raw: Raw, place: Place, where: str, whole: bool) -> Raw:
        ends = isinstance(raw, Map) and raw and set(raw) <= {"min", "max", "step"}
        return (Span() if ends else REFERENCE).read(raw, place, where, True)

    def json(self, whole: bool) -> Json:
        return {"anyOf": [REFERENCE.json(True), Span().json(True)]}


# a dot is part of the names of ddsim and k4run, and so are the brackets of an entry of a map
OPTIONS = Entries(Setting(FILE), name=r"[^\s]+", called="the name of an option")
SETTINGS = Entries(Setting(_IntervalOrReference()))

TIMEOUT = Key(Duration(), "how long it may run: one that runs longer fails")
SIMULATION = Section(
    {"with": Key(OPTIONS, "options of ddsim, by their own names"), "timeout": TIMEOUT}
)
RECONSTRUCTION = Section(
    {
        "use": Key(PATH, "the options file of k4run"),
        "with": Key(OPTIONS, "properties of its algorithms, as Algorithm.Property"),
        "directory": Key(PATH, "where the job must run"),
        "geometry_option": Key(TEXT, "the option of the job that takes the detector"),
        "input_option": Key(TEXT, "the option of the job that takes its input files"),
        "timeout": TIMEOUT,
    },
    short="use",
    choice=("use",),
)
# null for an option of one sample also takes back what all samples are given
OWN_OPTIONS = replace(OPTIONS, null=True)
EVENTS = Key(Whole(1), "events of each point")
SOURCES = ("particle", "generated", "simulated", "reconstructed")
SAMPLE = Section(
    {
        "particle": Key(Some(TEXT, single=True), "a particle gun fires this particle"),
        "generated": Key(PATHS, "files of generated events, to simulate"),
        "simulated": Key(PATHS, "files of simulated events, to reconstruct"),
        "reconstructed": Key(PATHS, "files of reconstructed events, to measure"),
        "energy": Key(AXIS, "total energy, mass included; a list makes several points"),
        "momentum": Key(AXIS, "momentum; a list makes several points"),
        "theta": Key(AXIS, "polar angle; a list makes several points"),
        "phi": Key(AXIS, "azimuth; the full circle if not given"),
        "vertex": Key(Some(VALUE, count=3), "where the gun stands: x, y and z"),
        "distribution": Key(
            Text(("uniform", "cos(theta)", "eta")), "in what an interval of theta is filled evenly"
        ),
        "stream": Key(
            Text(pattern=NAME, wanted="a name of letters, digits and _"),
            "events of its own, for a sample with the same gun as another",
        ),
        "at": Key(CONDITIONS, "the conditions the events of the files were made at"),
        "properties": Key(CONDITIONS, "other facts about the files, such as cross_section"),
        "skip": Key(Whole(0), "leave out the first events of the files"),
        "events_per_point": EVENTS,
        "simulation": Key(
            Section({"with": Key(OWN_OPTIONS, SIMULATION.keys["with"].about), "timeout": TIMEOUT}),
            "options of ddsim for this sample only",
        ),
        "reconstruction": Key(
            replace(
                RECONSTRUCTION,
                keys={
                    **RECONSTRUCTION.keys,
                    "with": Key(OWN_OPTIONS, RECONSTRUCTION.keys["with"].about),
                },
            ),
            "reconstruction of this sample only",
        ),
    },
    one_of=SOURCES,
    needs_one=True,
    choice=SOURCES,
)
IN_FILE = r"(?:samples\.[^.\s]+\.)?[a-z]+\.file"
"""The key of a value in a file of a job: ``reconstruction.file``, or that of one sample."""


@dataclass(frozen=True)
class _InFile(Shape):
    """A value in an XML file of a job: ``{reconstruction.file: FILE, xpath: EXPRESSION}``, with
    ``unit:`` if the file takes a bare number in a unit."""

    def read(self, raw: Raw, place: Place, where: str, whole: bool) -> Raw:
        assert isinstance(raw, Map)  # by the choice of :class:`_Place`
        files = [key for key in raw if re.fullmatch(IN_FILE, key)]
        others = [key for key in raw if key not in (*files, "xpath", "unit")]
        if others or len(files) != 1:
            at = raw.places[others[0]] if others else place
            message = f"{where} takes {{reconstruction.file: FILE, xpath: EXPRESSION}}"
            raise StudyError("value-invalid", message, at, "unit: is the only other key")
        result = Map()
        for key, shape in ((files[0], PATH), ("xpath", TEXT), ("unit", Text(tuple(UNITS)))):
            if key in raw:
                result.put(
                    key,
                    shape.read(raw[key], raw.places[key], f"{where}.{key}", True),
                    raw.places[key],
                )
        return result

    def json(self, whole: bool) -> Json:
        return {
            "type": "object",
            "properties": {
                "xpath": {"description": "the value in the file", "type": "string", "minLength": 1},
                "unit": {"description": "the unit of a bare number in the file", "enum": [*UNITS]},
            },
            "patternProperties": {f"^{IN_FILE}$": {"type": "string", "minLength": 1}},
            "additionalProperties": False,
            "required": ["xpath"],
            "not": {"propertyNames": {"enum": ["xpath", "unit"]}},  # and one file
            "maxProperties": 3,
        }


@dataclass(frozen=True)
class _Place(Shape):
    """A place: a text, places by the units in which they take bare numbers, or a value in a
    file (:class:`_InFile`), which has ``xpath:``."""

    def read(self, raw: Raw, place: Place, where: str, whole: bool) -> Raw:
        if isinstance(raw, Map) and "xpath" in raw:
            return _InFile().read(raw, place, where, whole)
        return _PLACES.read(raw, place, where, whole)

    def json(self, whole: bool) -> Json:
        return {"anyOf": [_PLACES.json(whole), _InFile().json(whole)]}


_PLACES = Either(
    Entries(Text(tuple(UNITS)), name=r"(?!xpath$)[^\s]+", called="a place", least=1), TEXT
)
PLACE = _Place()
PARAMETER = Section(
    {
        "title": Key(TEXT, "what it is, for people"),
        "sets": Key(
            Some(PLACE, single=True),
            "what it changes: geometry.ECal_cell_size, or {reconstruction.file: FILE, xpath: ...}",
        ),
        "min": Key(VALUE, "the smallest value that is physically possible"),
        "max": Key(VALUE, "the largest value that is physically possible"),
        "value": Key(VALUE, "its value where nothing varies it"),
        "formula": Key(TEXT, "how it follows from other parameters"),
    }
)
MEASUREMENT = Section(
    {
        "use": Key(TEXT, "the class that measures, as FILE.py:Class or package.module:Class", True),
        "with": Key(SETTINGS, "its samples, collections and settings"),
        "timeout": TIMEOUT,
    },
    short="use",
    choice=("use",),
)
_VALUES = "[1 mm, 2 mm, 5 mm], or {min: 1 mm, max: 5 mm}"
DOMAIN = Entries(Either(Span(), Some(VALUE, example=_VALUES)), least=1)
METRIC = Text(pattern=rf"{NAME}\.{NAME}", wanted="measurement.metric")
OBJECTIVE = Section(
    {
        "title": Key(TEXT, "what it is, for people"),
        "minimize": Key(METRIC, "the metric to make small, as measurement.metric"),
        "maximize": Key(METRIC, "the metric to make large, as measurement.metric"),
        "at": Key(
            replace(AT, hint="{energy: 10 GeV}, for example; only a constraint has at: every"),
            "at which point, if it is measured at several",
        ),
    },
    one_of=("minimize", "maximize"),
    needs_one=True,
    example="{minimize: MEASUREMENT.METRIC}",
)
CONSTRAINT = Section(
    {
        "metric": Key(METRIC, "the metric that has a limit, as measurement.metric", needed=True),
        "at": Key(Either(AT, Text(("every",))), "at which point, or every for all of them"),
        "min": Key(Limit(), "the smallest value allowed, in the unit of the metric"),
        "max": Key(Limit(), "the largest value allowed, in the unit of the metric"),
    },
    example="{metric: MEASUREMENT.METRIC, max: 5 mm}",
)
INNER = Section(
    {
        "parameters": Key(DOMAIN, "what is varied, and between which values", needed=True),
        "objectives": Key(
            Some(OBJECTIVE, example=f"[{OBJECTIVE.example}]"),
            "what is made small or large",
            needed=True,
        ),
        "constraints": Key(
            Some(CONSTRAINT, example=f"[{CONSTRAINT.example}]"),
            "limits that a candidate has to meet",
        ),
        "strategy": Key(
            Section(
                {
                    "use": Key(TEXT, "optuna, grid, or a class", needed=True),
                    "with": Key(SETTINGS, "its settings"),
                    "seed": Key(Whole(0), "decides its random numbers, else the study's seed does"),
                },
                short="use",
                choice=("use",),
            ),
            "how the candidates are chosen: optuna, grid, or a class",
            needed=True,
        ),
        "trials": Key(Whole(1), "at most this many candidates"),
    }
)
CONFIRM = Section(
    {
        "candidates": Key(Whole(0), "how many of the best are measured again, on new events"),
        "events_factor": Key(Whole(1), "with how many times the events"),
    },
    example="{candidates: 0} to leave it out",
)
OPTIMIZE = replace(
    INNER,
    keys={
        **INNER.keys,
        "confirm": Key(CONFIRM, "measure the best candidates again on new events"),
        "inner": Key(INNER, "a search of its own for each candidate"),
    },
)
OWN = ("title", "description", "topics", "authors")
"""The keys that say something of one file only: no other file takes them over."""
STUDY = Section(
    {
        "k4opt": Key(Whole(1), "the version of this format: 1", needed=True),
        "title": Key(TEXT, "what the study is, in a few words"),
        "description": Key(TEXT, "the question it answers"),
        "topics": Key(Some(TEXT), "topics for the catalog"),
        "authors": Key(Some(TEXT), "who made it"),
        "include": Key(PATHS, "files this one takes over; what it says itself holds"),
        "problem": Key(
            PATH, "a question shared by several studies; what it says cannot be changed"
        ),
        "geometry": Key(
            Section(
                {
                    "use": Key(PATH, "the compact file, relative to $K4GEO", needed=True),
                    "with": Key(OPTIONS, "constants of the compact file"),
                },
                short="use",
                choice=("use",),
            ),
            "the detector",
        ),
        "simulation": Key(SIMULATION, "how ddsim runs"),
        "reconstruction": Key(
            replace(
                RECONSTRUCTION,
                keys={
                    **RECONSTRUCTION.keys,
                    "use": Key(PATH, "the options file of k4run", needed=True),
                },
            ),
            "how k4run runs",
        ),
        "samples": Key(Entries(SAMPLE), "the physics events"),
        "parameters": Key(Entries(PARAMETER), "what can change"),
        "measurements": Key(Entries(MEASUREMENT), "what is measured, on which events", True),
        "seed": Key(Whole(0), "decides all random numbers"),
        "events_per_point": EVENTS,
        "scan": Key(DOMAIN, "measure every combination of these values"),
        "optimize": Key(OPTIMIZE, "search for the best values"),
    },
    one_of=("scan", "optimize"),
)


def read(document: Map, start: Place, whole: bool = False) -> Map:
    """``document``, the content of the file that begins at ``start``, or, if ``whole``, of all
    files of the study that begins there, with short forms written out. Raises
    :class:`StudyError` for what does not belong in it."""
    return cast(Map, STUDY.read(document, start, "", whole))


def json_schema() -> Json:
    """The JSON Schema of a study file, or of a file it includes."""
    study = STUDY.json(False)
    study["properties"]["k4opt"] = {"description": STUDY.keys["k4opt"].about, "const": 1}
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "k4Opt study",
        **study,
        "required": ["k4opt"],
        "$defs": {
            **_values(),
            "option": cast(Setting, OPTIONS.item).definition(),
            "setting": cast(Setting, SETTINGS.item).definition(),
        },
    }
