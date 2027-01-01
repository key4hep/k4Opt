"""HTCondor as k4opt's batch system: :class:`HTCondorJobs`, a
:class:`~k4opt.execution.batch.JobManager`.

Each attempt of a task runs as one HTCondor job, tagged with what it runs (``K4OptOwner``,
``K4OptWorkspace``, ``K4OptTask``, ``K4OptAttempt``), on a shared filesystem: the job reads the
session's files and writes its attempt's where the coordinator sees them, and HTCondor transfers
nothing of it. What HTCondor itself writes of a job (its event log, the job's output before k4opt's
launcher took it over) goes to :attr:`HTCondorSettings.directory`, which the schedd must be able to
write (AFS at CERN, whose schedds refuse such files on EOS).

k4opt reaches the schedd through a helper process (:mod:`k4opt.execution.batch._htcondor_client`)
run by the Python that has HTCondor's own bindings (the profile's, or the first of this machine's
that has them: :func:`k4opt.execution._placement.bindings_python`), in an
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
import json
import math
import os
import pwd
import re
import selectors
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from k4opt.execution.batch import (
    Exceeded,
    JobInfo,
    JobRequest,
    JobState,
    JobTags,
    NotSubmittedError,
    Scheduler,
    SchedulerError,
    _relay,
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
_KEY = re.compile(r"(\+|MY\.)?[A-Za-z_][A-Za-z0-9_]*", re.IGNORECASE)  # a submit command's name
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
    "jobmaxretries",
    "requirements",  # as an attribute: the submit command is the one way to add some
    "leavejobinqueue",
    "leave_in_queue",
    "hold",
    "queue",
    "env",
    "environment",
    "getenv",
    "jobflavour",
    "maxruntime",
    "allowedjobduration",
    "allowedexecuteduration",
    "sendcredential",
}
"""Job-ad attributes and submit commands (lower case) k4opt sets itself, which no profile may set:
what the job runs, where its files go, what it transfers, its retries, its environment, its
limits."""

_PROTECTED_PREFIXES = ("periodic", "onexit", "on_exit", "request", "k4opt")

_READ = frozenset(name.lower() for name in _PROJECTION)
"""The attributes k4opt reads of a job (lower case): none is a profile's to set, or a job could
be taken for restarted, ended or another's from the moment it is submitted."""


@dataclass(frozen=True, slots=True)
class HTCondorSettings:
    """How k4opt submits to HTCondor, as an execution profile's ``htcondor:`` says it.

    ``directory`` holds what HTCondor writes of each job (``jobs/OWNER/ATTEMPT.log``, ``.out``,
    ``.err``) and the helper's own log: a directory the schedd can write and every machine reads
    (AFS at CERN). ``flavour`` (CERN's ``+JobFlavour``) or ``max_runtime`` (seconds) say how
    long a job may run; HTCondor stops one that takes longer, and the site is told in the job
    attribute it reads, ``runtime_attribute`` (CERN's is ``MaxRuntime``). ``schedd`` and ``pool``
    say which schedd it is submitted to (``None``: the machine's default); ``python`` the
    interpreter with HTCondor's bindings; ``timeout`` how long a call may take, in seconds;
    ``submit`` further submit commands of a site (custom attributes, an accounting group,
    requirements), never one k4opt sets itself; ``credential`` whether each job is given the
    user's Kerberos credential (AFS, EOS)."""

    directory: Path
    flavour: str | None = None
    max_runtime: int | None = None
    runtime_attribute: str = "MaxRuntime"
    schedd: str | None = None
    pool: str | None = None
    python: str | None = None
    timeout: float = 60.0
    submit: Mapping[str, str] = field(default_factory=dict)
    credential: bool = True
    same_platform: bool | str | None = True

    def __post_init__(self) -> None:
        if self.same_platform is True:  # as this machine is, once: what every job asks for
            object.__setattr__(self, "same_platform", platform_requirement())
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
        if not _is_runtime_attribute(self.runtime_attribute):
            raise RunError(
                f"htcondor: runtime_attribute: {self.runtime_attribute!r} is no name of a job "
                "attribute for the run time, as MaxRuntime (CERN) or RequestRuntime (DESY)"
            )
        if (
            isinstance(self.timeout, bool)
            or not isinstance(self.timeout, int | float)
            or not math.isfinite(self.timeout)
            or self.timeout <= 0
        ):
            raise RunError("htcondor: timeout must be a positive number of seconds")
        # as given from where k4opt runs: the schedd and the helper read it from elsewhere
        object.__setattr__(self, "directory", Path(os.path.abspath(self.directory)))
        extras(self.submit, self.runtime_attribute)  # refused now, not at the first submission


def _is_runtime_attribute(name: str) -> bool:
    """Whether ``name`` may be the job attribute a site reads the run time from: a name that says
    so, and none that k4opt or HTCondor sets or reads for something else."""
    lower = name.lower()
    return (
        re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) is not None
        and lower.endswith(("runtime", "walltime"))
        and lower not in _READ
    )


