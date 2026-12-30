"""Every combination of the values, one after another."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

from k4opt.strategy.base import Choice, Number, Range, Stop, Strategy


class Grid(Strategy):
    """Proposes every combination of the values, the last parameter first. It learns nothing."""

    def propose(self) -> Mapping[str, Number]:
        index = len(self.trials) + len(self.running)
        found: dict[str, Number] = {}
        for name, domain in reversed(list(self.parameters.items())):
            values = values_of(domain)
            index, at = divmod(index, len(values))
            found[name] = values[at]
        if index:
            raise Stop
        return {name: found[name] for name in self.parameters}


def values_of(domain: Range | Choice) -> Sequence[Number]:
    """The values of ``domain``, one of which there are finitely many."""
    if isinstance(domain, Choice):
        return domain.values
    assert domain.step is not None
    assert domain.count is not None
    return [domain.min + i * domain.step for i in range(domain.count)]


def combinations(parameters: Mapping[str, Range | Choice]) -> int | None:
    """How many candidates there are, ``None`` if a parameter is continuous."""
    counts = [len(d.values) if isinstance(d, Choice) else d.count for d in parameters.values()]
    return None if None in counts else math.prod(filter(None, counts))
