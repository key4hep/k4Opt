"""What an evaluation of a candidate is asked and returns, as the engine checks and records it.

The engine gives a measurement an :class:`EvaluationRequest` and makes one
:class:`EvaluationResult` of what it returned, with named artifacts; an :class:`EvaluationRecord`
pairs them with what the framework observed. A :class:`Declaration` is what an implementation
declares, in the plain form a record keeps. The models check what the contract promises (nonblank
names, artifacts named as references name them) and nothing about scientific meaning, files on
disk or the search domain. Nested caller-owned data is copied on construction.
"""

from __future__ import annotations

import keyword
import math
import numbers
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from k4opt.errors import EvaluationContractError
from k4opt.frozen import FrozenMap, Json, freeze

type Scalar = bool | int | float | str
"""A parameter value of a candidate."""

OUTPUT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
"""What a metric or an artifact may be named: each is part of a reference, ``<task>/<metric>`` or
``<task>#<artifact>``."""

_SHA256 = re.compile(r"[0-9a-f]{64}")


class Status(StrEnum):
    """How an evaluation ended; the values are the strings written to ``summary.json``.

    ``blocked`` is the framework's alone: an evaluator that was not called because something it
    reads did not succeed (its stage failed). An evaluator never returns it.
    """

    VALID = "valid"
    INVALID = "invalid"
    FAILED = "failed"
    BLOCKED = "blocked"


def _name(value: object, what: str) -> str:
    """Return ``value`` unchanged if it is a nonblank string, else raise."""
    if not isinstance(value, str):
        raise EvaluationContractError(f"{what} must be a string, got {type(value).__name__}")
    if not value.strip():
        raise EvaluationContractError(f"{what} must not be blank")
    return value


def check_output_name(value: object, what: str) -> str:
    """``value`` if a metric or an artifact may be named so (:data:`OUTPUT_NAME`); raises
    :class:`EvaluationContractError` otherwise."""
    if not isinstance(value, str) or not OUTPUT_NAME.fullmatch(value):
        raise EvaluationContractError(
            f"{what} {value!r} must start with a letter or digit and hold only letters, digits, "
            "'.', '_' and '-'"
        )
    return value


def finite(value: object, what: str) -> int | float:
    """Return ``value`` as a finite ``int`` or ``float``; booleans are not numbers.

    Any other real number (``numpy.int64``, ``numpy.float32``) becomes the Python number it
    stands for, so values computed with numpy need no conversion.
    """
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise EvaluationContractError(f"{what} must be a number, got {value!r}")
    number = int(value) if isinstance(value, numbers.Integral) else float(value)
    if isinstance(number, float) and not math.isfinite(number):
        raise EvaluationContractError(f"{what} must be finite, got {value!r}")
    return number


def _paths(value: Mapping[str, Path], what: str) -> FrozenMap[str, Path]:
    if not isinstance(value, Mapping):
        raise EvaluationContractError(f"{what} must be a mapping of names to paths")
    for name, path in value.items():
        _name(name, f"{what} name")
        if not isinstance(path, Path):
            raise EvaluationContractError(
                f"{what}[{name!r}] must be a pathlib.Path, got {type(path).__name__}"
            )
    return FrozenMap(value)


def _artifacts(value: Mapping[str, Path]) -> FrozenMap[str, Path]:
    artifacts = _paths(value, "artifacts")
    for name in artifacts:
        check_output_name(name, "artifacts: name")
    return artifacts


def _json_mapping(value: Mapping[str, Json], what: str) -> FrozenMap[str, Json]:
    if not isinstance(value, Mapping):
        raise EvaluationContractError(f"{what} must be a mapping")
    frozen = freeze(value, what, EvaluationContractError)
    assert isinstance(frozen, FrozenMap)
    return frozen


