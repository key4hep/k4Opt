"""Immutable domain models of a parsed optimization problem.

The models describe the draft ``k4opt.problem/v1alpha1`` problem file format.
:class:`ProblemSpec` and its parts hold declarative data only: nothing here looks up an
evaluator or metric or touches the Key4hep stack. A problem loaded from its file, with its
geometry discovered and every geometry destination resolved, is a :class:`ResolvedProblem`
(:func:`k4opt.problem.config.resolve_problem`). Executor- and evaluator-owned content
(each stage's options, each evaluator's ``settings``) is stored as an immutable copy, so
neither the caller's YAML data nor the object handed out by :meth:`ProblemSpec.to_dict`
aliases the stored state.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from k4opt.frozen import FrozenMap, Json, same_json, thaw
from k4opt.frozen import freeze as _freeze_json
from k4opt.geometry import Catalog, GeometrySource
from k4opt.geometry import Parameter as GeometryParameter
from k4opt.problem._fields import _fail
from k4opt.problem.errors import ProblemConfigError
from k4opt.xmlio import Edit
from k4opt.yamlio import Source

SCHEMA_VERSION = "k4opt.problem/v1alpha1"

type Number = int | float

ParameterKind = Literal["continuous", "integer", "categorical"]
Direction = Literal["minimize", "maximize"]


def freeze(value: object, path: str) -> Json:
    """Return an immutable copy of a JSON-compatible ``value``.

    The shared :func:`k4opt.frozen.freeze`, reporting a :class:`ProblemConfigError` that
    names ``path``.
    """
    return _freeze_json(value, path, ProblemConfigError)


def canonical_reference(reference: str) -> str:
    """The target reference a problem's geometry ``reference`` stands for: ``constants.<name>``
    for a constant's name, any other reference as it is."""
    return reference if "." in reference else f"constants.{reference}"


def by_reference(values: Mapping[str, str]) -> dict[str, str]:
    """``values`` of a geometry in one order, by the reference each stands for: the order they are
    written in means nothing, so equal problems are equal, and identity, overrides and records
    agree."""
    return dict(sorted(values.items(), key=lambda item: canonical_reference(item[0])))


@dataclass(frozen=True, slots=True)
class GeometryDestination:
    """The attribute of the geometry a parameter sets, by ``reference``: a constant by its name
    (``ECal_cell_size``), any other attribute by its canonical target reference of
    :mod:`k4opt.geometry` (``InnerTrackerBarrel.layer[id=1].rphi_layout.nphi``). The reference is
    not looked up in a geometry here."""

    reference: str

    @property
    def canonical_target(self) -> str:
        """The target reference it stands for: ``constants.<name>`` for a constant's name."""
        return canonical_reference(self.reference)

    @property
    def label(self) -> str:
        """``geometry constants.ECal_cell_size``: the destination, for a person."""
        return f"geometry {self.canonical_target}"


@dataclass(frozen=True, slots=True)
class StageDestination:
    """The option ``option`` of the stage ``stage`` of each of ``samples`` that a parameter sets:
    a key of the particle gun (``energy``) or a ddsim option (``physics.rangecut``), run by an
    executor that lets a parameter set it (:attr:`~k4opt.problem.stages.Executor.settable`)."""

    stage: str
    option: str
    samples: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "samples", tuple(self.samples))

    @property
    def label(self) -> str:
        """``simulation physics.rangecut of gamma, pion``: the destination, for a person."""
        return f"{self.stage} {self.option} of {', '.join(self.samples)}"


@dataclass(frozen=True, slots=True)
class FileDestination:
    """A value in an XML file of the directory that the stage ``stage`` of each of ``samples``
    runs a private copy of (a reconstruction's ``directory``): the text of the element, or the
    attribute, that the XPath expression ``xpath`` selects in ``file``, relative to that
    directory. Only the candidate's copy is changed, and only what exists
    (:mod:`k4opt.xmlio`)."""

    stage: str
    file: str
    xpath: str
    samples: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "samples", tuple(self.samples))

    @property
    def label(self) -> str:
        """``reconstruction PandoraSettingsCLD/PandoraSettingsDefault.xml:
        /pandora/ShouldDisplayAlgorithmInfo of gamma``: the destination, for a person."""
        return f"{self.stage} {self.file}: {self.xpath} of {', '.join(self.samples)}"


@dataclass(frozen=True, slots=True)
class SettingDestination:
    """The setting ``setting`` that a parameter sets in every entry of ``evaluators`` bound as
    ``evaluator`` (:attr:`EvaluatorSpec.binding`); the implementation must declare it."""

    evaluator: str
    setting: str

    @property
    def label(self) -> str:
        """``evaluator readout: cell_size``: the destination, for a person."""
        return f"evaluator {self.evaluator}: {self.setting}"


