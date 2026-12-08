"""The wrapper of a job of the fake batch system (:mod:`tests.support.batch`): what a batch node
does with a job, run as ``python -I fake_batch_job.py SCHEDD ID``, detached from whatever started
it, as a batch system's jobs are from the coordinator.

It reads its job (``SCHEDD/jobs/ID.job.json``: the command, the node's environment, the faults to
inject), waits in the queue as long as it is told, then runs the command in a session of its own
with the node's environment (the command sends its output to the job's log itself; what it says
before that is kept in ``SCHEDD/jobs/ID.out``), and says what happens in
``SCHEDD/jobs/ID.run.json`` (written whole, atomically): ``running`` with its pid and start, then
``ended`` with the exit status (``null`` if a signal ended it), ``held`` or ``removed`` with a
reason. SIGTERM (the fake's ``remove``) stops the command's process group, as a batch system's
removal does.

Faults, each of one job: ``delay`` seconds in the queue; ``evict`` (seconds after the attempt was
claimed, then SIGTERM to the command; ``restart`` starts it again under the same id, or it is
``removed``, evicted); ``hold`` (seconds, then held, the command stopped); ``kill`` (once the
attempt's claim exists, SIGKILL to the command: an attempt claimed that never writes its outcome);
``duplicate`` (the command started twice at once); ``lose`` / ``truncate`` the outcome once the
command ended.
"""

import contextlib
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

schedd, job_id = Path(sys.argv[1]), sys.argv[2]
jobs = schedd / "jobs"
job = json.loads((jobs / f"{job_id}.job.json").read_text())
faults = job.get("faults", {})
command, env = job["command"], job["env"]
said = jobs / f"{job_id}.out"
outcome = Path(command[-1]).with_suffix(".outcome.json")  # the job file is the last argument
claim = Path(command[-1]).with_suffix(".claim")
running: list[subprocess.Popen] = []
state = {"pid": os.getpid(), "starts": 0, "started": None, "host": socket.gethostname()}


def say(**what):
    state.update(what)
    temporary = jobs / f".{job_id}.run.json.{os.getpid()}"
    temporary.write_text(json.dumps(state))
    os.replace(temporary, jobs / f"{job_id}.run.json")


def stop(signum=signal.SIGTERM):
    for process in running:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signum)
    deadline = time.monotonic() + 5
    for process in running:
        try:
            process.wait(max(deadline - time.monotonic(), 0.1))
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()


def removed(signum, frame):
    # in a signal handler, which may have interrupted a wait on the commands: reaped with
    # os.waitpid alone, never Popen.wait, whose lock the interrupted wait holds
    for process in running:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGTERM)
    deadline = time.monotonic() + 5
    left = [process.pid for process in running]
    while left and time.monotonic() < deadline:
        left = [pid for pid in left if _running(pid)]
        time.sleep(0.02)
    for pid in left:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(pid, signal.SIGKILL)
        with contextlib.suppress(ChildProcessError):
            os.waitpid(pid, 0)
    say(state="removed", reason="removed", exit_code=None)
    os._exit(0)


def _running(pid):
    try:
        done, _ = os.waitpid(pid, os.WNOHANG)
    except ChildProcessError:
        return False
    return done == 0


signal.signal(signal.SIGTERM, removed)
say(state="queued")
time.sleep(faults.get("delay", 0))


def start():
    state["starts"] += 1
    say(state="running", started=time.time(), starts=state["starts"])
    # what the command says before its launcher sends its output to the job's log, as a batch
    # system keeps a job's output: beside the job, never in the run directory
    with said.open("ab") as out:
        process = subprocess.Popen(
            command,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    running[:] = [process]
    if faults.get("duplicate"):
        with said.open("ab") as out:
            running.append(
                subprocess.Popen(
                    command,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=out,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            )
    # each command leads a process group of its own, which a test kills when it ends
    say(payloads=state.get("payloads", []) + [process.pid for process in running])


def wait_for(seconds):
    """Whether the commands still run after ``seconds``."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if all(process.poll() is not None for process in running):
            return False
        time.sleep(0.02)
    return True


def claimed():
    """Wait until the attempt is claimed (or the command ended): what an eviction then loses."""
    while not claim.exists() and running[0].poll() is None:
        time.sleep(0.01)


start()
if "evict" in faults:
    claimed()
if "evict" in faults and wait_for(faults["evict"]):
    stop()
    if not faults.get("restart"):
        say(state="removed", reason="evicted", exit_code=None)
        sys.exit(0)
    start()  # under the same id: its attempt is claimed already
if "hold" in faults and wait_for(faults["hold"]):
    stop()
    say(state="held", reason=faults.get("reason", "held by the fake batch system"))
    signal.pause()  # until it is removed
if faults.get("kill"):
    claimed()
    stop(signal.SIGKILL)
codes = [process.wait() for process in running]
if faults.get("lose"):
    outcome.unlink(missing_ok=True)
if faults.get("truncate") and outcome.exists():
    data = outcome.read_bytes()
    outcome.chmod(0o644)
    outcome.write_bytes(data[: len(data) // 2])
if faults.get("incomplete") and outcome.exists():  # its JSON and identity, not all it holds
    held = json.loads(outcome.read_text())
    held.get("outcome", {}).pop("status", None)
    outcome.chmod(0o644)
    outcome.write_text(json.dumps(held))
code = codes[0]
say(state="ended", exit_code=None if code < 0 else code, signal=-code if code < 0 else None)
