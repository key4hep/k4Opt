"""What an evaluator returns: ``{metric: value}``, or a :class:`Result` with diagnostics and files.

A value is a plain number (no uncertainty stated), a :class:`Value` with the evaluator's own
uncertainty, or the :class:`Mean` or :class:`Efficiency` of one entry per event. How entries are
combined is a choice of physics, so a bare list is refused. :func:`conclude` turns what was
returned into the :class:`~k4opt.evaluation.EvaluationResult` that k4opt checks and records.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from k4opt.evaluation.errors import EvaluationContractError
from k4opt.evaluation.models import EvaluationResult, Measurement, finite
from k4opt.frozen import FrozenMap


@dataclass(frozen=True, slots=True)
class Value:
    """A number with the evaluator's own symmetric ``uncertainty``; ``None`` states none, which
    is not zero. Only a diagnostic gives its ``unit`` here: a metric has the declared one."""

    value: int | float
    uncertainty: int | float | None = None
    unit: str | None = field(default=None, kw_only=True)


@dataclass(frozen=True, slots=True)
class Mean:
    """The unweighted mean of ``values``, one per event, with its standard error ``s / sqrt(N)``
    (``s`` with ``ddof=1``); a single value has none. Weighted events need a :class:`Value` with
    an estimate of the evaluator's own. Only a diagnostic gives its ``unit`` here."""

    values: Iterable[int | float]
    unit: str | None = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        object.__setattr__(self, "values", _entries(self.values, "Mean"))


@dataclass(frozen=True, slots=True)
class Efficiency:
    """The fraction of ``passed``, ``True`` or ``False`` for each event, that is ``True``.

    Its uncertainty is the standard deviation of what the true efficiency may be after these
    counts, each efficiency as likely before them (a Beta distribution; D. Casadei,
    JINST 7 (2012) P08021). It is ``sqrt(p (1 - p) / N)`` where both counts are large, and not zero
    where all passed or none did."""

    passed: Iterable[bool]

    def __post_init__(self) -> None:
        object.__setattr__(self, "passed", _entries(self.passed, "Efficiency"))


type Values = Mapping[str, int | float | Value | Mean | Efficiency]
"""Metrics by name; the class declares their units."""

type Diagnostics = Mapping[str, Value | Mean | Efficiency]
"""Diagnostics by name, each with its own unit, which a plain number has no place for."""


@dataclass(frozen=True, slots=True)
class Result:
    """The metrics (``values``) of an evaluation with its ``diagnostics`` and ``artifacts``.

    ``diagnostics`` are recorded for people: any names that are no metrics, each with its unit,
    and not necessarily the same for every candidate, so nothing is judged by them. ``artifacts``
    are the declared files, by name, written in ``request.workdir``."""

    values: Values = field(default_factory=lambda: FrozenMap({}))
    diagnostics: Diagnostics = field(default_factory=lambda: FrozenMap({}), kw_only=True)
    artifacts: Mapping[str, Path] = field(default_factory=lambda: FrozenMap({}), kw_only=True)

    def __post_init__(self) -> None:
        for name in ("values", "diagnostics"):
            if not isinstance(getattr(self, name), Mapping):
                raise EvaluationContractError(f"Result: {name} must be a mapping of name to value")


type Returned = Values | Result
"""What ``evaluate`` may return."""


def conclude(
    returned: object, metrics: Mapping[str, str], invalid: str | None = None
) -> EvaluationResult:
    """The result that ``returned`` (:data:`Returned`) stands for, by an evaluator that declares
    ``metrics`` (``{metric: unit}``): ``invalid`` for that reason if given, else ``valid``, unless
    a metric is the mean or efficiency of no events, which makes it ``invalid`` too. Raises
    :class:`EvaluationContractError` for anything that is no such result."""
    if isinstance(returned, Mapping):
        returned = Result(returned)
    if not isinstance(returned, Result):
        what = (
            "evaluate() must return" if invalid is None else "the result of self.invalid() must be"
        )
        raise EvaluationContractError(
            f"{what} {{metric: value}} or a Result, got {type(returned).__name__}; end "
            "an evaluation without a usable result with self.invalid('...') or self.fail('...')"
        )
    said = "evaluate() returned" if invalid is None else "self.invalid() was given"
    values, diagnostics = returned.values, returned.diagnostics
    unknown = [name for name in values if name not in metrics]
    # a result the evaluator itself calls invalid may lack metrics
    absent = [name for name in metrics if name not in values] if invalid is None else []
    if unknown:
        raise EvaluationContractError(
            f"{said} {_quoted(unknown)}, which the class does not declare"
            + (f", and not {_quoted(absent)}, which it does" if absent else "")
            + ". Correct the name, add it to metrics, or return it under diagnostics"
        )
    both = [name for name in diagnostics if name in metrics]
    if both:
        raise EvaluationContractError(
            f"{said} {_quoted(both)} under diagnostics, but the class declares it "
            "as a metric; return it with the values"
        )
    measured = {name: _measured(name, given, metrics[name]) for name, given in values.items()}
    empty = [name for name, measurement in measured.items() if measurement is None]
    if invalid is None and empty:
        if absent:  # the evaluator's mistake, which no selection excuses
            raise EvaluationContractError(
                f"evaluate() did not return {_quoted(absent)}, which the class declares; return "
                "every metric, or end the evaluation with self.invalid('...')"
            )
        invalid = f"{', '.join(empty)}: no events to measure"
    more = [_measured(name, given, None) for name, given in diagnostics.items()]
    measurements = [m for m in (*measured.values(), *more) if m is not None]
    if invalid is None:
        return EvaluationResult.valid(measurements, artifacts=returned.artifacts)
    return EvaluationResult.invalid(invalid, measurements, artifacts=returned.artifacts)


