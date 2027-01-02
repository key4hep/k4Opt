"""A stage a candidate finished is kept once accepted, whatever becomes of the candidate: it serves
again, held to what a recorded stage is, and only as what its coordinator accepted."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from k4opt import program
from k4opt.errors import exists
from k4opt.execution import EvaluationSession, ProvenanceError, RunRequest, _session
from k4opt.execution._baseline import Baseline
from k4opt.execution._kept import read_stage, stage_files
from k4opt.execution._reuse import Reuse, run_directories
from k4opt.execution.errors import InfrastructureLossError
from k4opt.problem import load_problem
from k4opt.program import Observation
from k4opt.record import SUMMARY_NAME, CheckedRecord, RecordError
from k4opt.record.signature import digest
from tests.support import simulation, stack
from tests.support.alone import evaluate_in
from tests.support.evaluators import by_name, cell_count, reco_cells
from tests.support.problems import statistics
from tests.support.tracing import needs_tracing
from tests.unit.execution.session.conftest import RADIUS
from tests.unit.execution.session.test_reconstruction import fake, job, reco_file

__all__ = ["fake", "job", "reco_file"]  # fixtures

pytestmark = needs_tracing

SIMULATION = "samples/gamma/simulation"
RECONSTRUCTION = "samples/gamma/reconstruction"
TRIAL = {"study": "s", "trial": 0}


def stages(run: Path) -> dict[str, Any]:
    found: dict[str, Any] = json.loads((run / SUMMARY_NAME).read_text())["samples"]["gamma"][
        "stages"
    ]
    return found


def evaluated(session: EvaluationSession, output: Path, **request: Any) -> Any:
    """The outcome of the one candidate of these tests, in ``output`` (again, where one was)."""
    values = {RADIUS: request.pop("radius", 450.0)}
    request.setdefault("run", TRIAL)
    asked = RunRequest(values, output, statistics(session.spec), again=exists(output), **request)
    with session.evaluate_each([asked]) as evaluations:
        ((_, outcome),) = evaluations
    if isinstance(outcome, Exception):
        raise outcome
    return outcome


type Interrupt = Callable[..., None]


@pytest.fixture
def interrupt(monkeypatch: pytest.MonkeyPatch) -> Interrupt:
    """Evaluate the candidate into a directory, with what was finished there before, and stop the
    session once its tasks ended, before its record is written, as Ctrl-C then does."""

    def stop(
        problem: Path,
        output: Path,
        evaluator: Any = None,
        observe: Observation = "files",
        **request: Any,
    ) -> None:
        def stopped(*args: Any) -> None:
            raise KeyboardInterrupt

        with monkeypatch.context() as patched:
            patched.setattr(_session, "publish", stopped)
            with EvaluationSession.open(
                problem, by_name(evaluator or cell_count()), observe=observe
            ) as session:
                session.recover({output: request.get("run", TRIAL)})
                with pytest.raises(KeyboardInterrupt):
                    evaluated(session, output, **request)
        assert not (output / SUMMARY_NAME).exists()

    return stop


def events_of(run: Path, stage: str = SIMULATION) -> Path:
    (path,) = (run / stage / "attempts").glob("*/*.root")
    return path


def checked(problem: Path, run: Path) -> None:
    CheckedRecord.from_summary(load_problem(problem), json.loads((run / SUMMARY_NAME).read_text()))


# what serves again


def test_the_simulation_of_an_interrupted_candidate_serves_another(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim, interrupt: Interrupt
) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    interrupt(problem_file, a)
    (kept,) = stage_files(a)
    stage = read_stage(kept)
    assert stage is not None and stage.run == TRIAL
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        assert session.recover({a: TRIAL}) == 1
        assert session.recover({a: TRIAL}) == 0  # known already
        outcome = evaluated(session, b)
    assert outcome.candidate.status == "valid" and len(fake.calls) == 1
    simulated = stages(b)["simulation"]
    reused = simulated["reused"]
    # it names the attempt that made it, not a record there never was
    assert reused["attempt"] == stage.attempt and reused["record"] == stage.workspace
    assert (reused["run_dir"], reused["by_footprint"]) == ("../a", False)
    assert b / reused["run_dir"] / reused["path"] == b / "../a" / events_of(a).relative_to(a)
    assert reused["observed"]["level"] == "files" and "undeclared" not in reused["observed"]
    assert simulated["elapsed_seconds"] == 0 and not simulated["outputs"]
    checked(problem_file, b)


def test_a_candidate_interrupted_again_and_again_runs_each_stage_once(
    tmp_path: Path,
    reco_file: Path,
    fake: simulation.FakeDdsim,
    interrupt: Interrupt,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # stopped while it reconstructs, then before its record is written, then recorded: one index
    # finds what each evaluation of the directory added, and a later resume what the record names
    run, reuse = tmp_path / "a", Reuse()
    execute, ran = program.execute, []

    def stopping(argv: list[str], **given: Any) -> int | None:
        name = Path(simulation.unobserved(argv)[0]).name
        if name == "k4run" and str(run) in str(given.get("cwd")):  # no dry run
            ran.append(argv)
            if len(ran) == 1:
                raise KeyboardInterrupt
        return execute(argv, **given)

    monkeypatch.setattr(program, "execute", stopping)
    with (
        EvaluationSession.open(reco_file, {"test.reco_cells": reco_cells()}) as session,
        pytest.raises(KeyboardInterrupt),
    ):
        evaluated(session, run)
    assert reuse.index([run], across=False) == 1

    interrupt(reco_file, run, reco_cells())
    assert (len(fake.calls), len(ran)) == (1, 2)
    assert reuse.index([run], across=False) == 1  # the reconstruction, made since

    with EvaluationSession.open(reco_file, {"test.reco_cells": reco_cells()}) as session:
        assert session.recover({run: TRIAL}) == 2
        assert evaluated(session, run).candidate.status == "valid"
    assert (len(fake.calls), len(ran)) == (1, 2)
    held = stages(run)
    assert all(held[n]["reused"]["run_dir"] == "." for n in ("simulation", "reconstruction"))
    checked(reco_file, run)

    for across, resumed in ((tmp_path / "b", True), (tmp_path / "c", False)):
        with EvaluationSession.open(reco_file, {"test.reco_cells": reco_cells()}) as session:
            assert session.reuse([run], resumed=resumed) == 2  # from the record alone
            assert evaluated(session, across).candidate.status == "valid"
        assert (len(fake.calls), len(ran)) == (1, 2)
        assert stages(across)["simulation"]["reused"]["attempt"]
        checked(reco_file, across)


def test_runs_without_a_record_are_found_below_a_directory(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim, interrupt: Interrupt
) -> None:
    study = tmp_path / "study"
    interrupt(problem_file, study / "trial-000000")
    interrupt(problem_file, study / "inner" / "trial-000001" / "trial-000000", radius=500.0)
    (study / "trial-000002" / "geometry").mkdir(parents=True)  # nothing finished there
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        evaluated(session, study / "trial-000003", radius=550.0)
    (study / "elsewhere").symlink_to(study / "trial-000000")
    (study / "loop").symlink_to(study)
    runs = [run.relative_to(study).as_posix() for run in run_directories(study)]
    assert runs[-1] == "trial-000003" and "inner/trial-000001/trial-000000" in runs
    assert len(runs) == 3 and {"elsewhere", "trial-000000"} & set(runs)  # once, by either name
    made = len(fake.calls)
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        assert session.reuse([study]) == 3
        for n, radius in enumerate((450.0, 500.0, 550.0)):
            evaluated(session, tmp_path / f"b{n}", radius=radius)
            assert stages(tmp_path / f"b{n}")["simulation"]["reused"]["by_footprint"] is True
    assert len(fake.calls) == made


def test_a_stage_file_where_no_run_has_one_makes_no_run_and_hides_none(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    interrupt: Interrupt,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stray = tmp_path / "a" / "b" / "c" / "attempts"
    interrupt(problem_file, stray / "run")
    (stray / f"{'a' * 16}.stage.json").write_text("{}")
    assert run_directories(tmp_path / "a") == [stray / "run"]
    # nearer the top of the filesystem than a run's could be
    monkeypatch.setattr(os, "walk", lambda *args, **given: [("/attempts", [], ["x.stage.json"])])
    assert run_directories(Path("/")) == []


def test_a_lost_candidate_is_evaluated_again_without_simulating_again(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    publish, lost = _session.publish, []

    def losing(run: Any, *args: Any) -> Any:
        if not lost:
            lost.append(run)
            raise InfrastructureLossError("the run directory went away")
        return publish(run, *args)

    monkeypatch.setattr(_session, "publish", losing)
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        with pytest.raises(InfrastructureLossError):
            evaluated(session, tmp_path / "a")
        evaluated(session, tmp_path / "a")
    assert len(fake.calls) == 1
    assert stages(tmp_path / "a")["simulation"]["reused"]["run_dir"] == "."


def test_candidates_lost_with_the_one_they_relied_on_keep_their_own_stages(
    tmp_path: Path, reco_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # b reuses a's simulation while a is under way and reconstructs it: a is lost, b with it.
    # Evaluated again, b first, neither makes anything again
    from tests.support.stack import install, install_k4run

    marks = tmp_path / "marks"
    marks.mkdir()
    install(monkeypatch, marks)
    install_k4run(monkeypatch)
    publish, failing = _session.publish, ["a"]

    def losing(run: Any, *args: Any) -> Any:
        if run.workspace.root.name in failing:
            failing.remove(run.workspace.root.name)
            raise InfrastructureLossError("the run directory went away")
        return publish(run, *args)

    monkeypatch.setattr(_session, "publish", losing)

    def attempts() -> list[int]:
        return [
            len(list(tmp_path.glob(f"[ab]/{s}/attempts/*.claim")))
            for s in (SIMULATION, RECONSTRUCTION)
        ]

    with EvaluationSession.open(reco_file, {"test.reco_cells": reco_cells()}, workers=2) as session:

        def both(*names: str) -> list[Any]:
            asked = [
                RunRequest(
                    {RADIUS: 450.0},
                    tmp_path / name,
                    statistics(session.spec),
                    {"study": "s", "trial": name},
                    again=exists(tmp_path / name),
                )
                for name in names
            ]
            with session.evaluate_each(asked) as evaluations:
                return [outcome for _, outcome in evaluations]

        assert all(isinstance(each, InfrastructureLossError) for each in both("a", "b"))
        made = attempts()
        assert made[0] == 1
        assert all(each.candidate.status == "valid" for each in both("b", "a"))
    assert attempts() == made


# what does not


def spoiled(run: Path, how: str) -> None:
    events = events_of(run)
    data = events.read_bytes()
    if how == "missing":
        events.unlink()
    elif how == "truncated":
        events.write_bytes(data[:-1])
    else:  # as long as it was
        events.write_bytes(bytes([data[0] ^ 1]) + data[1:])


@pytest.mark.parametrize("how", ["missing", "truncated", "altered"])
def test_an_output_that_is_not_what_was_accepted_is_made_again(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    interrupt: Interrupt,
    how: str,
) -> None:
    run = tmp_path / "a"
    interrupt(problem_file, run)
    spoiled(run, how)
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        session.recover({run: TRIAL})
        evaluated(session, run)
    assert len(fake.calls) == 2 and "reused" not in stages(run)["simulation"]
    # made again beside the first: the newest is looked at first, and serves
    first, second = stage_files(run)
    assert first.stat().st_mtime_ns > second.stat().st_mtime_ns
    (run / SUMMARY_NAME).unlink()
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        assert session.recover({run: TRIAL}) == 1  # one stage, made twice
        evaluated(session, tmp_path / "b")
    assert len(fake.calls) == 2
    assert stages(tmp_path / "b")["simulation"]["reused"]["path"].split("/")[4] == first.name[:16]


@pytest.mark.parametrize("change", ["radius", "seed", "events", "variable"])
def test_a_stage_made_from_something_else_is_made_again(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    interrupt: Interrupt,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    interrupt(problem_file, tmp_path / "a")
    if change == "variable":
        monkeypatch.setenv("DD4HEP_TEST_OPTION", "1")  # compared: part of the software
    asked: dict[str, Any] = {"radius": {"radius": 500.0}}.get(change, {})
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        assert session.recover({tmp_path / "a": TRIAL}) == 1
        if change in ("events", "seed"):
            more = statistics(session.spec)
            more = (
                replace(more, events={name: n + 1 for name, n in more.events.items()})
                if change == "events"
                else replace(more, seed=(more.seed or 0) + 1)
            )
            evaluate_in(session, {RADIUS: 450.0}, tmp_path / "b", more)
        else:
            evaluated(session, tmp_path / "b", **asked)
    assert len(fake.calls) == 2 and "reused" not in stages(tmp_path / "b")["simulation"]


@pytest.fixture
def calibration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A file the simulation reads that the problem does not name."""
    path = tmp_path / "private" / "calibration.json"
    path.parent.mkdir()
    path.write_text('{"scale": 1.05}\n')
    stack.install(monkeypatch, **{"*": {"read": [str(path)]}})
    return path