@dataclass(frozen=True, slots=True)
class EvaluationRequest:
    """Everything an evaluation of one candidate is given, as k4opt sends and records it.

    ``settings`` are those of its entry in ``evaluators``, with what the candidate's parameters set
    in it: an evaluator reads a candidate only through its settings, so what it measures depends on
    no parameter's name. ``inputs`` are prepared files, by the task that made each (``geometry``).
    ``workdir`` is where it may write. ``roles`` holds what each of its inputs reads, by the
    input's name. ``data`` holds the files that ``settings`` names, by the setting, as absolute
    paths: the session identified each by content when it opened and stops if one changes.
    """

    settings: Mapping[str, Json] = field(default_factory=lambda: FrozenMap({}))
    inputs: Mapping[str, Path] = field(default_factory=lambda: FrozenMap({}))
    workdir: Path | None = None
    roles: Mapping[str, tuple[RoleInput, ...]] = field(default_factory=lambda: FrozenMap({}))
    data: Mapping[str, Path] = field(default_factory=lambda: FrozenMap({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "settings", _json_mapping(self.settings, "settings"))
        object.__setattr__(self, "inputs", _paths(self.inputs, "inputs"))
        if self.workdir is not None and not isinstance(self.workdir, Path):
            raise EvaluationContractError("workdir must be a pathlib.Path")
        if not isinstance(self.roles, Mapping):
            raise EvaluationContractError("roles must be a mapping of role to inputs")
        roles = {}
        for role, items in self.roles.items():
            _name(role, "roles name")
            if not isinstance(items, tuple) or not all(isinstance(i, RoleInput) for i in items):
                raise EvaluationContractError(f"roles[{role!r}] must be a tuple of RoleInput")
            roles[role] = items
        object.__setattr__(self, "roles", FrozenMap(roles))
        object.__setattr__(self, "data", _paths(self.data, "data"))


@dataclass(frozen=True, slots=True)
class EvaluationResult:
    """The result of one evaluation, as k4opt checks and records it, made from what the
    measurement returned or raised (:func:`~k4opt.execution._measure.measure`).

    Build one with :meth:`valid`, :meth:`invalid` or :meth:`failed`. ``status`` separates
    three outcomes that are never collapsed into a number: ``valid`` (the evaluation ran and
    its result is scientifically usable), ``invalid`` (it ran, but the result is not usable, for
    example the evaluator's own checks failed) and ``failed`` (the execution failed); the last
    two need a ``message``. What it measured is in its artifacts: ``artifacts`` names local output
    files that can be inputs of a later evaluation, each named after :data:`OUTPUT_NAME`; whether
    they exist is not checked here (k4opt checks that each is a file in the evaluator's
    ``workdir``, and hashes it). ``message`` explains the status.
    """

    status: Status
    artifacts: Mapping[str, Path] = field(default_factory=lambda: FrozenMap({}))
    message: str | None = None

    @classmethod
    def valid(
        cls, *, artifacts: Mapping[str, Path] | None = None, message: str | None = None
    ) -> EvaluationResult:
        """A scientifically usable result."""
        return cls(Status.VALID, artifacts or {}, message)

    @classmethod
    def invalid(
        cls, message: str, *, artifacts: Mapping[str, Path] | None = None
    ) -> EvaluationResult:
        """The evaluation ran but its result is not usable; say why."""
        return cls(Status.INVALID, artifacts or {}, message)

    @classmethod
    def failed(
        cls, message: str, *, artifacts: Mapping[str, Path] | None = None
    ) -> EvaluationResult:
        """The execution failed (crash, missing output); say what happened."""
        return cls(Status.FAILED, artifacts or {}, message)

    def __post_init__(self) -> None:
        try:
            status = Status(self.status)
        except ValueError:
            raise EvaluationContractError(
                f"status must be one of {', '.join(s.value for s in Status)}, got {self.status!r}"
            ) from None
        object.__setattr__(self, "status", status)
        if status is not Status.VALID and (
            not isinstance(self.message, str) or not self.message.strip()
        ):
            raise EvaluationContractError(f"a {status.value} result needs a message")
        object.__setattr__(self, "artifacts", _artifacts(self.artifacts))
        if self.message is not None and not isinstance(self.message, str):
            raise EvaluationContractError("message must be a string")


@dataclass(frozen=True, slots=True)
class Artifact:
    """A file a task of a candidate made in its own directory, as its record names it.

    ``ref`` is its logical identity, ``<task>#<name>`` (``gamma/simulation#events``,
    ``gamma/calo.shower_shape#histogram``), which stays the same wherever the run directory is
    moved; ``path`` is where the file is; ``bytes`` its size. ``sha256`` is its content identity,
    or ``None`` if it was not hashed (the EDM4hep file of a simulation, which can be gigabytes):
    content is claimed only where it was hashed.
    """

    ref: str
    path: Path
    bytes: int
    sha256: str | None = None

    def __post_init__(self) -> None:
        task, separator, name = _name(self.ref, "ref").rpartition("#")
        if not separator or not task or not OUTPUT_NAME.fullmatch(name):
            raise EvaluationContractError(f"ref {self.ref!r} must be <task>#<name>")
        if not isinstance(self.path, Path):
            raise EvaluationContractError(f"{self.ref}: path must be a pathlib.Path")
        if isinstance(self.bytes, bool) or not isinstance(self.bytes, int) or self.bytes < 0:
            raise EvaluationContractError(f"{self.ref}: bytes must be a size, got {self.bytes!r}")
        if self.sha256 is not None and (
            not isinstance(self.sha256, str) or not _SHA256.fullmatch(self.sha256)
        ):
            raise EvaluationContractError(
                f"{self.ref}: sha256 must be 64 lowercase hex digits, got {self.sha256!r}"
            )


@dataclass(frozen=True, slots=True)
class RoleInput:
    """One item a role of an evaluation reads: the evaluation of the candidate by the evaluator
    ``binding`` (``significance``), or the ``stage`` of ``sample`` (``zz/simulation``).
    ``artifacts`` holds the files of an evaluation by name, or the file of a stage by the stage's
    name."""

    sample: str | None = None
    binding: str | None = None
    stage: str | None = None
    artifacts: Mapping[str, Artifact] = field(default_factory=lambda: FrozenMap({}))

    @property
    def label(self) -> str:
        """``binding`` or ``sample/stage``, as records name the item."""
        return self.binding or f"{self.sample}/{self.stage}"

    def __post_init__(self) -> None:
        if (self.binding is None) == (self.stage is None):
            raise EvaluationContractError(
                "a role input is an evaluation (binding) or a stage, exactly one of them"
            )
        if self.stage is None:
            _name(self.binding, "binding")
            if self.sample is not None:
                raise EvaluationContractError("an evaluation of the candidate has no sample")
        else:
            _name(self.stage, "stage")
            _name(self.sample, "sample")
        if not isinstance(self.artifacts, Mapping) or not all(
            isinstance(name, str) and isinstance(a, Artifact) for name, a in self.artifacts.items()
        ):
            raise EvaluationContractError("artifacts must be a mapping of name to Artifact")
        object.__setattr__(self, "artifacts", FrozenMap(self.artifacts))


type CandidateKey = tuple[tuple[str, str, str], ...]
"""Identity of a candidate within one problem: per parameter ``(name, tag, value)``, the tag the
type of its value (``str``, ``bool``, ``num``) and the value as the exact decimal of the number (or
the text, or ``true``/``false``)."""


@dataclass(frozen=True, slots=True)
class EvaluationRecord:
    """One evaluator's attempt at one candidate, as observed by the framework that ran it.

    ``request`` is the object the evaluator received and ``result`` the one it returned, or the
    result that stands in for it when it was not called: ``failed`` when a file it reads changed,
    ``blocked`` when a task it reads did not succeed. It holds only the evaluator's own work: the
    stages it read, which other evaluators may share, are recorded once by the caller, and
    ``request.roles`` names their files.
    ``candidate_key`` identifies the candidate
    within the problem that defined it: it is scoped to that problem definition and is neither a
    cross-problem hash nor a complete cache key. ``elapsed_seconds`` is the wall-clock duration
    of creating the measurement class and calling its ``measure()``, measured with
    ``time.perf_counter()``, and ``None`` if it was not called; it is not CPU time, memory use or
    an estimate.

    ``candidate_key`` and ``elapsed_seconds`` are what the framework observed, no proof of the
    software environment actually used.
    """

    request: EvaluationRequest
    result: EvaluationResult
    candidate_key: CandidateKey
    elapsed_seconds: float | None

    def __post_init__(self) -> None:
        if not isinstance(self.request, EvaluationRequest):
            raise EvaluationContractError("request must be an EvaluationRequest")
        if not isinstance(self.result, EvaluationResult):
            raise EvaluationContractError("result must be an EvaluationResult")
        if not isinstance(self.candidate_key, tuple) or not all(
            isinstance(part, tuple) and len(part) == 3 and all(isinstance(x, str) for x in part)
            for part in self.candidate_key
        ):
            raise EvaluationContractError(
                "candidate_key must be a tuple of (name, tag, value) string tuples"
            )
        if self.elapsed_seconds is None:
            return
        if finite(self.elapsed_seconds, "elapsed_seconds") < 0:
            raise EvaluationContractError(
                f"elapsed_seconds must not be negative, got {self.elapsed_seconds!r}"
            )
        object.__setattr__(self, "elapsed_seconds", float(self.elapsed_seconds))


@dataclass(frozen=True, slots=True)
class Role:
    """What the problem must give an input of an evaluator, as a record holds it: what each item
    given must provide.

    An item is an evaluation, which makes ``artifacts``, or with a ``stage`` the file of that stage
    of a sample. An input takes one item, or with ``many`` one or more.
    """

    many: bool = False
    artifacts: tuple[str, ...] = ()
    stage: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.many, bool):
            raise EvaluationContractError(f"many must be True or False, got {self.many!r}")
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
            if self.artifacts:
                raise EvaluationContractError("what reads a stage's file reads no artifacts")
        object.__setattr__(self, "artifacts", tuple(self.artifacts))


def is_name(role: object) -> bool:
    """Whether an input or a collection can be called ``role``."""
    return (
        isinstance(role, str)
        and role.isidentifier()
        and not keyword.iskeyword(role)
        and not role.startswith("_")
    )


@dataclass(frozen=True, slots=True)
class Declaration:
    """What an implementation declares: the names of the ``artifacts`` a ``valid`` result of it
    returns and its ``roles``; ``None`` for artifacts or roles it does not declare at all.
    ``files`` are its settings that name a file."""

    artifacts: tuple[str, ...] | None = None
    roles: Mapping[str, Role] | None = field(default=None)
    files: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.artifacts is not None:
            object.__setattr__(self, "artifacts", tuple(self.artifacts))
        if self.roles is not None:
            object.__setattr__(self, "roles", FrozenMap(dict(self.roles)))

    def to_dict(self) -> dict[str, Json]:
        """The declaration as a record holds it: each role as ``{many, stage, artifacts}``."""
        roles: dict[str, Json] | None = None
        if self.roles is not None:
            roles = {
                name: {"many": role.many, "stage": role.stage, "artifacts": role.artifacts}
                for name, role in self.roles.items()
            }
        return {
            "artifacts": self.artifacts,
            "roles": roles,
            **({"files": self.files} if self.files else {}),
        }
