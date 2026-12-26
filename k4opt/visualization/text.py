"""How a value reads, wherever a study is shown to a person: the figures' hover and k4Opt Studio,
which follows the same rules (``studio/src/results/format.ts``, checked against these).

A value is shown as the study records it, only worded for a reader: four significant digits, or as
many as its uncertainty resolves, which is shown with two (``125.123 ± 0.002``), a large number of
no unit with its SI prefix (``16.83 M``), a unit only where it means one (``1`` is a number of no
unit), a time in UTC as a date reads.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

_PREFIXES = ((1e12, "T"), (1e9, "G"), (1e6, "M"), (1e3, "k"))
_EXPONENT = re.compile(r"e([+-])0*(\d)")


def unit(name: str | None) -> str | None:
    """``name`` as a unit is shown: none for a number of no unit (``1``) or no unit at all."""
    return None if name in (None, "", "1") else name


def _digits(value: float, digits: int) -> str:
    """``value`` to ``digits`` significant digits, an exponent without its padding (``1.5e7``)."""
    return _EXPONENT.sub(lambda m: f"e{'-' if m[1] == '-' else ''}{m[2]}", f"{value:.{digits}g}")


def _digits_of(value: float, uncertainty: float | None) -> int:
    """How many significant digits of ``value`` are shown: four, or down to the second one of its
    ``uncertainty``, as many as a number holds."""
    if not uncertainty:
        return 4
    first, last = (int(f"{each:.1e}".split("e")[1]) for each in (value, uncertainty))
    return max(4, min(first - last + 2, 15))


def number(value: object, of: str | None = None, uncertainty: float | None = None) -> str:
    """``value`` in the unit ``of``, with its ``uncertainty`` if it has one: four significant
    digits, or as many as the uncertainty resolves (a whole number below a million exactly), and a
    value of no unit from 10 000 on by its SI prefix, as a count reads (``16.83 M``)."""
    shown = unit(of)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        text = str(value)
    # by the value as it is rounded: 999 950 reads as 1 M, not as 1000 k, and 9999.6 as 10 k, but
    # with an uncertainty of 12 as 999.95 k and 9999.6
    elif (
        shown is None
        and (rounded := abs(float(_digits(value, _digits_of(value, uncertainty))))) >= 1e4
    ):
        factor, prefix = next((f, p) for f, p in _PREFIXES if rounded >= f)
        text = _digits(value / factor, _digits_of(value, uncertainty))
        if uncertainty is not None:
            text += f" ± {_digits(uncertainty / factor, 2)}"
        return f"{text} {prefix}"
    elif abs(value) < 1e6 and value == int(value):
        text = str(int(value))
    else:
        text = _digits(value, _digits_of(value, uncertainty))
    if uncertainty is not None:
        text += f" ± {_digits(uncertainty, 2)}"
    return f"{text} {shown}" if shown else text


def choice(value: object, of: str | None = None) -> str:
    """``value`` of a categorical parameter in the unit ``of``, as it is: a name among others, which
    rounding could make another's (``10001`` and ``10002`` are no ``10 k``)."""
    whole = isinstance(value, float) and value.is_integer() and abs(value) < 1e16
    text = str(int(value)) if whole else str(value)  # type: ignore[call-overload]
    shown = unit(of)
    return f"{text} {shown}" if shown else text


def duration(seconds: float) -> str:
    """``seconds`` as a duration reads: ``0.2 ms``, ``4.1 s``, ``29 min 16 s``, ``2 h 05 min``."""
    milliseconds = float(_digits(seconds * 1000, 2))
    if milliseconds < 1000:  # 0.996 s reads as 1 s, not as 1e3 ms
        # 170 ms, not 1.7e2 ms
        return f"{_digits(seconds * 1000, 2) if milliseconds < 100 else int(milliseconds)} ms"
    if seconds < 60:
        return f"{_digits(seconds, 2)} s"
    whole = round(seconds)
    if whole < 3600:
        return f"{whole // 60} min {whole % 60} s"
    return f"{whole // 3600} h {whole % 3600 // 60:02d} min"


def when(iso: str) -> str:
    """The time ``iso`` names, in UTC as a date reads (``3 Nov 2026, 15:29 UTC``); as it is if it
    reads as no time."""
    try:
        moment = datetime.fromisoformat(iso)
    except ValueError:
        return iso
    moment = moment.astimezone(UTC) if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
    return f"{moment.day} {moment:%b %Y, %H:%M} UTC"
