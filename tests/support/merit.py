"""``test.merit``, a combined evaluator that reads evaluations of the candidate: the
significance it reads times its ``weight``; and ``test.total``, the sum of the merits it reads. For
the framework's tests."""

from k4opt.evaluation import Evaluator, Results


class Merit(Evaluator):
    name = "test.merit"
    version = "1"
    significance = Results(metrics={"expected_significance": "1"})
    weight: float
    metrics = {"merit": "1"}

    def evaluate(self):
        read = self.significance
        assert (read.sample, read.count, dict(read.properties)) == (None, None, {})
        return {"merit": self.weight * read["expected_significance"].value}


class Total(Evaluator):
    name = "test.total"
    version = "1"
    merits = Results(many=True, metrics={"merit": "1"})
    metrics = {"total": "1"}

    def evaluate(self):
        return {"total": sum(each["merit"].value for each in self.merits)}
