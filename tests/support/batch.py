"""A fake batch system for tests: :class:`FakeJobs`, a :class:`~k4opt.execution.batch.JobManager`
that runs each job as a detached process of this machine, in a node's environment of its own.

Nothing of a job is mocked: it runs the very command the batch backend submits (the recipe's
launcher, then the portable job), from its job file, claims its attempt and writes its outcome
beside it; the fake only plays the batch system around it. Its queue and history are files in its
``schedd`` directory (``jobs/ID.job.json``, what was submitted; ``jobs/ID.run.json``, what the job's
wrapper, :mod:`tests.support.fake_batch_job`, says of it), so that another :class:`FakeJobs` on the
same directory, in another process (a coordinator started again after a crash), sees the same jobs.

Faults are injected deterministically:

* of a job (:attr:`FakeJobs.faults`): by its task's label, a list of fault dicts for its first,
  second, ... submission (``"*"`` for any task), as :mod:`tests.support.fake_batch_job` reads them
  (``delay``, ``evict`` and ``restart``, ``hold``, ``kill``, ``duplicate``, ``lose``,
  ``truncate``, ``incomplete``), plus ``node``: variables of the node's environment, over
  :data:`NODE`; ``hide``: :meth:`FakeJobs.query` no longer knows the job by its id, only
  :meth:`FakeJobs.find` by its tags while it is live; ``exceeded``: the limit (``memory``,
  ``disk``, ``runtime``) the batch system says a held or removed job went beyond;
* of the batch system (:attr:`FakeJobs.calls`): by call (``submit``, ``query``, ``find``,
  ``remove``), a list of what its first, second, ... call does: ``None`` (answers), ``"down"``
  (raises :class:`~k4opt.execution.batch.SchedulerError` at once), ``"hang"`` (raises after
  :attr:`FakeJobs.call_timeout`, as a bounded call does), ``"refused"`` (``submit`` answers that
  it never takes the job), ``"ambiguous"`` (``submit`` creates the job, then raises), ``"late"``
  (``submit`` raises, and creates the job a moment later);
* around a submission: :attr:`FakeJobs.before` and :attr:`FakeJobs.after` are called with the
  request, before it reaches the batch system and once it did (a coordinator that dies there).
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Collection, Mapping
from pathlib import Path
from typing import Any

from k4opt.execution import _placement
from k4opt.execution.batch import (
    JobInfo,
    JobRequest,
    JobState,
    JobTags,
    SchedulerError,
    SubmissionRefusedError,
)
from k4opt.execution.profiles import Profile
from k4opt.software import compared_variables
from k4opt.software.identity import is_credential
from k4opt.software.recipe import PASSED, Recipe

WRAPPER = Path(__file__).with_name("fake_batch_job.py")

SECRET = "k4opt-fake-node-secret-4f1d9a"
"""The value of the node's credentials: it must never be written anywhere by k4opt."""

NODE = {
    "_CONDOR_SLOT": "slot1_1",
    "_CONDOR_SCRATCH_DIR": "/pool/condor/dir_1234",
    "BATCH_SYSTEM": "fake",
    "LOGNAME": "k4opt-slot",  # a slot's own login name (or none): who runs, not what
    "OMP_NUM_THREADS": "7",
    "PYTHON_CPU_COUNT": "1",
    "KRB5CCNAME": f"FILE:/tmp/krb5cc_{SECRET}",
    "BEARER_TOKEN": SECRET,
    "MY_SERVICE_TOKEN": SECRET,
    "BASH_FUNC_k4opt_poison%%": "() { touch /tmp/k4opt-poisoned; }",
}
"""What a batch node sets for its jobs, none of which may reach a result or a file: its own
bookkeeping, thread counts, credentials and an exported shell function (``BASH_ENV`` is added by
:class:`FakeJobs`, naming a script that marks it ran)."""


