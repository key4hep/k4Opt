"""What a strategy is, and what it sees."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Literal

from k4opt.measurement import Configured, configure

if TYPE_CHECKING:
    import numpy as np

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

    @property
    def values(self) -> tuple[float, ...]:
        """The values of a range with a ``step``, none for a continuous one."""
        return _values(self)


@lru_cache
def _values(range_: Range) -> tuple[float, ...]:
    if range_.step is None or range_.count is None:
        return ()
    low, step = Decimal(repr(range_.min)), Decimal(repr(range_.step))
    return tuple(float(low + i * step) for i in range(range_.count))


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


class Strategy(
    Configured,
    reserved=("k4opt", "parameters", "trials", "running", "rng", "limit_sizes"),
    own=("propose", "several_objectives", "constraints", "discrete"),
):
    """Chooses the candidates of a search: :meth:`propose` returns the next one. The attributes of
    a class that have a type are its settings.

    ``parameters`` says what each parameter may be, a :class:`Range` or a :class:`Choice`. For each
    proposal a strategy is made anew, with the ``trials`` that ended, in that order, those still
    ``running``, and random numbers ``rng`` of its own. ``limit_sizes`` has the size of each limit,
    in its unit, to compare violations of several.
    """

    several_objectives = False
    """Whether the class can handle more than one objective."""
    constraints = False
    """Whether it can handle constraints."""
    discrete = False
    """Whether it can handle lists of values, and ranges with a step."""

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        declared = cls.k4opt
        if other := [*declared.taken.keys() - declared.settings.keys(), *declared.metrics]:
            raise TypeError(f"{cls.__name__}: {other[0]} is no setting, all that a strategy has")

    def __init__(
        self,
        parameters: Mapping[str, Range | Choice],
        trials: Sequence[Trial] = (),
        running: Sequence[Trial] = (),
        *,
        rng: np.random.Generator | None = None,
        limit_sizes: Sequence[float] = (),
        **settings: Any,
    ) -> None:
        configure(self, type(self).k4opt.settings, settings)
        self.parameters, self.trials, self.running = parameters, trials, running
        self.limit_sizes = limit_sizes
        self.__rng = rng

    @property
    def rng(self) -> np.random.Generator:
        """Random numbers, the same each time this proposal is repeated."""
        import numpy as np

        if self.__rng is None:
            self.__rng = np.random.default_rng(0)
        return self.__rng

    def propose(self) -> Mapping[str, Number] | None:
        """The next candidate, a value for each parameter; ``None`` to be asked again once one of
        those running ended. Raises :class:`Stop` if there is none any more."""
        raise NotImplementedError