type Destination = GeometryDestination | StageDestination | FileDestination | SettingDestination
"""Where a parameter's value goes: an attribute of the geometry, an option of a stage of some
samples, a value in a file of such a stage or a setting of an evaluator binding."""


@dataclass(frozen=True, slots=True)
class Parameter:
    """A quantity of the scientific system that a candidate gives a value, and where it goes.

    ``name`` identifies it in the problem: candidates, records and optimizers key its value by
    it. Its ``kind`` says what values it takes: any number (``continuous``), any integer
    (``integer``) or one of its ``choices`` (``categorical``: the values that exist, which also
    fix their type). Which values a study searches is the study's (:class:`Domain`), never the
    problem's. ``default`` is its reference value, if it has one: what a candidate that gives it
    no value, and a study that neither searches nor fixes it, takes; with ``geometry_default``
    (``default: geometry``), the value the geometry it starts from holds where the parameter sets
    it, read when the problem is loaded with its geometry
    (:attr:`ResolvedProblem.defaults`). ``unit`` is the unit of its numbers. ``targets`` holds
    every destination its value is written into, at least one, grouped by kind in the order the
    problem gives them: attributes of the geometry (``<value>*<unit>``), options of a stage and
    values in its files (the value's text, :func:`k4opt.xmlio.xml_text`), settings of evaluators
    (``{value, unit}`` with a unit). ``title`` is what a reader is shown instead of the name
    (``ECAL cell size``), if given; nothing else reads it.
    """

    name: str
    kind: ParameterKind
    targets: tuple[Destination, ...]
    choices: tuple[str | bool | Number, ...] | None = None
    unit: str | None = None
    title: str | None = None
    default: str | bool | Number | None = None
    geometry_default: bool = False
    _members: frozenset[str | bool | Number] = field(
        init=False, repr=False, compare=False, default=frozenset()
    )  # the choices: a long list is asked for every value

    def __post_init__(self) -> None:
        object.__setattr__(self, "targets", tuple(self.targets))
        object.__setattr__(self, "_members", frozenset(self.choices or ()))

    def offers(self, value: str | bool | Number) -> bool:
        """Whether ``value``, of the kind of its choices, is one of them: 1 and 1.0 are one."""
        return value in self._members

    def to_dict(self) -> dict[str, object]:
        """Everything but the name, which keys it in the problem's ``parameters``; ``targets`` in
        one form of each target: a geometry reference, ``{option, samples}`` for a stage option and
        ``{file, xpath, samples}`` for a value in a file of a stage (its samples listed), the
        setting of an evaluator binding; a list where a kind has several."""
        data = _titled(self.title) | {"type": self.kind}
        if self.choices is not None:
            data["choices"] = list(self.choices)
        if self.unit is not None:
            data["unit"] = self.unit
        if self.geometry_default:
            data["default"] = "geometry"
        elif self.default is not None:
            data["default"] = self.default
        grouped: dict[str, list[object]] = {}
        settings: dict[str, list[object]] = {}
        for destination in self.targets:
            if isinstance(destination, GeometryDestination):
                grouped.setdefault("geometry", []).append(destination.reference)
            elif isinstance(destination, StageDestination):
                option = {"option": destination.option, "samples": list(destination.samples)}
                grouped.setdefault(destination.stage, []).append(option)
            elif isinstance(destination, FileDestination):
                value = {
                    "file": destination.file,
                    "xpath": destination.xpath,
                    "samples": list(destination.samples),
                }
                grouped.setdefault(destination.stage, []).append(value)
            else:
                grouped.setdefault("evaluators", [])
                settings.setdefault(destination.evaluator, []).append(destination.setting)
        data["targets"] = {
            kind: {binding: _one(items) for binding, items in settings.items()}
            if kind == "evaluators"
            else _one(items)
            for kind, items in grouped.items()
        }
        return data


@dataclass(frozen=True, slots=True)
class Domain:
    """The values a study searches of a parameter: an interval, ``range`` (inclusive, of a
    continuous or integer parameter), or a finite set, ``values`` (of any kind: for a continuous
    parameter, the representation it is searched through). Exactly one of them. Owned by a study;
    the values must be ones the parameter takes (:func:`k4opt.problem.candidate.validate_value`)."""

    range: tuple[Number, Number] | None = None
    values: tuple[str | bool | Number, ...] | None = None
    _members: frozenset[tuple[type, str | bool | Number]] = field(
        init=False, repr=False, compare=False, default=frozenset()
    )  # the values, each with its type: a long list is asked once per trial

    def __post_init__(self) -> None:
        if (self.range is None) == (self.values is None):
            raise ValueError("a domain has a range or values, one of them")
        if self.range is not None:
            object.__setattr__(self, "range", tuple(self.range))
        if self.values is not None:
            object.__setattr__(self, "values", tuple(self.values))
            members = frozenset((type(value), value) for value in self.values)
            object.__setattr__(self, "_members", members)

    def holds(self, value: str | bool | Number) -> bool:
        """Whether ``value`` is one of its values, of the same type: 1, 1.0 and True differ."""
        return (type(value), value) in self._members

    @property
    def edges(self) -> tuple[str | bool | Number, ...]:
        """What the domain's checks try: both ends of its range, or every one of its values."""
        if self.range is not None:
            return self.range
        assert self.values is not None
        return self.values

    def to_dict(self) -> dict[str, object]:
        if self.range is not None:
            return {"range": list(self.range)}
        assert self.values is not None
        return {"values": list(self.values)}


