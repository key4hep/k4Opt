"""The attempts of a task: claimed once, their outcome written once as plain JSON, one of them
accepted by the coordinator alone."""

from __future__ import annotations

import contextlib
import errno
import json
import os
import socket
import subprocess
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from k4opt.evaluation import (
    Artifact,
    EvaluationContractError,
    EvaluationResult,
    Measurement,
    Status,
)
from k4opt.execution import ProvenanceError, RunError
from k4opt.execution._attempts import (
    ClaimedError,
    OwnedError,
    Owner,
    accept,
    accepted,
    check_resolved,
    claim,
    decode,
    encode,
    forget_accepted,
    has_outcome,
    new_attempt,
    publish_outcome,
    read_outcome,
    same_outcome,
)
from k4opt.execution._tasks import GeometryWork, Observations, TaskOutcome, TaskSpec
from k4opt.execution._worker import RemoteTraceback, TaskError
from k4opt.execution.errors import InfrastructureLossError, LostError, UnfencedLossError
from k4opt.frozen import FrozenMap, same_json
from k4opt.problem.plan import (
    ATTEMPT_ID,
    GEOMETRY,
    Kind,
    Plan,
    Task,
    TaskId,
    attempt_directory,
)
from k4opt.record.results import PeakMemory

STAGE = TaskId(Kind.STAGE, "simulation", "gamma")
EVALUATION = TaskId(Kind.EVALUATOR, "test.cell_count", "gamma")
DIRECTORY = "samples/gamma/simulation"
EVALUATED = "samples/gamma/evaluators/test.cell_count"
SHA = "0" * 64
WORKSPACE = "c0ffee"
STAGE_SPEC = TaskSpec(WORKSPACE, Task(STAGE, (GEOMETRY,), DIRECTORY), attempt="a" * 16)
EVALUATION_SPEC = TaskSpec(WORKSPACE, Task(EVALUATION, (STAGE,), EVALUATED), attempt="b" * 16)


def stage_outcome() -> TaskOutcome:
    """An outcome of a stage, with every kind of value an outcome holds."""
    output = Path(f"{DIRECTORY}/attempts/{'a' * 16}/events.edm4hep.root")
    return TaskOutcome(
        STAGE,
        "done",
        None,
        output,
        FrozenMap({"stdout": output.parent / "ddsim.out"}),
        {
            "argv": ("ddsim", "--steeringFile", "x"),
            "events_read": 1000,
            "observed": {"level": "files", "complete": True, "undeclared": {}},
            "files": {"steering": {"path": "/abs/steer.py", "bytes": 3, "sha256": SHA}},
        },
        12.5,
        FrozenMap({"events": Artifact("gamma/simulation#events", output, 1234, SHA)}),
        memory=PeakMemory(1_000_000, 2_000_000),
    )


def evaluation_outcome() -> TaskOutcome:
    workdir = Path(f"samples/gamma/evaluators/test.cell_count/attempts/{'b' * 16}")
    result = EvaluationResult.invalid(
        "too few cells",
        [Measurement("simulation", "cells", 3), Measurement("simulation", "r", 0.1, "mm", 0.01)],
        artifacts={"histogram": workdir / "h.json"},
        provenance={"version": [1, 2], "note": None},
    )
    return TaskOutcome(
        EVALUATION,
        Status.INVALID,
        "too few cells",
        made=FrozenMap(
            {"histogram": Artifact("gamma/test.cell_count#histogram", workdir / "h.json", 7, SHA)}
        ),
        result=result,
        workdir=workdir,
        call_seconds=0.25,
        memory=PeakMemory(None, None),
    )


def observed_of(ended: object) -> Observations:
    """What a task that left ``ended`` observed of the files it made: a stat of each."""
    if not isinstance(ended, TaskOutcome):
        return Observations()
    return Observations(
        FrozenMap({made.ref: (made.bytes, 1, 2, 3) for made in ended.made.values()})
    )


