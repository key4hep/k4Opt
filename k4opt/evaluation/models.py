"""Immutable request and result models of the evaluation contract.

An evaluator receives one :class:`EvaluationRequest` and returns one
:class:`EvaluationResult` made of :class:`Measurement` objects and named artifacts. The
models check what the contract promises (finite numbers, nonnegative uncertainty,
nonblank names, unique metrics) and nothing about scientific meaning, files on disk or
the search domain. Nested caller-owned data is copied on construction.
"""

from __future__ import annotations

import math
import numbers
import re
import statistics
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from k4opt.evaluation.edm4hep import read_collection
from k4opt.evaluation.errors import EvaluationContractError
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


def _real(value: object, what: str) -> int | float:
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


def _is_boolean(value: object) -> bool:
    """Whether ``value`` is a boolean of Python or of numpy, which is not imported for it."""
    return isinstance(value, bool) or getattr(getattr(value, "dtype", None), "kind", None) == "b"


def _efficiency(passed: int, total: int) -> tuple[float, float]:
    """The fraction ``passed / total`` with its uncertainty: the standard deviation of what the
    true efficiency may be after these counts, each efficiency as likely before them (a Beta
    distribution; T. Ullrich and Z. Xu, physics/0701199). It is ``sqrt(p (1 - p) / N)`` where both
    counts are large, and not zero where all passed or none did."""
    n, k = total, passed
    variance = (k + 1) * (n - k + 1) / ((n + 2) ** 2 * (n + 3))
    return k / n, math.sqrt(variance)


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
    """Everything an evaluator is given for one candidate.

    ``settings`` is the evaluator-defined content of its entry in ``evaluators``, with what the
    candidate's parameters set in it (a parameter can set a setting the evaluator declares),
    defaults filled in and each quantity in its declared unit. An evaluator reads a candidate only
    through its settings, so what it measures depends on no parameter's name. ``collections`` maps
    each role the evaluator reads to the collection the problem names for it (or the declared
    default). ``inputs`` names already prepared local files (an EDM4hep file, by the stage that made
    it); which names an evaluator accepts is part of its documentation. ``workdir`` is where the
    evaluator may write; it is neither created nor checked here. ``events`` (positive) and ``seed``
    are those of the stage the evaluator reads, where that stage has them (a ddsim simulation).
    ``properties`` are those the problem gives the sample it measures (a cross section, say): facts
    k4opt records but never reads. ``roles`` holds what each role of a combined evaluator reads, a
    tuple of :class:`RoleInput` by role, and nothing for ``check()``, which runs before anything
    exists to read. ``data`` holds the files the problem names for the evaluator to read beyond the
    stages (its entry's ``data``: a calibration, a reference, a model), by name, as absolute paths:
    the session identified each by content when it opened and stops if one changes, so an
    evaluator reads such a file here, never at a path of its own.

    Every field is optional so that a toy evaluator needs little setup.
    """

    settings: Mapping[str, Json] = field(default_factory=lambda: FrozenMap({}))
    collections: Mapping[str, str] = field(default_factory=lambda: FrozenMap({}))
    inputs: Mapping[str, Path] = field(default_factory=lambda: FrozenMap({}))
    workdir: Path | None = None
    events: int | None = None
    seed: int | None = None
    properties: Mapping[str, Json] = field(default_factory=lambda: FrozenMap({}))
    roles: Mapping[str, tuple[RoleInput, ...]] = field(default_factory=lambda: FrozenMap({}))
    data: Mapping[str, Path] = field(default_factory=lambda: FrozenMap({}))

    def read(self, stage: str, collection: str, value_type: str) -> Iterator[Any]:
        """The collection ``collection`` of each event of the file that ``stage`` produced.

        See :func:`~k4opt.evaluation.edm4hep.read_collection`.
        """
        if stage not in self.inputs:
            raise EvaluationContractError(f"inputs[{stage!r}] is missing")
        return read_collection(self.inputs[stage], collection, value_type)

    def __post_init__(self) -> None:
        object.__setattr__(self, "settings", _json_mapping(self.settings, "settings"))
        if not isinstance(self.collections, Mapping):
            raise EvaluationContractError("collections must be a mapping of role to collection")
        for role, name in self.collections.items():
            _name(role, "collections role")
            _name(name, f"collections[{role!r}]")
        object.__setattr__(self, "collections", FrozenMap(self.collections))
        object.__setattr__(self, "inputs", _paths(self.inputs, "inputs"))
        if self.workdir is not None and not isinstance(self.workdir, Path):
            raise EvaluationContractError("workdir must be a pathlib.Path")
        _conditions(self.events, self.seed)
        object.__setattr__(self, "properties", _json_mapping(self.properties, "properties"))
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


