"""Internal: the ``parameters`` of a problem document, parsed in two phases.

The first phase reads each parameter on its own: its name, what values it takes (``type``, and
the ``choices`` of a categorical one), its ``unit``, its reference value (``default``) and its
``targets``, a mapping from each kind of target to
what the value goes to there: ``geometry`` to attributes of the geometry, a stage type
(``simulation``) to options of that stage or to values in its files (``{file, xpath}``: an XML file
of the directory the stage runs a private copy of), ``evaluators`` to settings of evaluator
bindings, each one target or a list of them. Each is read into one destination
(:data:`~k4opt.problem.models.Destination`), whichever form the document writes it in. The second
phase, once the samples and evaluators are known, resolves each destination against them (the
samples a stage target leaves to the problem, the stage and evaluator binding each names, an
executor that lets a parameter set a value in its files),
refuses a destination set twice or also written by the problem, and checks that the parameter's
values can be written where it sends them. What a study searches of it (its domain) is checked
when the study is read (:func:`k4opt.problem.domains.check_domains`). What the executors of the
stages say of the values (a positive energy, a known option) is checked with the samples
(:func:`k4opt.problem._samples._check_options`). Where a value in a file is, whether the file
exists and holds it once, needs the directory, which the session that runs the stage finds
(:func:`k4opt.execution`): a problem is read without it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, cast

from k4opt.errors import XmlError
from k4opt.geometry import InvalidTargetError, parse_reference
from k4opt.problem._fields import (
    _choice,
    _fail,
    _is_number,
    _mapping,
    _number,
    _optional_text,
    _sequence,
    _show,
    _text,
    _title,
)
from k4opt.problem._samples import _Place
from k4opt.problem._scans import expanded, written_name
from k4opt.problem.candidate import EXPRESSION_UNITS, validate_value
from k4opt.problem.errors import CandidateError
from k4opt.problem.models import (
    STAGE_KEYS,
    Destination,
    EvaluatorSpec,
    FileDestination,
    GeometryDestination,
    Number,
    Parameter,
    ParameterKind,
    Sample,
    SettingDestination,
    StageDestination,
)
from k4opt.problem.stages import STAGE_TYPES, executors
from k4opt.program import ProgramError, Settable
from k4opt.xmlio import check_file, check_text, check_xpath

_KINDS = ("continuous", "integer", "categorical")
_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")
_KEYS = ("title", "type", "choices", "open", "unit", "default", "targets")
# the kinds of target, each the key of ``targets`` that names it: the stage types in between
_TARGETS = ("geometry", *STAGE_TYPES, "evaluators")

# the largest integer below which a double holds every integer
_EXACT_INTEGERS = 2**53


@dataclass(frozen=True, slots=True)
class _Stage:
    """A stage destination as the document writes it: ``samples`` is ``None`` where it leaves
    them to the problem."""

    stage: str
    option: str
    samples: tuple[str, ...] | None


@dataclass(frozen=True, slots=True)
class _File:
    """A value in a file of a stage as the document writes it: ``samples`` is ``None`` where it
    leaves them to the problem."""

    stage: str
    file: str
    xpath: str
    samples: tuple[str, ...] | None


type _Draft = GeometryDestination | _Stage | _File | SettingDestination
"""A destination as the first phase reads it."""


@dataclass(frozen=True, slots=True)
class _Declared:
    """A parameter as the first phase reads it: its domain, and each destination with where it
    is written."""

    name: str
    kind: ParameterKind
    choices: tuple[str | bool | Number, ...] | None
    unit: str | None
    targets: tuple[tuple[str, _Draft], ...]
    title: str | None
    default: str | bool | Number | None = None
    geometry_default: bool = False
    open: bool = False


def _parameters(raw: object) -> list[_Declared]:
    """The ``parameters`` mapping in the document's order, each read on its own."""
    m = _mapping(raw, "parameters", tuple(raw) if isinstance(raw, Mapping) else ())
    declared = []
    for name, value in m.items():
        if not _NAME.fullmatch(name):
            raise _fail(
                "parameters",
                f"parameter name {_show(name)} must start with a lowercase letter and hold only "
                "lowercase letters, digits and '_', at most 64 characters",
            )
        declared.append(_parameter(name, value, f"parameters.{name}"))
    return declared