def _one(items: list[object]) -> object:
    """A list of targets of one kind as a problem writes it: the target alone if it is one."""
    return items[0] if len(items) == 1 else items


@dataclass(frozen=True, slots=True)
class EvaluatorSpec:
    """One binding of an evaluator implementation in a problem, with its settings.

    ``binding`` is its name in the problem (the key of its entry): tasks, records, run
    directories, parameter targets and metrics name it. ``implementation`` names the class that
    measures, ``FILE.py:Class`` (relative to the workspace root) or ``package.module:Class``,
    ``None`` if the caller gives it; it is never imported here, and the class's own ``name``,
    ``version`` and contract are what it declares, recorded when it runs. ``version``, if given,
    is the version the class must declare. ``stage`` is the pipeline stage it reads (``None``: it
    reads none), needed to plan its tasks without its class. An evaluator that reads a stage
    measures each of its ``samples`` on its own, from the stage of that sample; one that reads
    none measures the candidate once, and has no samples. A binding whose samples have settings
    of their own is several entries of one binding, each with its samples. ``collections`` names
    the collection of that stage's file for each role the evaluator declares; ``settings`` is
    owned by that evaluator's contract. A combined evaluator reads no stage either, but
    ``roles``: the items each of its roles reads, by role, in the order the problem gives them.
    ``required`` makes the candidate's status depend on each of its evaluations, as on one an
    objective or a constraint names; an evaluation that none of them needs is a diagnostic,
    recorded but not deciding the status. ``timeout`` is how many seconds each of its evaluations
    may take, its instance's creation included (``None``: the problem's ``timeout``, if any): one
    that takes longer is stopped, and fails. ``data`` names the files the evaluator reads beyond
    the stages it is given (a calibration, a reference histogram, a trained model), by the name it
    reads each under (``request.data``): a file or a directory, as the problem writes it. The
    session identifies them by content when it opens and refuses to go on once one changed, as it
    does the files of the stages.
    """

    binding: str
    settings: Mapping[str, Json] = field(default_factory=lambda: FrozenMap({}))
    stage: str | None = None
    collections: Mapping[str, str] = field(default_factory=lambda: FrozenMap({}))
    samples: tuple[str, ...] = ()
    roles: Mapping[str, tuple[Reference, ...]] = field(default_factory=lambda: FrozenMap({}))
    required: bool = False
    timeout: Number | None = None
    implementation: str | None = None
    version: str | None = None
    data: Mapping[str, str] = field(default_factory=lambda: FrozenMap({}))

    def __post_init__(self) -> None:
        # Direct construction gets the same defensive copy as parsing does.
        object.__setattr__(self, "data", FrozenMap(self.data))
        settings = freeze(self.settings, "settings")
        assert isinstance(settings, Mapping)
        object.__setattr__(self, "settings", settings)
        object.__setattr__(self, "collections", FrozenMap(self.collections))
        object.__setattr__(self, "samples", tuple(self.samples))
        roles = {role: tuple(items) for role, items in self.roles.items()}
        object.__setattr__(self, "roles", FrozenMap(roles))

    @property
    def reads(self) -> tuple[Reference, ...]:
        """Every item its roles read, each once, in the order the problem gives them."""
        return tuple(dict.fromkeys(item for items in self.roles.values() for item in items))

    def to_dict(self) -> dict[str, object]:
        """The entry as a problem writes it, but for its binding, which keys it; its samples as
        a list (:meth:`ProblemSpec.to_dict` writes several entries of one binding as one)."""
        data: dict[str, object] = {}
        if self.implementation is not None:
            data["implementation"] = self.implementation
        if self.version is not None:
            data["version"] = self.version
        if self.stage is not None:
            data["stage"] = self.stage
        if self.samples:
            data["samples"] = list(self.samples)
        if self.collections:
            data["collections"] = dict(self.collections)
        if self.roles:
            data["roles"] = {
                role: [item.to_dict() for item in items] for role, items in self.roles.items()
            }
        if self.settings:
            data["settings"] = thaw(self.settings)
        if self.required:
            data["required"] = True
        if self.timeout is not None:
            data["timeout"] = self.timeout
        if self.data:
            data["data"] = dict(self.data)
        return data


