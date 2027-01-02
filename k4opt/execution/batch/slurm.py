"""Slurm as k4opt's batch system: :class:`SlurmJobs`, a :class:`~k4opt.execution.batch.JobManager`.

Each attempt of a task runs as one Slurm job, on a shared filesystem: the job reads the
session's files and writes its attempt's where the coordinator sees them, and Slurm stages
nothing. What Slurm itself writes of a job (its output before k4opt's launcher took it over)
goes to :attr:`SlurmSettings.directory`.

k4opt talks to Slurm through its own commands (``sbatch``, ``squeue``, ``sacct``, ``scancel``,
``scontrol``), each run with an argument vector (no shell, nothing of a profile interpolated),
an environment k4opt builds (no credential, nothing of the shell's ``SBATCH_*`` or ``SLURM_*``,
the C locale, times in UTC), and a bounded time (:attr:`SlurmSettings.timeout`): a command that
does not answer in time is killed with its process group.

A job is named ``k4opt.<owner>.<attempt>.end``, by which alone it is found: in the queue
(``squeue``), whatever its age, for the live jobs of an owner; in the accounting (``sacct``),
never further back than a margin before the earliest submission k4opt asks of
(:data:`HISTORY_MARGIN`), for the jobs that left the queue. A name that does not read back as
what k4opt wrote (cut anywhere: it lacks its end, or another's) is never taken for a job of an
owner, and never for proof that none is left: a search of an owner's jobs that meets one that
may be that owner's fails instead. A job that left the queue, or that the queue says ended, is
taken as the accounting says it ended (its steps say whether one ran out of memory), and as the
queue said only when the accounting has still not recorded it :data:`ACCOUNTING_WAIT` seconds
later. Absent from both, it is unknown, never ended.

A job is submitted ``--no-requeue``; one Slurm started again all the same (its state, or a job
seen running that waits again) says so (``starts``), and the batch backend runs its attempt as a
new one, whose claim a second execution of the old one could not take anyway. It is given
nothing of the coordinator's environment (``--export=NIL``, Slurm 23.02.3 and later; before,
``--export=ALL`` of the environment k4opt builds for its commands): its script sets the user and
home of the machine it runs on, and runs k4opt's launcher, which makes the rest from the recipe.
A job is removed (``scancel``) by its id alone, once the queue confirmed it is this user's and
k4opt's, and only as this user (``--user``).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import pwd
import re
import shutil
import signal
import subprocess
import time
from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple

from k4opt.execution.batch import (
    Exceeded,
    JobInfo,
    JobRequest,
    JobState,
    JobTags,
    NotSubmittedError,
    Scheduler,
    SchedulerError,
    SubmissionRefusedError,
    _relay,
    register_manager,
)
from k4opt.execution.errors import RunError
from k4opt.jsonio import publish
from k4opt.software.recipe import RECIPE_FAILED

PREFIX = "k4opt"
"""How the name of every job k4opt submits begins: ``k4opt.<owner>.<attempt>.end``."""

END = "end"
"""How the name of every job k4opt submits ends: a name cut short anywhere lacks it."""

HISTORY_MARGIN = 2 * 3600.0
"""How long before the earliest submission of the jobs it looks for a search of the accounting
goes back, in seconds."""

ACCOUNTING_WAIT = 300.0
"""How long a job the queue says ended is taken for one that is ending while the accounting has
not recorded it yet, in seconds: what the accounting says of its steps (one that ran out of
memory) is waited for that long, then the queue's word is taken."""

NIL_SINCE = (23, 2, 3)
"""The first Slurm whose ``sbatch`` takes ``--export=NIL``: no variable of the submitter, and no
login environment made on the node either (as ``NONE`` and a list of variables do)."""

CLIENT = "K4OPT_SLURM_CLIENT"
"""The environment variable that holds, as JSON, where the shell a k4opt was started in found
Slurm's commands and its ``SLURM_CONF``, for one started again under a profile's recipe
(:mod:`k4opt.execution._restart`), whose ``PATH`` the recipe made anew. Never compared as a
variable of the software, and no job is given it."""

COMMANDS = ("sbatch", "squeue", "sacct", "scancel", "scontrol")

_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")  # an owner or an attempt, as a name holds it
_JOB = re.compile(r"[0-9]+")  # a job's id: no array, no step
_SEP = "\x1f"  # between the fields of a line of squeue and sacct: no name or reason holds it
_MAX_ANSWER = 16 * 1024**2  # bytes of one answer of a command
_OPTION = re.compile(r"[^\s-][^\n\r]*")  # a value of a profile's option: one line, no option

_SETTINGS = (
    "directory",
    "account",
    "partition",
    "qos",
    "constraint",
    "licenses",
    "reservation",
    "cluster",
    "commands",
    "timeout",
)
_OPTIONS = ("account", "partition", "qos", "constraint", "licenses", "reservation")
"""The settings passed to ``sbatch`` as they are, each as its option of the same name."""

# what the queue and the accounting say of a job's state (the long names; "CANCELLED by 123"
# is read by its first word)
_LIVE = {"PENDING": JobState.QUEUED, "CONFIGURING": JobState.QUEUED, "RUNNING": JobState.RUNNING}
_STILL = {"SUSPENDED", "STOPPED", "RESIZING", "SIGNALING"}  # started, not ended: running
_ENDING = {"COMPLETING", "STAGE_OUT"}  # its command ended, its job not yet: running, not final
# started again by Slurm; SPECIAL_EXIT is one requeued and held until released (a site's
# RequeueExitHold), never an end
_REQUEUED = {"REQUEUED", "REQUEUE_HOLD", "REQUEUE_FED", "SPECIAL_EXIT"}
_REQUEUE_HELD = {"REQUEUE_HOLD", "SPECIAL_EXIT"}
_HELD = {"RESV_DEL_HOLD"}
_ENDED = {"COMPLETED", "FAILED"}
_REMOVED = {
    "CANCELLED": "cancelled",
    "NODE_FAIL": "its node failed",
    "PREEMPTED": "preempted",
    "BOOT_FAIL": "its node failed to boot",
    "DEADLINE": "its deadline passed",
    "REVOKED": "revoked by another cluster",
    "TIMEOUT": "ran out of time",
    "OUT_OF_MEMORY": "ran out of memory",
}
_FINAL = _ENDED | set(_REMOVED)
_NO_HOST = ("None assigned", "(null)", "")  # what Slurm says of the node of a job given none

NEVER_STARTS = (
    "PartitionTimeLimit",
    "PartitionConfig",
    "QOSMaxWallDurationPerJobLimit",
    "AssocMaxWallDurationPerJobLimit",
    "QOSMaxMemoryPerJob",
    "QOSMaxCpuPerJobLimit",
    "InvalidAccount",
    "InvalidQOS",
    "BadConstraints",
    "MaxMemPerLimit",
)
"""Reasons of a pending job that Slurm will never start as it is: held, so that it is removed
and said, never waited for. A reason that may pass by itself is none of them (PartitionNodeLimit
also says the nodes it needs are down or drained, for a while): such a job waits, as any does."""