def _conditions(events: object, seed: object) -> None:
    """Raise unless ``events`` is ``None`` or positive and ``seed`` ``None`` or an integer."""
    if events is not None and (
        isinstance(events, bool) or not isinstance(events, int) or events < 1
    ):
        raise EvaluationContractError(f"events must be a positive integer, got {events!r}")
    if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int)):
        raise EvaluationContractError(f"seed must be an integer, got {seed!r}")


@dataclass(frozen=True, slots=True)
class Measurement:
    """One numerical result of an evaluation.

    ``metric`` names it among those of its evaluator, like ``ecal_barrel.position_rms``
    (:data:`OUTPUT_NAME`). ``value`` is a finite number. ``unit`` is a descriptive
    label and is never converted. ``uncertainty`` is a symmetric, nonnegative uncertainty of
    ``value``; ``None`` means that none was provided, not that it is zero. What a metric
    means, and how value and uncertainty are estimated, is defined by the evaluator's
    documentation for its version.
    """

    metric: str
    value: int | float
    unit: str | None = None
    uncertainty: int | float | None = None

    @classmethod
    def from_values(
        cls, metric: str, values: Sequence[int | float], unit: str | None = None
    ) -> Measurement:
        """The unweighted mean of ``values`` (one per event, say) with its statistical uncertainty.
        Values that are all ``True`` or ``False`` (an event passed, or not) give the efficiency:
        the fraction that is ``True``, with an uncertainty that is never zero.

        Every value counts once, so weighted events (signed weights included) need an estimate
        of the evaluator's own. The uncertainty is the standard error of the mean, ``s / sqrt(N)``
        with the sample standard deviation ``s`` (``ddof=1``); a single value has none.
        """
        where = f"measurement {metric}"
        if len(values) == 0:
            raise EvaluationContractError(f"{where}: no values to average")
        if all(map(_is_boolean, values)):
            fraction, spread = _efficiency(sum(map(bool, values)), len(values))
            return cls(metric, fraction, unit, spread)
        reals = [_real(value, f"{where}: value") for value in values]
        try:
            mean = statistics.fmean(reals)
            error = statistics.stdev(reals) / math.sqrt(len(reals)) if len(reals) > 1 else None
        except OverflowError:
            raise EvaluationContractError(f"{where}: values too large to average") from None
        return cls(metric, mean, unit, error)

    def __post_init__(self) -> None:
        where = f"measurement {check_output_name(self.metric, 'metric')}"
        object.__setattr__(self, "value", _real(self.value, f"{where}: value"))
        if self.unit is not None:
            _name(self.unit, f"{where}: unit")
        if self.uncertainty is not None:
            uncertainty = _real(self.uncertainty, f"{where}: uncertainty")
            if uncertainty < 0:
                raise EvaluationContractError(
                    f"{where}: uncertainty must not be negative, got {self.uncertainty!r}"
                )
            object.__setattr__(self, "uncertainty", uncertainty)