def test_an_input_that_changed_since_keeps_the_stage_from_serving_and_is_said(
    tmp_path: Path, problem_file: Path, calibration: Path, interrupt: Interrupt
) -> None:
    interrupt(problem_file, tmp_path / "a")
    calibration.write_text('{"scale": 1.10}\n')
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        session.recover({tmp_path / "a": TRIAL})
        evaluated(session, tmp_path / "b")
    simulated = stages(tmp_path / "b")["simulation"]
    assert "reused" not in simulated and "calibration.json changed" in simulated["not_reused"]


def test_that_an_output_served_its_session_says_nothing_once_it_is_found_again(
    tmp_path: Path, problem_file: Path, calibration: Path, interrupt: Interrupt
) -> None:
    run = tmp_path / "a"
    interrupt(problem_file, run)
    stage = read_stage(stage_files(run)[0])
    assert stage is not None
    signature = str(stage.signature["sha256"])
    held = Reuse()
    held.recover(run)
    found = held.find(signature)
    assert found is not None
    reuse = Reuse()  # the session that made it: it needs no footprint there
    reuse.ended(signature, "a", replace(found[0], recorded=False, record="a", attempt=None))
    assert reuse.find(signature) is not None
    calibration.write_text('{"scale": 1.10}\n')
    reuse.forget("a")  # its candidate is lost
    assert reuse.recover(run) == 1
    assert reuse.find(signature) is None
    assert "calibration.json changed" in str(reuse.refusal(signature))