_REFUSED = (
    "Invalid account",
    "Invalid partition",
    "Invalid qos",
    "Requested time limit is invalid",
    "Requested node configuration is not available",
    "Job violates accounting/QOS policy",
    "Memory specification can not be satisfied",
    "Invalid feature specification",
    "Invalid generic resource",
)
"""What ``sbatch`` says of a job it refused, which a profile's settings decide."""

_POLICY = "Job violates accounting/QOS policy"
"""What ``sbatch`` says of a job beyond any limit of an account or a QOS: how many jobs a person
may have in the queue, which passes, or how large one may be, which does not."""

_LIMIT = re.compile(r"\b(?:QOS|Assoc)[A-Z]\w+")
"""The limit such a job is beyond, which most versions of Slurm name on a line of its own
(``QOSMaxSubmitJobPerUserLimit``, ``AssocGrpSubmitJobsLimit``, ``QOSMaxCpuPerJobLimit``)."""

_IN_TURN = ("", "None", "(null)", "Priority", "Resources", "BeginTime", "Cleaning")
"""Reasons of a pending job that only waits for its turn."""

_UNITS = {"K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4, "P": 1024**5}

JOB_SCRIPT = f"""\
#!/bin/sh
# k4opt: what a Slurm job runs. Nothing of the environment it was submitted from is given to it
# (--export=NIL): who runs it and their home are those of the machine it runs on, and k4opt's
# launcher, the command after this script, makes the rest from the session's recipe.
[ -n "$USER" ] || USER=$(/usr/bin/id -un) || exit {RECIPE_FAILED}
[ -n "$LOGNAME" ] || LOGNAME=$USER
[ -n "$HOME" ] || HOME=$(/usr/bin/getent passwd "$USER" | /usr/bin/cut -d: -f6)
export USER LOGNAME HOME
exec "$@"
"""


@dataclass(frozen=True, slots=True)
class SlurmSettings:
    """How k4opt submits to Slurm, as an execution profile's ``slurm:`` says it.

    ``directory`` holds what Slurm writes of each job (``jobs/OWNER/ATTEMPT.out``, ``.err``) and
    the script every job runs: a directory every machine reads. ``account``, ``partition``,
    ``qos``, ``constraint``, ``licenses`` and ``reservation`` are given to ``sbatch`` as its
    options of these names (the site's to require: k4opt guesses none); ``cluster`` names the
    cluster of a multi-cluster site (``-M``); ``commands`` the directory of Slurm's commands
    (``None``: where the shell k4opt was started in finds them); ``timeout`` how long one may
    take, in seconds."""

    directory: Path
    account: str | None = None
    partition: str | None = None
    qos: str | None = None
    constraint: str | None = None
    licenses: str | None = None
    reservation: str | None = None
    cluster: str | None = None
    commands: str | None = None
    timeout: float = 60.0

    def __post_init__(self) -> None:
        for name in (*_OPTIONS, "cluster"):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, str) or not _OPTION.fullmatch(value)):
                raise RunError(f"slurm: {name} must be one line that is no option, got {value!r}")
        if self.cluster is not None and not _ID.fullmatch(self.cluster):
            raise RunError(f"slurm: cluster {self.cluster!r} is no name of a cluster")
        if (
            isinstance(self.timeout, bool)
            or not isinstance(self.timeout, int | float)
            or not math.isfinite(self.timeout)
            or self.timeout <= 0
        ):
            raise RunError("slurm: timeout must be a positive number of seconds")
        directory = os.path.abspath(self.directory)
        if "\\" in directory:  # it would turn Slurm's file patterns off for the whole path
            raise RunError(f"slurm: directory {directory!r} holds a backslash")
        object.__setattr__(self, "directory", Path(directory))
        if self.commands is not None:
            object.__setattr__(self, "commands", os.path.abspath(self.commands))


def job_name(owner: str, attempt: str) -> str:
    """The name of the job of ``attempt`` of ``owner``; :class:`ValueError` for an owner or
    attempt it would not read back as (:func:`name_parts`)."""
    for value in (owner, attempt):
        if not isinstance(value, str) or not _ID.fullmatch(value):
            raise ValueError(f"{value!r} is no id k4opt names a Slurm job by")
    name = f"{PREFIX}.{owner}.{attempt}.{END}"
    if name_parts(name) != (owner, attempt):  # pragma: no cover - the pattern holds no "."
        raise ValueError(f"{name!r} does not read back as the job of {attempt} of {owner}")
    return name


def name_parts(name: str) -> tuple[str, str] | None:
    """The owner and attempt of a job named by :func:`job_name`; ``None`` for any other name,
    and for one cut short anywhere (its end is missing then)."""
    parts = name.split(".")
    if len(parts) != 4 or parts[0] != PREFIX or parts[3] != END:
        return None
    owner, attempt = parts[1], parts[2]
    if not (_ID.fullmatch(owner) and _ID.fullmatch(attempt)):
        return None
    return owner, attempt


def ours(name: str) -> bool:
    """Whether a job of this name may be one k4opt submitted: one that is, or one cut short
    anywhere, down to its first letter."""
    return name.startswith(PREFIX + ".") or (bool(name) and (PREFIX + ".").startswith(name))


def _cut_from(name: str, owner: str) -> bool:
    """Whether ``name`` may be the name of a job of ``owner``, cut short. One cut within
    ``k4opt.`` says nothing of whose it is, and is far more likely a job the user named so."""
    whole = f"{PREFIX}.{owner}."
    return len(name) > len(PREFIX) + 1 and (name.startswith(whole) or whole.startswith(name))


def duration(seconds: float) -> str:
    """``seconds`` as ``--time`` takes it, rounded up to whole minutes (Slurm's own): never
    less than asked for."""
    minutes = max(1, math.ceil(seconds / 60))
    days, left = divmod(minutes, 24 * 60)
    return f"{days}-{left // 60:02d}:{left % 60:02d}:00"


def mebibytes(size: int) -> str:
    """``size`` bytes as ``--mem`` and ``--tmp`` take them, rounded up to whole MiB (Slurm's
    ``M``): never less than asked for."""
    return f"{max(1, math.ceil(size / 1024**2))}M"


def pattern(path: Path) -> str:
    """``path`` as Slurm's ``--output`` takes it to the letter: ``%`` begins a pattern there."""
    return str(path).replace("%", "%%")


def size(text: str, cpus: int | None = None, unit: str = "M") -> int | None:
    """A size as Slurm writes it (``4000M``, ``3.5G``, ``120K``; ``2000Mc`` per CPU, times
    ``cpus``; ``2000Mn`` per node), in bytes, a number without a unit in ``unit`` (``""``:
    bytes); ``None`` if it says none."""
    match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)([KMGTP]?)([nc]?)", text.strip())
    if match is None:
        return None
    value = float(match.group(1)) * _UNITS.get(match.group(2) or unit, 1)
    if match.group(3) == "c":
        if cpus is None:
            return None
        value *= cpus
    return int(value)


