"""HTCondor as k4opt's batch system: :class:`HTCondorJobs`, a
:class:`~k4opt.execution.batch.JobManager`.

Each attempt of a task runs as one HTCondor job, tagged with what it runs (``K4OptOwner``,
``K4OptWorkspace``, ``K4OptTask``, ``K4OptAttempt``), on a shared filesystem: the job reads the
session's files and writes its attempt's where the coordinator sees them, and HTCondor transfers
nothing of it. What HTCondor itself writes of a job (its event log, the job's output before k4opt's
launcher took it over) goes to :attr:`HTCondorSettings.directory`, which the schedd must be able to
write (AFS at CERN, whose schedds refuse such files on EOS).

k4opt reaches the schedd through a helper process (:mod:`k4opt.execution.batch._htcondor_client`)
run by the Python that has HTCondor's own bindings (``/usr/bin/python3`` by default, as at CERN), in
an
environment of its own: the Key4hep stack's libraries and Python never reach it, and k4opt does not
need the bindings itself. Every call is bounded (:attr:`HTCondorSettings.timeout`): one that does
not answer in time kills the helper, and the next call starts another, which reaches the same
schedd. A submission without an answer may have made its job all the same: the batch backend finds
it by its attempt's tag, never submitting it again.

The history of the schedd is read only for jobs k4opt submitted in this process, by their ids or
their attempt's tags, and never further back than a margin before the earliest of their
submissions (:data:`HISTORY_MARGIN`): the history is scanned newest first, and a job cannot leave
the queue before it was submitted. A job HTCondor started again after an eviction is removed by
the schedd itself (``periodic_remove``) when no coordinator looks, and by the backend when one
does: its attempt runs as a new one, never twice.
"""

from __future__ import annotations

import contextlib
import getpass
import json
import math
import os
import re
import selectors
import signal
import subprocess
import time
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from k4opt.execution.batch import (
    Exceeded,
    JobInfo,
    JobRequest,
    JobState,
    JobTags,
    SchedulerError,
    register_manager,
)
from k4opt.execution.errors import RunError
from k4opt.software.identity import is_credential

CLIENT = Path(__file__).with_name("_htcondor_client.py")
"""The helper process's program, run as a script by the bindings' Python."""

FLAVOURS = {
    "espresso": 20 * 60,
    "microcentury": 60 * 60,
    "longlunch": 2 * 3600,
    "workday": 8 * 3600,
    "tomorrow": 24 * 3600,
    "testmatch": 3 * 24 * 3600,
    "nextweek": 7 * 24 * 3600,
}
"""CERN's job flavours (``+JobFlavour``) and the run time each allows, in seconds."""

HISTORY_MARGIN = 2 * 3600.0
"""How long before the earliest submission of the jobs it looks for a search of the history goes
back, in seconds: what a job's record may be written after the change of state it records."""

PERIODIC_REMOVE = "NumJobStarts > 1 || (JobStatus == 1 && NumJobStarts > 0)"
"""Remove a job that started more than once, or waits to start again: HTCondor's own restart
after an eviction, which k4opt never takes (its attempt runs as a new one)."""

REMOVED_BY = "k4opt"
"""How the reason of every removal k4opt asks for begins."""

_MAX_ANSWER = 16 * 1024**2  # bytes of one answer of the helper
_TAG = re.compile(r"[A-Za-z0-9._/+:=-]+")  # what a tag may hold: ids and labels, nothing to escape

_PROJECTION = [
    "ClusterId",
    "ProcId",
    "Owner",
    "JobStatus",
    "ExitCode",
    "ExitBySignal",
    "NumJobStarts",
    "JobCurrentStartDate",
    "EnteredCurrentStatus",
    "HoldReason",
    "HoldReasonCode",
    "HoldReasonSubCode",
    "RemoveReason",
    "RemoteHost",
    "LastRemoteHost",
    "RequestMemory",
    "MemoryUsage",
    "K4OptOwner",
    "K4OptWorkspace",
    "K4OptTask",
    "K4OptAttempt",
]

_STATES = {
    1: JobState.QUEUED,
    2: JobState.RUNNING,
    3: JobState.REMOVED,
    4: JobState.ENDED,
    5: JobState.HELD,
    6: JobState.RUNNING,  # transferring its output
    7: JobState.RUNNING,  # suspended
}

_ALLOWED_COMMANDS = {"accounting_group", "accounting_group_user", "requirements"}
"""The submit commands a profile may add (``htcondor: submit:``), besides custom attributes."""