def extras(submit: Mapping[str, str], runtime_attribute: str = "MaxRuntime") -> dict[str, str]:
    """The submit commands of a site (``htcondor: submit:``), checked: custom attributes
    (``+Name``, ``MY.Name``) and :data:`_ALLOWED_COMMANDS`, none of which names what k4opt sets
    itself, the site's ``runtime_attribute`` among it, however it is spelled.
    :class:`~k4opt.execution.RunError` otherwise."""
    checked = {}
    for key, value in submit.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise RunError(f"htcondor: submit: {key!r}: give each value as a string")
        name = key.strip()
        if not _KEY.fullmatch(name):  # a name alone: no second command hidden after a newline
            raise RunError(f"htcondor: submit: {key!r} is no name of a submit command")
        lower = name.lower()
        custom = lower.startswith("+") or lower.startswith("my.")
        attribute = lower[1:] if lower.startswith("+") else lower[3:] if custom else lower
        allowed = not custom and lower in _ALLOWED_COMMANDS
        if not allowed and (
            not custom
            or attribute in _PROTECTED
            or attribute == runtime_attribute.lower()
            or attribute in _READ  # what k4opt reads of a job says what became of it
            or attribute.startswith(_PROTECTED_PREFIXES)
        ):
            raise RunError(
                f"htcondor: submit: {key!r} is not for a profile to set: k4opt sets what a job "
                "runs, its files, its transfers, its retries and its limits itself; a profile "
                "may add custom attributes (+Name, MY.Name) and "
                + ", ".join(sorted(_ALLOWED_COMMANDS))
            )
        if "\n" in value or "\r" in value:
            raise RunError(f"htcondor: submit: {key!r}: a value is one line")
        # a command by its name as HTCondor writes it; an attribute as it was given
        checked["MY." + name[1:] if lower.startswith("+") else name if custom else lower] = value
    return checked


def quoted(value: str) -> str:
    """``value`` as a ClassAd string literal, as ``classad2.quote`` writes it."""
    if any(ord(char) < 32 for char in value):
        raise ValueError(f"{value!r}: a ClassAd string holds no control character here")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def literal(text: str) -> str:
    """``text`` as a submit description takes it to the letter: ``$`` begins a macro there
    (``$(Cluster)``, ``$ENV(HOME)``), also inside quotes, and is written ``$(DOLLAR)``; two in a
    row begin one expanded where the job is matched (``$$(Arch)``), and are written
    ``$$(DOLLARDOLLAR)`` (two ``$(DOLLAR)`` in a row leave the second unexpanded).
    :class:`ValueError` for a newline, which would begin another command."""
    if "\n" in text or "\r" in text:
        raise ValueError(f"{text!r}: a value of an HTCondor job's description is one line")
    return "$$(DOLLARDOLLAR)".join(part.replace("$", "$(DOLLAR)") for part in text.split("$$"))


def arguments(argv: Collection[str]) -> str:
    """``argv`` in the quoted syntax of HTCondor's ``arguments`` command: the whole in double
    quotes, each argument with a space or a quote in single quotes, quotes doubled, and no
    macro expanded (:func:`literal`). :class:`ValueError` for an argument with a newline, which
    no job's arguments can hold."""
    words = []
    for arg in argv:
        if "\n" in arg or "\r" in arg:
            raise ValueError(f"{arg!r}: an argument of an HTCondor job holds no newline")
        word = literal(arg).replace('"', '""').replace("'", "''")
        if not word or any(char in word for char in " \t'"):
            word = f"'{word}'"
        words.append(word)
    return '"' + " ".join(words) + '"'


def platform_requirement() -> str | None:
    """What a job's machine must be for the software set up here to be set up there alike: the
    same architecture and major version of the system (``/etc/os-release``), in HTCondor's
    words; ``None`` where this machine does not say. In a container (a k4opt whose batch system
    is reached through a relay: :mod:`k4opt.execution.batch._relay`), the jobs run in the
    container, which brings its system: the architecture alone. Whether a machine can run the
    container is the site's to say (``htcondor.submit``'s ``requirements``), and the job that
    checks where the jobs run (the preflight) shows it."""
    import platform

    arch = {"x86_64": "X86_64", "aarch64": "aarch64", "ppc64le": "ppc64le"}.get(platform.machine())
    if arch is not None and _relay.current() is not None:
        return f'(Arch == "{arch}")'
    major = None
    try:
        for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
            if line.startswith("VERSION_ID="):
                major = line.split("=", 1)[1].strip().strip('"').split(".")[0]
    except OSError:
        pass
    if arch is None or major is None or not major.isdigit():
        return None
    return f'(Arch == "{arch}") && (OpSysMajorVer == {major})'


def _batch_name(name: str) -> str:
    """``name`` as a batch name ``condor_q`` shows: ``k4opt-`` and its letters, digits, ``.``,
    ``_`` and ``-``, the rest ``_``, at most 64 characters."""
    return "k4opt-" + re.sub(r"[^A-Za-z0-9._-]", "_", name)[:58]


def _tag(value: str) -> str:
    if not _TAG.fullmatch(value):
        raise ValueError(f"{value!r} is no tag k4opt gives a job")
    return value


def _named(value: str) -> str:
    """A tag that names a file or a directory of the job's logs: an id, no path."""
    if "/" in _tag(value) or value.startswith("."):
        raise ValueError(f"{value!r} is no id k4opt names a job's files by")
    return value


