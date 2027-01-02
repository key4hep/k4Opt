"""Immutable models of the problem the engine evaluates candidates of.

A study's run builds its :class:`ProblemSpec` (:mod:`k4opt.run.spec`). :class:`ProblemSpec` and
its parts hold declarative data only: nothing here looks up an evaluator or metric or touches the
Key4hep stack. A problem with its geometry discovered and every geometry destination resolved is
a :class:`ResolvedProblem` (:func:`k4opt.execution.resolve.resolve`). Executor- and
evaluator-owned content (each stage's options, each evaluator's ``settings``) is stored as an
immutable copy, so neither the caller's data nor the object handed out by
:meth:`ProblemSpec.to_dict` aliases the stored state.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from k4opt.execution.errors import ProblemConfigError
from k4opt.execution.stages import executors
from k4opt.fields import Fields
from k4opt.frozen import FrozenMap, Json, thaw
from k4opt.frozen import freeze as _freeze_json
from k4opt.geometry import Catalog, GeometrySource
from k4opt.geometry import Parameter as GeometryParameter
from k4opt.xmlio import Edit

_fail = Fields(ProblemConfigError).fail

type Number = int | float

ParameterKind = Literal["continuous", "integer", "categorical"]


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
    executor that lets a parameter set it (:attr:`~k4opt.execution.stages.Executor.settable`)."""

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
    """The setting ``setting`` that a parameter sets of the binding ``evaluator``
    (:attr:`EvaluatorSpec.binding`); the implementation must declare it."""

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

    ``name`` identifies it in the problem: candidates, records and optimizers key its value by it.
    Its ``kind`` says what values it takes: any number (``continuous``), any integer (``integer``)
    or one of its ``choices`` (``categorical``: the values that exist, which also fix their type;
    for one that is ``open`` they are examples, and any value of their type may be given). Which
    values a study searches is the study's, never the problem's: every candidate gives each
    parameter its value. ``unit`` is the unit of its numbers. ``targets`` holds
    every destination its value is written into, at least one, grouped by kind in the order the
    problem gives them: attributes of the geometry (``<value>*<unit>``), options of a stage and
    values in its files (the value's text, :func:`k4opt.xmlio.xml_text`), settings of evaluators
    (``{value, unit}`` with a unit).
    """

    name: str
    kind: ParameterKind
    targets: tuple[Destination, ...]
    choices: tuple[str | bool | Number, ...] | None = None
    unit: str | None = None
    open: bool = False
    _members: frozenset[str | bool | Number] = field(
        init=False, repr=False, compare=False, default=frozenset()
    )  # the choices: a long list is asked for every value

    def __post_init__(self) -> None:
        object.__setattr__(self, "targets", tuple(self.targets))
        object.__setattr__(self, "_members", frozenset(self.choices or ()))

    def offers(self, value: str | bool | Number) -> bool:
        """Whether ``value``, of the kind of its choices, is one of them (1 and 1.0 are one), or
        may be another."""
        return self.open or value in self._members

    def to_dict(self) -> dict[str, object]:
        """Everything but the name, which keys it in the problem's ``parameters``; ``targets`` in
        one form of each target: a geometry reference, ``{option, samples}`` for a stage option and
        ``{file, xpath, samples}`` for a value in a file of a stage (its samples listed), the
        setting of an evaluator binding; a list where a kind has several."""
        data: dict[str, object] = {"type": self.kind}
        if self.choices is not None:
            data["choices"] = list(self.choices)
        if self.open:
            data["open"] = True
        if self.unit is not None:
            data["unit"] = self.unit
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


def _one(items: list[object]) -> object:
    """A list of targets of one kind as a problem writes it: the target alone if it is one."""
    return items[0] if len(items) == 1 else items


@dataclass(frozen=True, slots=True)
class EvaluatorSpec:
    """One binding of an evaluator implementation in a problem, with its settings.

    ``binding`` is its name in the problem (the key of its entry): tasks, records, run directories,
    parameter targets and metrics name it. ``implementation`` names the class that measures,
    ``FILE.py:Class`` (relative to the workspace root) or ``package.module:Class``, ``None`` if the
    caller gives it; it is never imported here. ``stage`` is the pipeline stage it reads
    (``None``: it reads none), found in the text of its class, to plan its tasks without running it.
    An evaluator that reads a stage measures each of its ``samples`` on its own, from the stage of
    that sample; one that reads none measures the candidate once, and has no samples.
    ``collections`` names the collection of that stage's file for each role the evaluator declares;
    ``settings`` is owned by that evaluator's contract. A combined evaluator reads no stage either,
    but ``roles``: the items each of its roles reads, by role, in the order the problem gives them.
    ``timeout`` is how many seconds each of its evaluations may take,
    its instance's creation included (``None``: the problem's ``timeout``, if any): one that takes
    longer is stopped, and fails.
    """

    binding: str
    settings: Mapping[str, Json] = field(default_factory=lambda: FrozenMap({}))
    stage: str | None = None
    collections: Mapping[str, str] = field(default_factory=lambda: FrozenMap({}))
    samples: tuple[str, ...] = ()
    roles: Mapping[str, tuple[Reference, ...]] = field(default_factory=lambda: FrozenMap({}))
    timeout: Number | None = None
    implementation: str | None = None

    def __post_init__(self) -> None:
        # Direct construction gets the same defensive copy as parsing does.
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
        """The entry as a problem writes it, but for its binding, which keys it."""
        data: dict[str, object] = {}
        if self.implementation is not None:
            data["implementation"] = self.implementation
        if self.stage is not None:
            data["stage"] = self.stage
        if self.samples:
            data["samples"] = list(self.samples)
        if self.collections:
            data["collections"] = dict(self.collections)
        if self.roles:
            data["inputs"] = {
                role: [item.to_dict() for item in items] for role, items in self.roles.items()
            }
        if self.settings:
            data["settings"] = thaw(self.settings)
        if self.timeout is not None:
            data["timeout"] = self.timeout
        return data


@dataclass(frozen=True, slots=True)
class Reference:
    """An item a role of a combined evaluator reads: the evaluation of ``sample`` by the binding
    ``evaluator``, or its evaluation of the candidate without one, or the ``stage`` of ``sample``
    (its file)."""

    sample: str | None = None
    evaluator: str | None = None
    stage: str | None = None

    def __post_init__(self) -> None:
        if (self.evaluator is None) == (self.stage is None):
            raise ProblemConfigError(
                "a reference names an evaluator or a stage, exactly one of them"
            )
        if self.stage is not None and self.sample is None:
            raise ProblemConfigError(f"a reference to the stage {self.stage} names its sample")

    @property
    def label(self) -> str:
        """``[sample/]evaluator`` or ``sample/stage``: the task it reads, as records name it."""
        return "/".join(part for part in (self.sample, self.evaluator or self.stage) if part)

    def to_dict(self) -> dict[str, object]:
        of = {} if self.sample is None else {"sample": self.sample}
        if self.evaluator is not None:
            return {**of, "evaluator": self.evaluator}
        return {**of, "stage": self.stage}


STAGE_KEYS = ("executor", "file", "events", "first_event", "seed", "timeout", "edits")
"""The keys of a stage that are k4opt's own, not options of its executor: an option of that name
would hide the stage's own value in its definition (:meth:`Stage.to_dict`), and so is no option."""