@dataclass(frozen=True, slots=True)
class EvaluationResult:
    """What an evaluator returns for one request.

    Build one with :meth:`valid`, :meth:`invalid` or :meth:`failed`. ``status`` separates
    three outcomes that are never collapsed into a number: ``valid`` (the evaluation ran and
    its result is scientifically usable), ``invalid`` (it ran, but the result is not usable, for
    example the evaluator's own checks failed) and ``failed`` (the execution failed); the last
    two need a ``message``. Measurements are independent of the status: an ``invalid`` result
    may keep diagnostic values (hit counts of a configuration that violates a validity
    condition), which an optimizer must not use as objectives, and a ``valid`` result may have
    none (it only produced ``artifacts``; a problem that asks for a metric still requires it).
    A missing measurement is simply absent: never ``0`` or ``inf``. Each metric is measured
    once. ``artifacts`` names local output files that can be inputs of a later evaluation, each
    named after :data:`OUTPUT_NAME`; whether they exist is not checked here (k4opt checks that
    each is a file in the evaluator's ``workdir``, and hashes it). ``message`` explains the status.
    ``provenance`` is JSON-compatible metadata that the evaluator chose to supply.
    """

    status: Status
    measurements: tuple[Measurement, ...] = ()
    artifacts: Mapping[str, Path] = field(default_factory=lambda: FrozenMap({}))
    message: str | None = None
    provenance: Mapping[str, Json] = field(default_factory=lambda: FrozenMap({}))

    @classmethod
    def valid(
        cls,
        measurements: Sequence[Measurement] = (),
        *,
        artifacts: Mapping[str, Path] | None = None,
        provenance: Mapping[str, Json] | None = None,
        message: str | None = None,
    ) -> EvaluationResult:
        """A scientifically usable result."""
        return cls(Status.VALID, tuple(measurements), artifacts or {}, message, provenance or {})

    @classmethod
    def invalid(
        cls,
        message: str,
        measurements: Sequence[Measurement] = (),
        *,
        artifacts: Mapping[str, Path] | None = None,
        provenance: Mapping[str, Json] | None = None,
    ) -> EvaluationResult:
        """The evaluation ran but its result is not usable; say why. Diagnostics may be kept."""
        return cls(Status.INVALID, tuple(measurements), artifacts or {}, message, provenance or {})

    @classmethod
    def failed(
        cls,
        message: str,
        measurements: Sequence[Measurement] = (),
        *,
        artifacts: Mapping[str, Path] | None = None,
        provenance: Mapping[str, Json] | None = None,
    ) -> EvaluationResult:
        """The execution failed (crash, missing output); say what happened."""
        return cls(Status.FAILED, tuple(measurements), artifacts or {}, message, provenance or {})

    def __post_init__(self) -> None:
        try:
            status = Status(self.status)
        except ValueError:
            raise EvaluationContractError(
                f"status must be one of {', '.join(s.value for s in Status)}, got {self.status!r}"
            ) from None
        object.__setattr__(self, "status", status)
        if not isinstance(self.measurements, (list, tuple)):
            raise EvaluationContractError("measurements must be a list or tuple of Measurement")
        measurements = tuple(self.measurements)
        seen: set[str] = set()
        for index, measurement in enumerate(measurements):
            if not isinstance(measurement, Measurement):
                raise EvaluationContractError(
                    f"measurements[{index}] must be a Measurement, got {measurement!r}"
                )
            if measurement.metric in seen:
                raise EvaluationContractError(f"metric {measurement.metric!r} is measured twice")
            seen.add(measurement.metric)
        object.__setattr__(self, "measurements", measurements)
        if status is not Status.VALID and (
            not isinstance(self.message, str) or not self.message.strip()
        ):
            raise EvaluationContractError(f"a {status.value} result needs a message")
        object.__setattr__(self, "artifacts", _artifacts(self.artifacts))
        if self.message is not None and not isinstance(self.message, str):
            raise EvaluationContractError("message must be a string")
        object.__setattr__(self, "provenance", _json_mapping(self.provenance, "provenance"))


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
    """One item a role of a combined evaluator reads: the evaluation of ``sample`` by the
    evaluator ``binding`` (``zz/zh.selection``), the evaluation of the candidate by ``binding``
    (``significance``, without a ``sample``), or the ``stage`` of ``sample`` (``zz/simulation``).

    For an evaluation, ``measurements`` are those of its ``valid`` result, ``artifacts`` the files
    it returned, by name, ``settings`` the settings it received and ``provenance`` what it
    reported; for a stage, ``artifacts`` holds its file, by the stage's name, and ``provenance``
    how it was made. ``events`` and ``seed`` are those of the stage the item was made from, and
    ``properties`` those the problem gives ``sample``: k4opt only delivers them, so normalizing a
    sample (a cross section times a luminosity, say) is the combined evaluator's own work.
    """

    sample: str | None = None
    binding: str | None = None
    stage: str | None = None
    measurements: tuple[Measurement, ...] = ()
    artifacts: Mapping[str, Artifact] = field(default_factory=lambda: FrozenMap({}))
    events: int | None = None
    seed: int | None = None
    properties: Mapping[str, Json] = field(default_factory=lambda: FrozenMap({}))
    settings: Mapping[str, Json] = field(default_factory=lambda: FrozenMap({}))
    provenance: Mapping[str, Json] = field(default_factory=lambda: FrozenMap({}))

    @property
    def label(self) -> str:
        """``[sample/]binding`` or ``sample/stage``, as records name the item."""
        return "/".join(part for part in (self.sample, self.binding or self.stage) if part)

    def measurement(self, metric: str) -> Measurement:
        """The measurement of ``metric``; :class:`EvaluationContractError` if there is none, which
        a role that names the metric rules out."""
        for measured in self.measurements:
            if measured.metric == metric:
                return measured
        raise EvaluationContractError(
            f"{self.label} has no measurement of {metric}; name it in the metrics of the role "
            "that reads it, so that every valid result of it carries it"
        )

    def __post_init__(self) -> None:
        if self.sample is not None or self.stage is not None:
            _name(self.sample, "sample")
        if (self.binding is None) == (self.stage is None):
            raise EvaluationContractError(
                "a role input is an evaluation (binding) or a stage, exactly one of them"
            )
        if self.stage is None:
            _name(self.binding, "binding")
        else:
            _name(self.stage, "stage")
        if not isinstance(self.measurements, (list, tuple)) or not all(
            isinstance(m, Measurement) for m in self.measurements
        ):
            raise EvaluationContractError("measurements must be a tuple of Measurement")
        object.__setattr__(self, "measurements", tuple(self.measurements))
        if not isinstance(self.artifacts, Mapping) or not all(
            isinstance(name, str) and isinstance(a, Artifact) for name, a in self.artifacts.items()
        ):
            raise EvaluationContractError("artifacts must be a mapping of name to Artifact")
        object.__setattr__(self, "artifacts", FrozenMap(self.artifacts))
        _conditions(self.events, self.seed)
        for name in ("properties", "settings", "provenance"):
            object.__setattr__(self, name, _json_mapping(getattr(self, name), name))