def moment(text: str) -> float | None:
    """A time as Slurm writes it in UTC (``SLURM_TIME_FORMAT=standard``), in seconds since the
    epoch; ``None`` for none (``Unknown``, ``N/A``, ``None``)."""
    try:
        return datetime.strptime(text.strip(), "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC).timestamp()
    except ValueError:
        return None


def version(text: str) -> tuple[int, ...] | None:
    """The version ``sbatch --version`` says (``slurm 23.11.4``), ``None`` if it says none."""
    match = re.search(r"([0-9]+)\.([0-9]+)(?:\.([0-9]+))?", text)
    if match is None:
        return None
    return tuple(int(part or 0) for part in match.groups())


def _user() -> str:
    """The account the jobs are submitted as: that of this process, by its user id; in a
    container, that of the machine that runs Slurm's commands for it, which may name the same id
    otherwise (a container has its own account database), and is the one Slurm knows."""
    relay = _relay.current()
    if relay is not None:
        return str(relay.ask("slurm", {"whoami": True}, 60.0)["user"])
    return _own_user()


def _own_user() -> str:
    """The account this process runs as, by its user id."""
    return pwd.getpwuid(os.getuid()).pw_name


def _told() -> dict[str, str]:
    """What the shell a restarted k4opt came from said of Slurm (:data:`CLIENT`)."""
    with contextlib.suppress(ValueError, TypeError, AttributeError):
        told = json.loads(os.environ.get(CLIENT, "{}"))
        if isinstance(told, dict):
            return {str(key): str(value) for key, value in told.items()}
    return {}


def client() -> dict[str, str]:
    """:data:`CLIENT` for a k4opt started again under a recipe: where this shell finds Slurm's
    commands, and its ``SLURM_CONF``; nothing where it says neither. The commands are those the
    first k4opt found, however often it is started again: a recipe may put others on ``PATH``,
    which may be another Slurm's than the one that was checked."""
    told = _told()
    found = None if told.get("commands") else shutil.which("sbatch")
    if found:
        told["commands"] = os.path.dirname(os.path.realpath(found))
    if os.environ.get("SLURM_CONF"):
        told["SLURM_CONF"] = os.environ["SLURM_CONF"]
    return {CLIENT: json.dumps(told, sort_keys=True)} if told else {}


@dataclass(frozen=True, slots=True)
class _Row:
    """A job as one line of the queue or the accounting says it."""

    id: str
    name: str
    state: str
    reason: str
    submitted: float | None
    started: float | None
    host: str | None
    exit_code: int | None = None
    signaled: bool = False
    memory: int | None = None
    peak: int | None = None


class _Record(NamedTuple):
    """What the accounting says of a job: the job, whether that is all there is to say of how
    it ended (:meth:`SlurmJobs._sacct`), and when its latest run was submitted."""

    info: JobInfo
    complete: bool
    submitted: float | None


class SlurmJobs:
    """The jobs of one Slurm cluster, as the :class:`~k4opt.execution.batch.JobManager` of a
    batch session (:mod:`k4opt.execution.batch`), submitted as the user who runs k4opt. A job may
    run ``runtime`` seconds (``None``: as long as its partition allows); ``label`` is shown with
    every job (its comment), so that a person tells the jobs of a study apart."""

    name = "slurm"

    def __init__(
        self,
        settings: SlurmSettings,
        runtime: int | None = None,
        label: str | None = None,
        *,
        cluster: str | None = None,
    ) -> None:
        """``cluster`` is the one a study recorded it submitted to, where that is not the
        settings' own: looked for there, if it is not the default cluster."""
        self.settings = settings
        self._runtime = runtime
        self.label = label
        self._user = _user()
        self._recorded = cluster  # where a study said its jobs are
        self._cluster: str | None = settings.cluster  # once known
        self._default: str | None = None  # the cluster Slurm's commands reach by default
        self._commands: dict[str, str] = {}
        self._export: str | None = None
        self._submitted: dict[str, float] = {}  # when each job, and each attempt, was submitted
        self._tags: dict[str, JobTags] = {}  # what each job it submitted, or found, runs
        self._born = time.time()
        self._ran: set[str] = set()  # jobs seen started: one that waits again was requeued
        self._ending: dict[str, float] = {}  # since when the queue says it ended (monotonic)
        self._final: dict[str, JobInfo] = {}  # how a job ended, as the accounting says

    # what a manager says of itself

    @property
    def where(self) -> dict[str, str]:
        where = {"kind": "slurm", "user": self._user}
        cluster = self._cluster or self._recorded
        if cluster:
            where["cluster"] = cluster
        if self.settings.commands:  # a profile's own: no shell's PATH may find them again
            where["commands"] = self.settings.commands
        return where

    @property
    def runtime(self) -> float | None:
        return None if self._runtime is None else float(self._runtime)

    def unreachable(self, paths: Collection[Path]) -> list[str]:
        from k4opt.execution.batch._mounts import local_paths

        return local_paths(paths)

    def longer(self, seconds: float) -> str | None:
        hours = math.ceil(seconds / 3600)
        return f"give jobs longer: --runtime {hours}h, or runtime: {hours}h in the profile"

    # the batch system's calls

    def submit(self, request: JobRequest) -> str:
        tags = request.tags
        args = self.options(request)
        logs = self._logs(tags.owner)
        try:  # what comes before Slurm is asked for the job: no job of it can be there
            self._learn()
            # where Slurm writes what it keeps of the job, and the script it runs
            logs.mkdir(parents=True, exist_ok=True)
            script = self._script()
            export = self._export_mode()
        except OSError as exc:
            raise NotSubmittedError(
                f"the directory of the job's Slurm logs cannot be made: {exc.strerror or exc} "
                f"({exc.filename})"
            ) from None
        except SchedulerError as exc:
            raise NotSubmittedError(str(exc)) from None
        self._submitted[f"attempt:{tags.attempt}"] = time.time()
        code, out, err = self._run(
            "sbatch", [*args, f"--export={export}", str(script), *request.command]
        )
        if code != 0:
            raise _refusal(err) or SchedulerError(f"sbatch failed: {_last(err, code)}")
        match = re.fullmatch(
            r"([0-9]+)(?:;(\S+))?", out.strip().splitlines()[-1] if out.strip() else ""
        )
        if match is None:
            raise SchedulerError(f"sbatch answered a submission with {out.strip()!r}")
        job, cluster = match.group(1), match.group(2)
        if cluster and self._cluster is None:
            self._cluster = cluster
        self._register(job, tags.owner, tags.attempt, tags, fresh=True)
        self._submitted[job] = self._submitted[f"attempt:{tags.attempt}"]
        return job

    def options(self, request: JobRequest, *, test: bool = False) -> list[str]:
        """What ``sbatch`` is given for the job of ``request`` (but ``--export``, the script and
        the command): its name, where Slurm writes, one node, the processors its task keeps
        busy, its memory, scratch disk and run time, never requeued, and the site's settings. With
        ``test``, those of ``--test-only``, which writes nothing."""
        tags, settings = request.tags, self.settings
        name = job_name(tags.owner, tags.attempt)
        comment = f"{self.label or ''} {tags.workspace} {tags.task}".strip()
        if "\n" in comment or "\r" in comment:
            raise ValueError(f"{comment!r}: a job's comment is one line")
        command = list(request.command)
        if not command or not os.path.isabs(command[0]):
            raise ValueError(f"a job's program is an absolute path, got {command[:1]!r}")
        logs = self._logs(tags.owner)
        args = ["--test-only"] if test else ["--parsable"]
        args += [f"--job-name={name}", f"--comment={comment}"]
        if not test:
            args += [
                f"--chdir={logs}",
                f"--output={pattern(logs / f'{tags.attempt}.out')}",
                f"--error={pattern(logs / f'{tags.attempt}.err')}",
            ]
        args += ["--nodes=1", "--ntasks=1", f"--cpus-per-task={request.cpus}", "--no-requeue"]
        if request.memory is not None:
            args.append(f"--mem={mebibytes(request.memory)}")
        if request.disk is not None:
            args.append(f"--tmp={mebibytes(request.disk)}")
        runtime = self._runtime
        if request.runtime is not None:  # a job known to be short asks for no more
            runtime = (
                math.ceil(request.runtime)
                if runtime is None
                else min(runtime, math.ceil(request.runtime))
            )
        if runtime is not None:
            args.append(f"--time={duration(runtime)}")
        for option in _OPTIONS:
            value = getattr(settings, option)
            if value is not None:
                args.append(f"--{option}={value}")
        return args + self._clusters()

    def query(self, ids: Collection[str]) -> Mapping[str, JobInfo]:
        wanted = [job for job in ids if _JOB.fullmatch(job)]
        if not wanted:
            return {}
        rows, _, _ = self._queue()
        mine: dict[str, _Row | None] = {}
        for job in wanted:
            row = rows.get(job)
            mine[job] = row if row is not None and self._same(job, row) else None  # not another's
        # gone from the queue, or ended there: as the accounting says
        ask = [
            job
            for job, row in mine.items()
            if job not in self._final and (row is None or _word(row.state) in _FINAL)
        ]
        try:
            history = self._accounting(ask) if ask else {}
        except SchedulerError:
            history = {}  # what the queue said of the others stands; these as it said them
        now = time.monotonic()
        known: dict[str, JobInfo] = {}
        for job, row in mine.items():
            info = self._settled(job, row, history.get(job), now)
            if info is not None:
                known[job] = info
        return known

    def find(self, owner: str, attempt: str | None = None) -> list[JobInfo]:
        if not _ID.fullmatch(owner) or (attempt is not None and not _ID.fullmatch(attempt)):
            raise ValueError(f"{owner!r}, {attempt!r}: no owner and attempt of a k4opt job")
        rows, cut, unread = self._queue()
        # a malformed line may be about any job; a name, only about one it is the start of: the
        # user's own job "k4opt.sh" (what sbatch calls the script k4opt.sh) is none of k4opt's
        unread += [name for name in cut if _cut_from(name, owner)]
        if unread:  # one of its jobs, maybe: none can be said to be left
            raise SchedulerError(
                f"the queue lists jobs whose names cannot be read in full ({unread[0]!r}), so "
                "k4opt cannot tell whether they are its own"
            )
        mine = [row for row in rows.values() if _parts(row)[0] == owner]
        if attempt is None:
            # in the queue and not ended: live, whenever they were submitted (a coordinator that
            # died long ago left them), also one ending, until the queue no longer has it. The
            # queue's name is what the job under each id is now
            live = [row for row in mine if _word(row.state) not in _FINAL]
            for row in live:
                self._register(row.id, *_parts(row))
            return [self._info(row) for row in live]
        queued = {row.id: row for row in mine if _parts(row)[1] == attempt}
        key = f"attempt:{attempt}"
        for job in queued:
            self._register(job, owner, attempt)
        try:
            # by its name: the accounting's records of this attempt, whatever was known
            past = self._accounting_of(job_name(owner, attempt), key)
        except SchedulerError:
            if not queued:
                raise  # in neither, as far as is known: never "no job of it"
            past = {}
        # as query() says them: a job the queue says ended, as the accounting does
        now, found = time.monotonic(), []
        for job in sorted({*queued, *past}, key=int):
            record = past.get(job)
            if job not in queued and record is not None and self._since(job, rows, record):
                # this attempt's under an id Slurm gave another job since: as the accounting
                # says it, waited for as any, and nothing known of the other is changed
                said = self._settled(job, None, record, now, key=f"{job}/{attempt}")
                if said is not None:
                    found.append(said)
                continue
            self._register(job, owner, attempt)
            info = self._settled(job, queued.get(job), past.get(job), now)
            if info is None:
                continue
            self._submitted.setdefault(job, self._submitted.get(key, self._born))
            found.append(info)
        return found

    def remove(self, ids: Collection[str]) -> None:
        wanted = sorted({job for job in ids if _JOB.fullmatch(job)}, key=int)
        if not wanted:
            return
        rows, _, _ = self._queue()
        # this user's k4opt jobs, still in the queue and not ended: what is left to cancel
        verified = [
            job
            for job in wanted
            if job in rows
            and name_parts(rows[job].name) is not None
            and self._same(job, rows[job])
            and _word(rows[job].state) not in _FINAL
        ]
        if not verified:
            return
        code, _, err = self._run(
            "scancel", ["--quiet", f"--user={self._user}", *self._clusters(), *verified]
        )
        if code == 0:
            return
        lines = [line for line in err.strip().splitlines() if line.strip()]
        if lines and all(
            "Invalid job id" in line
            or "already completing or completed" in line
            or "Job/step already" in line
            for line in lines
        ):
            return  # gone meanwhile: removed
        raise SchedulerError(f"scancel did not remove every job: {_last(err, code)}")

    def close(self) -> None:
        """Nothing is kept open: each call runs a command of its own."""

    # what a command checks before anything is submitted

    def reachable(self) -> None:
        """Raise :class:`~k4opt.execution.RunError` unless Slurm can be used from here: its
        commands are found, the queue answers and the accounting can be read."""
        for program in () if _relay.current() else COMMANDS:  # the relay's machine has them
            try:
                self._command(program)
            except SchedulerError as exc:
                raise RunError(str(exc)) from None
        try:
            self._queue()
        except SchedulerError as exc:
            raise RunError(f"Slurm does not answer here: {exc}") from None
        since = datetime.fromtimestamp(time.time() - 60, UTC).strftime("%Y-%m-%dT%H:%M:%S")
        code, _, err = self._run(
            "sacct",
            [
                "-n",
                "-X",
                "-P",
                f"--user={self._user}",
                f"--starttime={since}",
                "--format=JobIDRaw",
                *self._clusters(),
            ],
        )
        if code != 0:
            raise RunError(
                f"Slurm's accounting cannot be read here ({_last(err, code)}): k4opt needs it "
                "(sacct) to tell how each job ended once it left the queue; ask your site, or "
                "run on this machine (--on local)"
            )

    def admits(self, memory: int | None) -> None:
        """Raise :class:`~k4opt.execution.RunError` if Slurm would refuse the jobs of a session
        (``sbatch --test-only``, which submits nothing): an account, partition, QoS or
        constraint it does not know, or a run time or memory beyond what they allow."""
        tags = JobTags("check", "check", "check", "check")
        request = JobRequest(tags, ("/bin/true",), Path("/dev/null"), 1, memory)
        try:  # the jobs' own script, in their shared directory: what Slurm reads, wherever it runs
            script = self._script()
        except OSError as exc:
            raise RunError(f"{self.settings.directory} cannot be written: {exc}") from None
        code, _, err = self._run(
            "sbatch",
            [
                *self.options(request, test=True),
                f"--export={self._export_mode()}",
                str(script),
                "/bin/true",
            ],
        )
        if code != 0:
            raise RunError(
                f"Slurm would not take a job of this profile: {_last(err, code)}; check its "
                "slurm: settings (account, partition, qos, constraint) and --runtime and "
                "--memory against what your site allows"
            )

    # inside

    def _logs(self, owner: str) -> Path:
        """Where Slurm writes what it keeps of the jobs of an owner."""
        if not _ID.fullmatch(owner):
            raise ValueError(f"{owner!r} is no id k4opt names a job's files by")
        return self.settings.directory / "jobs" / owner

    def _script(self) -> Path:
        """The script every job runs (:data:`JOB_SCRIPT`), written once, named by its content:
        another k4opt's, older or newer, sharing the directory, has a file of its own."""
        digest = hashlib.sha256(JOB_SCRIPT.encode()).hexdigest()[:12]
        path = self.settings.directory / f"slurm-job-{digest}.sh"
        self.settings.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            publish(path, JOB_SCRIPT, private=True)
        except FileExistsError:
            if path.read_text(encoding="utf-8") != JOB_SCRIPT:
                raise OSError(f"{path} is not the script of a k4opt job") from None
        return path

    def _export_mode(self) -> str:
        """``NIL`` where ``sbatch`` takes it, else ``ALL`` (of the environment k4opt builds for
        its commands, which holds nothing of the shell's)."""
        if self._export is None:
            _, out, _ = self._run("sbatch", ["--version"])
            found = version(out)
            self._export = "NIL" if found is not None and found >= NIL_SINCE else "ALL"
        return self._export

    def _clusters(self) -> list[str]:
        """``-M CLUSTER`` where the jobs are on a cluster that is not the default one."""
        if self.settings.cluster:
            return [f"--clusters={self.settings.cluster}"]
        if self._recorded is None:
            return []
        if self._default is None:
            self._default = self._cluster_name()
        return [] if self._default == self._recorded else [f"--clusters={self._recorded}"]

    def _cluster_name(self) -> str:
        """The name of the cluster Slurm's commands reach by default."""
        code, out, err = self._run("scontrol", ["show", "config"])
        if code == 0:
            for line in out.splitlines():
                key, _, value = line.partition("=")
                if key.strip() == "ClusterName" and value.strip():
                    return value.strip()
        raise SchedulerError(f"Slurm's cluster name cannot be read: {_last(err, code)}")

    def _learn(self) -> None:
        """Learn the cluster the jobs are on, for :attr:`where`, at the first call."""
        if self._cluster is None:
            self._cluster = self._recorded or self._cluster_name()

    def _queue(self) -> tuple[dict[str, _Row], list[str], list[str]]:
        """This user's jobs in the queue, whatever their state, by id; the names of those that
        may be k4opt's but are not whole; and the malformed lines that may be about one."""
        self._learn()
        fields = _SEP.join(["%i", "%u", "%T", "%V", "%S", "%N", "%r", "%j"])
        code, out, err = self._run(
            "squeue",
            [
                "--noheader",
                "--all",  # also partitions hidden from, or closed to, the user's groups
                f"--user={self._user}",
                "--states=all",
                f"--format={fields}",
                *self._clusters(),
            ],
        )
        if code != 0:
            raise SchedulerError(f"squeue failed: {_last(err, code)}")
        rows: dict[str, _Row] = {}
        cut: list[str] = []
        unread: list[str] = []
        for line in out.splitlines():
            if not line.strip() or line.startswith("CLUSTER:"):
                continue
            parts = line.split(_SEP)
            if len(parts) != 8:
                if PREFIX in line:
                    unread.append(line)
                continue
            job, user, state, submitted, started, host, reason, name = parts
            if user != self._user or not _JOB.fullmatch(job.strip()):
                continue  # another's, or an array or step: none of k4opt's
            if not ours(name):
                continue
            if name_parts(name) is None:
                cut.append(name)
                continue
            rows[job.strip()] = _Row(
                job.strip(),
                name,
                state.strip(),
                reason.strip(),
                moment(submitted),
                moment(started),
                host.strip() or None,
            )
        return rows, cut, unread

    def _accounting(self, ids: Collection[str]) -> dict[str, _Record]:
        """What the accounting says of the jobs ``ids``, for those it has recorded
        (:meth:`_sacct`)."""
        since = min(self._submitted.get(job, self._born) for job in ids) - HISTORY_MARGIN
        return self._sacct([f"--jobs={','.join(sorted(ids, key=int))}"], since, set(ids))

    def _accounting_of(self, name: str, key: str) -> dict[str, _Record]:
        """The jobs named ``name`` the accounting has, since the submission of ``key``."""
        since = self._submitted.get(key, self._born) - HISTORY_MARGIN
        return self._sacct([f"--name={name}"], since, None)

    def _sacct(self, which: list[str], since: float, ids: set[str] | None) -> dict[str, _Record]:
        """What the accounting says of each job ``which`` selects (of ``ids`` alone, if given):
        the job as its latest record of this manager's job says it, and whether that says all
        there is to say (:meth:`_complete`). A record's steps are those listed after it: an id
        Slurm gave another job before, or a run of the job before it was requeued, has steps of
        its own, never taken for this one's."""
        start = datetime.fromtimestamp(since, UTC).strftime("%Y-%m-%dT%H:%M:%S")
        fields = (
            "JobIDRaw,JobName%300,User,State,ExitCode,Submit,Start,NodeList,ReqMem,AllocCPUS,MaxRSS"
        )
        code, out, err = self._run(
            "sacct",
            [
                "--noheader",
                "--parsable2",
                f"--delimiter={_SEP}",
                "--duplicates",
                f"--user={self._user}",
                f"--starttime={start}",
                f"--format={fields}",
                *which,
                *self._clusters(),
            ],
        )
        if code != 0:
            raise SchedulerError(f"sacct failed: {_last(err, code)}")
        # each record of a job, with the steps listed after it: (row, [(step, state, peak, exit)])
        jobs: dict[str, list[tuple[_Row | None, list[tuple[str, str, int | None, str]]]]] = {}
        for line in out.splitlines():
            if not line.strip():
                continue
            parts = line.split(_SEP)
            if len(parts) != 11:
                if PREFIX in line:
                    raise SchedulerError(f"sacct gave a line that cannot be read: {line!r}")
                continue
            raw, name, user, state, exit_, submitted, started, host, req, cpus, rss = parts
            job, dot, step = raw.partition(".")
            if not _JOB.fullmatch(job) or (ids is not None and job not in ids):
                continue
            if dot:  # a step of the record above it: what it used, whether it ran out, how it ended
                records = jobs.get(job)
                if records:
                    records[-1][1].append((step, _word(state), size(rss, unit=""), exit_))
                continue
            if (user and user != self._user) or not ours(name):
                jobs.setdefault(job, []).append((None, []))  # another's: its steps are its own
                continue
            if name_parts(name) is None:
                raise SchedulerError(f"sacct gave a name that cannot be read in full: {name!r}")
            code_, _, signal_ = exit_.partition(":")
            allocated = int(cpus) if cpus.strip().isdigit() else None
            row = _Row(
                job,
                name,
                state.strip(),
                "",
                moment(submitted),
                moment(started),
                host.strip() or None,
                int(code_) if code_.strip().isdigit() else None,
                signal_.strip() not in ("", "0"),
                size(req, allocated) if req.strip() else None,
            )
            jobs.setdefault(job, []).append((row, []))
        found: dict[str, _Record] = {}
        window_of = self._submitted
        for job, records in jobs.items():
            # by its id: a record of the job this manager submitted, or found, under it, never
            # of one Slurm gave that id before. By its name: every record of that name is its
            # job's, whatever the id is now
            window = window_of.get(job, self._born) - HISTORY_MARGIN
            kept = [
                (row, steps)
                for row, steps in records
                if row is not None
                and (
                    ids is None
                    or (self._same(job, row) and (row.submitted is None or row.submitted >= window))
                )
            ]
            if not kept:
                continue
            # the latest run: the last listed of those submitted last (the runs of a requeued
            # job may all say when the job was submitted)
            _, (latest, steps) = max(
                enumerate(kept), key=lambda pair: (pair[1][0].submitted or 0.0, pair[0])
            )
            requeued = sum(1 for row, _ in kept if _word(row.state) in _REQUEUED)
            peaks = [peak for step, _, peak, _ in steps if step == "batch" and peak is not None]
            oom = any(state == "OUT_OF_MEMORY" for _, state, _, _ in steps)
            row = replace(latest, peak=max(peaks) if peaks else None)
            complete = self._complete(row)
            if _word(row.state) in _ENDED and row.host not in (None, *_NO_HOST):
                # a job that ran ended as its script did: what its .batch step says, once the
                # accounting recorded that step ended (its record of the job may say it ended
                # before it says how: an exit status of 0 it writes over a moment later)
                ended = [
                    exit_ for step, state, _, exit_ in steps if step == "batch" and state in _FINAL
                ]
                complete = bool(ended)
                if ended:
                    code_, _, signal_ = ended[-1].partition(":")
                    row = replace(
                        row,
                        exit_code=int(code_) if code_.strip().isdigit() else None,
                        signaled=signal_.strip() not in ("", "0"),
                    )
            info = self._info(row, oom=oom)
            if requeued:
                info = replace(info, starts=max(info.starts, 1) + requeued)
            # a run before a requeue says nothing of how the latest ended: it is known only once
            # its own record is complete. One still waiting or running is as the record says
            live = info.state not in (JobState.ENDED, JobState.REMOVED)
            found[job] = _Record(info, complete or (bool(requeued) and live), latest.submitted)
        return found

    @staticmethod
    def _complete(row: _Row) -> bool:
        """Whether the accounting's record ``row`` says all there is to say of how its job
        ended: one Slurm ended (a run time, a memory, a cancellation, a node: the record's own
        word), or one that never ran; one whose script ended is complete once its .batch step is
        recorded (:meth:`_sacct`). One that is still queued or running says nothing yet."""
        word = _word(row.state)
        return word in _REMOVED or (word in _ENDED and row.host in (None, *_NO_HOST))

    def _settled(
        self,
        job: str,
        row: _Row | None,
        record: _Record | None,
        now: float,
        key: str | None = None,
    ) -> JobInfo | None:
        """What became of ``job``, from the queue's ``row`` and the accounting's ``record`` of
        it (either ``None`` where it has none): as the queue says while it is queued or running
        there; once it ended, as the accounting says once it recorded all of it (kept: final);
        meanwhile as ending (running, started once: whether it was started again is said with
        how it ended), for :data:`ACCOUNTING_WAIT` at most from when it was first seen ended,
        whether the queue still lists it or not, then as what was said of it (a limit the queue
        says it went beyond, at once). ``None``: neither says it ended, nor lists it in the queue
        (unknown, never ended). What is known of it is kept under ``key``: its id, unless Slurm
        gave that id another job since, whose own is never touched."""
        key = job if key is None else key
        if key in self._final:
            return self._final[key]
        if row is not None and _word(row.state) not in _FINAL:
            return self._info(row)
        ended = record is not None and record[0].state in (JobState.ENDED, JobState.REMOVED)
        # a record still queued or running, of a job the queue says ended, is of a run before it
        # (requeued): the latest is not recorded yet, and what the queue says of it stands
        if record is not None and record[1] and (row is None or ended):
            if ended:
                self._final[key] = record[0]
            return record[0]
        if row is not None:
            said = self._info(row)
            if said.exceeded is not None:
                return said  # the queue's own word on a limit: nothing more to wait for
        elif record is not None and ended:
            said = record[0]  # gone from the queue; the accounting's record of it is not whole
        else:
            return None
        since = self._ending.setdefault(key, now)
        if now - since >= ACCOUNTING_WAIT:
            return said
        return replace(
            said,
            state=JobState.RUNNING,
            exit_code=None,
            starts=min(said.starts, 1),  # started again, or not: said with how it ended
            started=None,
            exceeded=None,
            reason="ending: Slurm's accounting has not recorded it yet",
        )

    def _since(self, job: str, rows: Mapping[str, _Row], record: _Record) -> bool:
        """Whether the job under ``job`` now is another than the one ``record`` says of, found
        by its name in the accounting: the queue lists another under that id, or this manager
        knows one it submitted, or found, after that one was submitted (whether it ever started
        or not)."""
        tags = record.info.tags
        if job in rows and name_parts(rows[job].name) != (tags.owner, tags.attempt):
            return True
        known = self._tags.get(job)
        if known is None or (known.owner, known.attempt) == (tags.owner, tags.attempt):
            return False
        submitted = self._submitted.get(job)
        return (
            submitted is not None and record.submitted is not None and record.submitted < submitted
        )

    def _same(self, job: str, row: _Row) -> bool:
        """Whether ``row`` is the job this manager knows under ``job``, if it knows one."""
        parts = name_parts(row.name)
        if parts is None:
            return False
        known = self._tags.get(job)
        return known is None or (known.owner, known.attempt) == parts

    def _register(
        self,
        job: str,
        owner: str,
        attempt: str,
        tags: JobTags | None = None,
        *,
        fresh: bool = False,
    ) -> None:
        """Know ``job`` as the job of ``attempt`` of ``owner`` (with ``tags``, where all of
        them are known): submitted under that id just now (``fresh``), or found by that name. An
        id known as another job's before, or given by a submission, is one Slurm reused:
        nothing said of that job (its end, its starts, its wait for the accounting, when it was
        submitted) is this one's."""
        known = self._tags.get(job)
        if fresh or (known is not None and (known.owner, known.attempt) != (owner, attempt)):
            self._final.pop(job, None)
            self._ending.pop(job, None)
            self._ran.discard(job)
            self._submitted.pop(job, None)
            known = None
        if tags is not None:
            self._tags[job] = tags
        elif known is None:
            self._tags[job] = JobTags(owner, "", "", attempt)

    def _info(self, row: _Row, *, oom: bool = False) -> JobInfo:
        """The job ``row`` describes, as k4opt reads a job's state."""
        parts = name_parts(row.name)
        assert parts is not None
        owner, attempt = parts
        tags = self._tags.get(row.id)
        if tags is None or (tags.owner, tags.attempt) != parts:  # never another job's, reused id
            tags = JobTags(owner, "", "", attempt)
        word = _word(row.state)
        exceeded: Exceeded | None = "memory" if oom or word == "OUT_OF_MEMORY" else None
        if word == "TIMEOUT":
            exceeded = "runtime"
        state: JobState
        starts = 0
        started = row.started
        reason: str | None = None
        exit_code: int | None = None
        if word in _LIVE:
            state = _LIVE[word]
            if word == "PENDING" and (
                row.reason.startswith("JobHeld") or row.reason in NEVER_STARTS
            ):
                state, reason = JobState.HELD, _held(row.reason)
            if state is JobState.RUNNING:
                self._ran.add(row.id)
                starts = 1
            elif row.id in self._ran:  # it ran, and waits again: Slurm started it again
                starts = 2
            if state is not JobState.RUNNING:
                started = None
            if state is JobState.QUEUED and row.reason not in _IN_TURN:
                reason = row.reason.partition(",")[0]  # without the nodes it may go on to list
        elif word in _STILL:
            state, starts = JobState.RUNNING, 1
            self._ran.add(row.id)
        elif word in _ENDING:
            state, starts, started = JobState.RUNNING, 1, None  # no limit of a task's: ending
            reason = "ending"
        elif word in _REQUEUED:
            state, starts, started = JobState.QUEUED, 2, None
            if word in _REQUEUE_HELD:
                state, reason = JobState.HELD, "held after Slurm started it again"
        elif word in _HELD:
            state, reason, started = JobState.HELD, row.state.lower(), None
        elif word in _ENDED:  # its command ended (a step of it may have run out of memory)
            state, starts = JobState.ENDED, 1
            exit_code = None if row.signaled else row.exit_code
            if word == "COMPLETED" and exit_code is None and not row.signaled:
                exit_code = 0  # the queue says how, not with which status: completed is 0
            if exceeded is not None:
                reason = "a step of it ran out of memory"
        elif word in _REMOVED:  # ended by Slurm, or by someone
            state, starts = JobState.REMOVED, 1 if row.started else 0
            reason = _REMOVED[word] + row.state[len(word) :].lower()
        else:  # a state k4opt does not know: queued, until the queue says more
            state, started = JobState.QUEUED, None
            reason = row.state.lower()
        return JobInfo(
            row.id,
            tags,
            state,
            exit_code,
            starts,
            started,
            reason,
            host=row.host if row.host not in (None, *_NO_HOST) else None,
            memory=row.memory,
            peak=row.peak,
            exceeded=exceeded,
            refused=word == "PENDING" and row.reason in NEVER_STARTS,
        )

    def _command(self, program: str) -> str:
        """The path of Slurm's ``program`` (:func:`command_path`), found once."""
        if program not in self._commands:
            self._commands[program] = command_path(program, self.settings.commands)
        return self._commands[program]

    def _run(self, program: str, args: list[str]) -> tuple[int, str, str]:
        """The exit status, output and errors of Slurm's ``program`` run with ``args``, within
        :attr:`SlurmSettings.timeout`; :class:`SchedulerError` if it cannot be run, does not end
        in time (it is killed, with what it started), or says too much. In a container, it is run
        on the machine that started it (:mod:`k4opt.execution.batch._relay`), as it is here."""
        relay = _relay.current()
        if relay is not None:
            asked = {
                "program": program,
                "args": args,
                "commands": self.settings.commands,
                "timeout": self.settings.timeout,
            }
            said = relay.ask("slurm", asked, self.settings.timeout)
            return int(said["code"]), str(said["out"]), str(said["err"])
        path = self._command(program)
        return run_command(program, path, args, command_environment(path), self.settings.timeout)


def command_path(program: str, named: str | None) -> str:
    """The path of Slurm's ``program``: in the directory ``named`` alone, if a profile names one
    (every command of one Slurm: none found elsewhere, which may reach another cluster);
    otherwise in the one the shell a restarted k4opt came from found, or on this process's
    ``PATH``. Raises :class:`SchedulerError` where there is none."""
    if named:
        path = os.path.join(named, program)
        if not os.access(path, os.X_OK):
            raise SchedulerError(
                f"Slurm's {program} is not in {named}, where the profile says Slurm's "
                "commands are (slurm: {commands: ...}): name the directory that holds all of "
                "sbatch, squeue, sacct, scancel and scontrol, or none"
            )
        found: str | None = path
    else:
        directory = _told().get("commands")
        told = os.path.join(directory, program) if directory else None
        found = told if told and os.access(told, os.X_OK) else shutil.which(program)
    if not found:
        raise SchedulerError(
            f"Slurm's {program} is not found here: start k4opt on a machine that submits to "
            "Slurm (a login node), or say where its commands are in a profile "
            "(slurm: {commands: /path/to/slurm/bin})"
        )
    return os.path.abspath(found)


def command_environment(command: str) -> dict[str, str]:
    """What Slurm's ``command`` (its path) is given: who runs it and where Slurm's commands and
    configuration are; never a credential, nothing of the shell's ``SBATCH_*`` or ``SLURM_*``
    (in an allocation, they would be taken for options of every job)."""
    env = {name: os.environ[name] for name in ("HOME", "USER", "LOGNAME") if name in os.environ}
    conf = os.environ.get("SLURM_CONF") or _told().get("SLURM_CONF")
    if conf:
        env["SLURM_CONF"] = conf
    env["PATH"] = ":".join(dict.fromkeys((os.path.dirname(command), "/usr/bin", "/bin")))
    env |= {"LC_ALL": "C", "TZ": "UTC", "SLURM_TIME_FORMAT": "standard"}
    return env


def run_command(
    program: str, path: str, args: list[str], env: Mapping[str, str], timeout: float
) -> tuple[int, str, str]:
    """The exit status, output and errors of Slurm's ``program`` (at ``path``) run with ``args``
    in ``env``, within ``timeout`` seconds; :class:`SchedulerError` if it cannot be run, does not
    end in time (it is killed, with what it started), or says too much."""
    try:
        process = subprocess.Popen(
            [path, *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=dict(env),
            start_new_session=True,  # Ctrl-C reaches k4opt alone, which kills it
            cwd="/",
        )
    except OSError as exc:
        raise SchedulerError(f"{program} cannot be run: {exc.strerror or exc}") from None
    try:
        out, err = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill(process)
        raise SchedulerError(f"{program} did not answer within {timeout:g} s") from None
    except BaseException:
        _kill(process)
        raise
    if len(out) > _MAX_ANSWER or len(err) > _MAX_ANSWER:
        raise SchedulerError(f"{program}'s answer is too long")
    return process.returncode, out.decode(errors="replace"), err.decode(errors="replace")


def answer(asked: Mapping[str, Any], allowed: Collection[str | None]) -> dict[str, Any]:
    """What the machine that started a k4opt in a container answers its request to run one of
    Slurm's commands (:mod:`k4opt.execution.batch._relay`): only one of :data:`COMMANDS`, of the
    Slurm a directory of ``allowed`` names (``None``: the one this machine finds), with arguments
    alone, never an environment or a path to run. Found, given its environment and run as a
    command of a manager here is (:func:`command_path`, :func:`command_environment`,
    :func:`run_command`)."""
    if asked.get("whoami") is True:
        return {"user": _own_user()}
    program, args, named = asked.get("program"), asked.get("args"), asked.get("commands")
    timeout = asked.get("timeout")
    if program not in COMMANDS:
        return {"error": f"{program!r} is none of Slurm's commands k4opt runs"}
    if not isinstance(args, list) or not all(
        isinstance(arg, str) and "\0" not in arg for arg in args
    ):
        return {"error": f"the arguments of {program} are no list of words"}
    if named not in allowed:
        return {"error": f"{named} is no Slurm that the profile or the study named"}
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, int | float)
        or not math.isfinite(timeout)
        or timeout <= 0
    ):
        return {"error": f"{timeout!r} is no time a command of Slurm may take"}
    try:
        path = command_path(program, named)
        code, out, err = run_command(program, path, args, command_environment(path), timeout)
    except SchedulerError as exc:
        return {"error": str(exc)}
    return {"code": code, "out": out, "err": err}


