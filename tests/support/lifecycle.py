"""``test.lifecycle``: writes a line to the file the environment variable ``LIFECYCLE_LOG`` names
for each of its ``check`` (``check <pid> <x>``) and each ``evaluate`` (``evaluate <pid> <x>``), so
that a test sees which process did what, for which candidate. It reads no stage and measures its
setting ``x``, a length that a parameter of the problem sets."""

import os

from k4opt.evaluation import Evaluator, Setting


def _log(line):
    with open(os.environ["LIFECYCLE_LOG"], "a") as log:  # one write per line: lines never mix
        log.write(f"{line}\n")


class Lifecycle(Evaluator):
    name = "test.lifecycle"
    version = "1"
    x: float = Setting(unit="mm")
    metrics = {"x": "mm"}

    def check(self, request):
        _log(f"check {os.getpid()} {self.x}")

    def evaluate(self, request):
        _log(f"evaluate {os.getpid()} {self.x}")
        return {"x": self.x}
