"""What a strategy proposes: the values of a candidate, checked to be some."""

from __future__ import annotations

import contextlib
import math
import sys
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

from k4opt.measurement.values import NOWHERE
from k4opt.plan.parameters import Domain
from k4opt.plan.search import Own, Search
from k4opt.strategy import Choice, Number, Range, Stop, Strategy, Trial
from k4opt.study.errors import Code, StudyError
from k4opt.study.schema import near
from k4opt.study.values import NUMBER, Interval, Quantity, Value, value_of
from k4opt.usercode import raised
from k4opt.workspace import as_given

if TYPE_CHECKING:
    import numpy as np

NEAR = 1e-6
"""So far from a value, in steps, or in widths of a range, a number still means it."""


def ranges_of(level: Mapping[str, Domain]) -> dict[str, Range | Choice]:
    """What each parameter of ``level`` may be, as a strategy sees it: numbers in the unit in
    which the study writes the first."""
    found: dict[str, Range | Choice] = {}
    for name, domain in level.items():
        if isinstance(domain, Interval):
            unit, step = domain.min.written, domain.step
            ends = domain.min.to(unit), domain.max.to(unit)
            found[name] = Range(unit, *ends, None if step is None else step.to(unit))
        else:
            first = domain[0]
            unit_ = first.written if isinstance(first, Quantity) else None
            found[name] = Choice(unit_, tuple(_number(each, unit_) for each in domain))
    return found


def number_of(value: Value, domain: Range | Choice) -> Number:
    """``value`` as a strategy sees it."""
    number = _number(value, domain.unit)
    if isinstance(domain, Range) and domain.step is not None:
        assert isinstance(number, float | int)
        return domain.values[round((number - domain.min) / domain.step)]
    return number


def _number(value: Value, unit: str | None) -> Number:
    if isinstance(value, Quantity):
        assert unit is not None
        return value.to(unit)
    assert not isinstance(value, Interval)
    return value


def proposed(
    search: Search,
    strategy: type[Strategy],
    level: Mapping[str, Domain],
    trials: Sequence[Trial] = (),
    running: Sequence[Trial] = (),
    limit_sizes: Sequence[float] = (),
    rng: np.random.Generator | None = None,
) -> dict[str, Value] | None:
    """The candidate that ``strategy``, that of ``search``, proposes for the parameters ``level``
    after these ``trials``; ``None`` if it waits for one that is ``running``. Raises
    :class:`~k4opt.strategy.Stop` if it has none any more, and :class:`StudyError` if it fails or
    proposes what is none."""
    ranges, own = ranges_of(level), search.own
    settings = {} if own is None else own.settings
    try:
        with contextlib.redirect_stdout(sys.stderr):  # what a class prints is no result
            made = strategy(ranges, trials, running, rng=rng, limit_sizes=limit_sizes, **settings)
            numbers = made.propose()
    except Stop:
        raise
    except (Exception, SystemExit) as exc:
        if own is None:
            raise
        raise _failed(own, exc) from exc
    if numbers is not None:
        try:
            return _candidate(level, ranges, numbers)
        except ValueError as exc:
            raise _wrong(search, "check-failed", f"proposed {exc}") from None
    if running:
        return None
    hint = "raise Stop, from k4opt import Stop, ends the search"
    raise _wrong(search, "check-failed", "waits (it returned None), and no trial is running", hint)


def _wrong(search: Search, code: Code, message: str, hint: str | None = None) -> StudyError:
    name = search.strategy.rpartition(":")[2]
    return StudyError(code, f"{name} {message}", search.own.place if search.own else None, hint)


def _failed(own: Own, exc: BaseException) -> StudyError:
    name = own.cls.__name__
    if isinstance(exc, ModuleNotFoundError) and exc.name:
        message = f"{name} needs {exc.name}, which is not installed here"
        return StudyError("class-invalid", message, own.place)
    text = as_given(raised(exc, own.cls)).removeprefix(f"{type(exc).__name__}: {name}: ")
    return StudyError("check-failed", f"{name}: {text}", own.place)


def _candidate(
    level: Mapping[str, Domain], ranges: Mapping[str, Range | Choice], numbers: object
) -> dict[str, Value]:
    """What the study means with ``numbers``. Raises :class:`ValueError`, which goes on from "it
    proposed"."""
    if not isinstance(numbers, Mapping):
        raise ValueError(f"{numbers!r}, which is no value for each parameter: {{name: value}}")
    for name in numbers:
        if name not in level:
            raise ValueError(f"a value for {name}, which is not searched; {near(name, level)}")
    if missing := [name for name in level if name not in numbers]:
        raise ValueError(f"no value for {missing[0]}")
    return {
        name: _value(name, domain, ranges[name], _plain(numbers[name]))
        for name, domain in level.items()
    }


def _plain(number: object) -> object:
    """``number`` without the types of numpy."""
    return number.item() if hasattr(number, "item") else number


def _value(name: str, domain: Domain, range_: Range | Choice, number: object) -> Value:
    unit = "" if range_.unit in (None, NUMBER) else f" {range_.unit}"
    wrong = f"{name} = {number!r}"
    if isinstance(range_, Choice):
        assert not isinstance(domain, Interval)
        for value, each in zip(domain, range_.values, strict=True):
            if _same(each, number):
                return value
        raise ValueError(f"{wrong}, which is none of {', '.join(map(str, range_.values))}{unit}")
    assert isinstance(domain, Interval)
    if isinstance(number, bool) or not isinstance(number, float | int) or not math.isfinite(number):
        raise ValueError(f"{wrong}, which is no number")
    far = NEAR * (range_.step or range_.max - range_.min)
    if not range_.min - far <= number <= range_.max + far:
        raise ValueError(f"{wrong}{unit}, outside of {range_.min:g} to {range_.max:g}{unit}")
    if range_.step is not None:
        i = min(max(round((number - range_.min) / range_.step), 0), len(range_.values) - 1)
        if abs(range_.values[i] - number) > far:
            raise ValueError(f"{wrong}{unit}, between two steps of {range_.step:g}{unit}")
        return domain.values()[i]
    if number <= range_.min or number >= range_.max:
        return domain.min if number <= range_.min else domain.max
    return value_of(number if range_.unit == NUMBER else f"{number!r} {range_.unit}", NOWHERE)


def _same(value: Number, number: object) -> bool:
    if isinstance(value, bool | str) or isinstance(number, bool | str):
        return type(value) is type(number) and value == number
    return isinstance(number, float | int) and math.isclose(value, number, rel_tol=NEAR)