def _kill(process: subprocess.Popen[bytes]) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)
    with contextlib.suppress(OSError, subprocess.TimeoutExpired, ValueError):
        process.communicate(timeout=5.0)


def _parts(row: _Row) -> tuple[str, str]:
    """The owner and attempt of a row of k4opt's (whose name was read in full)."""
    parts = name_parts(row.name)
    assert parts is not None
    return parts


def _word(state: str) -> str:
    """A state by its name alone: ``CANCELLED`` of ``CANCELLED by 1234``."""
    return state.split()[0] if state.split() else ""


def _held(reason: str) -> str:
    if reason in NEVER_STARTS:
        return f"Slurm will never start it as it is asked for ({reason})"
    return f"held ({reason})"


def _last(err: str, code: int) -> str:
    lines = [line.strip() for line in err.strip().splitlines() if line.strip()]
    return lines[-1] if lines else f"exit status {code}"


def _refusal(err: str) -> SubmissionRefusedError | None:
    """What ``err``, the errors of ``sbatch``, says of a job Slurm did not take; ``None`` if it does
    not say that it refused it: its job may be there all the same. A limit on how many jobs
    there may be passes; whether one Slurm does not name does (an old version says one text for
    every limit) is not known; any other holds for every job asked for like this one."""
    lines = [line.strip() for line in err.splitlines()]
    said = next(
        (line for line in lines if any(known.lower() in line.lower() for known in _REFUSED)), None
    )
    if said is None:
        return None
    named = _LIMIT.search(err)
    if _POLICY.lower() in said.lower() and (named is None or "SubmitJob" in named.group()):
        why = named.group() if named is not None else said
        return SubmissionRefusedError(
            f"Slurm takes no more jobs of yours for now ({why})",
            passes=None if named is None else True,
        )
    why = f"{said}, {named.group()}" if named is not None else said
    return SubmissionRefusedError(
        f"Slurm refused the job ({why}): check the slurm: settings of the profile (account, "
        "partition, qos, constraint) and --runtime and --memory",
        passes=False,
    )


