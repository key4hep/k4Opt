"""``test.trade_off``: two objectives that pull apart, ``a = x`` and ``b = 1/x`` of its setting
``x``, which a parameter of the problem sets, for the optimizer's tests. It reads no stage, so it
needs no simulation. Below ``invalid_below`` its result is ``invalid``, below ``failed_below``
``failed``."""

from k4opt.evaluation import Evaluator


class TradeOff(Evaluator):
    name = "test.trade_off"
    version = "1"
    x: float
    invalid_below: float = 0.0
    failed_below: float = 0.0
    metrics = {"a": "mm", "b": "1/mm"}

    def evaluate(self, request):
        x = self.x
        if x < self.failed_below:
            self.fail(f"x = {x} is below failed_below")
        if x < self.invalid_below:
            self.invalid(f"x = {x} is below invalid_below")
        return {"a": x, "b": 1 / x}