type CandidateKey = tuple[tuple[str, str, str, str], ...]
"""Identity of a candidate within one problem: per parameter ``(name, kind, tag, value)``, the
value as the exact decimal of the number (or the text, or ``true``/``false``)."""


@dataclass(frozen=True, slots=True)
class EvaluationRecord:
    """One evaluator's attempt at one candidate, as observed by the framework that ran it.

    ``request`` is the object the evaluator received and ``result`` the one it returned, or the
    result that stands in for it when it was not called: ``failed`` when the file of its stage
    lacks a collection it declares, ``blocked`` when a stage it reads could not be made. It
    holds only the evaluator's own work: the stages it read, which other evaluators may share,
    are recorded once by the caller, and ``request.inputs`` names their files.
    ``evaluator_name`` and ``evaluator_version`` are those of the evaluator object that ran (the
    caller verified that they match the problem). ``candidate_key`` identifies the candidate
    within the problem that defined it: it is scoped to that problem definition and is neither a
    cross-problem hash nor a complete cache key. ``elapsed_seconds`` is the wall-clock duration
    of the ``evaluate()`` call alone, measured with ``time.perf_counter()``, and ``None`` if the
    evaluator was not called; it is not CPU time, memory use or an estimate.

    ``result.provenance`` is what the evaluator chose to report; ``candidate_key`` and
    ``elapsed_seconds`` are what the framework observed. Neither is proof of the software
    environment actually used.
    """

    request: EvaluationRequest
    result: EvaluationResult
    evaluator_name: str
    evaluator_version: str
    candidate_key: CandidateKey
    elapsed_seconds: float | None

    def __post_init__(self) -> None:
        if not isinstance(self.request, EvaluationRequest):
            raise EvaluationContractError("request must be an EvaluationRequest")
        if not isinstance(self.result, EvaluationResult):
            raise EvaluationContractError("result must be an EvaluationResult")
        _name(self.evaluator_name, "evaluator_name")
        _name(self.evaluator_version, "evaluator_version")
        if not isinstance(self.candidate_key, tuple) or not all(
            isinstance(part, tuple) and len(part) == 4 and all(isinstance(x, str) for x in part)
            for part in self.candidate_key
        ):
            raise EvaluationContractError(
                "candidate_key must be a tuple of (name, kind, tag, value) string tuples"
            )
        if self.elapsed_seconds is None:
            return
        if _real(self.elapsed_seconds, "elapsed_seconds") < 0:
            raise EvaluationContractError(
                f"elapsed_seconds must not be negative, got {self.elapsed_seconds!r}"
            )
        object.__setattr__(self, "elapsed_seconds", float(self.elapsed_seconds))
