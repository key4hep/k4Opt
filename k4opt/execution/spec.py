"""Immutable models of the problem the engine evaluates candidates of.

A study's run builds its :class:`ProblemSpec` of the checked study (:mod:`k4opt.run.spec`); no
one writes it by hand, and no file holds it. :class:`ProblemSpec` and
its parts hold declarative data only: nothing here looks up a measurement or metric or touches the
Key4hep stack. A problem with its geometry discovered and every geometry destination resolved is
a :class:`ResolvedProblem` (:func:`k4opt.execution.resolve.resolve`). Executor- and
measurement-owned content (each stage's options, each measurement's ``settings``) is stored as an
immutable copy, so neither the caller's data nor the object handed out by
:meth:`ProblemSpec.to_dict` aliases the stored state.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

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
    a ddsim option (``physics.rangecut``) or an argument of a reconstruction job."""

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
    """The setting ``setting`` that a parameter sets of the binding ``measurement``
    (:attr:`MeasurementSpec.binding`); the implementation must declare it."""

    measurement: str
    setting: str

    @property
    def label(self) -> str:
        """``measurement readout: cell_size``: the destination, for a person."""
        return f"measurement {self.measurement}: {self.setting}"


type Destination = GeometryDestination | StageDestination | FileDestination | SettingDestination
"""Where a parameter's value goes: an attribute of the geometry, an option of a stage of some
samples, a value in a file of such a stage or a setting of a measurement binding."""


@dataclass(frozen=True, slots=True)
class Parameter:
    """A quantity of the scientific system that a candidate gives a value, and where it goes.

    ``name`` identifies it in the problem: candidates, records and optimizers key its value by it.
    It takes any value a candidate gives it (a text, a boolean or a number): which values a study
    searches, and in which unit, is the study's (:mod:`k4opt.plan`), never the problem's.
    ``targets`` holds every destination its value is written into, at least one, grouped by kind in
    the order the problem gives them: attributes of the geometry (the value's text), options of a
    stage and values in its files (the value's text, :func:`k4opt.xmlio.xml_text`), settings of
    measurements (the value itself).
    """

    name: str
    targets: tuple[Destination, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "targets", tuple(self.targets))

    def to_dict(self) -> dict[str, object]:
        """Everything but the name, which keys it in the problem's ``parameters``; ``targets`` in
        one form of each target: a geometry reference, ``{option, samples}`` for a stage option and
        ``{file, xpath, samples}`` for a value in a file of a stage (its samples listed), the
        setting of a measurement binding; a list where a kind has several."""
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
                grouped.setdefault("measurements", [])
                settings.setdefault(destination.measurement, []).append(destination.setting)
        return {
            "targets": {
                kind: {binding: _one(items) for binding, items in settings.items()}
                if kind == "measurements"
                else _one(items)
                for kind, items in grouped.items()
            }
        }


def _one(items: list[object]) -> object:
    """A list of targets of one kind as a problem writes it: the target alone if it is one."""
    return items[0] if len(items) == 1 else items