@dataclass(frozen=True, slots=True)
class Reference:
    """An item a role of a combined evaluator reads: the evaluation of ``sample`` by the binding
    ``evaluator``, or the ``stage`` of ``sample`` (its file); exactly one of them is set."""

    sample: str
    evaluator: str | None = None
    stage: str | None = None

    def __post_init__(self) -> None:
        if (self.evaluator is None) == (self.stage is None):
            raise ProblemConfigError(
                f"a reference to {self.sample} names an evaluator or a stage, exactly one of them"
            )

    @property
    def label(self) -> str:
        """``sample/evaluator`` or ``sample/stage``: the task it reads, as records name it."""
        return f"{self.sample}/{self.evaluator or self.stage}"

    def to_dict(self) -> dict[str, object]:
        if self.evaluator is not None:
            return {"sample": self.sample, "evaluator": self.evaluator}
        return {"sample": self.sample, "stage": self.stage}


STAGE_KEYS = ("executor", "file", "events", "first_event", "seed", "timeout", "edits")
"""The keys of a stage that are k4opt's own, not options of its executor: an option of that name
would hide the stage's own value in its definition (:meth:`Stage.to_dict`), and so is no option."""


@dataclass(frozen=True, slots=True)
class Stage:
    """One stage of a sample: a pipeline stage, run by an ``executor`` or given as a ``file``.

    ``type`` says what the stage does (``generation``, ``simulation``); the entry is named after
    it. A stage that runs has its executor's ``options``: the particle gun's keys for ``gun``,
    ddsim options for ``ddsim``, the job's options and arguments for ``k4run``. ``events`` (how
    many ddsim simulates), ``first_event`` (the event of a generation file it starts at, ``None``
    for the first one: a replicate reads others) and ``seed`` (of ddsim's or the job's random
    numbers), and ``edits``
    (what one candidate writes into the files of the directory such a stage runs a private copy
    of, :class:`~k4opt.xmlio.Edit`, in the order of the parameters' destinations), are only a
    candidate's stage's (:func:`~k4opt.problem.candidate.configure`, from a study's
    :class:`~k4opt.problem.statistics.Statistics`), never the problem's. A stage given as a
    ``file`` (a path; a relative one is read from the problem file's directory) is not run: the
    file is its output. Which executors and options are valid is checked by
    :func:`k4opt.problem.parse_problem`. ``timeout`` is how many seconds a stage that
    runs may take (``None``: the problem's ``timeout``, if any): one that takes longer is stopped,
    and fails.
    """

    type: str
    executor: str | None = None
    file: str | None = None
    events: int | None = None
    seed: int | None = None
    options: Mapping[str, Json] = field(default_factory=lambda: FrozenMap({}))
    timeout: Number | None = None
    edits: tuple[Edit, ...] = ()
    first_event: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "edits", tuple(self.edits))
        if (self.executor is None) == (self.file is None):
            raise ProblemConfigError(f"{self.type}: needs exactly one of 'executor' and 'file'")
        # Direct construction gets the same defensive copy as parsing does.
        options = freeze(self.options, self.type)
        assert isinstance(options, Mapping)
        clashing = [key for key in STAGE_KEYS if key in options]
        if clashing:
            raise ProblemConfigError(
                f"{self.type}: {', '.join(clashing)} is a key of the stage itself, not an "
                f"option of {self.executor}"
            )
        object.__setattr__(self, "options", options)

    def to_dict(self) -> dict[str, object]:
        if self.file is not None:
            return {"file": self.file}
        data: dict[str, object] = {"executor": self.executor}
        if self.events is not None:
            data["events"] = self.events
        if self.first_event is not None:
            data["first_event"] = self.first_event
        if self.seed is not None:
            data["seed"] = self.seed
        if self.timeout is not None:
            data["timeout"] = self.timeout
        if self.edits:
            data["edits"] = [edit.to_dict() for edit in self.edits]
        options = thaw(self.options)
        assert isinstance(options, dict)
        return data | options


@dataclass(frozen=True, slots=True)
class Sample:
    """One entry of ``samples``: the events a candidate is measured on, named ``name``.

    ``stages`` says how each stage of the sample is made, by stage type in pipeline order. The
    name is a label that evaluators, objectives and constraints refer to the sample by; what its
    events are is said by its stages alone. ``properties`` are facts about the sample that its
    evaluators may read (a process, a cross section), any JSON: k4opt records and delivers them,
    and never reads them itself. ``title`` is what a reader is shown instead of the name
    (``10 GeV γ``), if given.
    """

    name: str
    stages: Mapping[str, Stage] = field(default_factory=lambda: FrozenMap({}))
    properties: Mapping[str, Json] = field(default_factory=lambda: FrozenMap({}))
    title: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "stages", FrozenMap(self.stages))
        properties = freeze(self.properties, f"samples.{self.name}.properties")
        assert isinstance(properties, Mapping)
        object.__setattr__(self, "properties", properties)

    def to_dict(self) -> dict[str, object]:
        data = _titled(self.title)
        if self.properties:
            data["properties"] = thaw(self.properties)
        return data | {name: stage.to_dict() for name, stage in self.stages.items()}


