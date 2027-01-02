"""Internal: a measurement class bound to an entry of the problem's ``measurements``.

The session binds each entry once, when it opens, to the class it names and what that declares
(:func:`~k4opt.execution._measure.declaration_of`); each measurement of each candidate then creates
its own instance of the class where it runs (:func:`~k4opt.execution._measure.measure`), so no
state of one reaches another.
"""

from __future__ import annotations

from dataclasses import dataclass

from k4opt.execution.results import Declaration
from k4opt.execution.spec import MeasurementSpec
from k4opt.measurement import Measurement


@dataclass(frozen=True, slots=True)
class _Bound:
    """A binding of the problem, resolved once, when the session bound it: its entry, the class
    that measures it and what that declares (the record says it)."""

    entry: MeasurementSpec
    implementation: type[Measurement]
    declaration: Declaration
