"""``test.partial``: ``a = x`` (with an uncertainty of 0.5), ``b = 1/x`` and ``hits = 2x``,
rounded, of its setting ``x``, which a parameter of the problem sets; it reads no stage. Below
``invalid_below`` its result is ``invalid``, but keeps what it measured, as an evaluator may: the
values of a result it says is unusable."""

from k4opt.evaluation import EvaluationResult, Evaluator, Measurement


class Partial(Evaluator):
    name = "test.partial"
    version = "1"
    settings = {"x": float, "invalid_below": 0.0}
    metrics = {("analysis", "a"): "mm", ("analysis", "b"): "1/mm", ("analysis", "hits"): "1"}

    def evaluate(self, request):
        x = request.settings["x"]
        measured = [
            Measurement("analysis", "a", x, "mm", 0.5),
            Measurement("analysis", "b", 1 / x, "1/mm"),
            Measurement("analysis", "hits", round(2 * x), "1"),
        ]
        if x < request.settings["invalid_below"]:
            return EvaluationResult.invalid(f"x = {x} is below invalid_below", measured)
        return EvaluationResult.valid(measured)