def _escaped(part: str) -> str:
    """A part of a label, with ``%`` and ``/`` percent-escaped."""
    return part.replace("%", "%25").replace("/", "%2F")


@dataclass(frozen=True, slots=True)
class MetricRef:
    """A metric of one evaluation: the identity of every value an objective or a constraint names.

    ``evaluator`` is the binding that measures it (:attr:`EvaluatorSpec.binding`) and ``sample``
    the sample it measures it on, ``None`` for a binding that measures the candidate; ``stage``
    and ``metric`` name the measurement as the evaluator reports it. Two bindings, or one binding
    on two samples, may report the same metric, and their references differ.
    """

    evaluator: str
    stage: str
    metric: str
    sample: str | None = None

    @property
    def invocation(self) -> str:
        """``sample/evaluator``, or ``evaluator`` without a sample: the evaluation that measures
        it, as records name it."""
        return self.evaluator if self.sample is None else f"{self.sample}/{self.evaluator}"

    @property
    def label(self) -> str:
        """``sample/evaluator/stage/metric``, such as
        ``gamma/calo.photon/simulation/ecal_barrel.fired_cells``, or ``evaluator/stage/metric``
        without a sample; records, exports and the optimizer name the value by it.

        A stage or metric name may hold ``/``, so each part has its ``%`` and ``/``
        percent-escaped (``analysis%2Fx/y``; ``urllib.parse.unquote`` reverses it): two
        references never share a label, and its last two parts are always stage and metric.
        """
        parts = [self.evaluator, self.stage, self.metric]
        if self.sample is not None:
            parts.insert(0, self.sample)
        return "/".join(_escaped(part) for part in parts)


def _owner(sample: str | None, evaluator: str) -> dict[str, object]:
    """Where an objective or constraint takes its metric from, as the problem writes it."""
    owner: dict[str, object] = {} if sample is None else {"sample": sample}
    return owner | {"evaluator": evaluator}


def _titled(title: str | None) -> dict[str, object]:
    return {} if title is None else {"title": title}


@dataclass(frozen=True, slots=True)
class Objective:
    """A metric of an evaluator to minimize or maximize, measured on ``sample`` (``None`` for an
    evaluator that measures the candidate). ``stage`` classifies the metric. ``title`` is what a
    reader is shown instead of the metric (``Angular residual``), if given: it names what is
    measured, not the sample it is measured on."""

    evaluator: str
    stage: str
    metric: str
    direction: Direction
    sample: str | None = None
    title: str | None = None

    @property
    def ref(self) -> MetricRef:
        return MetricRef(self.evaluator, self.stage, self.metric, self.sample)

    @property
    def label(self) -> str:
        return self.ref.label

    def to_dict(self) -> dict[str, object]:
        return (
            _owner(self.sample, self.evaluator)
            | _titled(self.title)
            | {
                "stage": self.stage,
                "metric": self.metric,
                "direction": self.direction,
            }
        )


@dataclass(frozen=True, slots=True)
class Constraint:
    """A hard, inclusive limit on a metric of an evaluator, measured on ``sample`` (``None`` for
    an evaluator that measures the candidate): ``min`` and/or ``max``.

    ``scale`` is a positive characteristic size of the metric, in the unit of its limits: how far
    beyond a limit counts as far. An optimizer is told how far a candidate is beyond each limit in
    units of it (:attr:`~k4opt.record.Limit.normalized`), so that limits on metrics of different
    units or magnitudes add up meaningfully. The problem requires one on every constraint once
    there are constraints on two or more metrics; ``None`` otherwise, which counts as 1.
    ``title`` is what a reader is shown instead of the metric, as of an :class:`Objective`.
    """

    evaluator: str
    stage: str
    metric: str
    min: Number | None = None
    max: Number | None = None
    unit: str | None = None
    sample: str | None = None
    scale: Number | None = None
    title: str | None = None

    @property
    def ref(self) -> MetricRef:
        return MetricRef(self.evaluator, self.stage, self.metric, self.sample)

    @property
    def label(self) -> str:
        return self.ref.label

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = (
            _owner(self.sample, self.evaluator)
            | _titled(self.title)
            | {
                "stage": self.stage,
                "metric": self.metric,
            }
        )
        if self.min is not None:
            data["min"] = self.min
        if self.max is not None:
            data["max"] = self.max
        if self.unit is not None:
            data["unit"] = self.unit
        if self.scale is not None:
            data["scale"] = self.scale
        return data