@pytest.mark.parametrize("when", ["before", "during"])
def test_a_reconstruction_of_a_simulation_that_changed_is_not_kept(
    tmp_path: Path,
    reco_file: Path,
    fake: simulation.FakeDdsim,
    monkeypatch: pytest.MonkeyPatch,
    when: str,
) -> None:
    run, execute, submit = tmp_path / "a", program.execute, _session.InlineBackend.submit

    def spoil() -> None:
        with events_of(run).open("ab") as handle:
            handle.write(b"more")

    def execute_then(argv: list[str], **given: Any) -> int | None:
        if Path(simulation.unobserved(argv)[0]).name == "k4run" and (run / RECONSTRUCTION).exists():
            spoil()
        return execute(argv, **given)

    def submit_then(self: Any, spec: Any, seen: Any) -> Any:
        if spec.task.directory == RECONSTRUCTION:
            spoil()
        return submit(self, spec, seen)

    if when == "during":
        monkeypatch.setattr(program, "execute", execute_then)
    else:
        monkeypatch.setattr(_session.InlineBackend, "submit", submit_then)
    with (
        EvaluationSession.open(reco_file, {"test.reco_cells": reco_cells()}) as session,
        pytest.raises(ProvenanceError, match="simulation#events changed after it was made"),
    ):
        evaluated(session, run)
    outcomes = [json.loads(p.read_text()) for p in (run / RECONSTRUCTION).rglob("*.outcome.json")]
    said = {"before": "changed after it was made", "during": "changed while it ran"}[when]
    assert [said in each["outcome"]["message"] for each in outcomes] == [True]
    assert [path.parents[1].name for path in stage_files(run)] == ["simulation"]
    # nor does the simulation serve: it is not what it was
    with EvaluationSession.open(reco_file, {"test.reco_cells": reco_cells()}) as session:
        session.recover({run: TRIAL})
        monkeypatch.setattr(program, "execute", execute)
        monkeypatch.setattr(_session.InlineBackend, "submit", submit)
        evaluated(session, tmp_path / "b")
    assert len(fake.calls) == 2