_PROTECTED = {
    "cmd",
    "executable",
    "args",
    "arguments",
    "iwd",
    "initialdir",
    "out",
    "output",
    "err",
    "error",
    "userlog",
    "log",
    "jobuniverse",
    "universe",
    "shouldtransferfiles",
    "should_transfer_files",
    "transferexecutable",
    "transfer_executable",
    "transferinput",
    "transfer_input_files",
    "transferoutput",
    "transfer_output_files",
    "whentotransferoutput",
    "when_to_transfer_output",
    "maxretries",
    "max_retries",
    "leavejobinqueue",
    "leave_in_queue",
    "hold",
    "queue",
    "env",
    "environment",
    "getenv",
    "jobflavour",
    "maxruntime",
    "sendcredential",
}
"""Job-ad attributes and submit commands (lower case) k4opt sets itself, which no profile may set:
what the job runs, where its files go, what it transfers, its retries, its environment, its
limits."""

_PROTECTED_PREFIXES = ("periodic", "periodic_", "onexit", "on_exit", "request", "k4opt")


@dataclass(frozen=True, slots=True)
class HTCondorSettings:
    """How k4opt submits to HTCondor, as an execution profile's ``htcondor:`` says it.

    ``directory`` holds what HTCondor writes of each job (``jobs/OWNER/ATTEMPT.log``, ``.out``,
    ``.err``) and the helper's own log: a directory the schedd can write and every machine reads
    (AFS at CERN). ``flavour`` (CERN's ``+JobFlavour``) or ``max_runtime`` (seconds,
    ``+MaxRuntime``) say how long a job may run; ``schedd`` and ``pool`` which schedd it is
    submitted to (``None``: the machine's default); ``python`` the interpreter with HTCondor's
    bindings; ``timeout`` how long a call may take, in seconds; ``submit`` further submit commands
    of a site (custom attributes, an accounting group, requirements), never one k4opt sets itself;
    ``credential`` whether each job is given the user's Kerberos credential (AFS, EOS)."""

    directory: Path
    flavour: str | None = None
    max_runtime: int | None = None
    schedd: str | None = None
    pool: str | None = None
    python: str = "/usr/bin/python3"
    timeout: float = 60.0
    submit: Mapping[str, str] = field(default_factory=dict)
    credential: bool = True

    def __post_init__(self) -> None:
        if self.flavour is not None and self.max_runtime is not None:
            raise RunError("htcondor: give a flavour or a max_runtime, not both")
        if self.flavour is not None and self.flavour not in FLAVOURS:
            raise RunError(
                f"htcondor: unknown flavour {self.flavour!r}; one of {', '.join(FLAVOURS)}"
            )
        if self.max_runtime is not None and (
            isinstance(self.max_runtime, bool)
            or not isinstance(self.max_runtime, int)
            or self.max_runtime < 1
        ):
            raise RunError("htcondor: max_runtime must be a positive number of seconds")
        if not self.timeout > 0:
            raise RunError("htcondor: timeout must be positive")
        extras(self.submit)  # refused now, not at the first submission


def extras(submit: Mapping[str, str]) -> dict[str, str]:
    """The submit commands of a site (``htcondor: submit:``), checked: custom attributes
    (``+Name``, ``MY.Name``) and :data:`_ALLOWED_COMMANDS`, none of which names what k4opt sets
    itself, however it is spelled. :class:`~k4opt.execution.RunError` otherwise."""
    checked = {}
    for key, value in submit.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise RunError(f"htcondor: submit: {key!r}: give each value as a string")
        name = key.strip()
        lower = name.lower()
        custom = lower.startswith("+") or lower.startswith("my.")
        attribute = lower[1:] if lower.startswith("+") else lower[3:] if custom else lower
        if (
            attribute in _PROTECTED
            or attribute.startswith(_PROTECTED_PREFIXES)
            or (not custom and lower not in _ALLOWED_COMMANDS)
        ):
            raise RunError(
                f"htcondor: submit: {key!r} is not for a profile to set: k4opt sets what a job "
                "runs, its files, its transfers, its retries and its limits itself; a profile "
                "may add custom attributes (+Name, MY.Name) and "
                + ", ".join(sorted(_ALLOWED_COMMANDS))
            )
        if "\n" in value:
            raise RunError(f"htcondor: submit: {key!r}: a value is one line")
        checked["MY." + name[1:] if lower.startswith("+") else name] = value
    return checked