@dataclass(frozen=True, slots=True)
class Criteria:
    """How an evaluation of a candidate is judged: the ``objectives`` it is scored by and the
    ``constraints`` its feasibility is judged by, each a metric of an evaluation of a problem.
    A study's (:mod:`k4opt.optimization`), never the problem's: the problem says what is
    measured, a study what is optimized of it."""

    objectives: tuple[Objective, ...]
    constraints: tuple[Constraint, ...] = ()

    @property
    def references(self) -> tuple[MetricRef, ...]:
        """The metrics the objectives and constraints name, each once, objectives first."""
        refs = [o.ref for o in self.objectives] + [c.ref for c in self.constraints]
        return tuple(dict.fromkeys(refs))

    def to_dict(self) -> dict[str, object]:
        """What a record holds of them: each objective and constraint as a problem writes it."""
        return {
            "objectives": [objective.to_dict() for objective in self.objectives],
            "constraints": [constraint.to_dict() for constraint in self.constraints],
        }


def measured(criteria: Iterable[Criteria]) -> tuple[MetricRef, ...]:
    """The metrics any of ``criteria`` judges by, each once: every one an evaluation must carry
    when it is valid, whichever of them it is judged by."""
    return tuple(dict.fromkeys(ref for each in criteria for ref in each.references))


@dataclass(frozen=True, slots=True)
class GeometryChange:
    """One thing a problem changes in its geometry for every candidate, for a reader: what it is
    (``title``), why and how (``description``), and the attributes it writes (``values``: text by
    reference, ordered by reference). The words are the author's: k4opt does not check them."""

    title: str
    values: Mapping[str, str]
    description: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "values", FrozenMap(by_reference(self.values)))

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {"title": self.title}
        if self.description is not None:
            data["description"] = self.description
        data["set"] = dict(self.values)
        return data


@dataclass(frozen=True, slots=True)
class ProblemSpec:
    """A validated problem definition (``k4opt.problem/v1alpha1``).

    A problem says what can be evaluated and how it is measured: its parameters (what values
    exist, where they go, their reference values), its samples and their stages, and the
    evaluators that measure them. What to optimize (search domains, objectives, constraints) is a
    study's (:mod:`k4opt.optimization`). Built by :func:`k4opt.problem.load_problem`, which also
    checks that its geometry targets resolve, or by :func:`k4opt.problem.parse_problem`, which
    only validates the document. Nothing here claims that an evaluator or metric is defined.
    """

    # the starting detector description: a compact file, relative to the k4geo tree
    geometry: str
    parameters: tuple[Parameter, ...]
    evaluators: tuple[EvaluatorSpec, ...]
    samples: Mapping[str, Sample] = field(default_factory=lambda: FrozenMap({}))
    name: str | None = None
    # seconds each stage that runs and each evaluation may take, unless it sets its own
    timeout: Number | None = None
    # what the author says of the detector the problem studies
    geometry_description: str | None = None
    # what the problem writes into the geometry for every candidate, as its file gives it: the text
    # of each attribute by reference (``geometry.set``), or the same explained in groups, in the
    # file's order (``geometry.changes``); never both. :attr:`geometry_values` holds either
    geometry_set: Mapping[str, str] = field(default_factory=lambda: FrozenMap({}))
    geometry_changes: tuple[GeometryChange, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "evaluators", tuple(self.evaluators))
        object.__setattr__(self, "samples", FrozenMap(self.samples))
        object.__setattr__(self, "geometry_changes", tuple(self.geometry_changes))
        object.__setattr__(self, "geometry_set", FrozenMap(by_reference(self.geometry_set)))
        if self.geometry_set and self.geometry_changes:
            raise _fail(
                "geometry",
                "has both set and changes; move what set writes into changes, with a title",
            )
        _check_changes(self.geometry_changes)
        for sample in self.samples.values():
            for stage in sample.stages.values():
                if stage.events is not None or stage.seed is not None or stage.edits:
                    raise ProblemConfigError(
                        f"samples.{sample.name}.{stage.type}: events, seed and edits are a "
                        "candidate's stage's, made with a study's statistics, never a problem's"
                    )

    @property
    def bindings(self) -> tuple[str, ...]:
        """The names of the evaluator bindings, each once, in problem order."""
        return tuple(dict.fromkeys(entry.binding for entry in self.evaluators))

    @property
    def destinations(self) -> tuple[tuple[Parameter, Destination], ...]:
        """Every destination of every parameter, with its parameter, in problem order."""
        return tuple((p, d) for p in self.parameters for d in p.targets)

    @property
    def geometry_destinations(self) -> tuple[tuple[Parameter, GeometryDestination], ...]:
        """The destinations in the geometry, with their parameters, in problem order: one
        attribute each, and one override each per candidate."""
        return tuple((p, d) for p, d in self.destinations if isinstance(d, GeometryDestination))

    @property
    def geometry_values(self) -> Mapping[str, str]:
        """All the problem writes into the geometry for every candidate, by ``geometry.set`` or by
        ``geometry.changes``: the text of each attribute, by reference, ordered by reference (the
        file's order means nothing). A DD4hep expression is written as it is and evaluated by
        DD4hep, so it may follow the values the parameters set."""
        groups = [change.values for change in self.geometry_changes] or [self.geometry_set]
        return FrozenMap(by_reference({key: text for each in groups for key, text in each.items()}))

    def geometry_place(self, reference: str) -> str:
        """Where the problem writes ``reference`` of :attr:`geometry_values`: ``geometry.set``, or
        ``geometry.changes[0].set``."""
        for index, change in enumerate(self.geometry_changes):
            if reference in change.values:
                return f"geometry.changes[{index}].set"
        return "geometry.set"

    def pending(self, sample: str) -> dict[str, frozenset[str]]:
        """The options of each stage of ``sample`` that parameters set, by stage: the stage does
        not give them, and every candidate does."""
        return pending(self.parameters, sample)

    def file_targets(self, sample: str) -> dict[str, tuple[tuple[Parameter, FileDestination], ...]]:
        """The values in files of each stage of ``sample`` that parameters set, by stage, each with
        its parameter, in problem order: the stage's files hold them, and every candidate sets
        them."""
        found: dict[str, list[tuple[Parameter, FileDestination]]] = {}
        for parameter, destination in self.destinations:
            if isinstance(destination, FileDestination) and sample in destination.samples:
                found.setdefault(destination.stage, []).append((parameter, destination))
        return {stage: tuple(items) for stage, items in found.items()}

    def to_dict(self) -> dict[str, object]:
        """Plain JSON-compatible data in schema order; a fresh copy on every call.

        Every sample holds each of its stages in full, with its executor, also where the problem
        file shares them in ``stages`` or leaves the executor to the stage's default; every
        evaluator that reads a stage lists its samples (with their settings and collections in
        full, where samples of one binding have their own). ``parse_problem(spec.to_dict())``
        gives back an equal :class:`ProblemSpec`.
        """
        data: dict[str, object] = {"schema_version": SCHEMA_VERSION}
        if self.name is not None:
            data["name"] = self.name
        if self.timeout is not None:
            data["timeout"] = self.timeout
        geometry: dict[str, object] = {"file": self.geometry}
        if self.geometry_description is not None:
            geometry["description"] = self.geometry_description
        if self.geometry_changes:
            geometry["changes"] = [change.to_dict() for change in self.geometry_changes]
        elif self.geometry_set:
            geometry["set"] = dict(self.geometry_set)
        data["geometry"] = geometry if len(geometry) > 1 else self.geometry
        data["parameters"] = {parameter.name: parameter.to_dict() for parameter in self.parameters}
        if self.samples:
            data["samples"] = {name: sample.to_dict() for name, sample in self.samples.items()}
        data["evaluators"] = {
            binding: _binding_dict([e for e in self.evaluators if e.binding == binding])
            for binding in self.bindings
        }
        return data


