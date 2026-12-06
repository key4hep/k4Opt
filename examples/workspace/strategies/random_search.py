"""A strategy of your own, as small as it gets: every searched parameter drawn uniformly from its
range, from a seed derived from the study's and the trial's number.

The guide "Write a search strategy" explains it. Each draw depends only on the seed and the trial,
so a resumed study proposes what an uninterrupted one would have.
"""

import random

from k4opt.optimization import Proposal


class RandomSearch:
    def __init__(self, study):
        self.seed = study.seed
        self.ranges = {name: domain.range for name, domain in study.domains.items()}
        if None in self.ranges.values():
            raise ValueError("give every searched parameter a range: [low, high]")

    def propose(self, trial):
        draw = random.Random(f"{self.seed}/{trial}")
        return Proposal({name: draw.uniform(*bounds) for name, bounds in self.ranges.items()}, {})

    def proposed(self, trial, proposal):
        pass  # nothing to remember: every proposal follows from the seed and the trial

    def tell(self, trial, feedback):
        pass  # it does not learn: feedback.values holds the objectives of a valid trial