def _parameter(name: str, raw: object, path: str) -> _Declared:
    m = _mapping(raw, path, _KEYS, ("type", "targets"))
    kind = cast(ParameterKind, _choice(m["type"], f"{path}.type", _KINDS))
    unit = _optional_text(m, "unit", path)
    title = _title(m, path)
    targets = _targets(m["targets"], f"{path}.targets")
    if kind == "categorical":
        if "unit" in m:
            raise _fail(path, "'unit' is not allowed for a categorical parameter")
        if "choices" not in m:
            raise _fail(path, "categorical parameter needs 'choices': the values that exist")
        choices = _choices(m["choices"], f"{path}.choices")
        is_open = m.get("open", False)
        if not isinstance(is_open, bool):
            raise _fail(f"{path}.open", f"must be true or false, got {_show(is_open)}")
        declared = _Declared(name, kind, choices, None, targets, title, open=is_open)
    else:
        if "open" in m:
            raise _fail(path, "'open' is for a categorical parameter")
        if "choices" in m:
            raise _fail(
                path,
                f"'choices' are the values a categorical parameter takes; "
                f"{'an' if kind == 'integer' else 'a'} {kind} parameter takes any "
                f"{'integer' if kind == 'integer' else 'number'}; "
                "what a study searches of it is the study's (optimize: parameters)",
            )
        declared = _Declared(name, kind, None, unit, targets, title)
    if "default" not in m:
        return declared
    default = m["default"]
    if default == "geometry" and kind != "categorical":
        if not any(isinstance(draft, GeometryDestination) for _, draft in targets):
            raise _fail(
                f"{path}.default",
                "geometry: the value the geometry holds, but the parameter sets nothing of it",
            )
        return replace(declared, geometry_default=True)
    probe = Parameter(name, kind, (), declared.choices, unit)
    try:
        validate_value(probe, default)
    except CandidateError as exc:
        raise _fail(f"{path}.default", str(exc).partition(": ")[2] or str(exc)) from None
    return replace(declared, default=default)


def _choices(raw: object, path: str) -> tuple[str | bool | Number, ...]:
    """A list of values at ``path`` (a parameter's choices, a study's values): one or more, all
    of one kind (strings, booleans or numbers), none twice."""
    items = _sequence(raw, path)
    if not items:
        raise _fail(path, "must list at least one value")
    classes: set[str] = set()
    for index, item in enumerate(items):
        where = f"{path}[{index}]"
        if isinstance(item, bool):
            classes.add("boolean")
        elif isinstance(item, str):
            classes.add("string")
            _text(item, where)
        elif _is_number(item):
            classes.add("number")
            _number(item, where)
        else:
            raise _fail(where, f"values must be strings, booleans or numbers, got {_show(item)}")
    if len(classes) > 1:
        raise _fail(path, f"values must all be of one kind, found {sorted(classes)}")
    seen: set[str | bool | Number] = set()  # 1 and 1.0 are one
    for index, item in enumerate(items):
        if item in seen:
            raise _fail(f"{path}[{index}]", f"duplicate value {_show(item)}")
        seen.add(item)
    return tuple(items)


def _targets(raw: object, path: str) -> tuple[tuple[str, _Draft], ...]:
    """The destinations of ``targets``, each with where it is written: by kind, in the order of
    the kinds (the geometry, the stages in pipeline order, the evaluators), whatever the order of
    the document's keys, then in the order each kind lists them."""
    m = _mapping(raw, path, _TARGETS)
    if not m:
        raise _fail(path, f"must name at least one target: {', '.join(_TARGETS)}")
    drafts: list[tuple[str, _Draft]] = []
    for key in (kind for kind in _TARGETS if kind in m):
        value, where = m[key], f"{path}.{key}"
        if key == "geometry":
            drafts += [
                (at, GeometryDestination(_text(item, at))) for at, item in _each(value, where)
            ]
        elif key == "evaluators":
            bindings = _mapping(value, where, tuple(value) if isinstance(value, Mapping) else ())
            if not bindings:
                raise _fail(where, "must name an evaluator binding and the setting it receives")
            for binding, settings in bindings.items():
                for at, setting in _each(settings, f"{where}.{binding}"):
                    drafts.append((at, SettingDestination(binding, _text(setting, at))))
        else:
            drafts += [(at, _stage_target(key, item, at)) for at, item in _each(value, where)]
    return tuple(drafts)


def _each(value: object, path: str) -> list[tuple[str, object]]:
    """The targets of one kind as ``(where, target)``: one, or each item of a list of them."""
    if not isinstance(value, (list, tuple)):
        return [(path, value)]
    if not value:
        raise _fail(path, "must name at least one target")
    return [(f"{path}[{index}]", item) for index, item in enumerate(value)]


