"""``test.parameter_echo``: the value of its setting ``x``, a length in mm that a parameter of the
problem sets. It reads no pipeline stage, so it needs no
simulation; for the framework's tests."""

from k4opt.evaluation import Evaluator, Setting


class ParameterEcho(Evaluator):
    name = "test.parameter_echo"
    version = "1"
    x: float = Setting(unit="mm")
    metrics = {"candidate.first_value": "1"}

    def evaluate(self, request):
        return {"candidate.first_value": self.x}
