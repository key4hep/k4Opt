"""Record component: what the evaluation of a candidate found, as its ``summary.json`` holds it.

A candidate's evaluation ends with a :class:`CandidateRecord`: the result of each task of its
plan (:class:`TaskResult`), the candidate's status and message derived from the required ones.
It is written as the run record ``summary.json`` (:data:`SUMMARY_NAME`, schema ``k4opt.run/1``),
with an :class:`Assessment` of the candidate against the problem's objectives and constraints
(:class:`ObjectiveValue`, :class:`Limit`). :meth:`CheckedRecord.from_summary` reads a record back
and checks it against its problem before anything trusts it, without the evaluators or any file
it names: a record holds up only where a live evaluation would have accepted what it says. It
gives the assessment and each task of the record (:class:`RecordedTask`: how it ended, its time
and memory, what an evaluation measured).
:func:`peak_memory` reads back the memory its tasks took, :func:`observed_stages` what its stages
used, :func:`unused_local` the local builds none of them read and :func:`unverified_edits` the
files of values set by parameters that no observation showed a stage read. See
https://key4hep.github.io/k4Opt/reference/outputs/.

Typical use::

    from k4opt.record import CheckedRecord

    summary = json.loads(Path("runs/7mm/summary.json").read_text())
    record = CheckedRecord.from_summary(load_problem("problem.yaml"), summary)
    record.assessment.feasible  # True, False or None (not assessed)
    record.measurements  # every measurement of each valid evaluation, by MetricRef
"""

from k4opt.record.assess import Assessment, CheckedRecord, Limit, ObjectiveValue
from k4opt.record.errors import RecordError
from k4opt.record.results import CandidateRecord, PeakMemory, RecordedTask, TaskResult
from k4opt.record.write import (
    SUMMARY_NAME,
    observed_stages,
    peak_memory,
    recorded_inputs,
    unused_local,
    unverified_edits,
)

__all__ = [
    "SUMMARY_NAME",
    "Assessment",
    "CandidateRecord",
    "CheckedRecord",
    "Limit",
    "ObjectiveValue",
    "PeakMemory",
    "RecordError",
    "RecordedTask",
    "TaskResult",
    "observed_stages",
    "peak_memory",
    "recorded_inputs",
    "unused_local",
    "unverified_edits",
]