class HTCondorJobs:
    """The jobs of one HTCondor schedd, as the :class:`~k4opt.execution.batch.JobManager` of a
    batch session (:mod:`k4opt.execution.batch`), submitted as the user who runs k4opt."""

    name = "htcondor"

    def __init__(
        self, settings: HTCondorSettings, name: str | None = None, *, here: bool = False
    ) -> None:
        """Jobs submitted with ``settings``; ``name`` is what ``condor_q`` shows them under (its
        batch name), so that a person sees the jobs of a study as one line. In a container their
        helper runs on the machine that started this k4opt (:mod:`k4opt.execution.batch._relay`),
        but ``here``: on that machine, for a k4opt in a container (:func:`answer`)."""
        self.settings = settings
        self.batch_name = None if name is None else _batch_name(name)
        self._relay = None if here else _relay.current()
        self._user = _own_user() if here else _user()
        # the Python that runs the helper: the settings', else found here; in a container, by the
        # machine that runs the helper, which says it with its first answer
        self._python = settings.python
        if self._python is None and self._relay is None:
            from k4opt.execution._placement import bindings_python

            self._python = bindings_python()
        self._schedd: str | None = settings.schedd  # once the first helper said it
        self._helper: subprocess.Popen[bytes] | None = None
        self._selector: selectors.DefaultSelector | None = None
        self._buffer = b""
        self._submitted: dict[str, float] = {}  # when each job, and each attempt, was submitted
        self._tags: dict[str, JobTags] = {}  # what each job it submitted, or found, runs
        self._born = time.time()  # no job it is asked about was submitted before
        # when the user's credential was last given to the schedd (monotonic; never, at first)
        self._credential = float("-inf")
        self._credential_failing = False  # said once, until it is given again
        # when it may be tried again after it failed as the jobs were looked at (monotonic)
        self._credential_retry = float("-inf")
        self._credential_of: tuple[int, int, int] | None = None  # the ticket last given
        self._credential_failed_of: tuple[int, int, int] | None = None  # and last refused

    # what a manager says of itself

    @property
    def where(self) -> dict[str, str]:
        where = {"kind": "htcondor", "user": self._user}
        if self._python is not None:
            where["python"] = self._python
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

    def longer(self, seconds: float) -> str | None:
        if self.settings.flavour is None:
            return f"give the profile a longer one (htcondor: max_runtime: {math.ceil(seconds)})"
        fits = [name for name, most in FLAVOURS.items() if most >= seconds]
        if not fits:
            longest = max(FLAVOURS, key=FLAVOURS.__getitem__)
            return f"no flavour allows that much ({longest}: {FLAVOURS[longest]} s)"
        return f"choose a longer one in the profile (htcondor: flavour: {fits[0]})"

    # the batch system's calls

    def submit(self, request: JobRequest) -> str:
        tags = request.tags
        description = self.description(request)
        try:  # where HTCondor writes what it keeps of the job
            self._logs(tags).mkdir(parents=True, exist_ok=True)
        except OSError as exc:  # nothing was asked of the schedd: no job of it can be there
            raise NotSubmittedError(
                f"the directory of the job's HTCondor logs cannot be made: {exc.strerror or exc} "
                f"({exc.filename})"
            ) from None
        self._submitted[f"attempt:{tags.attempt}"] = time.time()
        try:
            self._given_credential(required=True)
        except SchedulerError as exc:
            raise NotSubmittedError(
                f"HTCondor could not be given your Kerberos ticket ({exc})"
            ) from None
        answer = self._call("submit", {"description": description})
        cluster = answer.get("cluster") if isinstance(answer, dict) else None
        if not isinstance(cluster, int) or isinstance(cluster, bool):
            raise SchedulerError(f"the schedd answered a submission with {answer!r}")
        job = f"{cluster}.0"
        self._submitted[job] = self._submitted[f"attempt:{tags.attempt}"]
        self._tags[job] = tags
        return job

    def description(self, request: JobRequest) -> dict[str, str]:
        """The submit description of the job of ``request``."""
        tags, settings = request.tags, self.settings
        logs = self._logs(tags)
        attempt = _named(tags.attempt)
        command = list(request.command)
        if not command or not os.path.isabs(command[0]):
            raise ValueError(f"a job's program is an absolute path, got {command[:1]!r}")
        description = {
            "universe": "vanilla",
            "executable": literal(command[0]),
            "arguments": arguments(command[1:]),
            "transfer_executable": "false",
            "should_transfer_files": "NO",
            "initialdir": literal(str(logs)),
            "log": literal(str(logs / f"{attempt}.log")),
            "output": literal(str(logs / f"{attempt}.out")),
            "error": literal(str(logs / f"{attempt}.err")),
            "request_cpus": str(request.cpus),
            # where a site turns file transfer on all the same (CERN does), nothing a job left
            # in its scratch directory is brought back: only what it says, to output and error
            "MY.TransferOutput": '""',
            "periodic_remove": PERIODIC_REMOVE,
            "MY.K4OptOwner": quoted(_tag(tags.owner)),
            "MY.K4OptWorkspace": quoted(_tag(tags.workspace)),
            "MY.K4OptTask": quoted(_tag(tags.task)),
            "MY.K4OptAttempt": quoted(attempt),
        }
        if self.batch_name is not None:  # one line in condor_q for all of them, with counts
            description["batch_name"] = self.batch_name
        if isinstance(settings.same_platform, str):
            # where the stack this machine set up is the one it sets up: another system's
            # machines would set up other software, and every job there would be refused
            description["requirements"] = settings.same_platform
        if request.memory is not None:
            description["request_memory"] = str(math.ceil(request.memory / 1024**2))  # MiB
        if request.disk is not None:
            description["request_disk"] = str(math.ceil(request.disk / 1024))  # KiB
        if settings.credential:
            description["MY.SendCredential"] = "true"
        flavour, max_runtime = settings.flavour, settings.max_runtime
        if request.runtime is not None:
            # a job known to be short asks for no more: where run times are flavours, the
            # shortest that holds it, never a longer one than the settings give
            needed = math.ceil(request.runtime)
            if flavour is not None:
                fits = [name for name, most in FLAVOURS.items() if most >= needed]
                flavour = min([*fits[:1], flavour], key=FLAVOURS.__getitem__)
            else:
                max_runtime = needed if max_runtime is None else min(max_runtime, needed)
        if flavour is not None:
            description["MY.JobFlavour"] = quoted(flavour)
        if max_runtime is not None:
            description[f"MY.{settings.runtime_attribute}"] = str(max_runtime)
        allowed = FLAVOURS[flavour] if flavour is not None else max_runtime
        if allowed is not None:  # by HTCondor itself, also where the site reads no attribute
            description["allowed_job_duration"] = str(allowed)
        for key, value in extras(settings.submit, settings.runtime_attribute).items():
            if key == "requirements" and "requirements" in description:
                value = f"({description['requirements']}) && ({value})"
            description[key] = value
        return description

    def _logs(self, tags: JobTags) -> Path:
        """Where HTCondor writes what it keeps of the jobs of an owner."""
        return self.settings.directory / "jobs" / _named(tags.owner)

    def _given_credential(self, *, required: bool) -> None:
        """Give the schedd's credential service the user's Kerberos ticket (as this process has
        it, made new while the study runs), as condor_submit does, at most hourly: on every
        submission and every look at the jobs, so that jobs that run for days, with nothing
        submitted meanwhile, are given new ones too. A job is not submitted without (``required``):
        :class:`SchedulerError`; the jobs are looked at all the same, said once, and it is given
        again :data:`CREDENTIAL_RETRY` seconds later."""
        if not self.settings.credential:
            return
        if self._relay is not None:
            # in a container, which need not see the ticket: the host, which does, says whether
            # it is due (a new one, or an hour since), at each look as here
            self._call("credential", {"required": required})
            return
        now = time.monotonic()
        ticket = _ticket_stamp()
        changed = ticket is not None and ticket != self._credential_of  # a new one, since
        if now - self._credential <= 3600 and not changed:
            return  # this ticket, given within the hour: what a submission needs
        if not required and now < self._credential_retry and ticket == self._credential_failed_of:
            return  # this ticket failed as the jobs were looked at: not at every look
        try:
            self._call("credential", {})
        except SchedulerError as exc:
            if required:
                raise
            self._credential_retry, self._credential_failed_of = now + CREDENTIAL_RETRY, ticket
            if not self._credential_failing:
                self._credential_failing = True
                print(
                    "k4opt: warning: HTCondor's credential service was not given your new "
                    f"Kerberos ticket ({exc}); the jobs are looked at all the same, and it is "
                    f"given again in {CREDENTIAL_RETRY / 60:g} min",
                    file=sys.stderr,
                )
            return
        self._credential, self._credential_failing = time.monotonic(), False
        self._credential_of = ticket

    def query(self, ids: Collection[str]) -> Mapping[str, JobInfo]:
        wanted = {job: _id(job) for job in ids}
        if not wanted:
            return {}
        self._given_credential(required=False)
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
            try:
                # twice as many as are looked for: a job may be in the history more than once
                history = self._history(f"{self._mine()} && ({ids_})", missing, 2 * len(missing))
            except SchedulerError:
                # what the queue said of the others stands; these are unknown, as jobs neither
                # the queue nor the history has (what they left decides, or the next look)
                return known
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
            # in the queue: live, also one being removed (HTCondor lists it as removed while
            # the machine that runs it has yet to stop it), until the queue no longer has it
            return [
                replace(job, state=JobState.RUNNING, reason="being removed", exceeded=None)
                if job.state is JobState.REMOVED
                else job
                for job in queued.values()
                if job.state in (*_LIVE, JobState.REMOVED)
            ]
        found = dict(queued)
        key = f"attempt:{attempt}"
        try:
            past = self._history(constraint, [key], 2, owner)
        except SchedulerError:
            if not any(info.tags.attempt == attempt for info in queued.values()):
                raise  # in neither, as far as is known: never "no job of it"
            past = {}  # the queue has it: what it says stands
        for job, info in past.items():
            found.setdefault(job, info)
        jobs = [info for info in found.values() if info.tags.attempt == attempt]
        for info in jobs:
            # found by its tag (a submission whose answer never came): known by its id from now
            # on, submitted when its attempt was, so that the history is searched for it too
            self._submitted.setdefault(info.id, self._submitted.get(key, self._born))
            self._tags.setdefault(info.id, info.tags)
        return jobs

    def remove(self, ids: Collection[str]) -> None:
        jobs = sorted({f"{cluster}.{proc}" for cluster, proc in (_id(job) for job in ids)})
        if not jobs:
            return
        done = self._call("remove", {"ids": jobs, "reason": f"{REMOVED_BY}: given up"})
        if not isinstance(done, dict):
            raise SchedulerError(f"the schedd answered a removal with {done!r}")
        # a job already gone, or ended, is removed; one the schedd failed or refused is not
        failed = [
            f"{name} {done[name]}"
            for name in ("TotalError", "TotalPermissionDenied")
            if isinstance(done.get(name), int) and done[name] > 0
        ]
        if failed:
            raise SchedulerError(f"the schedd did not remove every job ({', '.join(failed)})")

    def close(self) -> None:
        """End the helper: asked to, then killed if it does not."""
        helper, self._helper = self._helper, None
        if self._selector is not None:
            self._selector.close()
            self._selector = None
        self._buffer = b""
        if helper is None:
            return
        assert helper.stdin is not None
        try:
            with contextlib.suppress(OSError):
                os.write(helper.stdin.fileno(), b'{"op": "quit"}\n')
            with contextlib.suppress(OSError):
                helper.stdin.close()
            with contextlib.suppress(subprocess.TimeoutExpired):
                helper.wait(2.0)
        finally:  # whatever interrupts the wait: it is never left running, nor its pipes open
            _kill(helper)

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
        ``attempt:ID``; for one this manager did not submit, before it began), at most ``match``
        of them."""
        # a job this manager did not submit itself was submitted since the manager began, at
        # the earliest: the backend asks only of jobs of its own session
        cutoff = int(min(self._submitted.get(key, self._born) for key in keys) - HISTORY_MARGIN)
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
        of k4opt (of ``owner``, if given), lacks what its state needs, or is another job than
        the one this manager knows under its id is left out: unknown. Of one job given twice,
        the latest."""
        if not isinstance(answer, list):
            raise SchedulerError(f"the schedd answered with {type(answer).__name__}, not jobs")
        found: dict[str, tuple[float, JobInfo]] = {}
        for ad in answer:
            info = _info(ad, self._user) if isinstance(ad, dict) else None
            if info is None or (owner is not None and info.tags.owner != owner):
                continue
            if info.tags != self._tags.get(info.id, info.tags):
                continue  # not the job this manager submitted, or found, under that id
            when = _number(ad, "EnteredCurrentStatus") or 0.0
            if info.id not in found or when >= found[info.id][0]:
                found[info.id] = (when, info)
        return {job: info for job, (_, info) in found.items()}

    def _call(self, op: str, request: Mapping[str, Any]) -> Any:
        """The answer of the helper to ``op``, within :attr:`HTCondorSettings.timeout` seconds
        (the helper started first if there is none); :class:`SchedulerError` if it gives none in
        time (the helper is then killed), says it failed, or is no answer. In a container, the
        helper runs on the machine that started this k4opt, which asks it as it would here
        (:func:`answer`)."""
        relay = self._relay
        if relay is not None:
            # what the settings say, never what was learned since: by it the host keeps one
            # manager, which reaches its schedd as it does here (its own, by default: and its
            # credential service with it), whatever it learned; its logs go where the host keeps
            # them, not to this one's directory
            helper = {
                "python": self.settings.python,
                "schedd": self.settings.schedd,
                "pool": self.settings.pool,
                "timeout": self.settings.timeout,
            }
            asked = {"op": op, "request": dict(request), "helper": helper}
            said = relay.ask("htcondor", asked, self.settings.timeout)
            # what the host learned, said where the jobs are (where): what a resume reaches
            if isinstance(said.get("schedd"), str) and said["schedd"]:
                self._schedd = said["schedd"]
            if isinstance(said.get("python"), str) and said["python"]:
                self._python = said["python"]
            if "failed" in said:  # what it learned before it failed is kept all the same
                raise SchedulerError(str(said["failed"]))
            return said.get("ok")
        deadline = time.monotonic() + self.settings.timeout
        try:
            self._started(deadline)
            self._send(json.dumps({**request, "op": op}).encode() + b"\n", deadline)
            said = self._answer(deadline)
        except OSError as exc:  # it died, its pipe closed
            self._abandon()
            raise SchedulerError(f"the HTCondor helper ended: {exc}") from None
        except BaseException:
            # no answer in time, or interrupted (Ctrl-C) with a request under way: its answer
            # must never be read as the next call's, so the helper goes with it
            self._abandon()
            raise
        if "error" in said:
            raise SchedulerError(f"HTCondor: {said['error']}")
        return said.get("ok")

    def _started(self, deadline: float) -> subprocess.Popen[bytes]:
        """The helper, started now if there is none, once it said which schedd it reached."""
        if self._helper is not None and self._helper.poll() is None:
            return self._helper
        self._abandon()
        settings = self.settings
        if self._python is None:
            raise SchedulerError(_NO_BINDINGS)
        settings.directory.mkdir(parents=True, exist_ok=True)
        log = settings.directory / "htcondor-client.log"
        with open(log, "ab") as said:
            os.chmod(log, 0o600)
            self._helper = subprocess.Popen(
                [
                    self._python,
                    "-I",
                    str(CLIENT),
                    str(os.getpid()),
                    json.dumps(
                        {
                            "schedd": self._schedd,
                            "pool": settings.pool,
                            # this machine's own schedd, by whatever name the first helper
                            # found it: its credential service may be this machine's too
                            "own": settings.schedd is None and settings.pool is None,
                        }
                    ),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=said,
                env=helper_environment(),
                start_new_session=True,  # Ctrl-C reaches k4opt alone, whose cleanup asks it
                cwd="/",
            )
        assert self._helper.stdout is not None
        assert self._helper.stdin is not None
        os.set_blocking(self._helper.stdout.fileno(), False)
        os.set_blocking(self._helper.stdin.fileno(), False)
        self._selector = selectors.DefaultSelector()
        self._selector.register(self._helper.stdout, selectors.EVENT_READ)
        self._buffer = b""
        first = self._answer(deadline)
        if "error" in first:
            raise SchedulerError(f"HTCondor: {first['error']}")
        reached_ = first.get("ok")
        reached = reached_.get("schedd") if isinstance(reached_, dict) else None
        if isinstance(reached, str) and reached:
            self._schedd = reached
        return self._helper

    def _send(self, data: bytes, deadline: float) -> None:
        """Write ``data`` to the helper by ``deadline``: a helper that stopped reading never
        holds the call beyond it."""
        assert self._helper is not None
        assert self._helper.stdin is not None
        descriptor = self._helper.stdin.fileno()
        with selectors.DefaultSelector() as writable:
            writable.register(descriptor, selectors.EVENT_WRITE)
            view = memoryview(data)
            while view:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise SchedulerError(
                        f"HTCondor did not take a request within {self.settings.timeout:g} s"
                    )
                if not writable.select(left):
                    continue
                try:
                    view = view[os.write(descriptor, view) :]
                except BlockingIOError:
                    continue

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
            try:
                chunk = os.read(self._helper.stdout.fileno(), 1 << 16)
            except BlockingIOError:  # woken for nothing: looked at again, until the deadline
                continue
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


def _user() -> str:
    """The account this process runs as, which its jobs are submitted as: by its user id, never
    by ``LOGNAME`` or ``USER``, which a shell may leave as another's (the jobs of the account
    would then be searched under a name that owns none, and found to be none). In a container,
    that of the machine that runs the helper for it, which the schedd knows."""
    relay = _relay.current()
    if relay is not None:
        return str(relay.ask("htcondor", {"whoami": True}, 60.0)["user"])
    return _own_user()


def _own_user() -> str:
    return pwd.getpwuid(os.getuid()).pw_name


_NO_BINDINGS = (
    "no Python here has HTCondor's bindings (htcondor2): start k4opt on a machine that submits "
    "to HTCondor (at CERN: lxplus), or name the Python that has them in a profile "
    "(htcondor: {python: ...})"
)


def _ticket_stamp() -> tuple[int, int, int] | None:
    """The file of this process's Kerberos ticket as it is now (a new one is another), where it
    is in a file; ``None`` otherwise (a keyring: given hourly, as condor_submit does)."""
    named = os.environ.get("KRB5CCNAME") or f"FILE:/tmp/krb5cc_{os.getuid()}"
    kind, colon, place = named.partition(":")
    if colon and kind != "FILE":
        return None
    try:
        found = os.stat(place if colon else named)
    except OSError:
        return None
    return (found.st_ino, found.st_mtime_ns, found.st_size)


CREDENTIAL_RETRY = 600.0
"""Seconds before the credential service, not reached as the jobs were looked at, is given the
ticket again."""

OPS = ("submit", "query", "history", "remove", "credential")
"""What the helper is asked (:mod:`k4opt.execution.batch._htcondor_client`)."""

_HELPERS: dict[tuple[str | None, str, str | None, str | None, float], HTCondorJobs] = {}
"""The managers that run a helper here for a k4opt in a container, by what they reach."""
_HELPERS_LOCK = threading.Lock()


CLOSE_WAIT = 1.0
"""Seconds the end of the helpers waits for a call still answered, which no one reads now."""


def closed_helpers() -> None:
    """End the helpers run here for a k4opt in a container, once it ended: none is left to the
    end of this process. A call still answered (by a schedd that does not answer) is not waited
    for: its helper is killed, and the call ends with it."""
    held = _HELPERS_LOCK.acquire(timeout=CLOSE_WAIT)
    try:
        # under the lock, taken and cleared; without it (a call still under way, which may add
        # one), only looked at: a copy made at once, and nothing changed of what the call uses
        managers = list((_HELPERS if held else _HELPERS.copy()).values())
        if held:
            _HELPERS.clear()
    finally:
        if held:
            _HELPERS_LOCK.release()
    for jobs in managers:
        if held:
            jobs.close()
        elif (helper := jobs._helper) is not None and helper.returncode is None:
            # as the call may drop it meanwhile; one reaped is no group to kill any more
            # killed alone: the call that reads its pipes ends on their end, and closes them
            # itself (closed here, under a read, they could be another file's by then)
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(helper.pid, signal.SIGKILL)


def answer(
    asked: Mapping[str, Any], pythons: Collection[str | None], directory: Path
) -> dict[str, Any]:
    """What the machine that started a k4opt in a container answers its request to its
    HTCondor helper (:mod:`k4opt.execution.batch._relay`): run by one of ``pythons`` (the
    profile's, those of the schedds its study left jobs on; ``None``: the one found here), its
    log in ``directory`` (this
    machine's), asked one of :data:`OPS` with what the request gives, as a manager here asks
    it (:meth:`HTCondorJobs._call`), its deadline and the kill of a helper that does not answer
    included."""
    if asked.get("whoami") is True:
        return {"user": _own_user()}
    op, request, helper = asked.get("op"), asked.get("request"), asked.get("helper")
    if op not in OPS or not isinstance(request, dict) or not isinstance(helper, dict):
        return {"error": f"{op!r} is no request k4opt makes of its HTCondor helper"}
    python, timeout = helper.get("python"), helper.get("timeout")
    if not (python is None or isinstance(python, str)) or python not in pythons:
        return {"error": f"{python} is no Python that the profile or the study named"}
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, int | float)
        or not math.isfinite(timeout)
        or timeout <= 0
    ):
        return {"error": f"{timeout!r} is no time a call of HTCondor may take"}
    schedd, pool = helper.get("schedd"), helper.get("pool")
    if not all(value is None or isinstance(value, str) for value in (schedd, pool)):
        return {"error": "a schedd and a pool are named by text"}
    # one manager by what was configured: it keeps what it learns (the schedd it reached, the
    # Python found here) as it does for a k4opt here
    key = (python, str(directory), schedd, pool, float(timeout))
    with _HELPERS_LOCK:
        if key not in _HELPERS:
            settings = HTCondorSettings(
                directory, schedd=schedd, pool=pool, python=python, timeout=float(timeout)
            )
            _HELPERS[key] = HTCondorJobs(settings, here=True)
        jobs = _HELPERS[key]
        if jobs._python is None:
            return {"error": _NO_BINDINGS}
        try:
            if op == "credential":  # given when due, as the host sees the ticket
                jobs._given_credential(required=request.get("required") is not False)
                said = None
            else:
                said = jobs._call(str(op), request)
            return {"ok": said, "schedd": jobs._schedd, "python": jobs._python}
        except SchedulerError as exc:  # with the schedd it reached before: a resume's
            return {"failed": str(exc), "schedd": jobs._schedd, "python": jobs._python}