@dataclass(frozen=True, slots=True)
class MeasurementSpec:
    """One binding of a measurement implementation in a problem, with its settings.

    ``binding`` is its name in the problem (the key of its entry): tasks, records, run directories,
    parameter targets and metrics name it. ``implementation`` names the class that measures,
    ``FILE.py:Class`` (relative to the workspace root) or ``package.module:Class``, ``None`` if the
    caller gives it; it is never imported here. It measures the candidate once: ``roles`` holds the
    items each of its roles reads, by role, in the order the problem gives them (the file of a stage
    of a sample, or another measurement). ``settings`` is owned by that measurement's contract.
    ``timeout`` is how many seconds it may take on a candidate, its instance's creation included
    (``None``: no limit): one that takes longer is stopped, and fails.
    """

    binding: str
    settings: Mapping[str, Json] = field(default_factory=lambda: FrozenMap({}))
    roles: Mapping[str, tuple[Reference, ...]] = field(default_factory=lambda: FrozenMap({}))
    timeout: Number | None = None
    implementation: str | None = None

    def __post_init__(self) -> None:
        # Direct construction gets the same defensive copy as parsing does.
        settings = freeze(self.settings, "settings")
        assert isinstance(settings, Mapping)
        object.__setattr__(self, "settings", settings)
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
    """An item a role of a measurement reads: the measurement of the candidate by the binding
    ``measurement``, or the ``stage`` of ``sample`` (its file)."""

    sample: str | None = None
    measurement: str | None = None
    stage: str | None = None

    def __post_init__(self) -> None:
        if (self.measurement is None) == (self.stage is None):
            raise ProblemConfigError(
                "a reference names a measurement or a stage, exactly one of them"
            )
        if (self.stage is None) != (self.sample is None):
            raise ProblemConfigError(
                "a reference names a sample with its stage, and none with a measurement"
            )

    @property
    def label(self) -> str:
        """``measurement`` or ``sample/stage``: the task it reads, as records name it."""
        return self.measurement or f"{self.sample}/{self.stage}"

    def to_dict(self) -> dict[str, object]:
        if self.measurement is not None:
            return {"measurement": self.measurement}
        return {"sample": self.sample, "stage": self.stage}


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
    (``None``: no limit): one that takes longer is stopped, and fails."""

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
    name is a label that measurements refer to the sample by; what its events are is said by its
    stages alone.
    """

    name: str
    stages: Mapping[str, Stage] = field(default_factory=lambda: FrozenMap({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "stages", FrozenMap(self.stages))

    def to_dict(self) -> dict[str, object]:
        return {name: stage.to_dict() for name, stage in self.stages.items()}


@dataclass(frozen=True, slots=True)
class Criteria:
    """How an evaluation of a candidate is judged: the measurements, by binding, that are
    ``required`` to succeed. A measurement that none of them needs is a diagnostic, recorded but
    not deciding the status. A study's (:mod:`k4opt.run`), never the problem's."""

    required: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        """What a record holds of them."""
        return {"required": list(self.required)}


@dataclass(frozen=True, slots=True)
class ProblemSpec:
    """A problem the engine evaluates candidates of.

    A problem says what can be evaluated and how it is measured: its parameters (what values
    exist, where they go), its samples and their stages, and the measurements that measure them.
    What to optimize (search domains, objectives, limits) is a study's, whose run builds the
    problem (:func:`k4opt.run.spec.problem_of`). Nothing here claims that a measurement or metric
    is defined.
    """

    # the starting detector description: a compact file, relative to the k4geo tree
    geometry: str
    parameters: tuple[Parameter, ...]
    measurements: tuple[MeasurementSpec, ...]
    samples: Mapping[str, Sample] = field(default_factory=lambda: FrozenMap({}))
    name: str | None = None
    # the directory that ``geometry`` is relative to, if not $K4GEO (:class:`GeometrySource`)
    geometry_root: str | None = None
    # what the problem writes into the geometry for every candidate: the text of each attribute, by
    # reference, ordered by reference (the order it is given in means nothing). A DD4hep expression
    # is written as it is and evaluated by DD4hep, so it may follow the values the parameters set
    geometry_set: Mapping[str, str] = field(default_factory=lambda: FrozenMap({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "measurements", tuple(self.measurements))
        object.__setattr__(self, "samples", FrozenMap(self.samples))
        object.__setattr__(self, "geometry_set", FrozenMap(by_reference(self.geometry_set)))
        folded: dict[str, str] = {}  # run directories may be on a file system that folds case
        for name in self.bindings:
            if (other := folded.get(name.casefold())) is not None:
                raise _fail(
                    f"measurements.{name}",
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
        """The names of the measurement bindings, in problem order."""
        return tuple(entry.binding for entry in self.measurements)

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

        Every sample holds each of its stages in full, with its executor. Records hold it as the
        definition of their problem.
        """
        data: dict[str, object] = {}
        if self.name is not None:
            data["name"] = self.name
        geometry: dict[str, object] = {"file": self.geometry}
        if self.geometry_root is not None:
            geometry["root"] = self.geometry_root
        if self.geometry_set:
            geometry["set"] = dict(self.geometry_set)
        data["geometry"] = geometry if len(geometry) > 1 else self.geometry
        data["parameters"] = {parameter.name: parameter.to_dict() for parameter in self.parameters}
        if self.samples:
            data["samples"] = {name: sample.to_dict() for name, sample in self.samples.items()}
        data["measurements"] = {entry.binding: entry.to_dict() for entry in self.measurements}
        return data


def untimed(definition: Mapping[str, object]) -> dict[str, object]:
    """``definition`` without the ``timeout`` of the problem, of its stages and of its measurements:
    how long each may take changes nothing that it makes."""
    found = {key: value for key, value in definition.items() if key != "timeout"}
    samples, measurements = found.get("samples"), found.get("measurements")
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
    if isinstance(measurements, Mapping):
        found["measurements"] = {name: _untimed(entry) for name, entry in measurements.items()}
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
