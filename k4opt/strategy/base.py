"""What a strategy is, and what it sees."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from random import Random
from typing import Literal

type Number = str | bool | float
"""What a candidate gives one parameter: a number in the unit of the parameter, a text or a
boolean."""

type State = Literal["running", "complete", "infeasible", "invalid", "inconclusive", "failed"]


class Stop(Exception):  # noqa: N818  (an answer, no error)
    """Raised by a strategy that has nothing left to propose."""


@dataclass(frozen=True, slots=True)
class Range:
    """Every number from ``min`` to ``max`` in ``unit``, or those ``step`` apart, both ends
    included."""

    unit: str
    min: float
    max: float
    step: float | None = None

    @property
    def count(self) -> int | None:
        """How many values there are, ``None`` for a continuous range."""
        return None if self.step is None else round((self.max - self.min) / self.step) + 1


@dataclass(frozen=True, slots=True)
class Choice:
    """One of ``values``: numbers in ``unit``, or texts or booleans, which have none."""

    unit: str | None
    values: tuple[Number, ...]


@dataclass(frozen=True, slots=True)
class Trial:
    """One candidate of a search and what came of it. ``objectives``, smaller is always better,
    with their ``uncertainties`` where the class gives one, are empty if they were not measured.
    ``violations`` has one number for each limit, in the unit of the limit: above 0 it is violated.
    The limits of formulas come last, and are all there is for a candidate that is beyond one."""

    candidate: Mapping[str, Number]
    state: State
    objectives: tuple[float, ...] = ()
    uncertainties: tuple[float | None, ...] = ()
    violations: tuple[float, ...] = ()


@dataclass(slots=True)
class Strategy(ABC):
    """Proposes candidates from ``parameters``, what each may be. ``count`` is how many objectives
    there are, and ``sizes`` how large each limit is, in its unit, to compare violations of
    several.

    Before each proposal it is given the ``trials`` that ended, in that order, those still
    ``running``, and random numbers ``rng`` of its own for that proposal.
    """

    parameters: Mapping[str, Range | Choice]
    count: int = 1
    sizes: Sequence[float] = ()
    trials: Sequence[Trial] = ()
    running: Sequence[Trial] = ()
    rng: Random = field(default_factory=Random)

    @abstractmethod
    def propose(self) -> Mapping[str, Number]:
        """The next candidate, a value for each parameter. Raises :class:`Stop` if there is none."""
