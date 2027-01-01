"""Every combination of the values, one after another."""

from __future__ import annotations

import math
from collections.abc import Mapping

from k4opt.strategy.base import Choice, Number, Range, Stop, Strategy


class Grid(Strategy):
    """Proposes every combination of the values, the last parameter first. It learns nothing."""

    several_objectives = constraints = discrete = True

    def propose(self) -> Mapping[str, Number]:
        index = len(self.trials) + len(self.running)
        found: dict[str, Number] = {}
        for name, domain in reversed(list(self.parameters.items())):
            index, at = divmod(index, len(domain.values))
            found[name] = domain.values[at]
        if index:
            raise Stop
        return {name: found[name] for name in self.parameters}


def combinations(parameters: Mapping[str, Range | Choice]) -> int | None:
    """How many candidates there are, ``None`` if a parameter is continuous."""
    counts = [len(d.values) if isinstance(d, Choice) else d.count for d in parameters.values()]
    return None if None in counts else math.prod(filter(None, counts))