# --- as an execution profile configures it (k4opt.execution.profiles)


def _settings(fields: Any, given: object, where: str) -> dict[str, Any]:
    """The keywords of a :class:`SlurmSettings` a profile's ``slurm:`` gives, as far as a file
    can check them (``fields`` raises the profile's errors)."""
    from k4opt.fields import join

    section = fields.mapping(given, where, _SETTINGS)
    settings: dict[str, Any] = {}
    for key in ("directory", "commands"):
        if key in section:
            text = fields.text(section[key], join(where, key))
            settings[key] = Path(os.path.abspath(Path(text).expanduser()))
    for key in (*_OPTIONS, "cluster"):
        if key in section:
            value = section[key]
            text = fields.text(
                str(value) if isinstance(value, int) and not isinstance(value, bool) else value,
                join(where, key),
            )
            if not _OPTION.fullmatch(text):
                raise fields.fail(join(where, key), "must be one line, and no option")
            settings[key] = text
    if "timeout" in section:
        settings["timeout"] = float(fields.seconds(section["timeout"], join(where, "timeout")))
    return settings


def _check_settings(settings: Mapping[str, Any]) -> None:
    SlurmSettings(**_given(settings))


def _given(settings: Mapping[str, Any]) -> dict[str, Any]:
    given = dict(settings)
    if given.get("commands") is not None:
        given["commands"] = str(given["commands"])
    return given


