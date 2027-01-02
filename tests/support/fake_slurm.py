"""A fake Slurm for tests: its commands (``sbatch``, ``squeue``, ``sacct``, ``scancel``,
``scontrol``) as small programs on a ``PATH`` of their own, which :class:`FakeSlurm` writes.

They are no second batch system: each translates what Slurm's command would be asked into a
call of the fake batch system of :mod:`tests.support.batch` (whose jobs run the very command
submitted, detached, in a node's environment), and its answer into what Slurm's command would
print. The real :class:`~k4opt.execution.batch.slurm.SlurmJobs` so runs against them, through
its own subprocesses, as it would against Slurm.

What each command is asked is appended to ``ROOT/calls.jsonl`` (its arguments, and the
environment it was given). What they do besides is said by ``ROOT/config.json``
(:meth:`FakeSlurm.configure`):

* ``user`` whose jobs they are, ``version`` (``sbatch --version``), ``cluster`` (its name);
  ``reply_cluster``: ``sbatch --parsable`` answers ``ID;CLUSTER``;
* ``calls``: by command, what its first, second, ... call does: ``null`` (answers), ``"down"``
  (fails at once, as a controller that cannot be reached), ``"hang"`` (sleeps ``hang`` seconds:
  a caller's timeout kills it), ``"reject"`` (``sbatch`` refuses the job), ``"ambiguous"``
  (``sbatch`` makes the job, then fails as if its answer was lost), ``"late"`` (``sbatch`` fails,
  and its job is made by a later command, ``late`` seconds on);
* ``max_memory``: the most MiB a job may ask for (``--mem``): ``sbatch`` refuses more;
* ``submit_limit``: how many jobs the user may have in the queue: ``sbatch`` refuses one more;
* ``faults``: by task label, the faults of :class:`~tests.support.batch.FakeJobs` of each
  submission;
* ``min_job_age``: seconds an ended job stays in the queue (``null``: always);
  ``accounting_delay``: seconds the accounting says an ended job runs still;
  ``accounting``: ``false`` for a site without it; ``steps_delay``: seconds the accounting says
  an ended job ended (exit status ``0:0``) without its ``.batch`` step, as slurmdbd may;
* ``step_oom``: task labels whose job's ``.batch`` step the accounting says ran out of memory,
  while the job itself completed or failed (as Slurm says it for a program its cgroup killed);
* ``requeued``: task labels whose job the accounting lists once more, as requeued, before;
* ``states``: by task label, the state the queue says a live job of it is in (``SPECIAL_EXIT``:
  requeued and held by the site's RequeueExitHold), and its pending reason (``reasons``);
* ``truncate``: names are cut to so many characters; ``malformed``: the queue says a line of
  k4opt's it cannot read; ``hidden``: task labels whose jobs run in a hidden partition, which
  the queue lists only when asked for all partitions (``--all``);
* ``unrelated``: other jobs, in the queue and the accounting (``id``, ``user``, ``name``,
  ``state``, ``submitted`` seconds ago), which ``scancel`` records if it is ever asked to cancel
  one.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import math
import os
import pwd
import shlex
import sys
import time
import types
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve()
COMMANDS = ("sbatch", "squeue", "sacct", "scancel", "scontrol")
DEFAULTS: dict[str, Any] = {
    "version": "slurm 23.11.4",
    "cluster": "fakecluster",
    "reply_cluster": False,
    "calls": {},
    "submit_limit": None,
    "max_memory": None,
    "faults": {},
    "hang": 30.0,
    "late": 0.3,
    "min_job_age": None,
    "accounting": True,
    "accounting_delay": 0.0,
    "steps_delay": 0.0,
    "step_oom": [],
    "requeued": [],
    "truncate": None,
    "malformed": False,
    "hidden": [],
    "states": {},
    "reasons": {},
    "unrelated": [],
}


class FakeSlurm:
    """A fake Slurm in ``root``, whose jobs are ``user``'s (this process's account by default):
    :attr:`bin` holds its commands; :attr:`jobs` is the fake batch system they run jobs on, as a
    test looks at it."""

    def __init__(self, root: Path, user: str | None = None) -> None:
        from tests.support.batch import FakeJobs

        self.root = root
        self.bin = root / "bin"
        self.schedd = root / "schedd"
        self.bin.mkdir(parents=True, exist_ok=True)
        self.jobs = FakeJobs(self.schedd)
        self.user = user or pwd.getpwuid(os.getuid()).pw_name
        self.configure(**DEFAULTS, user=self.user)
        python = shlex.quote(sys.executable)
        paths = shlex.quote(os.pathsep.join([*sys.path[1:], os.environ.get("PYTHONPATH", "")]))
        libraries = shlex.quote(os.environ.get("LD_LIBRARY_PATH", ""))
        for command in COMMANDS:
            program = self.bin / command
            # the environment it was given is kept first, as it was; then what the fake itself
            # needs to run (this Python's libraries and modules), which Slurm's commands do not
            program.write_text(
                "#!/bin/sh\n"
                f"given=$(/usr/bin/mktemp {shlex.quote(str(root))}/given.XXXXXX) || exit 1\n"
                '/usr/bin/env -0 > "$given"\n'
                f"LD_LIBRARY_PATH={libraries} PYTHONPATH={paths} exec {python} "
                f'{shlex.quote(str(HERE))} {shlex.quote(str(root))} {command} "$given" "$@"\n'
            )
            program.chmod(0o755)

    def configure(self, **changes: Any) -> None:
        path = self.root / "config.json"
        config = json.loads(path.read_text()) if path.exists() else {}
        path.write_text(json.dumps(config | changes))

    def calls(self, command: str | None = None) -> list[dict[str, Any]]:
        """What its commands were asked, in order (``command``'s alone, if given)."""
        path = self.root / "calls.jsonl"
        if not path.exists():
            return []
        said = [json.loads(line) for line in path.read_text().splitlines() if line]
        return [call for call in said if command in (None, call["command"])]

    def cancelled_unrelated(self) -> list[str]:
        return list(_state_of(self.root).get("cancelled_unrelated", []))

    def shutdown(self) -> None:
        self.jobs.shutdown()


# --- the commands


def _state_of(root: Path) -> dict[str, Any]:
    path = root / "state.json"
    return json.loads(path.read_text()) if path.exists() else {}


@contextlib.contextmanager
def _locked(root: Path) -> Iterator[dict[str, Any]]:
    """The state of the fake (counters, jobs' names, late submissions), one command at a time."""
    with open(root / "lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = _state_of(root)
        try:
            yield state
        finally:
            (root / "state.json.new").write_text(json.dumps(state))
            os.replace(root / "state.json.new", root / "state.json")


def _when(seconds: float | None) -> str:
    if seconds is None:
        return "Unknown"
    return datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%dT%H:%M:%S")


def _mebibytes(memory: str) -> int:
    """``--mem`` in MiB, as Slurm reads it: a number with ``K``, ``M`` (the default), ``G`` or
    ``T``."""
    unit = memory[-1:].upper()
    scale = {"K": 1 / 1024, "M": 1, "G": 1024, "T": 1024**2}
    if unit not in scale:
        return int(memory)
    return math.ceil(float(memory[:-1]) * scale[unit])


def _options(args: list[str]) -> tuple[dict[str, str], list[str]]:
    """``--name=value`` options (``--flag`` alone: ``""``), until the first other argument."""
    options: dict[str, str] = {}
    for index, arg in enumerate(args):
        if not arg.startswith("-"):
            return options, args[index:]
        name, _, value = arg.partition("=")
        options[name.lstrip("-")] = value
    return options, []


class _Command:
    def __init__(self, root: Path, command: str, given: Path, args: list[str]) -> None:
        from tests.support.batch import FakeJobs

        self.root, self.command, self.args = root, command, args
        self.config = json.loads((root / "config.json").read_text())
        self.fake = FakeJobs(root / "schedd")
        pairs = (item.partition("=") for item in given.read_bytes().decode().split("\0"))
        self.given = {name: value for name, _, value in pairs if name}
        given.unlink()
        with (root / "calls.jsonl").open("a") as calls:
            calls.write(json.dumps({"command": command, "args": args, "env": self.given}))
            calls.write("\n")

    def run(self) -> int:
        with _locked(self.root) as state:
            counts = state.setdefault("calls", {})
            index = counts.get(self.command, 0)
            counts[self.command] = index + 1
            planned = self.config["calls"].get(self.command, [])
            how = planned[index] if index < len(planned) else None
            self._late(state)
        if how == "down":
            print(f"{self.command}: error: Unable to contact slurm controller", file=sys.stderr)
            return 1
        if how == "hang":
            time.sleep(self.config["hang"])
            return 1
        return getattr(self, self.command)(how)

    def _late(self, state: dict[str, Any]) -> None:
        """Make the jobs of late submissions that are due."""
        pending = []
        for due, request in state.get("late", []):
            if time.time() >= due:
                self._make(state, request)
            else:
                pending.append([due, request])
        state["late"] = pending

    # sbatch

    def sbatch(self, how: str | None) -> int:
        if self.args == ["--version"]:
            print(self.config["version"])
            return 0
        options, rest = _options(self.args)
        refusal = (
            "sbatch: error: Batch job submission failed: Invalid account or account/partition "
            "combination specified"
        )
        if not rest or not os.access(rest[0], os.R_OK):  # read where sbatch runs, as Slurm reads it
            print(f"sbatch: error: Unable to open file {rest[:1]}", file=sys.stderr)
            return 1
        most, asked = self.config.get("max_memory"), _mebibytes(options.get("mem", "0"))
        if most is not None and asked > most:
            print("sbatch: error: Memory specification can not be satisfied", file=sys.stderr)
            return 1
        if "test-only" in options:
            if how == "reject":
                print(refusal, file=sys.stderr)
                return 1
            print(
                "sbatch: Job 999 to start at 2026-12-13T12:00:00 using 1 processors",
                file=sys.stderr,
            )
            return 0
        if how == "reject":
            print(refusal, file=sys.stderr)
            return 1
        limit = self.config["submit_limit"]
        if limit is not None and len(self.fake.live()) >= limit:
            print(
                "sbatch: error: Batch job submission failed: Job violates accounting/QOS policy "
                "(job submit limit, user's size and/or time limits)\n"
                "sbatch: error: QOSMaxSubmitJobPerUserLimit",
                file=sys.stderr,
            )
            return 1
        request = {"options": options, "rest": rest, "env": self.given}
        if how == "late":
            with _locked(self.root) as state:
                state.setdefault("late", []).append([time.time() + self.config["late"], request])
            print("sbatch: error: Batch job submission failed: Socket timed out", file=sys.stderr)
            return 1
        with _locked(self.root) as state:
            job = self._make(state, request)
        if how == "ambiguous":
            print("sbatch: error: Batch job submission failed: Socket timed out", file=sys.stderr)
            return 1
        print(f"{job};{self.config['cluster']}" if self.config["reply_cluster"] else job)
        return 0

    def _make(self, state: dict[str, Any], request: dict[str, Any]) -> str:
        from k4opt.execution.batch import JobRequest, JobTags
        from k4opt.execution.batch.slurm import name_parts

        options, rest = request["options"], request["rest"]
        parts = name_parts(options["job-name"])
        assert parts is not None, options["job-name"]
        comment = options.get("comment", "").rsplit(" ", 2)
        workspace, task = comment[-2], comment[-1]
        memory = options.get("mem")
        tags = JobTags(parts[0], workspace, task, parts[1])
        job_request = JobRequest(
            tags,
            ("/bin/sh", *rest),  # the script, and the command it runs
            Path(options.get("output", "/dev/null")),
            int(options.get("cpus-per-task", "1")),
            None if memory is None else _mebibytes(memory) * 1024**2,
        )
        self.fake.faults = self.config["faults"]
        self.fake._made = state.setdefault("made", {})
        # what the fake batch system takes of this process's environment for a job (who runs
        # it), as Slurm would give it: nothing of the submitter's (NIL), or all it was given
        os.environ.clear()
        if options.get("export") != "NIL":
            os.environ.update(request["env"])
        job = self.fake.submit(job_request)
        state.setdefault("jobs", {})[job] = {
            "name": options["job-name"],
            "submitted": time.time(),
            "task": task,
            "options": options,
            "cpus": options.get("cpus-per-task", "1"),
            "memory": memory,
        }
        return job

    # squeue

    def _rows(self) -> list[dict[str, Any]]:
        """Every job the fake knows, as Slurm would say it: its state, times and name."""
        from k4opt.execution.batch import JobState

        state = _state_of(self.root)
        known = state.get("jobs", {})
        rows = []
        for info in self.fake.all():
            kept = known.get(info.id)
            if kept is None:
                continue
            run = self.root / "schedd" / "jobs" / f"{info.id}.run.json"
            ended_at = run.stat().st_mtime if run.exists() else None
            task = kept["task"]
            if info.state is JobState.QUEUED:
                word, reason = ("REQUEUED" if info.starts else "PENDING"), "Priority"
            elif info.state is JobState.RUNNING:
                word, reason = ("REQUEUED" if info.starts > 1 else "RUNNING"), "None"
            elif info.state is JobState.HELD:
                word = {"memory": "OUT_OF_MEMORY", "disk": "FAILED"}.get(info.exceeded or "", "")
                word, reason = word or "PENDING", "JobHeldAdmin" if not word else "None"
            elif info.state is JobState.ENDED:
                word, reason = ("COMPLETED" if info.exit_code == 0 else "FAILED"), "None"
            else:
                word = {"runtime": "TIMEOUT", "memory": "OUT_OF_MEMORY"}.get(info.exceeded or "")
                word, reason = word or f"CANCELLED by {os.getuid()}", "None"
            if word in ("PENDING", "RUNNING") and task in self.config["states"]:
                word = self.config["states"][task]
            if word == "PENDING" and task in self.config["reasons"]:
                reason = self.config["reasons"][task]
            name = kept["name"]
            if self.config["truncate"]:
                name = name[: self.config["truncate"]]
            exit_code = info.exit_code
            rows.append(
                {
                    "id": info.id,
                    "user": self.config["user"],
                    "state": word,
                    "reason": reason,
                    "submitted": kept["submitted"],
                    "started": info.started,
                    "node": info.host or "",
                    "name": name,
                    "comment": "",
                    "task": task,
                    "ended": ended_at
                    if word not in ("PENDING", "RUNNING", "REQUEUED", "SPECIAL_EXIT")
                    else None,
                    "exit": "0:9"
                    if exit_code is None and word == "FAILED"
                    else f"{exit_code or 0}:0",
                    "memory": kept.get("memory") or "",
                    "cpus": kept.get("cpus", "1"),
                }
            )
        rows.extend(
            {
                "id": str(other["id"]),
                "user": other.get("user", self.config["user"]),
                "state": other.get("state", "RUNNING"),
                "reason": "None",
                "submitted": time.time() - other.get("submitted", 0),
                "started": time.time() - other.get("submitted", 0),
                "node": "node9",
                "name": other["name"],
                "comment": "",
                "task": "",
                "ended": None,
                "exit": "0:0",
                "memory": "1000M",
                "cpus": "1",
            }
            for other in self.config["unrelated"]
        )
        return rows

    def squeue(self, how: str | None) -> int:
        options, _ = _options(self.args)
        user = options.get("user")
        every = options.get("states") == "all"
        hidden = set(self.config["hidden"]) if "all" not in options else set()
        live = ("PENDING", "RUNNING", "REQUEUED", "COMPLETING", "CONFIGURING", "SPECIAL_EXIT")
        specs = options["format"].split("\x1f")
        age = self.config["min_job_age"]
        for row in self._rows():
            if user is not None and row["user"] != user:
                continue
            if row["task"] in hidden:
                continue  # a hidden partition's: not listed without --all
            if row["state"].split()[0] not in live:
                if not every:
                    continue
                if (
                    age is not None
                    and row["ended"] is not None
                    and time.time() - row["ended"] > age
                ):
                    continue  # gone from the queue: the accounting alone has it
            fields = {
                "%i": row["id"],
                "%u": row["user"],
                "%T": row["state"],
                "%V": _when(row["submitted"]),
                "%S": _when(row["started"]),
                "%N": row["node"],
                "%r": row["reason"],
                "%j": row["name"],
                "%k": row["comment"],
            }
            print("\x1f".join(fields[spec] for spec in specs))
        if self.config["malformed"]:
            print(self.config["malformed"])
        return 0

    # sacct

    def sacct(self, how: str | None) -> int:
        if not self.config["accounting"]:
            print("sacct: error: Slurm accounting storage is disabled", file=sys.stderr)
            return 1
        options, _ = _options(self.args)
        ids = set(options["jobs"].split(",")) if options.get("jobs") else None
        name = options.get("name")
        user = options.get("user")
        delimiter = options.get("delimiter", "|")
        fields = [field.split("%")[0] for field in options["format"].split(",")]
        delay = self.config["accounting_delay"]
        lines = []
        for row in self._rows():
            if user is not None and row["user"] != user:
                continue
            if ids is not None and row["id"] not in ids:
                continue
            if name is not None and row["name"] != name:
                continue
            state = row["state"]
            if row["ended"] is not None and time.time() - row["ended"] < delay:
                state = "RUNNING"  # not recorded yet: as it was when it last was
            steps_late = (
                row["ended"] is not None and time.time() - row["ended"] < self.config["steps_delay"]
            )
            records = [dict(row, state=state, exit="0:0") if steps_late else dict(row, state=state)]
            if row["task"] in self.config["requeued"] and options.get("duplicates") is not None:
                # as slurmdbd lists them: each run says when the job was submitted
                records.insert(0, dict(row, state="REQUEUED"))
            lines.extend(
                self._line(fields, record, record["id"], record["state"]) for record in records
            )
            if state not in ("PENDING", "RUNNING", "REQUEUED") and not steps_late:
                oom = row["task"] in self.config["step_oom"]
                lines.append(
                    self._line(fields, row, f"{row['id']}.batch", "OUT_OF_MEMORY" if oom else state)
                )
                lines.append(self._line(fields, row, f"{row['id']}.extern", "COMPLETED"))
        print("\n".join(line.replace("|", delimiter) for line in lines))
        return 0

    def _line(self, fields: list[str], row: dict[str, Any], raw: str, state: str) -> str:
        step = "." in raw
        values = {
            "JobIDRaw": raw,
            "JobName": "batch" if raw.endswith(".batch") else "extern" if step else row["name"],
            "User": "" if step else row["user"],
            "State": state,
            "ExitCode": row["exit"],
            "Submit": _when(row["submitted"]),
            "Start": _when(row["started"]),
            "NodeList": row["node"],
            "ReqMem": row["memory"],
            "AllocCPUS": row["cpus"],
            "MaxRSS": "6291456K" if raw.endswith(".batch") else "",
        }
        return "|".join(values[field] for field in fields)

    # scancel

    def scancel(self, how: str | None) -> int:
        options, ids = _options(self.args)
        user = options.get("user")
        unrelated = {str(other["id"]): other for other in self.config["unrelated"]}
        known = _state_of(self.root).get("jobs", {})
        failed = False
        for job in ids:
            if job in unrelated:
                if user is None or unrelated[job].get("user", self.config["user"]) == user:
                    with _locked(self.root) as state:
                        state.setdefault("cancelled_unrelated", []).append(job)
                continue
            if job not in known:
                print(
                    f"scancel: error: Kill job error on job id {job}: Invalid job id specified",
                    file=sys.stderr,
                )
                failed = True
                continue
            if user is not None and user != self.config["user"]:
                continue
            self.fake.remove([job])
        return 1 if failed else 0

    # scontrol

    def scontrol(self, how: str | None) -> int:
        if self.args[:2] == ["show", "config"]:
            print("Configuration data as of 2026-12-13T12:00:00")
            print(f"ClusterName             = {self.config['cluster']}")
            print("MinJobAge               = 300 sec")
            return 0
        print(f"scontrol: unknown command {self.args!r}", file=sys.stderr)
        return 1


def main(argv: list[str]) -> int:
    root, command, given, *args = argv
    return _Command(Path(root), command, Path(given), args).run()


if __name__ == "__main__":
    # the stack's own "tests" package is on the path: this one is named by hand
    sys.path.insert(0, str(HERE.parents[2]))
    tests = types.ModuleType("tests")
    tests.__path__ = [str(HERE.parents[1])]
    sys.modules["tests"] = tests
    sys.exit(main(sys.argv[1:]))
