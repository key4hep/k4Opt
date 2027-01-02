"""The strategy that studies/13_strategy.yaml names: the real one is in examples/workspace."""

from k4opt import Setting, Stop, Strategy


class Compass(Strategy):
    step: float = Setting(default=0.25)

    def propose(self):
        raise Stop
