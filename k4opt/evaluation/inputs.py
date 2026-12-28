"""The inputs of an evaluator: attributes of its class that say what it reads.

::

    class Hits(Evaluator):
        events = Events("simulation", hits="SimCalorimeterHit")

        def evaluate(self):
            for event in self.events:  # one event at a time, event.hits its hits
                ...

* :class:`Events`: the events of a sample, from the file of a stage. An evaluator whose only such
  input it is measures each sample on its own. With ``many=True``, or beside other inputs, the
  problem names the samples under ``inputs:``, and the evaluator measures the candidate.
* :class:`Results`: what another evaluator measured, which the problem names under ``inputs:``.
* :class:`Geometry`: the candidate's compact file.

On an instance, an input is what it reads: a :class:`Sample`, an :class:`Evaluation`, a tuple of
these with ``many=True``, or a path. ``check()`` runs before anything is made, so it has their
names, numbers of events, seeds and properties, but neither files nor values (:func:`give`).
"""

from __future__ import annotations

import keyword
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, cast, overload

from k4opt.evaluation.edm4hep import Event, read_events
from k4opt.evaluation.errors import (
    EvaluationContractError,
    EvaluationFailed,
    FileUnread,
    ReaderUnavailable,
)
from k4opt.evaluation.models import (
    EvaluationRequest,
    Measurement,
    RoleInput,
    check_output_name,
)
from k4opt.frozen import FrozenMap, Json


def check_about(what: str, about: object) -> None:
    """Raise :class:`EvaluationContractError` unless ``about``, what ``what`` is in words, is text
    or not given (``None``)."""
    if about is not None and (not isinstance(about, str) or not about.strip()):
        raise EvaluationContractError(f"{what}: about must be a text, got {about!r}")


_ELEMENT = r"[A-Za-z_]\w*(?:::[A-Za-z_]\w*)?"
_TYPE = re.compile(_ELEMENT)
# EDM4hep's associations: podio::Link<From, To> (ReconstructedParticle to MCParticle, say)
_LINK = re.compile(rf"(?:podio::)?Link<\s*(?P<a>{_ELEMENT})\s*,\s*(?P<b>{_ELEMENT})\s*>")


def _podio(element: str) -> str:
    return element if "::" in element else f"edm4hep::{element}"


@dataclass(frozen=True, slots=True)
class Collection:
    """An EDM4hep collection an evaluator reads of the events of a sample.

    ``type`` is the type of its elements, ``"SimCalorimeterHit"`` (the ``edm4hep::`` prefix is
    implied), or a link between two of them, ``"Link<ReconstructedParticle,MCParticle>"``
    (podio's ``podio::Link<edm4hep::ReconstructedParticle,edm4hep::MCParticle>``), whose
    elements relate one of each (``getFrom()``, ``getTo()``, ``getWeight()``). The problem names
    the collection under ``collections:``, unless ``default`` names it
    (``"MCParticles"``); the problem may still name another. ``about`` says what it is, for the
    one who has to name it: ``"Hits of the calorimeter"``.
    """

    type: str
    default: str | None = None
    about: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.type, str) or not (
            _TYPE.fullmatch(self.type) or _LINK.fullmatch(self.type)
        ):
            raise EvaluationContractError(
                f"Collection: type must be an EDM4hep type such as 'SimCalorimeterHit', or a "
                f"link such as 'Link<ReconstructedParticle,MCParticle>', got {self.type!r}"
            )
        if self.default is not None and (not isinstance(self.default, str) or not self.default):
            raise EvaluationContractError(
                f"Collection: default must be a collection name, got {self.default!r}"
            )
        check_about("Collection", self.about)

    @property
    def podio_type(self) -> str:
        """``type`` as podio names it, ``edm4hep::SimCalorimeterHit``,
        ``podio::Link<edm4hep::ReconstructedParticle,edm4hep::MCParticle>``."""
        link = _LINK.fullmatch(self.type)
        if link is not None:
            return f"podio::Link<{_podio(link['a'])},{_podio(link['b'])}>"
        return _podio(self.type)