class FakeJobs:
    """The fake batch system whose state is in ``schedd``."""

    name = "fake"

    def __init__(self, schedd: Path, call_timeout: float = 1.0) -> None:
        self.schedd = schedd
        self.runtime: float | None = None  # the most a job may run, as a batch system says it
        self.unreachable_paths: dict[Path, str] = {}  # paths its jobs would not see, and why
        self.closed = 0  # how many times it was closed
        self.jobs = schedd / "jobs"
        self.jobs.mkdir(parents=True, exist_ok=True)
        self.call_timeout = call_timeout
        self.late_after = 0.3  # seconds until a ``late`` submission makes its job
        self.faults: dict[str, list[dict[str, Any]]] = {}
        self.calls: dict[str, list[str | None]] = {}
        self.before: Callable[[JobRequest], None] | None = None
        self.after: Callable[[JobRequest], None] | None = None
        self.submitted: list[JobRequest] = []  # every request, in order
        self.processes: list[subprocess.Popen[bytes]] = []
        self._made: dict[str, int] = {}  # submissions by task label
        self._done: dict[str, int] = {}  # calls made, by kind
        self.poison = schedd / "poison.sh"
        self.poisoned = schedd / "poisoned"
        self.poison.write_text(f"touch {self.poisoned}\n")

    # the batch system's calls

    @property
    def where(self) -> dict[str, str]:
        return {"kind": "fake", "schedd": str(self.schedd)}

    def unreachable(self, paths: Collection[Path]) -> list[str]:
        return [self.unreachable_paths[path] for path in paths if path in self.unreachable_paths]

    def longer(self, seconds: float) -> str | None:
        return None

    def close(self) -> None:
        self.closed += 1

    def submit(self, request: JobRequest) -> str:
        if self.before is not None:
            self.before(request)
        self.submitted.append(request)
        how = self._call("submit")
        if how == "refused":
            raise SubmissionRefusedError("no account of this name", passes=False)
        if how == "late":
            timer = threading.Timer(self.late_after, self._create, (request,))
            timer.daemon = True
            timer.start()
            raise SchedulerError("the batch system did not answer in time (late)")
        job = self._create(request)
        if how == "ambiguous":
            raise SchedulerError("the answer to the submission was lost (ambiguous)")
        if self.after is not None:
            self.after(request)
        return job

    def query(self, ids: Collection[str]) -> Mapping[str, JobInfo]:
        self._call("query")
        known = {job.id: job for job in self._all() if job.id not in self._hidden()}
        return {job: known[job] for job in ids if job in known}

    def _hidden(self) -> set[str]:
        """The jobs :meth:`query` no longer knows by their id (``hide``): gone from the queue,
        to be found by their tag alone."""
        hidden = set()
        for path in self.jobs.glob("*.job.json"):
            try:
                record = json.loads(path.read_text())
            except ValueError:  # being written
                continue
            if record.get("hide"):
                hidden.add(record["id"])
        return hidden

    def find(self, owner: str, attempt: str | None = None) -> list[JobInfo]:
        """The owner's live jobs, or every job of one of its attempts, as a batch system's queue
        and history say them."""
        self._call("find")
        return [
            job
            for job in self._all()
            if job.tags.owner == owner
            and (job.tags.attempt == attempt if attempt is not None else job.state in _LIVE)
        ]

    def remove(self, ids: Collection[str]) -> None:
        self._call("remove")
        for job in ids:
            marker = self.jobs / f"{job}.removed"
            if (self.jobs / f"{job}.job.json").exists() and not marker.exists():
                marker.write_text("removed")
                run = self._run(job)
                pid = run.get("pid") if run else None
                if isinstance(pid, int) and _alive(pid):
                    with _gone():
                        os.kill(pid, signal.SIGTERM)

    # what tests look at

    def all(self) -> list[JobInfo]:
        """Every job, as :meth:`query` gives it, without any fault."""
        return self._all()

    def live(self) -> list[JobInfo]:
        return [job for job in self._all() if job.state in _LIVE]

    def shutdown(self) -> None:
        """Stop every job and what it runs: nothing of a test outlives it."""
        for path in self.jobs.glob("*.run.json"):
            run = json.loads(path.read_text())
            for pid in (run.get("pid"), *run.get("payloads", [])):
                if isinstance(pid, int):
                    with _gone():
                        os.killpg(pid, signal.SIGKILL)
        for process in self.processes:
            with _gone():
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()

    # inside

    def _call(self, kind: str) -> str | None:
        index = self._done.get(kind, 0)
        self._done[kind] = index + 1
        planned = self.calls.get(kind, [])
        how = planned[index] if index < len(planned) else None
        if how == "down":
            raise SchedulerError(f"the batch system cannot be reached ({kind})")
        if how == "hang":
            time.sleep(self.call_timeout)
            raise SchedulerError(f"the batch system did not answer within {self.call_timeout} s")
        return how

    def _create(self, request: JobRequest) -> str:
        label = request.tags.task
        count = self._made[label] = self._made.get(label, 0) + 1
        planned = self.faults.get(label) or self.faults.get("*") or []
        faults = dict(planned[count - 1]) if count <= len(planned) else {}
        node = {**NODE, "BASH_ENV": str(self.poison), **faults.pop("node", {})}
        number = 0
        while True:  # the next id, made exclusively: two processes never take the same
            number += 1
            path = self.jobs / f"{number}.job.json"
            try:
                descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                continue
            break
        job = str(number)
        env = {name: value for name, value in os.environ.items() if name in PASSED}
        env |= {"PATH": "/usr/bin:/bin", "TMPDIR": str(self.schedd / "tmp")} | node
        (self.schedd / "tmp").mkdir(exist_ok=True)
        record = {
            "id": job,
            "tags": {
                "owner": request.tags.owner,
                "workspace": request.tags.workspace,
                "task": request.tags.task,
                "attempt": request.tags.attempt,
            },
            "command": list(request.command),
            "log": str(request.log),
            "cpus": request.cpus,
            "memory": request.memory,
            "disk": request.disk,
            "env": env,
            "hide": bool(faults.pop("hide", False)),
            "exceeded": faults.pop("exceeded", None),
            "faults": faults,
        }
        with os.fdopen(descriptor, "w") as handle:
            json.dump(record, handle)
        with (self.schedd / f"wrapper-{job}.log").open("wb") as said:
            process = subprocess.Popen(
                [sys.executable, "-I", str(WRAPPER), str(self.schedd), job],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=said,
                start_new_session=True,
                env={"PATH": "/usr/bin:/bin"},
            )
        self.processes.append(process)
        return job

    def _run(self, job: str) -> dict[str, Any] | None:
        try:
            return json.loads((self.jobs / f"{job}.run.json").read_text())  # type: ignore[no-any-return]
        except FileNotFoundError:
            return None

    def _all(self) -> list[JobInfo]:
        for process in self.processes:
            process.poll()  # reaped: a wrapper that ended is no zombie
        found = []
        for path in sorted(self.jobs.glob("*.job.json"), key=lambda p: int(p.name.split(".")[0])):
            try:
                record = json.loads(path.read_text())
            except ValueError:  # being written
                continue
            job = record["id"]
            tags = JobTags(**record["tags"])
            run = self._run(job) or {}
            state, reason = JobState.QUEUED, None
            said = run.get("state")
            if said == "running":
                pid = run.get("pid")
                alive = isinstance(pid, int) and _alive(pid)
                state = JobState.RUNNING if alive else JobState.ENDED
            elif said == "ended":
                state = JobState.ENDED
            elif said == "held":
                state, reason = JobState.HELD, run.get("reason")
            elif said == "removed":
                state, reason = JobState.REMOVED, run.get("reason")
            if (self.jobs / f"{job}.removed").exists() and state is not JobState.ENDED:
                state, reason = JobState.REMOVED, reason or "removed"
            exceeded = (
                record.get("exceeded") if state in (JobState.HELD, JobState.REMOVED) else None
            )
            found.append(
                JobInfo(
                    job,
                    tags,
                    state,
                    run.get("exit_code") if state is JobState.ENDED else None,
                    run.get("starts", 0),
                    run.get("started"),
                    reason,
                    host=run.get("host"),
                    memory=record.get("memory"),
                    exceeded=exceeded,
                )
            )
        return found