def quoted(value: str) -> str:
    """``value`` as a ClassAd string literal, as ``classad2.quote`` writes it."""
    if any(ord(char) < 32 for char in value):
        raise ValueError(f"{value!r}: a ClassAd string holds no control character here")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def arguments(argv: Collection[str]) -> str:
    """``argv`` in the quoted syntax of HTCondor's ``arguments`` command: the whole in double
    quotes, each argument with a space or a quote in single quotes, quotes doubled.
    :class:`ValueError` for an argument with a newline, which no job's arguments can hold."""
    words = []
    for arg in argv:
        if "\n" in arg or "\r" in arg:
            raise ValueError(f"{arg!r}: an argument of an HTCondor job holds no newline")
        word = arg.replace('"', '""').replace("'", "''")
        if not word or any(char in word for char in " \t'"):
            word = f"'{word}'"
        words.append(word)
    return '"' + " ".join(words) + '"'


def _tag(value: str) -> str:
    if not _TAG.fullmatch(value):
        raise ValueError(f"{value!r} is no tag k4opt gives a job")
    return value


class HTCondorJobs:
    """The jobs of one HTCondor schedd, as the :class:`~k4opt.execution.batch.JobManager` of a
    batch session (:mod:`k4opt.execution.batch`), submitted as the user who runs k4opt."""

    name = "htcondor"

    def __init__(self, settings: HTCondorSettings) -> None:
        self.settings = settings
        self._user = getpass.getuser()
        self._schedd: str | None = settings.schedd  # once the first helper said it
        self._helper: subprocess.Popen[bytes] | None = None
        self._selector: selectors.DefaultSelector | None = None
        self._buffer = b""
        self._submitted: dict[str, float] = {}  # when each job, and each attempt, was submitted
        self._credential = 0.0  # when the user's credential was last given to the schedd

    # what a manager says of itself

    @property
    def where(self) -> dict[str, str]:
        where = {"kind": "htcondor", "user": self._user, "python": self.settings.python}
        schedd = self._schedd or self.settings.schedd
        if schedd:
            where["schedd"] = schedd
        if self.settings.pool:
            where["pool"] = self.settings.pool
        return where

    @property
    def runtime(self) -> float | None:
        if self.settings.flavour is not None:
            return float(FLAVOURS[self.settings.flavour])
        if self.settings.max_runtime is not None:
            return float(self.settings.max_runtime)
        return None

    def unreachable(self, paths: Collection[Path]) -> list[str]:
        from k4opt.execution.batch._mounts import local_paths

        return local_paths(paths)

    # the batch system's calls

    def submit(self, request: JobRequest) -> str:
        tags = request.tags
        self._submitted[f"attempt:{tags.attempt}"] = time.time()
        if self.settings.credential and time.time() - self._credential > 3600:
            self._call("credential", {})  # as condor_submit does, at most hourly
            self._credential = time.time()
        answer = self._call("submit", {"description": self.description(request)})
        if not isinstance(answer, dict) or not isinstance(answer.get("cluster"), int):
            raise SchedulerError(f"the schedd answered a submission with {answer!r}")
        job = f"{answer['cluster']}.0"
        self._submitted[job] = self._submitted[f"attempt:{tags.attempt}"]
        return job

    def description(self, request: JobRequest) -> dict[str, str]:
        """The submit description of the job of ``request``."""
        tags, settings = request.tags, self.settings
        logs = settings.directory / "jobs" / _tag(tags.owner)
        attempt = _tag(tags.attempt)
        command = list(request.command)
        if not command or not os.path.isabs(command[0]):
            raise ValueError(f"a job's program is an absolute path, got {command[:1]!r}")
        description = {
            "universe": "vanilla",
            "executable": command[0],
            "arguments": arguments(command[1:]),
            "transfer_executable": "false",
            "should_transfer_files": "NO",
            "initialdir": str(logs),
            "log": str(logs / f"{attempt}.log"),
            "output": str(logs / f"{attempt}.out"),
            "error": str(logs / f"{attempt}.err"),
            "request_cpus": str(request.cpus),
            "periodic_remove": PERIODIC_REMOVE,
            "MY.K4OptOwner": quoted(_tag(tags.owner)),
            "MY.K4OptWorkspace": quoted(_tag(tags.workspace)),
            "MY.K4OptTask": quoted(_tag(tags.task)),
            "MY.K4OptAttempt": quoted(attempt),
        }
        if request.memory is not None:
            description["request_memory"] = str(math.ceil(request.memory / 1024**2))  # MiB
        if request.disk is not None:
            description["request_disk"] = str(math.ceil(request.disk / 1024))  # KiB
        if settings.credential:
            description["MY.SendCredential"] = "true"
        if settings.flavour is not None:
            description["MY.JobFlavour"] = quoted(settings.flavour)
        if settings.max_runtime is not None:
            description["MY.MaxRuntime"] = str(settings.max_runtime)
        for key, value in extras(settings.submit).items():
            if key == "requirements" and "requirements" in description:
                value = f"({description['requirements']}) && ({value})"
            description[key] = value
        logs.mkdir(parents=True, exist_ok=True)
        return description

    def query(self, ids: Collection[str]) -> Mapping[str, JobInfo]:
        wanted = {job: _id(job) for job in ids}
        if not wanted:
            return {}
        found = self._jobs(
            self._call("query", {"constraint": self._mine(), "projection": _PROJECTION})
        )
        known = {job: found[job] for job in wanted if job in found}
        missing = [job for job in wanted if job not in known]
        if missing:
            ids_ = " || ".join(
                f"(ClusterId == {cluster} && ProcId == {proc})"
                for cluster, proc in (wanted[job] for job in missing)
            )
            history = self._history(f"{self._mine()} && ({ids_})", missing, len(missing))
            known |= {job: history[job] for job in missing if job in history}
        return known

    def find(self, owner: str, attempt: str | None = None) -> list[JobInfo]:
        constraint = f"{self._mine(owner)}"
        if attempt is not None:
            constraint += f" && K4OptAttempt == {quoted(_tag(attempt))}"
        queued = self._jobs(
            self._call("query", {"constraint": constraint, "projection": _PROJECTION}), owner
        )
        if attempt is None:
            return [job for job in queued.values() if job.state in _LIVE]
        found = dict(queued)
        if f"attempt:{attempt}" in self._submitted:
            for job, info in self._history(constraint, [f"attempt:{attempt}"], 2, owner).items():
                found.setdefault(job, info)
        return [info for info in found.values() if info.tags.attempt == attempt]

    def remove(self, ids: Collection[str]) -> None:
        jobs = sorted({f"{cluster}.{proc}" for cluster, proc in (_id(job) for job in ids)})
        if jobs:
            self._call("remove", {"ids": jobs, "reason": f"{REMOVED_BY}: given up"})

    def close(self) -> None:
        """End the helper: asked to, then killed if it does not."""
        helper, self._helper = self._helper, None
        if self._selector is not None:
            self._selector.close()
            self._selector = None
        self._buffer = b""
        if helper is None:
            return
        with contextlib.suppress(OSError):
            assert helper.stdin is not None
            helper.stdin.write(b'{"op": "quit"}\n')
            helper.stdin.flush()
            helper.stdin.close()
        try:
            helper.wait(2.0)
        except subprocess.TimeoutExpired:
            _kill(helper)
        with contextlib.suppress(OSError):
            if helper.stdout is not None:
                helper.stdout.close()

    # inside

    def _mine(self, owner: str | None = None) -> str:
        """The constraint of the user's jobs submitted by k4opt (of ``owner``, if given)."""
        constraint = f"Owner == {quoted(self._user)} && K4OptAttempt =!= undefined"
        if owner is not None:
            constraint += f" && K4OptOwner == {quoted(_tag(owner))}"
        return constraint

    def _history(
        self, constraint: str, keys: Collection[str], match: int, owner: str | None = None
    ) -> dict[str, JobInfo]:
        """The jobs of ``constraint`` in the history, read no further back than
        :data:`HISTORY_MARGIN` before the earliest submission of ``keys`` (job ids, or
        ``attempt:ID``), at most ``match`` of them."""
        times = [self._submitted[key] for key in keys if key in self._submitted]
        if not times:  # nothing this process submitted: it cannot be in the history
            return {}
        cutoff = int(min(times) - HISTORY_MARGIN)
        answer = self._call(
            "history",
            {
                "constraint": constraint,
                "projection": _PROJECTION,
                "match": match,
                "since": f"EnteredCurrentStatus < {cutoff}",
            },
        )
        return self._jobs(answer, owner)

    def _jobs(self, answer: Any, owner: str | None = None) -> dict[str, JobInfo]:
        """The jobs of an answer of the helper, each by its id; an ad that is not of this user,
        of k4opt (of ``owner``, if given), or lacks what its state needs is left out: unknown.
        Of one job given twice, the latest."""
        if not isinstance(answer, list):
            raise SchedulerError(f"the schedd answered with {type(answer).__name__}, not jobs")
        found: dict[str, tuple[float, JobInfo]] = {}
        for ad in answer:
            info = _info(ad, self._user) if isinstance(ad, dict) else None
            if info is None or (owner is not None and info.tags.owner != owner):
                continue
            entered = ad.get("EnteredCurrentStatus")
            when = float(entered) if isinstance(entered, int | float) else 0.0
            if info.id not in found or when >= found[info.id][0]:
                found[info.id] = (when, info)
        return {job: info for job, (_, info) in found.items()}

    def _call(self, op: str, request: Mapping[str, Any]) -> Any:
        """The answer of the helper to ``op``, within :attr:`HTCondorSettings.timeout` seconds
        (the helper started first if there is none); :class:`SchedulerError` if it gives none in
        time (the helper is then killed), says it failed, or is no answer."""
        deadline = time.monotonic() + self.settings.timeout
        try:
            helper = self._started(deadline)
            assert helper.stdin is not None
            helper.stdin.write(json.dumps({"op": op, **request}).encode() + b"\n")
            helper.stdin.flush()
            said = self._answer(deadline)
        except SchedulerError:
            self._abandon()
            raise
        except OSError as exc:  # it died, its pipe closed
            self._abandon()
            raise SchedulerError(f"the HTCondor helper ended: {exc}") from None
        if "error" in said:
            raise SchedulerError(f"HTCondor: {said['error']}")
        return said.get("ok")

    def _started(self, deadline: float) -> subprocess.Popen[bytes]:
        """The helper, started now if there is none, once it said which schedd it reached."""
        if self._helper is not None and self._helper.poll() is None:
            return self._helper
        self._abandon()
        settings = self.settings
        settings.directory.mkdir(parents=True, exist_ok=True)
        log = settings.directory / "htcondor-client.log"
        with open(log, "ab") as said:
            os.chmod(log, 0o600)
            self._helper = subprocess.Popen(
                [
                    settings.python,
                    "-I",
                    str(CLIENT),
                    str(os.getpid()),
                    json.dumps({"schedd": self._schedd, "pool": settings.pool}),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=said,
                env=_environment(),
                start_new_session=True,  # Ctrl-C reaches k4opt alone, whose cleanup asks it
                cwd="/",
            )
        assert self._helper.stdout is not None
        os.set_blocking(self._helper.stdout.fileno(), False)
        self._selector = selectors.DefaultSelector()
        self._selector.register(self._helper.stdout, selectors.EVENT_READ)
        self._buffer = b""
        first = self._answer(deadline)
        if "error" in first:
            raise SchedulerError(f"HTCondor: {first['error']}")
        reached = first.get("ok", {}).get("schedd")
        if isinstance(reached, str) and reached:
            self._schedd = reached
        return self._helper

    def _answer(self, deadline: float) -> dict[str, Any]:
        """The next line the helper writes, as JSON, by ``deadline``."""
        assert self._helper is not None
        assert self._helper.stdout is not None
        assert self._selector is not None
        while b"\n" not in self._buffer:
            left = deadline - time.monotonic()
            if left <= 0:
                raise SchedulerError(f"HTCondor did not answer within {self.settings.timeout:g} s")
            if not self._selector.select(left):
                continue
            chunk = os.read(self._helper.stdout.fileno(), 1 << 16)
            if not chunk:
                raise SchedulerError("the HTCondor helper ended without an answer")
            self._buffer += chunk
            if len(self._buffer) > _MAX_ANSWER:
                raise SchedulerError("the HTCondor helper's answer is too long")
        line, _, self._buffer = self._buffer.partition(b"\n")
        try:
            said = json.loads(line)
        except ValueError:
            raise SchedulerError("the HTCondor helper's answer cannot be read") from None
        if not isinstance(said, dict):
            raise SchedulerError("the HTCondor helper's answer cannot be read")
        return said

    def _abandon(self) -> None:
        """Kill the helper, if any, whatever it does: the next call starts another."""
        helper, self._helper = self._helper, None
        if self._selector is not None:
            self._selector.close()
            self._selector = None
        self._buffer = b""
        if helper is not None:
            _kill(helper)


_LIVE = (JobState.QUEUED, JobState.RUNNING, JobState.HELD)


def _id(job: str) -> tuple[int, int]:
    cluster, dot, proc = job.partition(".")
    if not (cluster.isdigit() and dot and proc.isdigit()):
        raise ValueError(f"{job!r} is no HTCondor job id")
    return int(cluster), int(proc)


def _kill(helper: subprocess.Popen[bytes]) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(helper.pid, signal.SIGKILL)
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        helper.wait(5.0)
    for pipe in (helper.stdin, helper.stdout):
        with contextlib.suppress(OSError):
            if pipe is not None:
                pipe.close()


def _environment() -> dict[str, str]:
    """What the helper is given of this process's environment: who runs it, the credentials,
    HTCondor's own configuration, the system's ``PATH``; nothing of a software stack."""
    keep = {"HOME", "USER", "LOGNAME", "CONDOR_CONFIG", "TMPDIR"}
    env = {
        name: value
        for name, value in os.environ.items()
        if name in keep or name.startswith("_CONDOR_") or is_credential(name)
    }
    env["PATH"] = "/usr/bin:/bin"
    return env


def _number(ad: Mapping[str, Any], name: str) -> float | None:
    value = ad.get(name)
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def _host(ad: Mapping[str, Any]) -> str | None:
    for name in ("RemoteHost", "LastRemoteHost"):
        value = ad.get(name)
        if isinstance(value, str) and value:
            return value.rpartition("@")[2]
    return None


RUNTIME_REMOVAL = re.compile(r"wall ?time exceeded", re.IGNORECASE)
"""What the reason of a removal by CERN's runtime policy holds: "Job removed by
SYSTEM_PERIODIC_REMOVE due to wall time exceeded allowed max." (seen 2026-12-07, an espresso job
removed 20 min 11 s after it started)."""


def _info(ad: Mapping[str, Any], user: str) -> JobInfo | None:
    """The job an ad of the schedd describes; ``None`` if it is not one of ``user``'s k4opt
    jobs or lacks what its state needs (then it is unknown, never ended)."""
    cluster, proc, status = ad.get("ClusterId"), ad.get("ProcId"), ad.get("JobStatus")
    tags = [ad.get(f"K4Opt{name}") for name in ("Owner", "Workspace", "Task", "Attempt")]
    if (
        not isinstance(cluster, int)
        or not isinstance(proc, int)
        or status not in _STATES
        or ad.get("Owner") != user
        or not all(isinstance(tag, str) and tag for tag in tags)
    ):
        return None
    state = _STATES[status]
    exit_code: int | None = None
    if state is JobState.ENDED:
        by_signal, code = ad.get("ExitBySignal"), ad.get("ExitCode")
        if by_signal is True:
            exit_code = None
        elif isinstance(code, int) and not isinstance(code, bool):
            exit_code = code
        else:
            return None  # ended, without saying how: not known
    reason: str | None = None
    exceeded: Exceeded | None = None
    if state is JobState.HELD:
        held = ad.get("HoldReason")
        reason = held if isinstance(held, str) else None
        code_, sub = ad.get("HoldReasonCode"), ad.get("HoldReasonSubCode")
        if code_ == 34 and sub == 102:
            exceeded = "memory"
        elif code_ == 34 and sub == 104:
            exceeded = "disk"
        elif code_ in (46, 47):
            exceeded = "runtime"
    elif state is JobState.REMOVED:
        removed = ad.get("RemoveReason")
        reason = removed if isinstance(removed, str) else None
        if (
            reason is not None
            and not reason.startswith(REMOVED_BY)
            and "PeriodicRemove" not in reason
            and RUNTIME_REMOVAL.search(reason)
        ):
            exceeded = "runtime"
    memory, peak = _number(ad, "RequestMemory"), _number(ad, "MemoryUsage")
    starts = _number(ad, "NumJobStarts")
    return JobInfo(
        f"{cluster}.{proc}",
        JobTags(*tags),  # type: ignore[arg-type]
        state,
        exit_code,
        int(starts) if starts is not None else 0,
        _number(ad, "JobCurrentStartDate"),
        reason,
        host=_host(ad),
        memory=int(memory * 1024**2) if memory is not None else None,
        peak=int(peak * 1024**2) if peak is not None else None,
        exceeded=exceeded,
    )


def _from_where(where: Mapping[str, str]) -> HTCondorJobs:
    """A manager of the schedd ``where`` names (:attr:`HTCondorJobs.where`), to remove the jobs
    a study left there: its files go to k4opt's cache."""
    directory = Path(os.path.expanduser("~/.cache/k4opt/htcondor"))
    settings = HTCondorSettings(
        directory,
        schedd=where.get("schedd"),
        pool=where.get("pool"),
        python=where.get("python", "/usr/bin/python3"),
    )
    return HTCondorJobs(settings)


register_manager("htcondor", _from_where)