def _defaults(home: Path) -> dict[str, Any]:
    return {"directory": home / ".cache" / "k4opt" / "slurm"}


def _manager(settings: Mapping[str, Any], runtime: int | None, name: str | None) -> SlurmJobs:
    return SlurmJobs(SlurmSettings(**_given(settings)), runtime, name)


def _check(settings: Mapping[str, Any], runtime: int | None, memory: int | None) -> None:
    """Before anything is asked: Slurm's commands, its queue and its accounting answer here;
    once how long and with how much memory a job runs is known: Slurm would take such a job."""
    given = dict(settings)
    given.setdefault("directory", Path(os.path.expanduser("~/.cache/k4opt/slurm")))
    jobs = SlurmJobs(SlurmSettings(**_given(given)), runtime)
    try:
        if runtime is None:
            jobs.reachable()
        else:
            jobs.admits(memory)
    except SchedulerError as exc:
        raise RunError(str(exc)) from None


def _described(settings: Mapping[str, Any]) -> list[tuple[str, str, str]]:
    said = [f"{key} {settings[key]}" for key in (*_OPTIONS, "cluster") if settings.get(key)]
    lines = [("slurm", ", ".join(said), "the profile's slurm: settings")] if said else []
    lines.append(("job logs", str(settings["directory"]), "what Slurm writes of each job"))
    return lines