def _id(job: str) -> tuple[int, int]:
    cluster, dot, proc = job.partition(".")
    if not (cluster.isdigit() and dot and proc.isdigit()):
        raise ValueError(f"{job!r} is no HTCondor job id")
    return int(cluster), int(proc)


def _kill(helper: subprocess.Popen[bytes]) -> None:
    if helper.returncode is None:  # not reaped yet: its process group is still its own
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(helper.pid, signal.SIGKILL)
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        helper.wait(5.0)
    for pipe in (helper.stdin, helper.stdout):
        with contextlib.suppress(OSError):
            if pipe is not None:
                pipe.close()


CLIENT_SETTINGS = "K4OPT_HTCONDOR_CLIENT"
"""The environment variable that holds, as JSON, the settings of HTCondor's client
(``CONDOR_CONFIG``, ``_CONDOR_*``) of the shell a k4opt was started in, for one started again
under a profile's recipe (:mod:`k4opt.execution._restart`), whose environment the recipe made
anew: its helper talks to the HTCondor that shell named. Never compared as a variable of the
software, and no job is given it."""


def client_settings(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """The settings of HTCondor's client in ``environ`` (``os.environ`` if ``None``)."""
    environ = os.environ if environ is None else environ
    return {
        name: value
        for name, value in environ.items()
        if name == "CONDOR_CONFIG" or name.startswith("_CONDOR_")
    }


def _told() -> dict[str, str]:
    """The settings of HTCondor's client where this k4opt runs: those the shell a restarted one
    came from had (:data:`CLIENT_SETTINGS`), then this process's own, which win."""
    found: dict[str, str] = {}
    with contextlib.suppress(ValueError, TypeError, AttributeError):
        told = json.loads(os.environ.get(CLIENT_SETTINGS, "{}"))
        found = client_settings({str(key): str(value) for key, value in told.items()})
    return found | client_settings()


def helper_environment() -> dict[str, str]:
    """What the helper is given of this process's environment: who runs it, the credentials,
    HTCondor's own configuration (also as the shell a restarted k4opt came from said it,
    (:data:`CLIENT_SETTINGS`), the system's ``PATH``; nothing of a software stack."""
    keep = {"HOME", "USER", "LOGNAME", "TMPDIR"}
    env = {name: value for name, value in os.environ.items() if name in keep or is_credential(name)}
    env.update(_told())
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


RUNTIME_REMOVAL = re.compile(r"removed by SYSTEM_PERIODIC_REMOVE due to wall ?time exceeded")
"""What the reason of a removal by CERN's runtime policy holds: "Job removed by
SYSTEM_PERIODIC_REMOVE due to wall time exceeded allowed max." (seen 2026-12-07, an espresso job
removed 20 min 11 s after it started)."""


_MEASURED = re.compile(r"Last measured usage: ([0-9]+) megabytes")
"""How the starter says what a job held for its memory used last: "Job has gone over cgroup
memory limit of 3000 megabytes. Last measured usage: 5980 megabytes." (seen 2026-12-08)."""


def _info(ad: Mapping[str, Any], user: str) -> JobInfo | None:
    """The job an ad of the schedd describes; ``None`` if it is not one of ``user``'s k4opt
    jobs or lacks what its state needs (then it is unknown, never ended)."""
    cluster, proc, status = ad.get("ClusterId"), ad.get("ProcId"), ad.get("JobStatus")
    tags = [ad.get(f"K4Opt{name}") for name in ("Owner", "Workspace", "Task", "Attempt")]
    if (
        not isinstance(cluster, int)
        or not isinstance(proc, int)
        or isinstance(cluster, bool)
        or isinstance(proc, bool)
        or isinstance(status, bool)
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
            measured = _MEASURED.search(reason or "")
            if measured is not None:  # the starter's own, at the moment it stopped the job:
                # MemoryUsage is updated only now and then, and lags far behind a sudden rise
                said_peak = int(measured.group(1)) * 1024**2
                peak_ = _number(ad, "MemoryUsage")
                ad = {**ad, "MemoryUsage": max(said_peak / 1024**2, peak_ or 0)}
        elif code_ == 34 and sub == 104:
            exceeded = "disk"
        elif code_ in (46, 47):
            exceeded = "runtime"
    elif state is JobState.REMOVED:
        removed = ad.get("RemoveReason")
        reason = removed if isinstance(removed, str) else None
        if (
            reason is not None
            and RUNTIME_REMOVAL.search(reason)  # the schedd's own policy, in its own words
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
    a study left there: its files go to k4opt's cache. Raises :class:`RunError` where another
    user submitted them: this one's search would find none of them, and say they are gone."""
    user, me = where.get("user"), _user()
    if user is not None and user != me:
        raise RunError(
            f"the jobs were submitted by {user}, not by {me}: only they can remove them, "
            "or run the study's command again"
        )
    directory = Path(os.path.expanduser("~/.cache/k4opt/htcondor"))
    settings = HTCondorSettings(
        directory,
        schedd=where.get("schedd"),
        pool=where.get("pool"),
        python=where.get("python"),
    )
    return HTCondorJobs(settings)


register_manager("htcondor", _from_where)


# --- as an execution profile configures it (k4opt.execution.profiles)

_SETTINGS = (
    "directory",
    "flavour",
    "max_runtime",
    "runtime_attribute",
    "schedd",
    "pool",
    "python",
    "timeout",
    "submit",
    "credential",
)


def _settings(fields: Any, given: object, where: str) -> dict[str, Any]:
    """The keywords of an :class:`HTCondorSettings` a profile's ``htcondor:`` gives, as far as
    a file can check them (``fields`` raises the profile's errors): the settings check the rest
    when they are made."""
    from k4opt.execution.batch._mounts import on_eos
    from k4opt.fields import join

    section = fields.mapping(given, where, _SETTINGS)
    settings: dict[str, Any] = {}
    if "directory" in section:
        text = fields.text(section["directory"], join(where, "directory"))
        directory = Path(os.path.abspath(Path(text).expanduser()))
        if on_eos(directory):
            raise fields.fail(
                join(where, "directory"),
                f"{text} is on EOS, where CERN's schedds refuse a job's log; give a directory "
                "on AFS (it holds small files only)",
            )
        settings["directory"] = directory
    for key in ("flavour", "runtime_attribute", "schedd", "pool", "python"):
        if key in section:
            settings[key] = fields.text(section[key], join(where, key))
    if "max_runtime" in section:
        settings["max_runtime"] = fields.integer(
            section["max_runtime"], join(where, "max_runtime"), minimum=1
        )
    if "timeout" in section:
        settings["timeout"] = float(fields.seconds(section["timeout"], join(where, "timeout")))
    if "credential" in section:
        if not isinstance(section["credential"], bool):
            raise fields.fail(join(where, "credential"), "must be true or false")
        settings["credential"] = section["credential"]
    if "submit" in section:
        given_ = section["submit"]
        keys = (
            tuple(key for key in given_ if isinstance(key, str))
            if isinstance(given_, Mapping)
            else ()
        )
        submit = fields.mapping(given_, join(where, "submit"), keys)
        settings["submit"] = {
            key: fields.text(text, join(join(where, "submit"), key)) for key, text in submit.items()
        }
    return settings


def _check_settings(settings: Mapping[str, Any]) -> None:
    HTCondorSettings(**dict(settings))


def _defaults(home: Path) -> dict[str, Any]:
    """Where HTCondor writes what it keeps of the jobs, below the home the jobs have: never on
    EOS, where CERN's schedds refuse a job's log."""
    from k4opt.execution.batch._mounts import on_eos
    from k4opt.execution.profiles import ProfileError

    directory = home / ".cache" / "k4opt" / "htcondor"
    if on_eos(directory):
        raise ProfileError(
            f"{directory} is on EOS, where CERN's schedds refuse a job's log; say where "
            "HTCondor may write in a profile (htcondor: {directory: ...})"
        )
    return {"directory": directory}


def _runtime(settings: Mapping[str, Any]) -> int | None:
    """How long the settings let a job run, in seconds: its ``max_runtime``, or what its
    ``flavour`` allows."""
    if "max_runtime" in settings:
        return int(settings["max_runtime"])
    if "flavour" in settings:
        return FLAVOURS.get(str(settings["flavour"]))
    return None


def _limit(settings: Mapping[str, Any]) -> str | None:
    from k4opt.execution.profiles import duration

    if "max_runtime" in settings:
        return f"at most {duration(settings['max_runtime'])}"
    if "flavour" in settings:
        return f"as long as the {settings['flavour']} flavour allows"
    return None


def _manager(settings: Mapping[str, Any], runtime: int | None, name: str | None) -> HTCondorJobs:
    """The jobs of ``settings``; a ``runtime`` given (the command line's) before what the
    settings say."""
    given = dict(settings)
    if runtime is not None:
        given.pop("flavour", None)
        given["max_runtime"] = runtime
    return HTCondorJobs(HTCondorSettings(**given), name)


def _check(settings: Mapping[str, Any], runtime: int | None, memory: int | None) -> None:
    """Before anything is asked: HTCondor can be used from here (its bindings, its
    configuration), and the jobs are given a valid Kerberos ticket where they are given one."""
    if runtime is not None:  # nothing more to check once a job's resources are known
        return
    from k4opt.execution import _placement

    if _relay.current() is not None:  # in a container: its host checked, where the helper runs
        return
    python = settings.get("python") or _placement.bindings_python()
    # none: said as it is, a shell inside a container included
    _placement.check_submitter(None if python is None else str(python))
    if settings.get("credential", True) and _placement.kerberos() is False:
        raise RunError(_placement.no_ticket("HTCondor, EOS and AFS need"))


def _client() -> dict[str, str]:
    from k4opt.execution import _placement

    client = _told()  # also as told: a k4opt started again may start itself again
    said = {CLIENT_SETTINGS: json.dumps(client, sort_keys=True)} if client else {}
    # the Python with the bindings this shell found, if it looked: the recipe's may have none
    found = (_placement._BINDINGS[0] if _placement._BINDINGS else None) or os.environ.get(
        _placement.FOUND_PYTHON
    )  # also as told: one started again may start itself again, without looking
    return said | ({_placement.FOUND_PYTHON: found} if found else {})


def _described(settings: Mapping[str, Any]) -> list[tuple[str, str, str]]:
    return [("job logs", str(settings["directory"]), "what HTCondor writes of each job")]


def _by_hand(where: Mapping[str, str], owner: str) -> str:
    schedd = f" -name {where['schedd']}" if where.get("schedd") else ""
    pool = f" -pool {where['pool']}" if where.get("pool") else ""
    constraint = f"'K4OptOwner == \"{owner}\"'"
    return f"; to remove them by hand: condor_rm{pool}{schedd} -constraint {constraint}"


SCHEDULER = Scheduler(
    kind="htcondor",
    title="HTCondor",
    profile="condor",
    settings=_settings,
    check_settings=_check_settings,
    defaults=_defaults,
    runtime=_runtime,
    limits=("flavour", "max_runtime"),
    limit=_limit,
    named={seconds: name for name, seconds in FLAVOURS.items()},
    manager=_manager,
    check=_check,
    client=_client,
    described=_described,
    by_hand=_by_hand,
)
