"""``test.candidate_check``: records the value of its setting ``x``, which a parameter of the
problem sets, in every request its ``check()`` (in ``CandidateCheck.seen()[0]``) and
``evaluate()`` (in ``[1]``) see, and rejects in ``check()`` a value equal to its ``rejects`` setting
(raises an ``EvaluationContractError`` for one equal to its ``refuses`` setting), for the
optimizer's tests. It reads no stage, so it needs no simulation."""

from k4opt.evaluation import EvaluationContractError, Evaluator

_SEEN = ([], [])  # not on the class, which an evaluation must not change


class CandidateCheck(Evaluator):
    name = "test.candidate_check"
    version = "1"
    x: float
    rejects: float = -1.0
    refuses: float = -1.0
    metrics = {"seen": "1"}

    @staticmethod
    def seen():
        return _SEEN

    def check(self, request):
        _SEEN[0].append(self.x)
        if self.x == self.refuses:
            raise EvaluationContractError(f"this evaluator cannot work with {self.x:g}")
        if self.x == self.rejects:
            self.reject(f"this evaluator cannot measure {self.x:g}")

    def evaluate(self, request):
        _SEEN[1].append(self.x)
        return {"seen": self.x}