@dataclass(frozen=True, slots=True)
class Stage:
    """One stage of a sample: a pipeline stage, run by an ``executor`` or given as a ``file``.

    ``type`` says what the stage does (``generation``, ``simulation``); the entry is named after
    it. A stage that runs has its executor's ``options``: the particle gun's keys for ``gun``,
    ddsim options for ``ddsim``, the job's options and arguments for ``k4run``, the ``files`` that
    hold its events for ``files``. ``events`` (how many ddsim simulates, or are read),
    ``first_event`` (the event of a generation file, or of ``files``, it starts at, ``None`` for the
    first one) and ``seed`` (of ddsim's or the job's random numbers), and
    ``edits`` (what one candidate writes into the files of the directory such a stage runs a private
    copy of, :class:`~k4opt.xmlio.Edit`, in the order of the parameters' destinations), are only a
    candidate's stage's (:func:`~k4opt.execution.candidate.configure`, from a study's
    :class:`~k4opt.execution.statistics.Statistics`), never the problem's. A generation given as a
    ``file`` (a path; a relative one is read from the workspace root) is not run: the file
    is its output. Which executors and options are valid is checked with the study
    (:mod:`k4opt.plan`). ``timeout`` is how many seconds a stage that runs may take
    (``None``: the problem's ``timeout``, if any): one that takes longer is stopped, and fails."""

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
        if self.file is not None and "files" in executors(self.type):
            raise ProblemConfigError(f"{self.type}: events that exist already are its files")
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

    @property
    def is_source(self) -> bool:
        """Whether it is made from files alone (:attr:`~k4opt.execution.stages.Executor.source`)."""
        return self.executor is not None and executors(self.type)[self.executor].source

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
    name is a label that evaluators refer to the sample by; what its
    events are is said by its stages alone. ``properties`` are facts about the sample that its
    evaluators may read (a process, a cross section), any JSON: k4opt records and delivers them,
    and never reads them itself.
    """

    name: str
    stages: Mapping[str, Stage] = field(default_factory=lambda: FrozenMap({}))
    properties: Mapping[str, Json] = field(default_factory=lambda: FrozenMap({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "stages", FrozenMap(self.stages))
        properties = freeze(self.properties, f"samples.{self.name}.properties")
        assert isinstance(properties, Mapping)
        object.__setattr__(self, "properties", properties)

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {}
        if self.properties:
            data["properties"] = thaw(self.properties)
        return data | {name: stage.to_dict() for name, stage in self.stages.items()}


@dataclass(frozen=True, slots=True)
class MetricRef:
    """A metric of one evaluation: the identity of every value it measures.

    ``evaluator`` is the binding that measures it (:attr:`EvaluatorSpec.binding`) and ``sample``
    the sample it measures it on, ``None`` for a binding that measures the candidate; ``metric`` is
    the name the evaluator gives it. Two bindings, or one binding on two samples, may report the
    same metric, and their references differ.
    """

    evaluator: str
    metric: str
    sample: str | None = None

    def __post_init__(self) -> None:
        for part in (self.evaluator, self.metric, self.sample or ""):
            if "/" in part:  # two references would share a label
                raise ProblemConfigError(f"a metric reference: {part!r} must not contain '/'")

    @property
    def invocation(self) -> str:
        """``sample/evaluator``, or ``evaluator`` without a sample: the evaluation that measures
        it, as records name it."""
        return self.evaluator if self.sample is None else f"{self.sample}/{self.evaluator}"

    @property
    def label(self) -> str:
        """``sample/evaluator/metric``, such as ``gamma/calo.photon/ecal_barrel.fired_cells``, or
        ``evaluator/metric`` without a sample; records, exports and the optimizer name the value
        by it. No part holds a ``/``, so two references never share a label."""
        return f"{self.invocation}/{self.metric}"


@dataclass(frozen=True, slots=True)
class Criteria:
    """How an evaluation of a candidate is judged: the evaluators, by binding, that are
    ``required`` to succeed. An evaluation that none of them needs is a diagnostic, recorded but
    not deciding the status. A study's (:mod:`k4opt.run`), never the problem's."""

    required: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        """What a record holds of them."""
        return {"required": list(self.required)}


@dataclass(frozen=True, slots=True)
class ProblemSpec:
    """A problem the engine evaluates candidates of.

    A problem says what can be evaluated and how it is measured: its parameters (what values
    exist, where they go), its samples and their stages, and the evaluators that measure them.
    What to optimize (search domains, objectives, limits) is a study's, whose run builds the
    problem (:func:`k4opt.run.spec.problem_of`). Nothing here claims that an evaluator or metric
    is defined.
    """

    # the starting detector description: a compact file, relative to the k4geo tree
    geometry: str
    parameters: tuple[Parameter, ...]
    evaluators: tuple[EvaluatorSpec, ...]
    samples: Mapping[str, Sample] = field(default_factory=lambda: FrozenMap({}))
    name: str | None = None
    # seconds each stage that runs and each evaluation may take, unless it sets its own
    timeout: Number | None = None
    # the directory that ``geometry`` is relative to, if not $K4GEO (:class:`GeometrySource`)
    geometry_root: str | None = None
    # what the problem writes into the geometry for every candidate: the text of each attribute, by
    # reference, ordered by reference (the order it is given in means nothing). A DD4hep expression
    # is written as it is and evaluated by DD4hep, so it may follow the values the parameters set
    geometry_set: Mapping[str, str] = field(default_factory=lambda: FrozenMap({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "evaluators", tuple(self.evaluators))
        object.__setattr__(self, "samples", FrozenMap(self.samples))
        object.__setattr__(self, "geometry_set", FrozenMap(by_reference(self.geometry_set)))
        folded: dict[str, str] = {}  # run directories may be on a file system that folds case
        for name in self.bindings:
            if (other := folded.get(name.casefold())) is not None:
                raise _fail(
                    f"evaluators.{name}",
                    f"must differ from {other!r} in more than case, which run directories may not "
                    "tell apart",
                )
            folded[name.casefold()] = name
        for sample in self.samples.values():
            for stage in sample.stages.values():
                if stage.events is not None or stage.seed is not None or stage.edits:
                    raise ProblemConfigError(
                        f"samples.{sample.name}.{stage.type}: events, seed and edits are a "
                        "candidate's stage's, made with a study's statistics, never a problem's"
                    )

    @property
    def bindings(self) -> tuple[str, ...]:
        """The names of the evaluator bindings, in problem order."""
        return tuple(entry.binding for entry in self.evaluators)

    @property
    def destinations(self) -> tuple[tuple[Parameter, Destination], ...]:
        """Every destination of every parameter, with its parameter, in problem order."""
        return tuple((p, d) for p in self.parameters for d in p.targets)

    @property
    def geometry_destinations(self) -> tuple[tuple[Parameter, GeometryDestination], ...]:
        """The destinations in the geometry, with their parameters, in problem order: one
        attribute each, and one override each per candidate."""
        return tuple((p, d) for p, d in self.destinations if isinstance(d, GeometryDestination))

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

        Every sample holds each of its stages in full, with its executor; every evaluator that
        reads a stage lists its samples. Records hold it as the definition of their problem.
        """
        data: dict[str, object] = {}
        if self.name is not None:
            data["name"] = self.name
        if self.timeout is not None:
            data["timeout"] = self.timeout
        geometry: dict[str, object] = {"file": self.geometry}
        if self.geometry_root is not None:
            geometry["root"] = self.geometry_root
        if self.geometry_set:
            geometry["set"] = dict(self.geometry_set)
        data["geometry"] = geometry if len(geometry) > 1 else self.geometry
        data["parameters"] = {parameter.name: parameter.to_dict() for parameter in self.parameters}
        if self.samples:
            data["samples"] = {name: sample.to_dict() for name, sample in self.samples.items()}
        data["evaluators"] = {entry.binding: entry.to_dict() for entry in self.evaluators}
        return data