def test_a_stage_that_ended_after_the_software_changed_is_not_kept(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim, monkeypatch: pytest.MonkeyPatch
) -> None:
    execute = program.execute

    def changing(argv: list[str], **given: Any) -> int | None:
        os.environ["DD4HEP_TEST_OPTION"] = "1"
        return execute(argv, **given)

    monkeypatch.setenv("DD4HEP_TEST_OPTION", "0")
    monkeypatch.setattr(program, "execute", changing)
    with (
        EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session,
        pytest.raises(ProvenanceError, match="DD4HEP_TEST_OPTION"),
    ):
        evaluated(session, tmp_path / "a")
    assert len(fake.calls) == 1 and stage_files(tmp_path / "a") == []


def test_what_a_stage_is_kept_for_does_not_look_at_the_candidates_before_it(
    problem_file: Path, fake: simulation.FakeDdsim, monkeypatch: pytest.MonkeyPatch
) -> None:
    def looked(*args: Any) -> None:
        raise AssertionError("what earlier candidates read was looked at")

    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        monkeypatch.setattr(Baseline, "_verify_observed", looked)
        session._baseline.verify_stages()


def test_a_stage_that_cannot_be_kept_does_not_stop_its_candidate(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*args: Any) -> None:
        raise OSError("No space left on device")

    monkeypatch.setattr(_session, "keep_stage", full)
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        assert evaluated(session, tmp_path / "a").candidate.status == "valid"
    assert stage_files(tmp_path / "a") == []
    checked(problem_file, tmp_path / "a")