@dataclass(frozen=True, slots=True)
class Role:
    """What the problem must give an input of an evaluator that measures the candidate, as a record
    holds it: what each item given must provide.

    An item is an evaluation, which measures ``metrics`` (each with its unit) and makes
    ``artifacts``, or with a ``stage`` the file of that stage of a sample. An input takes one item,
    or with ``many`` one or more.
    """

    many: bool = False
    metrics: Mapping[str, str] = field(default_factory=lambda: FrozenMap({}))
    artifacts: tuple[str, ...] = ()
    stage: str | None = None
    # not of the contract a record holds and is checked against
    about: str | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        check_about("input", self.about)
        if not isinstance(self.many, bool):
            raise EvaluationContractError(f"many must be True or False, got {self.many!r}")
        if not isinstance(self.metrics, Mapping):
            raise EvaluationContractError(
                "metrics must say the unit each is read in, such as {'resolution': '%'}, got "
                f"{self.metrics!r}"
            )
        for name, unit in self.metrics.items():
            check_output_name(name, "metrics:")
            if not isinstance(unit, str) or not unit.strip():
                raise EvaluationContractError(f"metrics.{name}: unit must be a text, got {unit!r}")
        if not isinstance(self.artifacts, (list, tuple)):
            raise EvaluationContractError(
                f"artifacts must be a list of names, got {self.artifacts!r}"
            )
        for name in self.artifacts:
            check_output_name(name, "artifacts:")
        if len(set(self.artifacts)) != len(self.artifacts):
            raise EvaluationContractError(f"artifacts {list(self.artifacts)} name one twice")
        if self.stage is not None:
            if not isinstance(self.stage, str) or not self.stage.strip():
                raise EvaluationContractError(
                    f"stage must name a pipeline stage, got {self.stage!r}"
                )
            if self.metrics or self.artifacts:
                raise EvaluationContractError(
                    "what reads a stage's file reads no metrics or artifacts"
                )
        object.__setattr__(self, "metrics", FrozenMap(dict(self.metrics)))
        object.__setattr__(self, "artifacts", tuple(self.artifacts))


def is_name(role: object) -> bool:
    """Whether an input or a collection can be called ``role``."""
    return (
        isinstance(role, str)
        and role.isidentifier()
        and not keyword.iskeyword(role)
        and not role.startswith("_")
    )


class Input[R]:
    """An input of an evaluator class; on an instance, what it reads."""

    name = ""
    about: str | None = None

    def __set_name__(self, owner: type, name: str) -> None:
        if self.name not in ("", name):  # it would read what the problem gives the last one
            raise EvaluationContractError(
                f"{owner.__qualname__}.{name} is the same object as the input {self.name}: write "
                f"{type(self).__name__}(...) again for each input"
            )
        self.name = name

    @overload
    def __get__(self, instance: None, owner: type) -> Input[R]: ...
    @overload
    def __get__(self, instance: object, owner: type) -> R: ...
    def __get__(self, instance: object | None, owner: type) -> Any:
        return self if instance is None else self.read(given(instance, self.name))

    def read(self, given: Given) -> R:
        """What the input is for an instance that was ``given`` this."""
        raise NotImplementedError


class Events[R](Input[R]):
    """The events of a sample, from the file of the pipeline ``stage`` (``"simulation"``).

    ``collections`` are the EDM4hep collections to read, each by the name an event has it under:
    its type, ``hits="SimCalorimeterHit"``, or a :class:`Collection` with more to say. The problem
    names the collection each one is in this detector. With ``many=True`` the input reads one or
    more samples, and is a tuple of them.
    """

    @overload
    def __init__(
        self: Events[Sample],
        stage: str,
        *,
        many: Literal[False] = False,
        about: str | None = None,
        **collections: str | Collection,
    ) -> None: ...
    @overload
    def __init__(
        self: Events[tuple[Sample, ...]],
        stage: str,
        *,
        many: Literal[True],
        about: str | None = None,
        **collections: str | Collection,
    ) -> None: ...
    def __init__(
        self,
        stage: str,
        *,
        many: bool = False,
        about: str | None = None,
        **collections: str | Collection,
    ) -> None:
        self.role = Role(many, stage=stage, about=about)
        self.stage, self.many, self.about = stage, many, about
        self.collections: Mapping[str, Collection] = FrozenMap(
            {
                name: each if isinstance(each, Collection) else Collection(each)
                for name, each in collections.items()
            }
        )
        for name in self.collections:
            if not is_name(name):
                raise EvaluationContractError(
                    f"Events: {name!r} cannot be the name of a collection"
                )

    def read(self, given: Given) -> R:
        request = given.request
        if self.name in given.roles:
            found = tuple(
                Sample(
                    item,
                    self,
                    _named(self.collections, request.collections),
                    given.running,
                    events=given.events.get(self.name, {}).get(item.sample or ""),
                )
                for item in given.roles[self.name]
            )
            return cast(R, found if self.many else found[0])
        path = request.inputs.get(self.stage)
        item = RoleInput(
            given.sample or "sample",
            stage=self.stage,
            events=request.events,
            seed=request.seed,
            properties=request.properties,
        )
        names = _named(self.collections, request.collections)
        return cast(R, Sample(item, self, names, given.running, path))