def _check_changes(changes: tuple[GeometryChange, ...]) -> None:
    """Refuse an attribute that two of ``changes`` write, or one of them by two references."""
    owner: dict[str, str] = {}  # the change that writes each attribute, by its full reference
    for index, change in enumerate(changes):
        path = f"geometry.changes[{index}]"
        for reference in change.values:
            full = canonical_reference(reference)
            if full in owner:
                raise _fail(
                    f"{path}.set.{reference}",
                    f"{full} is written by {owner[full]} already; keep one of them",
                )
            owner[full] = f"{path} ({change.title!r})"


def _binding_dict(entries: list[EvaluatorSpec]) -> dict[str, object]:
    """One binding as a problem writes it: its entry, or for several entries (samples with
    settings or collections of their own), what they share and each sample's own in full."""
    if len(entries) == 1:
        return entries[0].to_dict()
    data = {
        key: value
        for key, value in entries[0].to_dict().items()
        if key not in ("samples", "settings", "collections")
    }
    data["samples"] = {
        sample: {
            **({"settings": thaw(entry.settings)} if entry.settings else {}),
            **({"collections": dict(entry.collections)} if entry.collections else {}),
        }
        for entry in entries
        for sample in entry.samples
    }
    return data


# the sections of a problem that map names in an order it defines: candidates, samplers,
# records and reports follow it
_ORDERED = ("parameters", "samples", "evaluators")


def ordered(definition: Mapping[str, object]) -> dict[str, object]:
    """``definition`` (:meth:`ProblemSpec.to_dict` data) with each section whose order the problem
    defines (``parameters``, ``samples``) as a list of ``[name, value]`` pairs, so that comparing
    two, or a digest of one, sees that order too."""
    return {
        key: [[name, item] for name, item in value.items()]
        if key in _ORDERED and isinstance(value, Mapping)
        else value
        for key, value in definition.items()
    }


def same_problem(one: ProblemSpec, other: ProblemSpec) -> bool:
    """Whether ``one`` and ``other`` are one definition, to the letter: every part, names, titles
    and the evaluators' implementations included, in the order the problem gives (its
    parameters, samples and evaluators: :func:`ordered`), each value as JSON (``True``, ``1`` and
    ``1.0`` are three values). What a problem read twice must be to be the one a caller read."""
    return same_json(ordered(one.to_dict()), ordered(other.to_dict()))