def untimed(definition: Mapping[str, object]) -> dict[str, object]:
    """``definition`` without the ``timeout`` of the problem, of its stages and of its evaluators:
    how long each may take changes nothing that it makes."""
    found = {key: value for key, value in definition.items() if key != "timeout"}
    samples, evaluators = found.get("samples"), found.get("evaluators")
    if isinstance(samples, Mapping):  # its stages, beside its title and properties
        found["samples"] = {
            name: {
                key: item if key in ("title", "properties") else _untimed(item)
                for key, item in sample.items()
            }
            if isinstance(sample, Mapping)
            else sample
            for name, sample in samples.items()
        }
    if isinstance(evaluators, Mapping):
        found["evaluators"] = {name: _untimed(entry) for name, entry in evaluators.items()}
    return found


def _untimed(entry: object) -> object:
    if isinstance(entry, Mapping):
        return {key: value for key, value in entry.items() if key != "timeout"}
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
    """A problem with its geometry resolved (:func:`k4opt.execution.resolve.resolve`): its
    definition (``spec``), the root of its workspace (``root``, :mod:`k4opt.workspace`), against
    which every relative path it names is read, the geometry it starts from, discovered once
    (``source``, ``catalog``), and the attribute each geometry destination sets, in the order of
    :attr:`ProblemSpec.geometry_destinations` (``targets``)."""

    spec: ProblemSpec
    root: Path
    source: GeometrySource
    catalog: Catalog
    targets: tuple[GeometryParameter, ...]
    # the attribute each value the problem writes itself is written to, in the order of
    # :attr:`ProblemSpec.geometry_set`
    set_targets: tuple[GeometryParameter, ...] = ()