_LIVE = (JobState.QUEUED, JobState.RUNNING, JobState.HELD)


def _gone() -> contextlib.suppress:
    """Suppress the errors of signaling a process that is gone, or not ours."""
    return contextlib.suppress(ProcessLookupError, PermissionError)


def _alive(pid: int) -> bool:
    """Whether ``pid`` runs: neither gone nor a zombie."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    return stat.rpartition(")")[2].split()[0] != "Z"


def launch_of(
    profile: Profile,
    jobs: int,
    copy: _placement.Copied | None = None,
    cwd: Path | None = None,
) -> dict[str, Any]:
    """The launch of a command on ``profile``, whose environment is kept as that command does, with
    a ``copy`` (one that is not there, if not given) and run in ``cwd`` (by default this one)."""
    kept = _placement.keep_environment(profile, lambda paths: [])
    copy = copy or _placement.Copied(Path("/copies"), "workspace-0", (), Path("/workspace"), {})
    return _placement.launch_of(profile, jobs, copy, kept, cwd or Path.cwd())


def recipe_for_this_process() -> Recipe:
    """A recipe that makes this process's environment again from a node's, for tests alone: an
    ``export`` of each variable but the credentials, those a node passes on and those a shell sets
    itself. A recipe a person writes sources the setup of the software instead; this one stands
    for it, so that the session's software is what the jobs check."""
    shell = {"_", "PWD", "OLDPWD", "SHLVL"}
    lines, made = [], set(PASSED)
    for name, value in sorted(os.environ.items()):
        function = name.removeprefix("BASH_FUNC_").removesuffix("%%")
        if name.startswith("BASH_FUNC_") and name.endswith("%%") and function.isidentifier():
            lines.append(f"{function} {value}\nexport -f {function}")  # an exported function
        elif name in PASSED or name in shell or is_credential(name) or not name.isidentifier():
            continue
        else:
            lines.append(f"export {name}={_quoted(value)}")
        made.add(name)
    assert set(compared_variables()) <= made, set(compared_variables()) - made
    return Recipe(tuple(lines))


def _quoted(value: str) -> str:
    return "'" + value.replace("'", "'\"'\"'") + "'"
