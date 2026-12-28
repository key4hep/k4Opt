"""``test.partial``: ``a = x`` (with an uncertainty of 0.5), ``b = 1/x`` and ``hits = 2x``,
rounded, of its setting ``x``, which a parameter of the problem sets; it reads no stage. Below
``invalid_below`` its result is ``invalid``, but keeps what it measured, as an evaluator may: the
values of a result it says is unusable."""

from k4opt.evaluation import Evaluator, Value


class Partial(Evaluator):
    name = "test.partial"
    version = "1"
    settings = {"x": float, "invalid_below": 0.0}
    metrics = {"a": "mm", "b": "1/mm", "hits": "1"}

    def evaluate(self, request):
        x = request.settings["x"]
        measured = {"a": Value(x, 0.5), "b": 1 / x, "hits": round(2 * x)}
        if x < request.settings["invalid_below"]:
            self.invalid(f"x = {x} is below invalid_below", measured)
        return measured
