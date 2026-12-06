"""Internal: one attempt of a task, run from a file, independently of the coordinator.

A *job file* (:func:`write_job`) holds all an attempt needs: what every task of the session needs
(the :class:`~k4opt.execution._worker.SessionSpec` a worker process gets), the task's description
with the attempt it runs as, the directory of its candidate's workspace and the stats of the
files its reads made. :func:`run_job` runs it as the coordinator's own workers run a task, through
a :class:`~k4opt.execution._process.ProcessBackend` of one worker: the worker refuses to start
unless k4opt's code, the evaluators and the software are the session's, the task's time limit
holds, the programs it starts die with it, and its peak memory is measured. The attempt is claimed
first, and its outcome is written beside its directory last
(:mod:`k4opt.execution._attempts`), where the coordinator, or any process that reads the
workspace, takes it.

An attempt claimed already is another execution's (a batch system that started the job again
after an eviction): the job then writes nothing and ends with :data:`CLAIMED`. A job sent
SIGTERM (a batch system that evicts, cancels or times it out) stops its worker and every process
group its task started, writes no outcome and ends with :data:`TERMINATED`: the attempt stays
without an outcome, which the coordinator takes for infrastructure. A process the task started in
a session of its own (``setsid``, ``start_new_session=True``) is in none of those groups and is
not stopped: evaluators must not start one, and a batch backend contains a job's whole process
tree itself.

Run it as ``python -P -c ...`` the way :func:`job_command` writes it, so that the k4opt that
runs it is the one the session runs. The job sees the run directory where the coordinator sees
it, on the same filesystem: the stats it observes of the files it makes, and those it checks of
the files its reads made, hold only there (:class:`~k4opt.execution._tasks.Observations`). The
job file is a pickle the coordinator wrote, readable by its owner alone: it is never read from
where another could have written it.
"""

from __future__ import annotations

import pickle
import signal
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import k4opt
from k4opt.execution._attempts import ClaimedError, encode, publish_outcome
from k4opt.execution._process import ProcessBackend
from k4opt.execution._tasks import Observations, TaskOutcome, TaskSpec, Workspace
from k4opt.execution._worker import SessionSpec
from k4opt.jsonio import publish

CLAIMED = 3
"""The exit status of a job whose attempt was claimed already: it wrote nothing."""

TERMINATED = 128 + signal.SIGTERM
"""The exit status of a job sent SIGTERM: what its task started was stopped, and it wrote no
outcome."""


class _Terminated(BaseException):
    """SIGTERM reached the job: what runs is stopped as the backend stops it, never left behind."""


def _terminate(signum: int, frame: object) -> None:
    raise _Terminated


_HOME = Path(k4opt.__file__).resolve().parents[1]  # the directory this very k4opt comes from

_MAIN = (
    "import sys; sys.path.insert(0, sys.argv[1]); "
    "from k4opt.execution._job import main; sys.exit(main(sys.argv[2:]))"
)

_POLL = 1.0  # seconds between looks at the worker while the task runs


@dataclass(frozen=True, slots=True)
class Job:
    """One attempt of a task: the ``session`` every task of it needs, the task's ``spec`` (with
    its attempt), the ``root`` of its candidate's workspace where the job runs, and what was
    ``seen`` of the files its reads made."""

    session: SessionSpec
    spec: TaskSpec
    root: Path
    seen: Observations


def write_job(path: Path, job: Job) -> None:
    """Write ``job`` to ``path``, readable by its owner alone, never over another file."""
    if job.spec.attempt is None or job.spec.task.directory is None:
        raise ValueError(f"{job.spec.task.id.label}: a job runs an attempt of a task that writes")
    publish(path, pickle.dumps(job), private=True)


def job_command(path: Path, python: str | None = None) -> list[str]:
    """The command that runs the job in ``path`` with this k4opt, first on the path of
    ``python`` (this interpreter if ``None``)."""
    return [python or sys.executable, "-P", "-c", _MAIN, str(_HOME), str(path)]


def run_job(path: Path) -> int:
    """Run the job in ``path``: claim its attempt, run its task in a worker process and write its
    outcome. Returns 0 once the outcome is written, :data:`CLAIMED` if the attempt was another
    execution's, which wrote nothing here, and :data:`TERMINATED` if SIGTERM stopped it."""
    job = pickle.loads(path.read_bytes())
    assert isinstance(job, Job)
    spec = job.spec
    directory, attempt = spec.task.directory, spec.attempt
    assert directory is not None
    assert attempt is not None
    # SIGTERM unwinds into the backend's cleanup, which stops the worker and the process groups
    # its task started; without it, Python would end here and leave them running
    previous = signal.signal(signal.SIGTERM, _terminate)
    try:
        backend = ProcessBackend(job.session, 1)
        ended: TaskOutcome | BaseException
        observed = Observations()
        try:
            backend.open(Workspace(spec.workspace, job.root))
            backend.submit(spec, job.seen)  # claims the attempt before a worker is taken for it
            while not (completions := backend.wait(_POLL)):
                pass
            ((_, ended, observed),) = completions
        except ClaimedError:
            return CLAIMED
        except _Terminated:
            return TERMINATED
        except Exception as exc:  # a worker that refused the session, one that could not be reached
            ended = exc
        finally:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)  # the cleanup itself runs to its end
            backend.close()
        publish_outcome(job.root, directory, attempt, encode(spec, ended, observed))
        return 0
    finally:
        signal.signal(signal.SIGTERM, previous)


def main(argv: Sequence[str]) -> int:
    """Run the job whose file ``argv[0]`` names."""
    if len(argv) != 1:
        print("usage: run a k4opt job file: JOB", file=sys.stderr)
        return 2
    return run_job(Path(argv[0]))