class Results[R](Input[R]):
    """What another evaluator measured: its ``metrics``, each with the unit this evaluator reads
    it in, and its ``artifacts``. With ``many=True`` the input reads one or more evaluations, and
    is a tuple of them."""

    @overload
    def __init__(
        self: Results[Evaluation],
        *,
        metrics: Mapping[str, str] = ...,
        artifacts: tuple[str, ...] = ...,
        many: Literal[False] = False,
        about: str | None = None,
    ) -> None: ...
    @overload
    def __init__(
        self: Results[tuple[Evaluation, ...]],
        *,
        metrics: Mapping[str, str] = ...,
        artifacts: tuple[str, ...] = ...,
        many: Literal[True],
        about: str | None = None,
    ) -> None: ...
    def __init__(
        self,
        *,
        metrics: Mapping[str, str] = FrozenMap({}),
        artifacts: tuple[str, ...] = (),
        many: bool = False,
        about: str | None = None,
    ) -> None:
        self.role = Role(many, metrics, artifacts, about=about)
        self.many, self.about = many, about

    def read(self, given: Given) -> R:
        found = tuple(Evaluation(i, self.role, given.running) for i in given.roles[self.name])
        return cast(R, found if self.many else found[0])


class Geometry(Input[Path]):
    """The candidate's compact file, as a path."""

    def __init__(self, *, about: str | None = None) -> None:
        check_about("Geometry", about)
        self.about = about

    def read(self, given: Given) -> Path:
        _only_running(given.running, f"self.{self.name}")
        try:
            return given.request.inputs["geometry"]
        except KeyError:
            raise EvaluationContractError(f"{self.name}: there is no geometry") from None


def _named(declared: Mapping[str, Collection], names: Mapping[str, str]) -> dict[str, str]:
    """The collection each of ``declared`` is in this detector."""
    return {name: names[name] for name in declared if name in names}


def _only_running(running: bool, what: str) -> None:
    if not running:
        raise EvaluationContractError(f"{what} exists only in evaluate()")


class Sample:
    """The events of one sample, which an :class:`Events` input reads: iterating over it gives each
    event, with the declared collections as attributes (``event.hits``), all of that one event."""

    def __init__(
        self,
        item: RoleInput,
        read: Events[Any],
        collections: Mapping[str, str],
        running: bool = True,
        path: Path | None = None,
        events: Sequence[Event] | None = None,
    ) -> None:
        self._item, self._read, self._running, self._path = item, read, running, path
        self._events = events
        self.collections: Mapping[str, str] = FrozenMap(dict(collections))
        """The collection the problem names for each declared one."""

    @property
    def name(self) -> str:
        """The sample's name in the problem."""
        return self._item.sample or ""

    @property
    def path(self) -> Path:
        """The file of the events."""
        _only_running(self._running, f"the file of {self.name}")
        if self._path is not None:
            return self._path
        if self._events is not None:
            raise EvaluationContractError(f"{self.name} is a list of events and no file")
        try:
            return self._item.artifacts[self._read.stage].path
        except KeyError:
            raise EvaluationContractError(
                f"{self._item.label}: its {self._read.stage} file is missing"
            ) from None

    @property
    def count(self) -> int | None:
        """How many events the study asks for; ``None`` if the problem gives the file."""
        return self._item.events

    @property
    def seed(self) -> int | None:
        """The seed the events were made with; ``None`` if the problem gives the file."""
        return self._item.seed

    @property
    def properties(self) -> Mapping[str, Json]:
        """The ``properties`` the problem gives the sample, such as a cross section."""
        return self._item.properties

    def __iter__(self) -> Iterator[Event]:
        declared = self._read.collections
        if not declared:
            raise EvaluationContractError(
                f"{self._read.name} declares no collections to read: name them, such as "
                f'Events("{self._read.stage}", hits="SimCalorimeterHit"), or read its .path'
            )
        if self._events is not None:
            _only_running(self._running, f"the events of {self.name}")
            return iter(self._events)
        wanted = {
            name: (self.collections[name], collection.podio_type)
            for name, collection in declared.items()
        }
        return _labelled(read_events(self.path, wanted), self._item.label)

    def __repr__(self) -> str:
        return f"<sample {self._item.label}>"