_TITLED = ("parameters", "samples", "objectives", "constraints")


def _untitled(item: object) -> object:
    if isinstance(item, Mapping):
        return {key: value for key, value in item.items() if key != "title"}
    return item


def _written(geometry: object) -> object:
    """The ``geometry`` of a definition without what its author says of it: the compact file alone,
    or with what ``geometry.set`` would write. Only the words are left out: anything else that is
    not as :meth:`ProblemSpec.to_dict` writes it, as in a damaged record, stays, and differs."""
    if not isinstance(geometry, Mapping):
        return geometry
    found = {key: value for key, value in geometry.items() if key != "description"}
    if "changes" in found and "set" not in found:
        values = _merged(found["changes"])
        if values is None:
            return found
        del found["changes"]
        found["set"] = values
    alone = found.keys() == {"file"} and isinstance(found["file"], str)
    return found["file"] if alone else found


def _merged(changes: object) -> dict[str, str] | None:
    """What all of ``changes`` (``geometry.changes`` of a definition) write, ordered by reference;
    ``None`` if they are not as a problem writes them."""
    if not isinstance(changes, (list, tuple)) or not changes:
        return None
    values: dict[str, str] = {}
    for change in changes:
        if not isinstance(change, Mapping) or not change.keys() <= {"title", "description", "set"}:
            return None
        written = change.get("set")
        if not isinstance(written, Mapping) or not written or values.keys() & written.keys():
            return None
        values.update(written)
    if not all(isinstance(key, str) for key in values):
        return None
    return by_reference(values)


def essential(definition: Mapping[str, object]) -> dict[str, object]:
    """``definition`` (:meth:`ProblemSpec.to_dict` data) as two are compared: :func:`ordered`,
    without what only names or explains things for a reader, its ``name``, every ``title`` and what
    it says of the geometry (:func:`_written`), and without
    where the evaluators' classes are (``implementation``), which their identity covers. Two
    problems that differ only in those are one problem: a study goes on, and keeps its records."""
    found = ordered(definition)
    found.pop("name", None)
    if "geometry" in found:
        found["geometry"] = _written(found["geometry"])
    evaluators = found.get("evaluators")
    if isinstance(evaluators, list):  # ordered: [name, entry] pairs
        found["evaluators"] = [
            [pair[0], without_implementation(pair[1])] if isinstance(pair, list) else pair
            for pair in evaluators
        ]
    for key in _TITLED:
        value = found.get(key)
        if not isinstance(value, list):
            continue
        found[key] = [
            [entry[0], _untitled(entry[1])] if key in _ORDERED else _untitled(entry)
            for entry in value
        ]
    return found


def without_implementation(entry: object) -> object:
    """An evaluator of a definition without its ``implementation``: where its class is."""
    if isinstance(entry, Mapping):
        return {key: value for key, value in entry.items() if key != "implementation"}
    return entry


def pending(parameters: tuple[Parameter, ...], sample: str) -> dict[str, frozenset[str]]:
    """The options of each stage of ``sample`` that ``parameters`` set, by stage."""
    found: dict[str, set[str]] = {}
    for parameter in parameters:
        for destination in parameter.targets:
            if isinstance(destination, StageDestination) and sample in destination.samples:
                found.setdefault(destination.stage, set()).add(destination.option)
    return {stage: frozenset(options) for stage, options in found.items()}


@dataclass(frozen=True, slots=True)
class ResolvedProblem:
    """A problem as loaded from its file: its definition (``spec``), the file (``path``,
    absolute), the root of its workspace (``root``, :mod:`k4opt.workspace`), against which every
    relative path it names is read, the files it was composed of (``sources``,
    :func:`k4opt.yamlio.compose`), the geometry it starts from, discovered once (``source``,
    ``catalog``), and the attribute each geometry destination sets, in the order of
    :attr:`ProblemSpec.geometry_destinations` (``targets``)."""

    spec: ProblemSpec
    path: Path
    root: Path
    source: GeometrySource
    catalog: Catalog
    targets: tuple[GeometryParameter, ...]
    sources: tuple[Source, ...] = ()
    # the reference value of each parameter that has one, by name, in problem order: its
    # ``default``, or what the geometry holds for one whose default is the geometry's
    defaults: Mapping[str, str | bool | Number] = field(default_factory=lambda: FrozenMap({}))
    # why the geometry gives no reference value to a parameter whose default is the geometry's
    # (an expression, another unit, different values where it sets it), by name: said where that
    # default is needed, never before
    unsettled: Mapping[str, str] = field(default_factory=lambda: FrozenMap({}))
    # the attribute each value the problem writes itself is written to, in the order of
    # :attr:`ProblemSpec.geometry_values`
    set_targets: tuple[GeometryParameter, ...] = ()