def _stage_target(stage: str, raw: object, path: str) -> _Stage | _File:
    """A stage target: an option alone (``physics.rangecut``), of the problem's only sample,
    ``{option, samples}``, or a value in a file of the stage, ``{file, xpath, samples}``."""
    if not isinstance(raw, Mapping):
        return _Stage(stage, _text(raw, path), None)
    m = _mapping(raw, path, ("option", "file", "xpath", "samples"))
    if ("option" in m) == ("file" in m or "xpath" in m):
        raise _fail(
            path,
            "names an option of the stage ({option: NAME}) or a value in a file of it "
            "({file: PATH, xpath: EXPRESSION}), exactly one of them",
        )
    samples = _listed_samples(m, path)
    if "option" in m:
        return _Stage(stage, _text(m["option"], f"{path}.option"), samples)
    for key in ("file", "xpath"):
        if key not in m:
            raise _fail(
                path, f"missing required key {key!r}: a value in a file needs file and xpath"
            )
    file, xpath = _text(m["file"], f"{path}.file"), _text(m["xpath"], f"{path}.xpath")
    try:
        check_file(file)
    except XmlError as exc:
        raise _fail(
            f"{path}.file", f"{exc}; it is a file of the directory the stage runs a copy of"
        ) from None
    try:
        check_xpath(xpath)
    except XmlError as exc:
        raise _fail(f"{path}.xpath", str(exc)) from None
    return _File(stage, file, xpath, samples)


def _listed_samples(m: Mapping[str, object], path: str) -> tuple[str, ...] | None:
    """The ``samples`` a stage target lists; ``None`` if it lists none."""
    samples = None
    if "samples" in m:
        listed = _sequence(m["samples"], f"{path}.samples")
        if not listed:
            raise _fail(f"{path}.samples", "must list at least one sample")
        samples = tuple(_text(s, f"{path}.samples[{i}]") for i, s in enumerate(listed))
    return samples


# --- the second phase: destinations resolved against the samples and evaluators -------------


def _destinations(
    declared: list[_Declared],
    samples: Mapping[str, Sample],
    places: Mapping[tuple[str, str], _Place],
    evaluators: tuple[EvaluatorSpec, ...],
    written: Mapping[str, Sequence[str]],
) -> tuple[Parameter, ...]:
    """Each parameter with its destinations resolved: a stage destination's samples, the stage
    and evaluator binding each names. Refused: a destination set twice, by one parameter or
    two; a stage option or a setting the problem also writes, which would leave a value that
    reads as used but never is; a value that cannot be written where it goes."""
    first: dict[tuple[str, ...], str] = {}  # each destination, by what it sets: who set it first
    parameters = []
    for item in declared:
        targets: list[Destination] = []
        for path, draft in item.targets:
            keys: list[tuple[str, ...]]
            if isinstance(draft, GeometryDestination):
                destination: Destination = draft
                keys = [("geometry", _canonical(draft, path))]
                _check_expression(item, path)
            elif isinstance(draft, SettingDestination):
                destination = draft
                keys = [("setting", draft.evaluator, draft.setting)]
                _check_setting(item, draft, path, evaluators)
            elif isinstance(draft, _File):
                destination = _file(item, draft, path, samples, written)
                keys = [
                    ("file", sample, destination.stage, destination.file, destination.xpath)
                    for sample in destination.samples
                ]
            else:
                destination = _stage(item, draft, path, samples, places, written)
                keys = [
                    ("stage", sample, destination.stage, destination.option)
                    for sample in destination.samples
                ]
            for key in keys:
                if key in first:
                    by = first[key]
                    whom = "this parameter" if by == item.name else f"parameters.{by}"
                    raise _fail(path, f"{_label(key)} is set by {whom} already")
                first[key] = item.name
            targets.append(destination)
        parameters.append(
            Parameter(
                item.name,
                item.kind,
                tuple(targets),
                item.choices,
                item.unit,
                item.title,
                item.default,
                item.geometry_default,
                item.open,
            )
        )
    return tuple(parameters)


def _label(key: tuple[str, ...]) -> str:
    """What a destination sets, for a message: ``constants.X``, ``samples.gamma.simulation.x``,
    ``the setting threshold of evaluator calo.photon``."""
    if key[0] == "geometry":
        return f"the geometry's {key[1]}"
    if key[0] == "stage":
        return f"samples.{key[1]}.{key[2]}.{key[3]}"
    if key[0] == "file":
        return f"{key[4]} in {key[3]} of samples.{key[1]}.{key[2]}"
    return f"the setting {key[2]} of evaluator {key[1]!r}"