def _by_hand(where: Mapping[str, str], owner: str) -> str:
    cluster = f" -M {where['cluster']}" if where.get("cluster") else ""
    user = where.get("user", "$USER")
    bin_ = f"{where['commands']}/" if where.get("commands") else ""
    return (
        f"; to see them: {bin_}squeue{cluster} -a -u {user} -h -o '%i %j' | grep "
        f"' {PREFIX}.{owner}.', then {bin_}scancel{cluster} the ids it lists"
    )


SCHEDULER = Scheduler(
    kind="slurm",
    title="Slurm",
    profile="slurm",
    settings=_settings,
    check_settings=_check_settings,
    defaults=_defaults,
    runtime=lambda settings: None,  # a profile's runtime, or the command line's, says it
    limits=(),
    limit=lambda settings: None,
    named={},
    manager=_manager,
    check=_check,
    client=client,
    described=_described,
    by_hand=_by_hand,
)


def _from_where(where: Mapping[str, str]) -> SlurmJobs:
    """A manager of the cluster ``where`` names (:attr:`SlurmJobs.where`), to remove the jobs a
    study left there: its files go to k4opt's cache. Raises :class:`RunError` where another user
    submitted them: this one's search would find none of them, and say they are gone."""
    user, me = where.get("user"), _user()
    if user is not None and user != me:
        raise RunError(
            f"the jobs were submitted by {user}, not by {me}: only they can remove them, "
            "or run the study's command again"
        )
    directory = Path(os.path.expanduser("~/.cache/k4opt/slurm"))
    settings = SlurmSettings(directory, commands=where.get("commands"))
    return SlurmJobs(settings, cluster=where.get("cluster"))


register_manager("slurm", _from_where)
