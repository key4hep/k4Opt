"""Internal: where the tasks of a session run, as its ``workers`` say, and what follows from it.

``workers`` is ``"inline"`` (in the session's own process, one task after another), a number of
worker processes of this machine (``"auto"``: as many as its usable processors), or a
:class:`~k4opt.execution.batch.Batch` (jobs of a batch system). From it follow the backend the
session's tasks run on (:func:`started`), what a record says of how they ran (:func:`recorded`),
and the warnings of a machine that may not carry them (:func:`crowding`). None of it is part of
what is evaluated: a candidate's record is the same wherever its tasks ran.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Collection, Mapping
from pathlib import Path
from typing import Any, Literal

import k4opt
from k4opt.execution._binding import _Binding, task_cpus
from k4opt.execution._cpus import AUTO, INLINE, usable_cpus, usable_memory
from k4opt.execution._process import ProcessBackend
from k4opt.execution._tasks import GEOMETRY_TIMEOUT, SessionContext
from k4opt.execution._worker import SessionSpec
from k4opt.execution.batch import Batch
from k4opt.execution.batch._backend import BatchBackend
from k4opt.execution.errors import RunError
from k4opt.execution.spec import ProblemSpec
from k4opt.execution.tasks import Kind
from k4opt.frozen import FrozenMap, Json
from k4opt.terminal import duration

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


_CONTAINER: list[tuple[str, ...]] = [()]
"""The command of the container this process runs in, as its profile named it (empty: none)."""


def contained(command: tuple[str, ...]) -> None:
    """Say that this process runs in the container ``command`` started (empty: none), which its
    records say (:func:`recorded`)."""
    _CONTAINER[0] = tuple(command)


def container() -> tuple[str, ...]:
    """The command of the container this process runs in (:func:`contained`), empty if none."""
    return _CONTAINER[0]


_LAUNCH: list[Mapping[str, Any] | None] = [None]


def launched(launch: Mapping[str, Any] | None) -> None:
    """Say what this process was started with, as a command line settled it (``launch.json``)."""
    _LAUNCH[0] = launch


def launched_with() -> Mapping[str, Any] | None:
    """What the command line started this process with: its environment and where its code was
    copied, which a study keeps to be resumed on. ``None`` in a process of someone's own."""
    return _LAUNCH[0]


def recorded(where: Where) -> Mapping[str, Json]:
    """What a record says of how its tasks ran (its ``execution``): provenance, which no identity
    or comparison of records reads. The container the coordinator runs in, if any
    (:func:`contained`), is part of it."""
    said = _recorded(where)
    if not container():
        return said
    return FrozenMap({**dict(said), "container": tuple(container())})


def _recorded(where: Where) -> Mapping[str, Json]:
    if isinstance(where, Batch):
        # as it is when a record is written: a manager may learn its scheduler's name only once
        # it asked it something
        said: dict[str, Json] = {
            "backend": "batch",
            "jobs": where.jobs.name,
            "capacity": where.capacity,
            "recipe": where.recipe.sha256,
            "staging": where.staging,
            "where": FrozenMap(dict(where.jobs.where)),
        }
        said |= {
            key: value
            for key, value in (
                ("profile", where.profile),
                ("memory", where.memory),
                ("disk", where.disk),
            )
            if value is not None
        }
        return FrozenMap(said)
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


def paths(where: Where, baseline_files: Collection[Path], roots: Collection[Path]) -> list[Path]:
    """What the jobs of a batch system must see of this machine, at the same paths: the Python
    that runs k4opt and what it is installed in, k4opt itself, what the session keeps for its
    jobs, where it was started, and the session's own ``roots`` and files. None for a session
    that runs here."""
    if not isinstance(where, Batch):
        return []
    here = [
        Path(sys.executable),
        Path(sys.prefix),
        Path(k4opt.__file__).resolve().parent,
        Path(os.path.abspath(where.directory)),
        Path.cwd(),
    ]
    return list(dict.fromkeys([*here, *roots, *baseline_files]))


def fitting(binding: _Binding, spec: ProblemSpec, where: Where) -> list[str]:
    """What a batch system's run time makes of the session's time limits: :class:`RunError` for
    a task that may run longer than a job may (its ``timeout`` and what a job is left beyond
    it, :attr:`~k4opt.execution.batch.Timing.overrun`: it would be removed before its limit
    stopped it, which no record could tell from the batch system failing). A task without a
    limit of its own is bounded by the run time of its job, which the person chose: nothing to
    warn of. Nothing where jobs run as long as they need, or for a session that runs here."""
    most = where.jobs.runtime if isinstance(where, Batch) else None
    if not isinstance(where, Batch) or most is None:
        return []
    overrun, default = where.timing.overrun, binding.timeout
    limits: list[tuple[str, float | None]] = [("the geometry", GEOMETRY_TIMEOUT)]
    for task in binding.plan.of(Kind.STAGE):
        if task.given is None and task.id.sample is not None:
            stage = binding.contexts[task.id.sample].stages[task.id.name]
            if not stage.is_source:
                limits.append((task.id.label, default if stage.timeout is None else stage.timeout))
    limits += [
        (entry.binding, default if entry.timeout is None else entry.timeout)
        for entry in spec.evaluators
    ]
    late = [
        (label, limit) for label, limit in limits if limit is not None and limit + overrun > most
    ]
    if late:
        label, limit = max(late, key=lambda each: each[1])
        longer = where.jobs.longer(limit + overrun)
        raise RunError(
            f"{label} may run for {duration(limit)} (its timeout), and its job "
            f"{duration(overrun)} beyond that, but a job of the execution profile may run for "
            f"{duration(most)}: the batch system would remove it first"
            + (f"; {longer}" if longer else "; give the profile a longer run time")
        )
    return []


def _memory(binding: _Binding, workers: int | None) -> list[str]:
    """Why the session's workers may not fit in the memory this process may use, if they may
    not: as many programs of the stack (ddsim, k4run) at once as there are workers, each of
    :data:`PROGRAM_MEMORY`. k4opt reserves and limits no memory; a program the kernel kills for
    want of it is run again, and stops its candidate, without a verdict, if that keeps
    happening."""
    runs = any(
        task.given is None
        and task.id.sample is not None
        and not binding.contexts[task.id.sample].stages[task.id.name].is_source
        for task in binding.plan.of(Kind.STAGE)
    )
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