def _canonical(destination: GeometryDestination, path: str) -> str:
    """The canonical form of the reference ``destination`` names, which a geometry looks it up
    by; two spellings of one reference are one destination."""
    try:
        return parse_reference(destination.canonical_target).text
    except InvalidTargetError as exc:
        raise _fail(path, str(exc)) from exc


def _stage(
    item: _Declared,
    draft: _Stage,
    path: str,
    samples: Mapping[str, Sample],
    places: Mapping[tuple[str, str], _Place],
    written: Mapping[str, Sequence[str]],
) -> StageDestination:
    """A stage destination with its samples: those it lists, or the problem's only one. Each
    must run the stage by an executor that lets a parameter set the option, and not set the
    option itself."""
    named = _samples_of(draft, path, written, f"{{option: {draft.option}, samples: [...]}}")
    if draft.option in ("events", "seed"):  # what a candidate is evaluated with, not what it is
        raise _fail(
            path,
            f"{draft.option!r} is a study's ({draft.option}: in the study), how a candidate is "
            "evaluated, not a property of the candidate: a parameter cannot set it",
        )
    if draft.option in STAGE_KEYS:  # its definition would say one value, the stage use another
        raise _fail(
            path,
            f"{draft.option!r} is a key of the stage itself, not an option of its executor: a "
            "parameter cannot set it",
        )
    for sample in named:
        stage = samples[sample].stages.get(draft.stage)
        called = written_name(sample, written)
        where = f"samples.{called}.{draft.stage}"
        if stage is None:
            raise _fail(path, f"sample {called} defines no {draft.stage} stage; add {where}")
        if stage.executor is None:
            raise _fail(
                path,
                f"{where} is given as a file, which is not run, so no parameter can set its "
                f"option {draft.option!r}",
            )
        try:
            settable = executors(draft.stage)[stage.executor].settable(draft.option)
        except ProgramError as exc:  # its message names the option: simulation.physics.pdgfile: ...
            reason = str(exc).partition(": ")[2] or str(exc)
            raise _fail(path, f"{stage.executor} option {draft.option!r}: {reason}") from None
        if draft.option in stage.options:
            raise _fail(
                places[sample, draft.stage].key(draft.option),
                f"is set by parameters.{item.name}; leave it out here",
            )
        _check_form(item, settable, draft.option, path)
    return StageDestination(draft.stage, draft.option, named)


def _samples_of(
    draft: _Stage | _File, path: str, written: Mapping[str, Sequence[str]], form: str
) -> tuple[str, ...]:
    """The samples a stage target sets: those it lists, each one of the problem's, or the
    problem's only one; ``form`` shows how to list them."""
    if draft.samples is not None:
        return expanded(draft.samples, written, f"{path}.samples")
    if len(written) == 1:
        return expanded(tuple(written), written, path)
    if not written:
        raise _fail(path, f"the problem has no samples whose {draft.stage} it could set")
    raise _fail(
        path,
        f"the problem has the samples {', '.join(written)}; say which this parameter sets: {form}",
    )


def _file(
    item: _Declared,
    draft: _File,
    path: str,
    samples: Mapping[str, Sample],
    written: Mapping[str, Sequence[str]],
) -> FileDestination:
    """A value in a file of a stage, with its samples: those it lists, or the problem's only one.
    Each must run the stage by an executor that lets a parameter set a value in its files
    (:attr:`~k4opt.problem.stages.Executor.editable`), and the parameter's values must be
    writable there as text (:func:`_check_text_value`). Whether the file holds the value is the
    session's to find, which has the directory."""
    form = f"{{file: {draft.file}, xpath: ..., samples: [...]}}"
    named = _samples_of(draft, path, written, form)
    for sample in named:
        stage = samples[sample].stages.get(draft.stage)
        called = written_name(sample, written)
        where = f"samples.{called}.{draft.stage}"
        if stage is None:
            raise _fail(path, f"sample {called} defines no {draft.stage} stage; add {where}")
        if stage.executor is None:
            raise _fail(
                path,
                f"{where} is given as a file, which is not run, so no parameter can set a value in "
                "its files",
            )
        editable = executors(draft.stage)[stage.executor].editable
        if editable is None:
            raise _fail(
                path,
                f"{stage.executor} runs from no copy of a directory, so no parameter can set a "
                "value in its files",
            )
        try:
            editable(stage.options)
        except ProgramError as exc:
            reason = str(exc).partition(": ")[2] or str(exc)
            raise _fail(path, f"{where}: {reason}") from None
    _check_text_value(item, path)
    return FileDestination(draft.stage, draft.file, draft.xpath, named)


