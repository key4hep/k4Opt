"""``test.merit``, a combined evaluator that reads evaluations of the candidate: the
significance it reads times its ``weight``; and ``test.total``, the sum of the merits it reads. For
the framework's tests."""

from k4opt.evaluation import Evaluator, Role


class Merit(Evaluator):
    name = "test.merit"
    version = "1"
    roles = {"significance": Role(metrics=["expected_significance"])}
    settings = {"weight": float}
    metrics = {"merit": "1"}

    def evaluate(self, request):
        (item,) = request.roles["significance"]
        assert (item.sample, item.events, dict(item.properties)) == (None, None, {})
        return {
            "merit": request.settings["weight"] * item.measurement("expected_significance").value
        }


class Total(Evaluator):
    name = "test.total"
    version = "1"
    roles = {"merits": Role(many=True, metrics=["merit"])}
    metrics = {"total": "1"}

    def evaluate(self, request):
        return {"total": sum(item.measurement("merit").value for item in request.roles["merits"])}