@pytest.mark.parametrize(
    ("spec", "outcome"), [(STAGE_SPEC, stage_outcome()), (EVALUATION_SPEC, evaluation_outcome())]
)
def test_an_outcome_reads_back_as_it_was_written(
    tmp_path: Path, spec: TaskSpec, outcome: TaskOutcome
) -> None:
    observed = replace(
        observed_of(outcome),
        tree=FrozenMap({"a.xml": (5, 6, 7, 8)}),
        hashes=FrozenMap({"a.xml": SHA}),
    )
    encoded = encode(spec, outcome, observed)
    attempt = spec.attempt
    assert attempt is not None
    sha256 = publish_outcome(tmp_path, DIRECTORY, attempt, encoded)
    held, read_sha = read_outcome(tmp_path, DIRECTORY, attempt)
    assert read_sha == sha256 and same_json(held, encoded)
    assert (held["workspace"], held["attempt"]) == (WORKSPACE, attempt)
    taken, seen = decode(held, spec)
    assert isinstance(taken, TaskOutcome)
    assert same_json(encode(spec, taken, seen), encoded)
    assert taken.task == outcome.task and taken.made == outcome.made and seen == observed
    if outcome.result is not None:
        assert taken.result == outcome.result
    assert same_json(taken.provenance, outcome.provenance)


def test_an_outcome_is_plain_json_and_written_once(tmp_path: Path) -> None:
    attempt = new_attempt()
    encoded = encode(STAGE_SPEC, stage_outcome(), observed_of(stage_outcome()))
    publish_outcome(tmp_path, DIRECTORY, attempt, encoded)
    path = tmp_path / DIRECTORY / "attempts" / f"{attempt}.outcome.json"
    assert json.loads(path.read_text())["schema"] == "k4opt.outcome/4"
    with pytest.raises(FileExistsError):
        publish_outcome(tmp_path, DIRECTORY, attempt, encoded)


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (ProvenanceError("k4opt's code changed"), ProvenanceError),
        (EvaluationContractError("no metric"), EvaluationContractError),
        (RunError("a worker refused"), RunError),
        (ZeroDivisionError("an evaluator's own"), TaskError),
    ],
)
def test_an_exception_is_raised_again_as_the_k4opt_error_it_was(
    error: Exception, kind: type[Exception]
) -> None:
    try:
        raise error
    except Exception as exc:  # with its traceback
        encoded = encode(STAGE_SPEC, exc, observed_of(exc))
    raised, observed = decode(json.loads(json.dumps(encoded)), STAGE_SPEC)
    assert type(raised) is kind and str(error) in str(raised)
    assert isinstance(raised.__cause__, RemoteTraceback)
    assert "Traceback" in str(raised.__cause__) and observed == Observations()


def test_something_in_the_way_of_an_attempt_s_directory_is_no_outcome_of_it(
    tmp_path: Path,
) -> None:
    # FileExistsError says the attempt has an outcome: one raised for its directory (a file in
    # the way, or a directory a stale view does not show) was read so, and the attempt, taken
    # for fenced, was left without a fence
    (tmp_path / DIRECTORY).mkdir(parents=True)
    (tmp_path / DIRECTORY / "attempts").write_text("in the way")
    with pytest.raises(NotADirectoryError) as raised:
        publish_outcome(tmp_path, DIRECTORY, f"{7:016x}", {})
    assert not isinstance(raised.value, FileExistsError)


def test_an_outcome_imports_no_code_but_k4opt_s_own_errors() -> None:
    encoded = encode(STAGE_SPEC, RunError("x"), Observations())
    for named in ("os.system", "k4opt.execution.batch._job.run_job", "subprocess.Popen"):
        encoded["error"]["type"] = named
        raised, _ = decode(encoded, STAGE_SPEC)
        assert type(raised) is TaskError and named in str(raised)


