"""A simple strategy: look one step to each side, and go where it is best."""

import math

from k4opt import Setting, Stop, Strategy


class Compass(Strategy):
    """Measures the center and one step to each side of every parameter, moves to the best of
    these points, and halves the step where the center is the best."""

    constraints = True

    step: float = Setting(text="the first step, as a share of each range", default=0.25, max=0.5)
    min_step: float = Setting(text="stops below this step", default=0.02, min=0.001)

    def propose(self):
        ranges = [(each.min, each.max) for each in self.parameters.values()]
        score = {tuple(trial.candidate.values()): self.score(trial) for trial in self.trials}
        running = {tuple(trial.candidate.values()) for trial in self.running}
        center, step = tuple((low + high) / 2 for low, high in ranges), self.step
        while step >= self.min_step:
            points = [center]
            for i, (low, high) in enumerate(ranges):
                for move in (-step, step):
                    x = min(max(center[i] + move * (high - low), low), high)
                    points.append((*center[:i], x, *center[i + 1 :]))
            for point in points:
                if point not in score and point not in running:
                    return dict(zip(self.parameters, point, strict=True))
            if running.intersection(points):
                return None  # where to go depends on what is still measured
            best = min(points, key=score.get)
            if best == center:
                step /= 2
            center = best
        raise Stop

    def score(self, trial):
        """Small is good: first the limits, then the objective."""
        if not trial.objectives:  # it could not be measured, or cannot be built
            return math.inf, math.inf
        return sum(max(each, 0) for each in trial.violations), trial.objectives[0]
