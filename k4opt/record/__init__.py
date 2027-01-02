"""Record component: what the evaluation of a candidate found, as its ``summary.json`` holds it.

A candidate's evaluation ends with a :class:`CandidateRecord`: the result of each task of its
plan (:class:`TaskResult`), the candidate's status and message derived from the required ones.
It is written as the run record ``summary.json`` (:data:`SUMMARY_NAME`, schema ``k4opt.run/1``).
:func:`unused_local` reads back the local builds none of its stages read. See
https://key4hep.github.io/k4Opt/reference/outputs/.
"""

from k4opt.record.results import CandidateRecord, PeakMemory, TaskResult
from k4opt.record.write import (
    SUMMARY_NAME,
    recorded_inputs,
    unused_local,
)

__all__ = [
    "SUMMARY_NAME",
    "CandidateRecord",
    "PeakMemory",
    "TaskResult",
    "recorded_inputs",
    "unused_local",
]