def _labelled(events: Iterator[Event], label: str) -> Iterator[Event]:
    """``events`` of the input ``label``, which an error of reading them names: the files of all
    samples have the same name."""
    try:
        yield from events
    except ReaderUnavailable:  # says nothing about this file
        raise
    except FileUnread as exc:
        # from its cause: whether the filesystem failed the reader is told by that
        raise FileUnread(f"{label}: {exc}", exc.path) from exc.__cause__
    except EvaluationFailed as exc:
        raise EvaluationFailed(f"{label}: {exc}") from exc


class Evaluation:
    """What another evaluator measured, which a :class:`Results` input reads:
    ``evaluation["resolution"]`` is a declared metric, with its ``value``, ``uncertainty`` and
    ``unit``."""

    def __init__(self, item: RoleInput, read: Role, running: bool = True) -> None:
        self._item, self._read, self._running = item, read, running

    @property
    def evaluator(self) -> str:
        """The evaluator's name in the problem."""
        return self._item.binding or ""

    @property
    def sample(self) -> str | None:
        """The sample it measured; ``None`` if it measured the candidate."""
        return self._item.sample

    @property
    def label(self) -> str:
        """``sample/evaluator``, or the evaluator alone: what a message calls it."""
        return self._item.label

    @property
    def count(self) -> int | None:
        """How many events the study asks for of the sample."""
        return self._item.events

    @property
    def seed(self) -> int | None:
        """The seed the sample was made with."""
        return self._item.seed

    @property
    def properties(self) -> Mapping[str, Json]:
        """The ``properties`` the problem gives the sample, such as a cross section."""
        return self._item.properties

    @property
    def settings(self) -> Mapping[str, Json]:
        """The settings it measured with."""
        _only_running(self._running, f"the settings of {self.label}")
        return self._item.settings

    @property
    def artifacts(self) -> Mapping[str, Path]:
        """The path of each declared artifact."""
        _only_running(self._running, f"the artifacts of {self.label}")
        return FrozenMap({name: self._item.artifacts[name].path for name in self._read.artifacts})

    def __getitem__(self, metric: str) -> Measurement:
        _only_running(self._running, f"the metrics of {self.label}")
        if metric not in self._read.metrics:
            declared = ", ".join(self._read.metrics) or "none"
            raise EvaluationContractError(
                f"{self.label}: {metric!r} is not among the metrics this input declares "
                f"({declared}); add it to Results(metrics={{...}})"
            )
        return self._item.measurement(metric)

    def __repr__(self) -> str:
        return f"<evaluation {self.label}>"


@dataclass(frozen=True, slots=True)
class Given:
    """What k4opt gives an instance beside its settings: the ``request`` of its evaluation, of
    ``sample`` if it measures one, whether it is ``running`` (in ``evaluate()``) or only checked,
    and ``events`` that stand in for a file, by input and sample."""

    request: EvaluationRequest
    sample: str | None = None
    running: bool = True
    events: Mapping[str, Mapping[str, Sequence[Event]]] = field(
        default_factory=lambda: FrozenMap({})
    )

    @property
    def roles(self) -> Mapping[str, tuple[RoleInput, ...]]:
        return self.request.roles


_GIVEN = "_k4opt_given"


def give(evaluator: object, what: Given) -> None:
    """Give ``evaluator``, a new instance, its inputs, seed and directory."""
    vars(evaluator)[_GIVEN] = what


def given(evaluator: object, name: str, running: bool = False) -> Given:
    """What k4opt gave the instance ``evaluator``, for its attribute ``name``, which with
    ``running`` exists only in ``evaluate()``."""
    found: Given | None = vars(evaluator).get(_GIVEN)
    if found is None:
        raise EvaluationContractError(
            f"self.{name} does not exist in extra_metrics(), which runs before any candidate"
        )
    if running:
        _only_running(found.running, f"self.{name}")
    return found