def _measured(name: str, given: object, declared: str | None) -> Measurement | None:
    """The measurement ``name`` that ``given`` stands for, in the unit ``declared`` for a metric
    or, if that is ``None``, the one a diagnostic gives; ``None`` if it combines no entries."""
    unit = "1" if isinstance(given, Efficiency) else getattr(given, "unit", None)
    if declared is not None:
        if isinstance(given, (Value, Mean)) and unit is not None:
            raise EvaluationContractError(
                f"{name!r} is a metric, whose unit metrics declares ({declared}); leave out unit="
            )
        if isinstance(given, Efficiency) and declared != "1":
            raise EvaluationContractError(
                f"{name!r} is an Efficiency, a fraction from 0 to 1, but metrics declares its unit "
                f"as {declared!r}; declare '1', or return a Value in {declared!r}"
            )
        unit = declared
    if isinstance(given, Mean):
        combined = _mean(name, tuple(given.values))
    elif isinstance(given, Efficiency):
        combined = _efficiency(name, tuple(given.passed))
    elif isinstance(given, Value):
        combined = given
    elif isinstance(given, Iterable) and not isinstance(given, (str, bytes, Mapping)):
        raise EvaluationContractError(_uncombined(name, given))
    else:  # a number; Measurement refuses anything else
        combined = Value(given)  # type: ignore[arg-type]
    if unit is None:
        raise EvaluationContractError(
            f"diagnostic {name!r} needs its unit: Value(..., unit='GeV'), '1' for a plain number"
        )
    if combined is None:
        Measurement(name, 0, unit)  # its name and unit are checked all the same
        return None
    return Measurement(name, combined.value, unit, combined.uncertainty)


def _mean(name: str, values: Sequence[object]) -> Value | None:
    if any(map(_is_boolean, values)):
        raise EvaluationContractError(
            f"{name!r} is the Mean of true and false; for the fraction that passed, return "
            "Efficiency(passed)"
        )
    if not values:
        return None
    reals = [finite(value, f"{name!r}: a value of its Mean") for value in values]
    try:
        error = statistics.stdev(reals) / math.sqrt(len(reals)) if len(reals) > 1 else None
        return Value(statistics.fmean(reals), error)
    except OverflowError:
        raise EvaluationContractError(f"{name!r}: values too large to average") from None


def _efficiency(name: str, passed: Sequence[object]) -> Value | None:
    for value in passed:
        if not _is_boolean(value):
            raise EvaluationContractError(
                f"{name!r} is an Efficiency, which counts True and False, got {value!r}; for the "
                "average of numbers, return Mean(values)"
            )
    if not passed:
        return None
    n, k = len(passed), sum(map(bool, passed))
    return Value(k / n, math.sqrt((k + 1) * (n - k + 1) / ((n + 2) ** 2 * (n + 3))))


def _is_boolean(value: object) -> bool:
    """Whether ``value`` is one boolean, of Python or of numpy, which is not imported for it."""
    if isinstance(value, bool):
        return True
    kind = getattr(getattr(value, "dtype", None), "kind", None)
    return kind == "b" and getattr(value, "ndim", None) == 0  # not a row of an array


def _entries(given: object, what: str) -> tuple[object, ...]:
    """The entries of a list, a numpy array or a generator, as they are now."""
    try:
        if isinstance(given, (str, bytes, Mapping)):
            raise TypeError
        return tuple(given)  # type: ignore[arg-type]
    except TypeError:  # a zero-dimensional numpy array is iterable in type only
        raise EvaluationContractError(
            f"{what} needs a list with one entry per event, got {given!r}"
        ) from None


def _uncombined(name: str, given: Iterable[object]) -> str:
    """Why the list, array or pair ``given`` is no value, and what to return instead."""
    try:
        size = f" of {len(given)} entries"  # type: ignore[arg-type]
    except TypeError:
        size = ""
    return (
        f"{name!r} is a {type(given).__name__}{size}. Say how to combine them: Mean(values) or "
        "Efficiency(passed); a number with its uncertainty is Value(value, uncertainty)"
    )


def _quoted(names: Iterable[object]) -> str:
    return ", ".join(map(repr, names))
