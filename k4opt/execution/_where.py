"""Internal: where the tasks of a session run, as its ``workers`` say, and what follows from it.

``workers`` is ``"inline"`` (in the session's own process, one task after another), a number of
worker processes of this machine (``"auto"``: as many as its usable processors), or a
:class:`~k4opt.execution.batch.Batch` (jobs of a batch system). From it follow the backend the
session's tasks run on (:func:`started`), what a record says of how they ran (:func:`recorded`),
and the warnings of a machine that may not carry them (:func:`crowding`). None of it is part of
what is evaluated: a candidate's record is the same wherever its tasks ran.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

from k4opt.execution._binding import _Binding, task_cpus
from k4opt.execution._cpus import AUTO, INLINE, usable_cpus, usable_memory
from k4opt.execution._process import ProcessBackend
from k4opt.execution._tasks import SessionContext
from k4opt.execution._worker import SessionSpec
from k4opt.execution.batch import Batch
from k4opt.execution.batch._backend import BatchBackend
from k4opt.execution.errors import RunError
from k4opt.frozen import FrozenMap, Json
from k4opt.problem.plan import Kind

type Workers = int | Literal["auto", "inline"] | Batch
"""Where a session's tasks run, as a caller says it."""

type Where = int | Batch | None
"""Where a session's tasks run, settled: that many worker processes, a batch system, or
(``None``) the session's own process."""

PROGRAM_MEMORY = 2 * 1024**3
"""What k4opt expects one task that runs a program of the stack (ddsim, k4run) to take at its
peak, in bytes, for :func:`crowding`: CLD's simulation and reconstruction peak at 1.3 to
1.6 GiB."""


def settled(workers: Workers) -> Where:
    """Where ``workers`` says the tasks run: a :class:`~k4opt.execution.batch.Batch` as it is,
    the number of worker processes it says (for ``"auto"``, the processors this process may use),
    ``None`` for ``"inline"``. :class:`RunError` unless it is one of these."""
    if isinstance(workers, Batch):
        return workers
    if workers == INLINE:
        return None
    if workers == AUTO:
        return usable_cpus()
    if isinstance(workers, bool) or not isinstance(workers, int) or workers < 1:
        raise RunError(f"workers must be a positive integer, 'auto' or 'inline', got {workers!r}")
    return workers


def recorded(where: Where) -> Mapping[str, Json]:
    """What a record says of how its tasks ran (its ``execution``): provenance, which no identity
    or comparison of records reads."""
    if isinstance(where, Batch):
        return FrozenMap(
            {
                "backend": "batch",
                "jobs": where.jobs.name,
                "capacity": where.capacity,
                "recipe": where.recipe.sha256,
            }
        )
    if where is not None:
        return FrozenMap({"backend": "process", "workers": where})
    return FrozenMap({"backend": "inline"})


def started(
    where: Where, described: SessionSpec, context: SessionContext, binding: _Binding
) -> ProcessBackend | BatchBackend:
    """The backend of a session whose tasks run in worker processes or as jobs (``where``, not
    ``None``), checked before it is given: one worker is started and set up, or the recipe of a
    batch is probed, so that a session that cannot work refuses when it opens. The caller closes
    it."""
    backend: ProcessBackend | BatchBackend
    if isinstance(where, Batch):  # where its jobs run, as they will check it
        backend = BatchBackend(described, where, context, dict(binding.evaluations))
    else:
        assert where is not None
        backend = ProcessBackend(described, where)
    try:
        if isinstance(backend, BatchBackend):
            backend.probe()
        else:
            backend.start()
    except BaseException:
        backend.close()
        raise
    return backend


def crowding(binding: _Binding, where: Where) -> list[str]:
    """Why this machine may not carry the session's worker processes, if it may not: a
    simulation on more threads than there are workers or processors, more workers than
    processors, more programs at once than fit in memory. Nothing for a batch system, which
    places its jobs itself."""
    if isinstance(where, Batch):
        return []
    count, usable = where, usable_cpus()
    crowded = []
    slots = 1 if count is None else count
    for task in binding.plan.tasks:
        cpus = task_cpus(binding.contexts, task)
        beyond = f"more than the {usable} processors this process may use"
        if count is not None and cpus > count:
            crowded.append(
                f"{task.id.label} simulates with {cpus} threads, more than the {count} "
                f"worker(s) of the session: it runs alone, on {cpus} processors"
                + ("" if cpus <= usable else f", {beyond}")
            )
        elif cpus > usable:  # within the workers, which are then too many themselves
            crowded.append(f"{task.id.label} simulates with {cpus} threads, {beyond}")
    if slots > usable:
        crowded.append(
            f"{slots} workers, more than the {usable} processors this process may use: tasks "
            "will share processors"
        )
    return crowded + _memory(binding, count)


def _memory(binding: _Binding, workers: int | None) -> list[str]:
    """Why the session's workers may not fit in the memory this process may use, if they may
    not: as many programs of the stack (ddsim, k4run) at once as there are workers, each of
    :data:`PROGRAM_MEMORY`. k4opt reserves and limits no memory; a program the kernel kills for
    want of it is run again, and stops its candidate, without a verdict, if that keeps
    happening."""
    runs = any(task.given is None for task in binding.plan.of(Kind.STAGE))
    memory = usable_memory()
    if workers is None or not runs or memory is None:
        return []
    expected = workers * PROGRAM_MEMORY
    if expected <= memory:
        return []
    return [
        f"{workers} workers may run {workers} programs of the stack (ddsim, k4run) at once, about "
        f"{expected / 1024**3:.0f} GiB at {PROGRAM_MEMORY / 1024**3:.0f} GiB each, more than the "
        f"{memory / 1024**3:.1f} GiB this process may use: a program the kernel kills for "
        "memory runs again, and stops its candidate if it keeps being killed; fewer --workers?"
    ]