def test_reading_an_outcome_imports_no_module_not_even_one_of_k4opt() -> None:
    # importing k4opt.__main__ runs the command line, which exits; decoding names it alone
    script = (
        "import sys, json\n"
        "from k4opt.execution._attempts import decode\n"
        "from k4opt.execution._worker import TaskError\n"
        "from k4opt.execution._tasks import TaskSpec\n"
        "from k4opt.problem.plan import GEOMETRY, Kind, Task, TaskId\n"
        "stage = Task(TaskId(Kind.STAGE, 'simulation', 'gamma'), (GEOMETRY,), sys.argv[2])\n"
        "STAGE_SPEC = TaskSpec(sys.argv[3], stage, attempt=sys.argv[4])\n"
        "held = json.loads(sys.argv[1])\n"
        "before = set(sys.modules)\n"
        "for name in ('k4opt.__main__.Nothing', 'k4opt.publication.write.Nothing'):\n"
        "    held['error']['type'] = name\n"
        "    raised, _ = decode(held, STAGE_SPEC)\n"
        "    assert type(raised) is TaskError, raised\n"
        "assert set(sys.modules) == before, set(sys.modules) - before\n"
        "print('decoded')\n"
    )
    held = encode(STAGE_SPEC, RunError("x"), Observations())
    done = subprocess.run(
        [sys.executable, "-c", script, json.dumps(held), DIRECTORY, WORKSPACE, "a" * 16],
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0 and done.stdout == "decoded\n", done.stderr


@pytest.mark.parametrize(
    "other",
    [
        replace(STAGE_SPEC, workspace="another"),  # another candidate's
        replace(STAGE_SPEC, attempt="c" * 16),  # another attempt of the task
        TaskSpec(WORKSPACE, Task(EVALUATION, (STAGE,), DIRECTORY), attempt="a" * 16),
    ],
)
def test_an_outcome_of_another_attempt_is_refused_before_it_is_read(other: TaskSpec) -> None:
    for ended in (stage_outcome(), RunError("x")):
        held = encode(other, ended, observed_of(ended))
        with pytest.raises(RunError, match="an outcome of another attempt"):
            decode(held, STAGE_SPEC)


def test_an_outcome_of_another_schema_is_a_loss_as_one_that_cannot_be_read() -> None:
    held = encode(STAGE_SPEC, stage_outcome(), observed_of(stage_outcome()))
    for other in ({**held, "schema": "x"}, {k: v for k, v in held.items() if k != "schema"}):
        with pytest.raises(InfrastructureLossError, match="is incomplete"):
            decode(other, STAGE_SPEC)


def test_an_outcome_of_another_attempt_is_an_error_and_an_incomplete_one_a_loss() -> None:
    # what must never happen is never retried over; an outcome of the attempt itself that does
    # not hold all an outcome holds says nothing of the candidate, and is
    held = encode(STAGE_SPEC, stage_outcome(), observed_of(stage_outcome()))
    with pytest.raises(RunError, match="an outcome of another attempt") as refused:
        decode(held | {"attempt": "f" * 16}, STAGE_SPEC)
    assert not isinstance(refused.value, LostError)
    for missing in ("observed", "outcome"):
        incomplete = {key: value for key, value in held.items() if key != missing}
        with pytest.raises(InfrastructureLossError, match="is incomplete"):
            decode(incomplete, STAGE_SPEC)
    cut = held | {"outcome": {k: v for k, v in held["outcome"].items() if k != "status"}}
    with pytest.raises(InfrastructureLossError, match="is incomplete"):
        decode(cut, STAGE_SPEC)


@pytest.mark.parametrize("missing", ["workspace", "task", "attempt"])
def test_an_outcome_that_does_not_name_its_attempt_whole_is_a_loss_not_another_attempt_s(
    missing: str,
) -> None:
    # valid JSON, cut where it names its attempt: nothing says it is another attempt's, so it is
    # incomplete, and its task runs again; only one that names another attempt is refused
    held = encode(STAGE_SPEC, stage_outcome(), observed_of(stage_outcome()))
    without = {key: value for key, value in held.items() if key != missing}
    with pytest.raises(InfrastructureLossError, match="is incomplete") as lost:
        decode(without, STAGE_SPEC)
    assert isinstance(lost.value, LostError)
    for malformed in (None, 7, ["a"], {"kind": "stage"}):  # there, but no name of an attempt
        with pytest.raises(InfrastructureLossError, match="is incomplete"):
            decode(held | {missing: malformed}, STAGE_SPEC)
    whole = {"workspace": "another", "attempt": "f" * 16, "task": held["task"] | {"name": "x"}}
    with pytest.raises(RunError, match="an outcome of another attempt") as refused:
        decode(held | {missing: whole[missing]}, STAGE_SPEC)
    assert not isinstance(refused.value, LostError)


def test_an_outcome_without_what_was_observed_of_its_files_is_a_loss() -> None:
    # the coordinator watches each file a task made from the stat taken where it was made: an
    # outcome that names a file and no observation of it is not whole, and is never taken (it
    # used to be, and failed later, as a KeyError where its result was made)
    made = stage_outcome()
    with pytest.raises(InfrastructureLossError, match="nothing observed of gamma/simulation#"):
        decode(encode(STAGE_SPEC, made, Observations()), STAGE_SPEC)
    held = encode(STAGE_SPEC, made, observed_of(made))
    for part, value in (("made", None), ("made", {"gamma/simulation#events": [1, 2, 3]})):
        with pytest.raises(InfrastructureLossError, match="is incomplete"):
            decode(held | {"observed": held["observed"] | {part: value}}, STAGE_SPEC)
    unhashed = held | {"observed": held["observed"] | {"tree": {"a.xml": [5, 6, 7, 8]}}}
    with pytest.raises(InfrastructureLossError, match="not all hashed"):
        decode(unhashed, STAGE_SPEC)


@pytest.mark.parametrize(
    ("part", "value"),
    [
        ("status", 3),
        ("message", 3),
        ("output", 3),
        ("artifacts", ["x"]),
        ("provenance", None),
        ("elapsed_seconds", "soon"),
        ("made", {"events": {"ref": "gamma/simulation#events", "path": "p", "bytes": "many"}}),
        ("own_refs", None),
        ("memory", {"process": "much", "program": None}),
        ("task", {"kind": "nothing", "name": "simulation", "sample": "gamma"}),
    ],
)
def test_an_outcome_with_a_part_of_another_kind_is_a_loss(part: str, value: object) -> None:
    held = encode(STAGE_SPEC, stage_outcome(), observed_of(stage_outcome()))
    malformed = held | {"outcome": held["outcome"] | {part: value}}
    with pytest.raises(InfrastructureLossError, match="is incomplete"):
        decode(malformed, STAGE_SPEC)


def test_an_outcome_that_breaks_the_contract_of_its_task_is_a_loss() -> None:
    # what ran checked it before it wrote it: a coordinator that reads what no task could have
    # returned reads a file that is not what was written, which says nothing of the candidate.
    # A measurement the contract refuses used to stop the candidate as its error, and an
    # evaluation without a result passed, to fail later
    evaluated = encode(EVALUATION_SPEC, evaluation_outcome(), observed_of(evaluation_outcome()))
    made = encode(STAGE_SPEC, stage_outcome(), observed_of(stage_outcome()))
    result = evaluated["outcome"]["result"]
    negative = dict(result, measurements=[dict(result["measurements"][1], uncertainty=-1.0)])
    for broken, spec in (
        (evaluated["outcome"] | {"result": negative}, EVALUATION_SPEC),
        (evaluated["outcome"] | {"result": None}, EVALUATION_SPEC),
        (evaluated["outcome"] | {"status": "valid"}, EVALUATION_SPEC),  # its result is invalid
        (
            evaluated["outcome"] | {"status": "blocked", "result": result | {"status": "blocked"}},
            EVALUATION_SPEC,
        ),
        (made["outcome"] | {"result": result}, STAGE_SPEC),
        (made["outcome"] | {"status": "valid"}, STAGE_SPEC),
        (made["outcome"] | {"status": "failed", "message": None}, STAGE_SPEC),
    ):
        held = (evaluated if spec is EVALUATION_SPEC else made) | {"outcome": broken}
        with pytest.raises(InfrastructureLossError, match="is incomplete"):
            decode(held, spec)
    taken, _ = decode(
        made | {"outcome": made["outcome"] | {"status": "failed", "message": "x"}}, STAGE_SPEC
    )
    assert isinstance(taken, TaskOutcome) and taken.status == "failed"


def test_an_outcome_the_filesystem_fails_to_read_is_a_loss_and_none_is_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    held = encode(STAGE_SPEC, stage_outcome(), observed_of(stage_outcome()))
    publish_outcome(tmp_path, DIRECTORY, "a" * 16, held)
    real = Path.read_bytes

    def failing(self: Path) -> bytes:
        if self.name.endswith(".outcome.json"):
            raise OSError(5, "Input/output error")
        return real(self)

    with monkeypatch.context() as patched:
        patched.setattr(Path, "read_bytes", failing)
        with pytest.raises(InfrastructureLossError, match="Input/output error"):
            read_outcome(tmp_path, DIRECTORY, "a" * 16)
    with pytest.raises(FileNotFoundError):  # one that is not there is not there: no loss yet
        read_outcome(tmp_path, DIRECTORY, "c" * 16)


@pytest.mark.parametrize(
    "where",
    [
        Path(f"{DIRECTORY}/attempts/{'c' * 16}/events.edm4hep.root"),  # another attempt's
        Path(f"{DIRECTORY}/attempts/{'a' * 16}/../{'c' * 16}/events.edm4hep.root"),
        Path(f"{DIRECTORY}/events.edm4hep.root"),  # the task's directory, no attempt's
        Path("/elsewhere/run/events.edm4hep.root"),  # outside the workspace
    ],
)
def test_an_outcome_whose_files_are_not_its_attempt_s_is_refused(where: Path) -> None:
    good = stage_outcome()
    for bad in (
        replace(good, output=where),
        replace(good, artifacts=FrozenMap({"stdout": where})),
        replace(good, made=FrozenMap({"events": replace(good.made["events"], path=where)})),
    ):
        with pytest.raises(RunError, match="not in its attempt's directory"):
            decode(encode(STAGE_SPEC, bad, observed_of(bad)), STAGE_SPEC)
    evaluated = evaluation_outcome()
    assert evaluated.result is not None
    stale = replace(evaluated, workdir=Path(f"{EVALUATED}/attempts/{'c' * 16}"))
    with pytest.raises(RunError, match="is not its attempt's"):
        decode(encode(EVALUATION_SPEC, stale, observed_of(stale)), EVALUATION_SPEC)
    returned = replace(evaluated.result, artifacts={"histogram": where})
    held = encode(EVALUATION_SPEC, replace(evaluated, result=returned), observed_of(evaluated))
    with pytest.raises(RunError, match="not in its attempt's directory"):
        decode(held, EVALUATION_SPEC)
    assert decode(encode(EVALUATION_SPEC, evaluated, observed_of(evaluated)), EVALUATION_SPEC)


def test_an_output_from_outside_is_taken_only_as_the_file_the_task_was_given() -> None:
    given = Path("/data/compact/detector.xml")
    spec = TaskSpec(
        WORKSPACE,
        Task(GEOMETRY, (), "geometry"),
        geometry=GeometryWork(given=given),
        attempt="d" * 16,
    )
    made = TaskOutcome(GEOMETRY, "done", output=given)
    taken, _ = decode(encode(spec, made, observed_of(made)), spec)
    assert isinstance(taken, TaskOutcome) and taken.output == given
    other = replace(made, output=Path("/data/compact/other.xml"))
    with pytest.raises(RunError, match="not in its attempt's directory"):
        decode(encode(spec, other, observed_of(other)), spec)


def test_an_attempt_is_claimed_once(tmp_path: Path) -> None:
    attempt = new_attempt()
    assert ATTEMPT_ID.fullmatch(attempt) and attempt != new_attempt()
    claim(tmp_path, DIRECTORY, attempt)
    with pytest.raises(ClaimedError, match="claimed already"):
        claim(tmp_path, DIRECTORY, attempt)
    holder = json.loads((tmp_path / DIRECTORY / "attempts" / f"{attempt}.claim").read_text())
    assert holder["attempt"] == attempt and isinstance(holder["pid"], int)
    claim(tmp_path, DIRECTORY, new_attempt())  # another attempt of the same task


def test_a_claim_or_an_owner_file_that_cannot_be_written_is_the_filesystems_and_left_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # created, but the disk is full as it is written: no verdict on the candidate, and no file
    # left half made, which would claim the attempt or own the directory for nobody
    from k4opt.execution import _attempts

    def full(*args: Any, **more: Any) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    from k4opt import jsonio

    with monkeypatch.context() as patched:
        patched.setattr(jsonio.os, "fsync", full)
        with pytest.raises(UnfencedLossError, match=r"cannot be claimed.*No space left"):
            claim(tmp_path, DIRECTORY, "a" * 16)
    assert not (tmp_path / DIRECTORY / "attempts" / f"{'a' * 16}.claim").exists()
    assert os.listdir(tmp_path / DIRECTORY / "attempts") == []  # nor its staged file
    claim(tmp_path, DIRECTORY, "a" * 16)  # nothing kept it: claimed once the disk has room

    class Full:
        def write(self, text: str) -> int:
            raise OSError(errno.ENOSPC, "No space left on device")

        def __enter__(self) -> Any:
            return self

        def __exit__(self, *exc: object) -> None:
            return None

    def opening(descriptor: int, *args: Any, **more: Any) -> Full:
        os.close(descriptor)
        return Full()

    owner = Owner(tmp_path / "run", WORKSPACE)
    with monkeypatch.context() as patched:
        patched.setattr(_attempts.os, "fdopen", opening)
        with pytest.raises(UnfencedLossError, match=r"cannot create.*No space left"):
            owner.acquire(again=False)
    assert not (tmp_path / "run" / "owner.json").exists()
    assert os.listdir(tmp_path / "run") == []  # nor the file it was written in first
    owner.acquire(again=True)  # nothing kept it: owned once the disk has room


def test_the_coordinator_names_the_accepted_attempt(tmp_path: Path) -> None:
    assert accepted(tmp_path, DIRECTORY) is None
    first, second = new_attempt(), new_attempt()
    accept(tmp_path, DIRECTORY, STAGE, first, SHA, WORKSPACE)
    assert accepted(tmp_path, DIRECTORY) == first
    held = json.loads((tmp_path / DIRECTORY / "accepted.json").read_text())
    assert held == {
        "task": "gamma/simulation",
        "attempt": first,
        "outcome": SHA,
        "workspace": WORKSPACE,
    }
    # a later evaluation of the candidate in the same directory forgets it first, then accepts
    # its own; the attempts stay
    claim(tmp_path, DIRECTORY, first)
    forget_accepted(tmp_path, Plan((Task(STAGE, (), DIRECTORY), Task(GEOMETRY, (), "geometry"))))
    assert accepted(tmp_path, DIRECTORY) is None
    assert (tmp_path / DIRECTORY / "attempts" / f"{first}.claim").exists()
    accept(tmp_path, DIRECTORY, STAGE, second, SHA, "later")
    assert accepted(tmp_path, DIRECTORY) == second


def test_one_coordinator_owns_a_new_run_directory(tmp_path: Path) -> None:
    run = tmp_path / "a" / "run"
    first = Owner(run, "first")
    first.acquire(again=False)
    assert json.loads((run / "owner.json").read_text())["workspace"] == "first"
    for again in (False, True):  # a second one, for a new directory or to resume it
        with pytest.raises(OwnedError, match=r"already exists|is in use.*also the id"):
            Owner(run, "second").acquire(again)
    assert json.loads((run / "owner.json").read_text())["workspace"] == "first"
    first.release()
    assert not run.exists()  # it created the directory, and nothing was made in it
    second = Owner(run, "second")
    second.acquire(again=False)
    (run / "geometry").mkdir()
    second.release()
    assert run.is_dir() and not (run / "owner.json").exists()


def test_a_run_directory_whose_owner_left_its_file_is_never_taken_over(tmp_path: Path) -> None:
    # a coordinator of this host that was killed: its file stays until a person removes it
    gone = subprocess.run(
        [sys.executable, "-c", "import os; print(os.getpid())"],
        text=True,
        capture_output=True,
        check=True,
    )
    left = json.dumps({"workspace": "w", "host": socket.gethostname(), "pid": int(gone.stdout)})
    (tmp_path / "owner.json").write_text(left)
    for _ in range(2):  # two coordinators that find it: neither takes it
        with pytest.raises(OwnedError, match=r"which no longer runs\. .*remove .*owner\.json"):
            Owner(tmp_path, "later").acquire(again=True)
    assert (tmp_path / "owner.json").read_text() == left
    assert sorted(path.name for path in tmp_path.iterdir()) == ["owner.json"]
    (tmp_path / "owner.json").unlink()  # removed by a person: the next one owns it
    owner = Owner(tmp_path, "later")
    owner.acquire(again=True)
    assert json.loads((tmp_path / "owner.json").read_text())["workspace"] == "later"
    owner.release()
    assert not (tmp_path / "owner.json").exists()


@pytest.mark.parametrize(
    ("held", "over", "taken"), [(True, ".", True), (False, ".", False), (True, "other", False)]
)
def test_an_abandoned_run_directory_is_taken_over_only_with_the_lock_over_it_held(
    tmp_path: Path, held: bool, over: str, taken: bool
) -> None:
    run = tmp_path / "trial"
    run.mkdir()
    left = json.dumps({"workspace": "w", "host": "a-node-that-died", "pid": 1})
    (run / "owner.json").write_text(left)
    lock = SimpleNamespace(directory=tmp_path / over, held=held)
    owner = Owner(run, "later")
    if taken:
        owner.acquire(again=True, authority=lock)
        assert json.loads((run / "owner.json").read_text())["workspace"] == "later"
        return
    with pytest.raises(OwnedError, match="is in use"):
        owner.acquire(again=True, authority=lock)
    assert (run / "owner.json").read_text() == left


@pytest.mark.parametrize(("pid", "taken"), [(os.getpid, True), (os.getppid, False)])
def test_a_killed_study_is_resumed_by_a_process_of_the_same_id(
    tmp_path: Path, pid: Callable[[], int], taken: bool
) -> None:
    # as in a container, where a study is process 2 each time; its parent is another that runs
    run = tmp_path / "trial"
    run.mkdir()
    left = json.dumps({"workspace": "w", "host": socket.gethostname(), "pid": pid()})
    (run / "owner.json").write_text(left)
    study = SimpleNamespace(directory=tmp_path, held=True)
    with contextlib.nullcontext() if taken else pytest.raises(OwnedError, match="still running"):
        Owner(run, "later").acquire(again=True, authority=study)
    assert ((run / "owner.json").read_text() == left) is not taken


@pytest.mark.parametrize("host", ["", None, 1])
def test_a_run_directory_whose_owner_is_on_no_known_host_is_never_taken_over(
    tmp_path: Path, host: Any
) -> None:
    run = tmp_path / "trial"
    run.mkdir()
    (run / "owner.json").write_text(json.dumps({"workspace": "w", "host": host, "pid": 1}))
    with pytest.raises(OwnedError, match="is in use"):
        Owner(run, "later").acquire(
            again=True, authority=SimpleNamespace(directory=tmp_path, held=True)
        )


def test_an_owner_releases_its_own_file_alone(tmp_path: Path) -> None:
    first = Owner(tmp_path, "first")
    first.acquire(again=True)
    # a person removed it while the first still ran, and a second coordinator made its own
    (tmp_path / "owner.json").unlink()
    second = Owner(tmp_path, "second")
    second.acquire(again=True)
    first.release()
    assert json.loads((tmp_path / "owner.json").read_text())["workspace"] == "second"
    second.release()
    assert not (tmp_path / "owner.json").exists()


GEOMETRY_SPEC = TaskSpec(WORKSPACE, Task(GEOMETRY, (), "geometry"), attempt="e" * 16)


@pytest.mark.parametrize("key", ["compact", "manifest"])
def test_a_geometry_whose_files_are_another_attempt_s_is_refused(key: str) -> None:
    own = Path("geometry/attempts") / ("e" * 16)
    made = TaskOutcome(
        GEOMETRY,
        "done",
        output=own / "compact/det.xml",
        provenance={
            "compact": (own / "compact/det.xml").as_posix(),
            "manifest": (own / "manifest.json").as_posix(),
        },
    )
    assert decode(encode(GEOMETRY_SPEC, made, observed_of(made)), GEOMETRY_SPEC)
    other = f"geometry/attempts/{'f' * 16}/elsewhere"
    stale = replace(made, provenance={**made.provenance, key: other})
    with pytest.raises(RunError, match=rf"provenance\.{key} .* not in its attempt's directory"):
        decode(encode(GEOMETRY_SPEC, stale, observed_of(stale)), GEOMETRY_SPEC)


def test_a_file_that_leads_into_another_attempt_is_refused(tmp_path: Path) -> None:
    own = tmp_path / DIRECTORY / "attempts" / ("a" * 16)
    other = tmp_path / DIRECTORY / "attempts" / ("c" * 16)
    own.mkdir(parents=True)
    other.mkdir()
    (other / "events.edm4hep.root").write_bytes(b"another attempt's events")
    for name in ("ddsim.out",):
        (own / name).write_text("")
    outcome = stage_outcome()
    (own / "events.edm4hep.root").write_bytes(b"its events")
    check_resolved(outcome, STAGE_SPEC, tmp_path)  # its own files, where they are
    # a workspace below a symlinked directory is followed alike on both sides
    (tmp_path.parent / f"{tmp_path.name}-alias").symlink_to(tmp_path)
    check_resolved(outcome, STAGE_SPEC, tmp_path.parent / f"{tmp_path.name}-alias")
    (own / "events.edm4hep.root").unlink()
    (own / "events.edm4hep.root").symlink_to(other / "events.edm4hep.root")
    with pytest.raises(RunError, match=r"leads to .* outside its attempt's directory"):
        check_resolved(outcome, STAGE_SPEC, tmp_path)
    # nor may the attempt's own directory be a link to another's
    (own / "events.edm4hep.root").unlink()
    (own / "ddsim.out").unlink()
    own.rmdir()
    own.symlink_to(other)
    with pytest.raises(RunError, match=r"its attempt's directory .* leads to"):
        check_resolved(outcome, STAGE_SPEC, tmp_path)


def test_a_link_the_filesystem_cannot_read_is_a_loss_never_a_file_that_leads_elsewhere(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the workspace is reached through a link (/eos/user/... from one's home): a link that
    # cannot be read now left the path unresolved, and the attempt's directory "led" elsewhere,
    # which ended its candidate's trial for good
    real = tmp_path / "real"
    own = real / DIRECTORY / "attempts" / ("a" * 16)
    own.mkdir(parents=True)
    (own / "ddsim.out").write_text("")
    (own / "events.edm4hep.root").write_bytes(b"its events")
    alias = tmp_path / "alias"
    alias.symlink_to(real)
    outcome = stage_outcome()
    check_resolved(outcome, STAGE_SPEC, alias)
    lstat = os.lstat

    def failing(path: Any, *args: Any, **more: Any) -> Any:
        if os.fspath(path) == str(alias):
            raise OSError(errno.EIO, "Input/output error", os.fspath(path))
        return lstat(path, *args, **more)

    monkeypatch.setattr(os, "lstat", failing)
    with pytest.raises(InfrastructureLossError, match="Input/output error"):
        check_resolved(outcome, STAGE_SPEC, alias)


def test_a_task_writes_in_its_attempt_s_own_directory() -> None:
    attempt = new_attempt()
    spec = TaskSpec("w", Task(STAGE, (GEOMETRY,), DIRECTORY), attempt=attempt)
    assert spec.own == attempt_directory(DIRECTORY, attempt) == f"{DIRECTORY}/attempts/{attempt}"
    assert TaskSpec("w", Task(STAGE, (), None)).own is None  # a stage that writes nothing
    with pytest.raises(ValueError, match="no attempt id"):
        attempt_directory(DIRECTORY, "../../elsewhere")
    with pytest.raises(RunError, match="no attempt id"):
        claim(Path("/nonexistent"), DIRECTORY, "../x")


def test_whether_an_attempt_has_an_outcome_is_not_answered_by_a_filesystem_that_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # a job that starts late asks before it runs anything: told "none" by a filesystem that
    # failed the look, it would claim and run a task the coordinator gave up
    attempt = "a" * 16
    assert not has_outcome(tmp_path, DIRECTORY, attempt)
    publish_outcome(tmp_path, DIRECTORY, attempt, {"schema": "test"})
    assert has_outcome(tmp_path, DIRECTORY, attempt)
    stat = os.stat

    def failing(path: Any, *args: Any, **more: Any) -> Any:
        if os.fspath(path).endswith(".outcome.json"):
            raise OSError(errno.ESTALE, "Stale file handle", os.fspath(path))
        return stat(path, *args, **more)

    monkeypatch.setattr(os, "stat", failing)
    with pytest.raises(OSError, match="Stale file handle"):
        has_outcome(tmp_path, DIRECTORY, attempt)


def test_two_outcomes_are_the_same_only_if_they_differ_in_where_they_were_written() -> None:
    outcome = {"attempt": "a", "status": "ok", "ran": {"host": "one"}}
    assert same_outcome(outcome, outcome | {"ran": {"host": "two"}})
    assert not same_outcome(outcome, outcome | {"status": "failed"})