def _check_text_value(item: _Declared, path: str) -> None:
    """The parameter's values can be written into a file as text (:func:`k4opt.xmlio.xml_text`):
    without a unit, which the file decides and k4opt would not convert, each string one an XML
    document can hold. A number is written exactly (its digits, or the shortest text of a float),
    and how it is read is the reader's: no precision is assumed of it here, as it is of a
    destination that k4opt knows reads a double (the parameter's other destinations check
    that)."""
    if item.unit is not None:
        raise _fail(
            path,
            f"a value in a file is written as the number alone, in whatever unit the file reads "
            f"it (k4opt converts no {item.unit!r} into it): the parameter must have no unit",
        )
    for choice in item.choices or ():
        if isinstance(choice, str):
            try:
                check_text(choice)
            except XmlError as exc:
                raise _fail(path, str(exc)) from None


def _check_setting(
    item: _Declared,
    destination: SettingDestination,
    path: str,
    evaluators: tuple[EvaluatorSpec, ...],
) -> None:
    """A setting destination names a binding of the problem that does not write the setting
    itself; whether the implementation declares it, and of what kind, is checked when
    the implementation is bound to the problem."""
    bindings = [entry.binding for entry in evaluators]
    if destination.evaluator not in bindings:
        raise _fail(
            path,
            f"the problem has no evaluator {destination.evaluator!r} (a key of its evaluators); "
            f"its evaluators are {', '.join(bindings)}",
        )
    for entry in evaluators:
        if entry.binding == destination.evaluator and destination.setting in entry.settings:
            raise _fail(
                f"evaluators.{entry.binding}.settings.{destination.setting}",
                f"is set by parameters.{item.name}; leave it out here",
            )


def _check_form(item: _Declared, settable: Settable, option: str, path: str) -> None:
    """The parameter's values can be written into ``option`` in the form ``settable`` says."""
    if settable.form == "text":
        if item.kind != "categorical" or not all(isinstance(c, str) for c in item.choices or ()):
            raise _fail(
                path,
                f"option {option!r} takes a name: the parameter must be categorical, with string "
                f"choices, not {item.kind}",
            )
        return
    if settable.form == "quantity":
        if item.kind == "categorical" or item.unit not in settable.units:
            given = item.kind if item.unit is None else f"{item.kind} in {item.unit}"
            raise _fail(
                path,
                f"option {option!r} takes a quantity in {', '.join(settable.units)}: the "
                f"parameter must be continuous or integer, with one of these units, not {given}",
            )
        _check_exact(item, path)
        return
    if settable.form == "value":
        if item.unit is not None:
            raise _fail(
                path,
                f"option {option!r} takes a bare value, whose unit the job decides (k4opt cannot "
                f"convert {item.unit!r} into it): the parameter must have no unit",
            )
        _check_exact(item, path)
        return
    _check_expression(item, path)


# units a geometry spells otherwise (``50.18*degree``), by what a parameter writes instead
_SPELLED = {"degree": "deg", "degrees": "deg", "radian": "rad", "radians": "rad"}


def _check_expression(item: _Declared, path: str) -> None:
    """The parameter's values can be written as a DD4hep expression, as the geometry and ddsim
    read them: a number, with a unit DD4hep knows if it has one, a string or a boolean, each
    number a double exactly."""
    if item.unit is not None and item.unit not in EXPRESSION_UNITS:
        hint = _SPELLED.get(item.unit)
        raise _fail(
            path,
            f"unit {item.unit!r} cannot be written into a DD4hep expression; supported: "
            f"{', '.join(EXPRESSION_UNITS)}" + (f" (write {hint!r})" if hint else ""),
        )
    _check_exact(item, path)


def _check_exact(item: _Declared, path: str) -> None:
    """Every number the problem gives of the parameter (its choices, its default) is a double
    exactly: a destination reads its value as text that DD4hep or Geant4 evaluates as a double,
    and the record says that text, so a value the tool would round is refused rather than
    recorded as something it never used. A study's domain is checked so when the study is read
    (:func:`k4opt.problem.domains.check_domains`), and each candidate's value when it is
    configured."""
    reason = "is written as text the destination reads as a double, which cannot hold"
    numbers = [c for c in item.choices or () if _is_number(c)]
    if _is_number(item.default):
        numbers.append(cast(Any, item.default))
    for number in numbers:
        if not _double(cast(Any, number)):
            raise _fail(path, f"the parameter {reason} {_show(number)} exactly")


def _double(number: int | float) -> bool:
    """Whether a double holds ``number`` exactly."""
    try:
        return float(number) == number
    except OverflowError:
        return False