def test_a_stage_of_another_study_is_not_taken_for_one_of_the_study(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim, interrupt: Interrupt
) -> None:
    # linked or copied where a trial of this study was: it has no more than --reuse would give it
    other = tmp_path / "other"
    interrupt(problem_file, other, run={"study": "other", "trial": 0})
    (tmp_path / "linked").symlink_to(other)
    shutil.copytree(other, tmp_path / "copied")
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        for name in ("linked", "copied"):
            assert session.recover({tmp_path / name: TRIAL}) == 0
        assert session.reuse([tmp_path / "linked"]) == 1


def test_a_study_s_records_are_not_read_as_interrupted_runs(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    # a record is the resume's to check with every other (reuse, resumed): recover takes none
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        evaluated(session, tmp_path / "a")
    for kept in stage_files(tmp_path / "a"):
        kept.unlink()
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        assert session.recover({tmp_path / "a": TRIAL}) == 0


@pytest.mark.parametrize("observe", ["files", "none"])
@pytest.mark.parametrize("through", ["itself", "a link"])
@pytest.mark.parametrize("recorded", [True, False])
def test_a_stage_of_the_study_is_its_own_though_reuse_names_it_too(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    interrupt: Interrupt,
    recorded: bool,
    through: str,
    observe: Observation,
) -> None:
    # --reuse of a directory that holds the study --resume goes on with: what it needs of another
    # study (files observed) is not asked of its own stages, and the record names them as its own,
    # so that the study can be moved
    run, named = tmp_path / "runs" / "s", tmp_path / "runs"
    if recorded:
        with EvaluationSession.open(
            problem_file, {"test.cell_count": cell_count()}, observe=observe
        ) as session:
            evaluated(session, run)
    else:
        interrupt(problem_file, run, observe=observe)
    if through == "a link":
        named = tmp_path / "linked"
        named.symlink_to(tmp_path / "runs")
    with EvaluationSession.open(
        problem_file, {"test.cell_count": cell_count()}, observe=observe
    ) as session:
        assert session.reuse([named]) == 1
        own = session.reuse([run], resumed=True) if recorded else session.recover({run: TRIAL})
        assert own == 1
        assert session.reuse([named]) == 0  # and stays its own
        evaluated(session, tmp_path / "b")
    assert len(fake.calls) == 1
    reused = stages(tmp_path / "b")["simulation"]["reused"]
    assert (reused["run_dir"], reused["by_footprint"]) == ("../runs/s", False)


def test_a_record_that_says_it_reused_nothing_is_one_of_a_stage_that_ran(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    run = tmp_path / "a"
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        evaluated(session, run)
    record = json.loads((run / SUMMARY_NAME).read_text())
    record["samples"]["gamma"]["stages"]["simulation"]["reused"] = None
    (run / SUMMARY_NAME).write_text(json.dumps(record))
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        assert session.reuse([run]) == 1
        evaluated(session, tmp_path / "b")
    assert len(fake.calls) == 1


# what binds the file of a stage to what the stage made


def rewrite(path: Path, change: Callable[[dict[str, Any]], Any], signed: bool = False) -> None:
    held = json.loads(path.read_text())
    change(held)
    if signed:  # whole again, as something that wrote it wrongly would leave it
        held["sha256"] = digest({k: v for k, v in held.items() if k != "sha256"})
    path.write_text(json.dumps(held))


def outcome_of(kept: Path) -> Path:
    return kept.with_name(kept.name.replace(".stage.json", ".outcome.json"))


def _signature(kept: Path, other: Path) -> None:
    taken = json.loads(other.read_text())["signature"]  # whole in itself, of another stage
    rewrite(kept, lambda held: held.update(signature=taken))


def _field(name: str) -> Callable[[Path, Path], None]:
    def change(kept: Path, other: Path) -> None:
        taken = json.loads(other.read_text())[name]
        rewrite(kept, lambda held: held.update({name: taken}), signed=True)

    return change


def _own_directory_links(kept: Path, other: Path) -> None:
    own, others = (path.with_name(path.name[:16]) for path in (kept, other))
    shutil.rmtree(own)
    own.symlink_to(others)


def _output_links(kept: Path, other: Path) -> None:
    (own,), (others,) = (path.with_name(path.name[:16]).glob("*.root") for path in (kept, other))
    own.unlink()
    own.symlink_to(others)


def _attempts_link(kept: Path, other: Path) -> None:
    attempts = kept.parent
    attempts.rename(attempts.with_name("moved"))
    attempts.symlink_to(attempts.with_name("moved"))


def _of_another_type(held: dict[str, Any]) -> None:
    held["signature"]["document"]["stage"] = "reconstruction"
    held["signature"]["sha256"] = digest(held["signature"]["document"])


MIXED: Mapping[str, Callable[[Path, Path], Any]] = {
    "another's file": lambda kept, other: shutil.copy(other, kept),
    "another's outcome": lambda kept, other: shutil.copy(outcome_of(other), outcome_of(kept)),
    "another's signature": _signature,
    "another's attempt": _field("attempt"),
    "another's outcome named": _field("outcome"),
    "another's evaluation": _field("workspace"),
    "no outcome": lambda kept, other: outcome_of(kept).unlink(),
    "cut short": lambda kept, other: kept.write_bytes(kept.read_bytes()[:-20]),
    "no object": lambda kept, other: kept.write_text("[]"),
    "another schema": lambda kept, other: rewrite(
        kept, lambda held: held.update(schema="k4opt.stage/0"), signed=True
    ),
    "a signature altered": lambda kept, other: rewrite(
        kept, lambda held: held["signature"]["document"].update(program=None), signed=True
    ),
    "another type of stage": lambda kept, other: rewrite(kept, _of_another_type, signed=True),
    "another sample": lambda kept, other: rewrite(
        kept, lambda held: held.update(task="pion/simulation"), signed=True
    ),
    "a directory above": lambda kept, other: rewrite(
        kept, lambda held: held.update(directory="samples/../simulation"), signed=True
    ),
    "its directory a link": _own_directory_links,
    "its output a link": _output_links,
    "the attempts a link": _attempts_link,
}


@pytest.mark.parametrize("how", MIXED)
@pytest.mark.parametrize("among", ["attempts", "candidates"])
def test_a_stage_put_together_from_two_is_none(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    interrupt: Interrupt,
    how: str,
    among: str,
) -> None:
    run = tmp_path / "a"
    interrupt(problem_file, run)
    (kept,) = stage_files(run)
    if among == "attempts":  # the same stage, made twice in one directory
        interrupt(problem_file, run, run={"study": "s", "trial": 1})
        other = next(path for path in stage_files(run) if path != kept)
    else:  # of another geometry
        interrupt(problem_file, tmp_path / "b", radius=500.0)
        (other,) = stage_files(tmp_path / "b")
    assert read_stage(kept) is not None and read_stage(other) is not None
    if how == "another's signature" and among == "attempts":
        pytest.skip("the same signature: both were made from the same things")
    MIXED[how](kept, other)
    assert read_stage(kept) is None


# what its record says


@pytest.mark.parametrize(
    ("key", "value", "said"),
    [
        ("attempt", "../x", "is no attempt id"),
        ("observed", "files", "reused.observed"),
        ("observed", {"footprint": "x"}, "reused.observed.footprint"),
        ("footprint", "x", "reused.footprint"),
        ("footprint", {}, "reused.footprint.path"),
        ("footprint", {"path": "footprint.json.gz"}, "reused.footprint.sha256"),
    ],
)
def test_a_record_whose_recovered_stage_does_not_hold_up_is_refused(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    interrupt: Interrupt,
    key: str,
    value: Any,
    said: str,
) -> None:
    run = tmp_path / "a"
    interrupt(problem_file, run)
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        session.recover({run: TRIAL})
        evaluated(session, run)
    record = json.loads((run / SUMMARY_NAME).read_text())
    record["samples"]["gamma"]["stages"]["simulation"]["reused"][key] = value
    with pytest.raises(RecordError, match=said):
        CheckedRecord.from_summary(load_problem(problem_file), record)
    (run / SUMMARY_NAME).write_text(json.dumps(record))
    assert Reuse().index([run]) == 0  # no source, and no error


def test_a_recovered_stage_is_held_to_its_footprint_whatever_its_record_leaves_out(
    tmp_path: Path, problem_file: Path, calibration: Path, interrupt: Interrupt
) -> None:
    run = tmp_path / "a"
    interrupt(problem_file, run)
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        session.recover({run: TRIAL})
        evaluated(session, run)
    record = json.loads((run / SUMMARY_NAME).read_text())
    stage = record["samples"]["gamma"]["stages"]["simulation"]
    del stage["reused"]["observed"]
    (run / SUMMARY_NAME).write_text(json.dumps(record))
    calibration.write_text('{"scale": 1.10}\n')
    reuse = Reuse()
    assert reuse.index([run], across=False) == 1
    assert reuse.find(stage["signature"]["sha256"]) is None
    assert "calibration.json changed" in str(reuse.refusal(stage["signature"]["sha256"]))


@pytest.mark.parametrize("how", ["dangling", "unreadable"])
def test_a_stage_file_that_cannot_be_looked_at_hides_no_other(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    interrupt: Interrupt,
    monkeypatch: pytest.MonkeyPatch,
    how: str,
) -> None:
    run = tmp_path / "a"
    interrupt(problem_file, run)
    (kept,) = stage_files(run)
    other = kept.with_name("f" * 16 + ".stage.json")
    if how == "dangling":
        other.symlink_to(tmp_path / "nowhere")
    else:
        other.write_text("{}")
        stat = Path.stat

        def failing(path: Path, **given: Any) -> os.stat_result:
            if path == other:
                raise OSError(errno.EIO, "Input/output error", str(path))
            return stat(path, **given)

        monkeypatch.setattr(Path, "stat", failing)
    assert kept in stage_files(run)
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        assert session.recover({run: TRIAL}) == 1
        evaluated(session, tmp_path / "b")
    assert len(fake.calls) == 1


def test_the_outcome_a_kept_stage_names_is_the_one_accepted(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim, interrupt: Interrupt
) -> None:
    interrupt(problem_file, tmp_path / "a")
    (kept,) = stage_files(tmp_path / "a")
    held = json.loads(kept.read_text())
    accepted = json.loads((tmp_path / "a" / SIMULATION / "accepted.json").read_text())
    assert {key: held[key] for key in accepted} == accepted
    assert held["outcome"] == hashlib.sha256(outcome_of(kept).read_bytes()).hexdigest()
