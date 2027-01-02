"""Internal: where and how the tasks of candidates run.

A backend executes task descriptions (:class:`~k4opt.execution._tasks.TaskSpec`) and returns what
they left behind (:class:`~k4opt.execution._tasks.TaskOutcome`); which task runs when is the
scheduler's to decide (:mod:`k4opt.execution._schedule`), and what becomes of the results, the
coordinator's. A backend never publishes a record, never touches an optimizer's storage and
holds nothing of a candidate but the place of its workspace, from :meth:`Backend.open` to
:meth:`Backend.close_workspace`.

:class:`InlineBackend` runs each task at once, in the caller's thread, one at a time.
:class:`~k4opt.execution._process.ProcessBackend` runs each task in a worker process of this
machine, as many at once as it has workers.
:class:`~k4opt.execution.batch._backend.BatchBackend` runs each as a job of a batch system
(:mod:`k4opt.execution.batch`).

Every task handed to a backend runs as one attempt (:attr:`Handle.attempt`), and every completion
names the attempt it is of, so that the coordinator tells the attempt it waits for from one it gave
up. A backend may lose an attempt: it then ends with a :class:`~k4opt.execution.errors.LostError`,
which says nothing about the candidate, and the coordinator runs the task again as a new attempt, at
most :attr:`Backend.retries` times. Canceling an attempt gives it up: the coordinator never accepts
it, whether or not it still runs somewhere.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from k4opt.execution._attempts import claim
from k4opt.execution._instances import _Bound
from k4opt.execution._tasks import Observations, SessionContext, TaskOutcome, TaskSpec, Workspace
from k4opt.execution._work import execute_task
from k4opt.execution.errors import ResourceLossError
from k4opt.execution.tasks import Kind, TaskId


@dataclass(frozen=True, slots=True)
class Handle:
    """An attempt handed to a backend: ``attempt`` of the task ``task`` of the candidate whose
    workspace is ``workspace`` (``None`` for a task that writes nothing, which runs as no
    attempt). ``job`` is what the backend knows it by, if anything (a batch system's job id):
    provenance, not part of what tells attempts apart."""

    workspace: str
    task: TaskId
    attempt: str | None = None
    job: str | None = field(default=None, compare=False)


class Left:
    """What a backend gives for an attempt that ended where it ran, having written its outcome
    beside its directory: the coordinator takes it from that file (:data:`LEFT`)."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "LEFT"


LEFT = Left()
"""The attempt ended where it ran: its outcome is its file
(:func:`~k4opt.execution._attempts.read_outcome`), which the coordinator reads."""


class Exceeded(Left):
    """What a backend gives for an attempt that ended where it ran, having written its outcome,
    whose job its batch system says went beyond one of its limits (``lost``): the coordinator
    takes the outcome from its file, and the limit where the outcome is no success
    (:func:`~k4opt.execution._drive._left`)."""

    __slots__ = ("lost",)

    def __init__(self, lost: ResourceLossError) -> None:
        self.lost = lost

    def __repr__(self) -> str:
        return f"Exceeded({self.lost})"


type Completion = tuple[Handle, TaskOutcome | Exception | Left, Observations]
"""An attempt that ended: what it left behind, :data:`LEFT` if that is in its outcome file, or the
exception that stops its candidate (a :class:`~k4opt.execution.errors.LostError` if the attempt was
lost)."""


class Backend(Protocol):
    """Executes the tasks of candidates.

    ``capacity`` is how many slots the scheduler may keep busy with this backend, and
    :meth:`cost` how many a task holds that keeps ``cpus`` processors busy (its
    :attr:`~k4opt.execution._work.TaskSpec.cpus`). ``retries`` is how many new attempts of a task
    the coordinator makes after it lost one. A task is submitted only once the workspace of its
    candidate is open; ``seen`` are the stats of the files the task's reads made, taken where
    they were made. :meth:`wait` returns the attempts that ended, each named by the handle
    :meth:`submit` returned, with what it left behind and the stats of what it made, or the
    exception that stops its candidate. :meth:`cancel` gives the attempts up: none of them is
    reported any more, and each is stopped, or asked to stop, before it returns; one that still
    runs somewhere can only fill its own attempt's directory, which nobody reads.
    """

    @property
    def capacity(self) -> int: ...

    @property
    def retries(self) -> int: ...

    def cost(self, cpus: int) -> int: ...

    def open(self, workspace: Workspace) -> None: ...

    def submit(self, spec: TaskSpec, seen: Observations) -> Handle: ...

    def wait(self, timeout: float) -> list[Completion]: ...

    def cancel(self, handles: Collection[Handle]) -> None: ...

    def close_workspace(self, workspace: str) -> None: ...

    def close(self) -> None: ...


def claimed(spec: TaskSpec, root: Path | None) -> None:
    """Claim the attempt ``spec`` runs as, in the workspace ``root`` here, before anything of it
    runs (:func:`~k4opt.execution._attempts.claim`): whatever executes a task claims it, so that
    a second execution of the same attempt writes nothing. Raises
    :class:`~k4opt.execution._attempts.ClaimedError`. A task that writes nothing has no attempt."""
    directory = spec.task.directory
    if spec.attempt is not None and root is not None and directory is not None:
        claim(root, directory, spec.attempt)


class InlineBackend:
    """Runs each task as it is submitted, in the caller's thread, one at a time, as k4opt has
    always evaluated a candidate: a measurement creates its instance of the implementation
    ``bound`` to it, as in a worker process. A task that raises ends with the exception, as a
    worker's does: it is the task's completion, written as its attempt's outcome, and the
    coordinator raises it again. Nothing it runs is lost unless the coordinator is."""

    capacity = 1
    retries = 0

    def __init__(self, context: SessionContext, bound: Mapping[TaskId, _Bound]) -> None:
        self._context = context
        self._bound = bound
        self._roots: dict[str, Path | None] = {}
        self._ended: list[Completion] = []

    def cost(self, cpus: int) -> int:
        return 1

    def open(self, workspace: Workspace) -> None:
        self._roots[workspace.id] = workspace.root

    def submit(self, spec: TaskSpec, seen: Observations) -> Handle:
        task = spec.task.id
        bound = self._bound[task] if task.kind is Kind.MEASUREMENT else None
        root = self._roots[spec.workspace]
        claimed(spec, root)
        ended: TaskOutcome | Exception
        try:
            ended, observed = execute_task(self._context, spec, root, seen, bound)
        except Exception as exc:  # it ended, raising, as a worker's task can: an outcome too
            ended, observed = exc, Observations()
        handle = Handle(spec.workspace, task, spec.attempt)
        self._ended.append((handle, ended, observed))
        return handle

    def wait(self, timeout: float) -> list[Completion]:
        ended, self._ended = self._ended, []
        return ended

    def cancel(self, handles: Collection[Handle]) -> None:
        """Nothing runs between calls: a task ends within :meth:`submit`."""
        cancelled = set(handles)
        self._ended = [ended for ended in self._ended if ended[0] not in cancelled]

    def close_workspace(self, workspace: str) -> None:
        self._roots.pop(workspace, None)

    def close(self) -> None:
        self._roots.clear()
        self._ended.clear()
