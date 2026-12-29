"""A candidate whose evaluator reads a reconstruction: the fake ddsim, then the fake k4run of
``tests/support/fake_stack`` (a real process) from a copy of the job's directory."""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.evaluation import EvaluationContractError, edm4hep
from k4opt.execution import EvaluationSession, ProvenanceError, Rejected, RunError
from k4opt.k4run import properties
from k4opt.problem import Statistics
from k4opt.problem.statistics import stage_seed
from k4opt.record import SUMMARY_NAME, CheckedRecord
from tests.support import simulation, stack
from tests.support.common import accepted
from tests.support.evaluators import reco_cells
from tests.support.problems import GAMMA, SEED, statistics
from tests.support.simulation import COLLECTION, events_with
from tests.support.stack import install_k4run
from tests.unit.execution.session.conftest import RADIUS, run_candidate


@pytest.fixture
def job(tmp_path: Path) -> Path:
    """A reconstruction's directory: its options file and a file it reads where it runs."""
    directory = tmp_path / "CLDConfig"
    (directory / "PandoraSettingsCLD").mkdir(parents=True)
    (directory / "CLDReconstruction.py").write_text("# the job\n")
    (directory / "PandoraSettingsCLD" / "Likelihood.xml").write_text("<data/>\n")
    return directory


@pytest.fixture
def reco_file(problem_file: Path, job: Path) -> Path:
    """The problem, whose evaluator reads a reconstruction of the simulation."""
    doc = yaml.safe_load(problem_file.read_text())
    doc["samples"]["gamma"]["reconstruction"] = {
        "executor": "k4run",
        "directory": str(job),
        "options": "CLDReconstruction.py",
        "geometry": "compactFile",
        "cms": 91,
    }
    doc["evaluators"] = {
        "test.reco_cells": {"stage": "reconstruction", "collections": {"hits": COLLECTION}}
    }
    problem_file.write_text(yaml.safe_dump(doc))
    return problem_file


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> simulation.FakeDdsim:
    fake = simulation.install(monkeypatch, events_with([1, 1, 2], [4, 5], [6, 7, 8, 9]))
    install_k4run(monkeypatch)
    return fake


def evaluate(problem: Path, output: Path, **changes: Any) -> Any:
    return run_candidate(
        problem, [f"{RADIUS}=450"], output, evaluators={"test.reco_cells": reco_cells()}, **changes
    )


def test_the_reconstruction_runs_on_the_candidate_s_geometry_and_simulation(
    tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim, job: Path
) -> None:
    outcome = evaluate(reco_file, tmp_path / "run")
    assert outcome.candidate.status == "valid"
    assert len(fake.calls) == 1
    summary = json.loads((tmp_path / "run" / SUMMARY_NAME).read_text())
    assert list(summary["samples"]["gamma"]["stages"]) == [
        "generation",
        "simulation",
        "reconstruction",
    ]
    record = summary["samples"]["gamma"]["stages"]["reconstruction"]
    assert record["status"] == "done"
    assert record["reads"] == ["geometry", "gamma/simulation"]
    assert record["varies"] == [RADIUS]
    assert record["events_read"] == 3
    simulated = accepted(tmp_path / "run", "samples/gamma/simulation")
    reconstructed = accepted(tmp_path / "run", "samples/gamma/reconstruction")
    argv = record["argv"]
    assert argv[1] == "CLDReconstruction.py"
    assert "--IOSvc.Input" in argv
    assert argv[argv.index("--IOSvc.Input") + 1] == str(simulated / "events.edm4hep.root")
    assert any(arg.startswith("--compactFile=") and "geometry" in arg for arg in argv)
    assert record["outputs"]["events"]["path"] == (
        f"samples/gamma/reconstruction/attempts/{reconstructed.name}/events.edm4hep.root"
    )
    logs = ["command", "footprint", "joboptions", "options", "stderr", "stdout"]
    assert sorted(record["logs"]) == logs
    assert sorted(record["files"]) == [
        "directory/CLDReconstruction.py",
        "directory/PandoraSettingsCLD/Likelihood.xml",
    ]
    assert record["files"]["directory/CLDReconstruction.py"]["bytes"] == len("# the job\n")
    assert (reconstructed / "job" / "PandoraSettingsCLD" / "Likelihood.xml").is_file()
    programs = summary["environment"]["observed"]["programs"]
    assert programs["k4run"]["path"].endswith("fake_stack/bin/k4run")
    assert (
        programs["k4run"]["sha256"]
        == hashlib.sha256(Path(programs["k4run"]["path"]).read_bytes()).hexdigest()
    )
    assert argv[0] == programs["k4run"]["path"]  # the executable identified is the one run
    assert programs["ddsim"]["path"] == simulation.DDSIM
    (measured,) = summary["samples"]["gamma"]["evaluations"]["test.reco_cells"]["measurements"]
    assert measured["metric"] == "ecal_barrel.mean_hit_cells"


@pytest.mark.parametrize(("events", "simulations"), [((3, 3), 1), ((3, 2), 2)])
def test_two_reconstructions_of_the_same_events_share_the_simulation(
    tmp_path: Path,
    reco_file: Path,
    fake: simulation.FakeDdsim,
    events: tuple[int, int],
    simulations: int,
) -> None:
    doc = yaml.safe_load(reco_file.read_text())
    tuned = copy.deepcopy(doc["samples"]["gamma"])
    tuned["reconstruction"]["cms"] = 240
    doc["samples"]["tuned"] = tuned
    doc["evaluators"]["test.reco_cells"]["samples"] = ["gamma", "tuned"]
    reco_file.write_text(yaml.safe_dump(doc))
    given = Statistics(SEED, dict(zip(("gamma", "tuned"), events, strict=True)))
    with EvaluationSession.open(reco_file, {"test.reco_cells": reco_cells()}) as session:
        assert not [w for w in session.warnings if "identical stages" in w]
        outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", given)
    assert len(fake.calls) == simulations
    if simulations == 1:  # (the fake file of the other holds one event too many)
        assert outcome.candidate.status == "valid"
        stages = [outcome.summary["samples"][name]["stages"] for name in ("gamma", "tuned")]
        assert ["reused" in each["simulation"] for each in stages].count(True) == 1
        assert not [each for each in stages if "reused" in each["reconstruction"]]


def test_a_reconstruction_draws_new_random_numbers_for_a_replicate(
    tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim
) -> None:
    # every reconstruction is seeded, from the study's seed: the job's own random numbers too
    with EvaluationSession.open(reco_file, {"test.reco_cells": reco_cells()}) as session:
        for name, replicate in (("a", 0), ("b", 1)):
            outcome = session.evaluate(
                {RADIUS: 450.0}, tmp_path / name, statistics(session.spec), replicate=replicate
            )
            assert outcome.candidate.status == "valid"
            CheckedRecord.from_summary(session.spec, outcome.summary)  # its seed checked
    for name, replicate in (("a", 0), ("b", 1)):
        seed = stage_seed(SEED, GAMMA, "reconstruction", replicate)
        stage = accepted(tmp_path / name, "samples/gamma/reconstruction")
        assert f"UniqueIDGenSvc().Seed = {seed}" in (stage / "k4opt.opts.py").read_text()
        assert properties((stage / "joboptions.txt").read_text())["UniqueIDGenSvc.Seed"] == seed
        record = json.loads((tmp_path / name / SUMMARY_NAME).read_text())
        assert record["samples"]["gamma"]["stages"]["reconstruction"]["definition"]["seed"] == seed


def test_the_session_identifies_every_file_of_the_job_s_directory(
    reco_file: Path, fake: simulation.FakeDdsim, job: Path
) -> None:
    with EvaluationSession.open(reco_file, {"test.reco_cells": reco_cells()}) as session:
        inputs = session.identity()["inputs"]
        label = "samples.gamma.reconstruction.directory/PandoraSettingsCLD/Likelihood.xml"
        assert inputs[label]["bytes"] == len("<data/>\n")
        assert "sha256" in inputs[label]
        (job / "PandoraSettingsCLD" / "Likelihood.xml").write_text("<other/>\n")
        with pytest.raises(ProvenanceError, match=r"Likelihood\.xml"):
            session.verify_inputs()


def test_a_job_that_does_not_take_its_arguments_is_refused_before_anything_runs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim
) -> None:
    install_k4run(monkeypatch, refuse="argument --cms: invalid choice: '91'")
    # no parameter reaches the job: it is tried as the problem writes it, for any candidate
    with pytest.raises(EvaluationContractError) as raised:
        evaluate(reco_file, tmp_path / "run")
    assert str(raised.value) == (
        "samples.gamma.reconstruction: the job does not take its arguments: k4run: error: "
        "argument --cms: invalid choice: '91'"
    )
    assert fake.calls == []
    assert not (tmp_path / "run").exists()


def test_a_missing_directory_names_the_variable_that_is_not_set(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim
) -> None:
    monkeypatch.delenv("K4OPT_NO_SUCH_CONFIG", raising=False)
    doc = yaml.safe_load(reco_file.read_text())
    doc["samples"]["gamma"]["reconstruction"]["directory"] = "$K4OPT_NO_SUCH_CONFIG/CLDConfig"
    reco_file.write_text(yaml.safe_dump(doc))
    with pytest.raises(EvaluationContractError, match=r"\$K4OPT_NO_SUCH_CONFIG not set"):
        evaluate(reco_file, tmp_path / "run")


def test_a_job_that_read_another_geometry_fails_its_candidate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim
) -> None:
    install_k4run(monkeypatch, geometry=["/k4geo/CLD_o2_v07.xml"])
    outcome = evaluate(reco_file, tmp_path / "run")
    assert outcome.candidate.status == "failed"
    record = json.loads((tmp_path / "run" / SUMMARY_NAME).read_text())
    message = record["samples"]["gamma"]["stages"]["reconstruction"]["message"]
    assert "GeoSvc.detectors is ['/k4geo/CLD_o2_v07.xml']" in message
    assert "that k4opt passed as --compactFile" in message


def test_a_file_of_the_job_not_seen_after_it_ran_is_lost_never_a_failed_reconstruction(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim
) -> None:
    # read before k4run ran, not seen where it ran afterwards: a filesystem's lapse, which
    # used to fail the stage ("the job's files changed") and so judge the candidate
    from k4opt.execution import _reconstruction
    from k4opt.execution.errors import InfrastructureLossError

    real, asked = _reconstruction.readable_identity, []

    def lapsing(path: Path) -> Any:
        if path.name == "Likelihood.xml":
            asked.append(path)
            if len(asked) == 2:
                return None
        return real(path)

    monkeypatch.setattr(_reconstruction, "readable_identity", lapsing)
    with pytest.raises(InfrastructureLossError, match=r"Likelihood.xml\) is not there where"):
        evaluate(reco_file, tmp_path / "run")
    assert not (tmp_path / "run" / SUMMARY_NAME).exists()


def test_a_file_of_the_job_not_listed_after_it_ran_is_lost_too(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    reco_file: Path,
    job: Path,
    fake: simulation.FakeDdsim,
) -> None:
    # the directory listed again after k4run ran lacks a file read before: "gone" used to
    # fail the stage as a file that changed does
    from k4opt.execution import _reconstruction
    from k4opt.execution.errors import InfrastructureLossError

    real = _reconstruction.k4run.reconstruct
    (job / "PandoraSettingsCLD" / "Photons.xml").write_text("<data/>\n")

    def reconstructing(**given: Any) -> Any:
        run = real(**given)
        (job / "PandoraSettingsCLD" / "Photons.xml").unlink()
        return run

    monkeypatch.setattr(_reconstruction.k4run, "reconstruct", reconstructing)
    with pytest.raises(InfrastructureLossError, match="is not there where it was read"):
        evaluate(reco_file, tmp_path / "run")
    assert not (tmp_path / "run" / SUMMARY_NAME).exists()


def test_a_job_s_directory_that_cannot_be_listed_after_it_ran_is_lost(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    reco_file: Path,
    job: Path,
    fake: simulation.FakeDdsim,
) -> None:
    # the only file of a directory of the job is not seen after k4run ran: listed again, the
    # directory is an empty one, which is refused as a job's is when a session opens, and that
    # error ended the study
    from k4opt.execution import _reconstruction
    from k4opt.execution.errors import InfrastructureLossError

    real = _reconstruction.k4run.reconstruct

    def reconstructing(**given: Any) -> Any:
        run = real(**given)
        (job / "PandoraSettingsCLD" / "Likelihood.xml").unlink()
        return run

    monkeypatch.setattr(_reconstruction.k4run, "reconstruct", reconstructing)
    with pytest.raises(InfrastructureLossError, match="is not there where it was read"):
        evaluate(reco_file, tmp_path / "run")

    def emptied(**given: Any) -> Any:
        run = real(**given)
        (job / "PandoraSettingsCLD" / "Likelihood.xml").unlink(missing_ok=True)
        monkeypatch.setattr(_reconstruction, "readable_identity", lambda path: {"bytes": 0})
        return run

    (job / "PandoraSettingsCLD" / "Likelihood.xml").write_text("<data/>\n")
    monkeypatch.setattr(_reconstruction.k4run, "reconstruct", emptied)
    with pytest.raises(InfrastructureLossError, match="cannot be listed as before"):
        evaluate(reco_file, tmp_path / "again")

    # and before k4run runs: listed when the session opened, not where the stage begins
    def unlisted(context: Any, stage: Any) -> Any:
        raise _reconstruction.k4run.K4runError("PandoraSettingsCLD is an empty directory")

    monkeypatch.setattr(_reconstruction, "_job_files", unlisted)
    with pytest.raises(InfrastructureLossError, match="cannot be listed as before"):
        _reconstruction._listed(None, None)  # type: ignore[arg-type]


def test_a_file_given_as_a_stage_is_known_to_be_there_when_its_events_are_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # supplied, or the problem's file: identified just before, so a reader that finds none of
    # it says nothing of the file; a stage's own output may not have been written at all
    from types import SimpleNamespace

    from k4opt.execution import _reconstruction, _stages

    asked: list[bool] = []

    def looked(path: Path, read: Any, sha256: Any = None, given: bool = False) -> int:
        asked.append(given)
        return 3

    monkeypatch.setattr(_stages, "inspected", looked)
    monkeypatch.setattr(_reconstruction, "inspected", looked)
    path = tmp_path / "events.edm4hep.root"

    def context(supplied: set[str], files: dict[str, Path]) -> Any:
        return SimpleNamespace(
            supplied=frozenset(supplied),
            files=lambda: files,
            conditions=lambda stage: (None, None),
            sample="gamma",
        )

    for stage, inspect in (
        ("simulation", _stages._inspect_simulation),
        ("reconstruction", _reconstruction._inspect_reconstruction),
    ):
        asked.clear()
        inspect(context({stage}, {}), path, {})
        inspect(context(set(), {stage: path}), path, {})
        inspect(context(set(), {}), path, {})
        assert asked == [True, True, False], stage


def test_a_reconstruction_that_lost_events_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim
) -> None:
    read = edm4hep._frames
    monkeypatch.setattr(
        edm4hep,
        "_frames",
        lambda path: read(path)[: 2 if "reconstruction" in Path(path).parts else 3],
    )
    outcome = evaluate(reco_file, tmp_path / "run")
    assert outcome.candidate.status == "failed"
    record = json.loads((tmp_path / "run" / SUMMARY_NAME).read_text())
    stage = record["samples"]["gamma"]["stages"]["reconstruction"]
    assert stage["message"] == (
        "incomplete reconstruction: 2 of the 3 simulated events in events.edm4hep.root"
    )


def test_a_supplied_simulation_is_reconstructed_without_ddsim(
    tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim
) -> None:
    given = tmp_path / "frozen.edm4hep.root"
    given.write_text("frozen")
    outcome = evaluate(reco_file, tmp_path / "run", inputs=[f"gamma/simulation={given}"])
    assert fake.calls == []
    assert outcome.candidate.status == "valid"
    assert not outcome.candidate.represents_candidate  # the radius reaches the simulation
    record = json.loads((tmp_path / "run" / SUMMARY_NAME).read_text())
    argv = record["samples"]["gamma"]["stages"]["reconstruction"]["argv"]
    assert argv[argv.index("--IOSvc.Input") + 1] == str(given)
    # no stage runs ddsim: the session identifies the k4run it runs, and only that
    assert list(record["environment"]["observed"]["programs"]) == ["k4run"]


@pytest.mark.parametrize(("held", "valid"), [(3, True), (2, False)])
def test_a_supplied_reconstruction_holds_the_events_the_study_asks_for(
    tmp_path: Path,
    reco_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    held: int,
    valid: bool,
) -> None:
    # never sliced: a reconstruction of other events than the study's evaluates no candidate of
    # it, and says what to give the study to evaluate the file
    simulation.install(monkeypatch, simulation.events_with(*[[1]] * held))
    given = tmp_path / "earlier.edm4hep.root"
    given.write_text("earlier")
    outcome = evaluate(reco_file, tmp_path / "run", inputs=[f"gamma/reconstruction={given}"])
    record = json.loads((tmp_path / "run" / SUMMARY_NAME).read_text())
    stage = record["samples"]["gamma"]["stages"]["reconstruction"]
    assert stage["events_read"] == held and "seed" not in stage["definition"]
    if valid:
        assert outcome.candidate.status == "valid"
    else:
        assert outcome.candidate.status == "failed"
        assert stage["message"] == (
            "earlier.edm4hep.root holds 2 events, but the study evaluates 3 of gamma; to evaluate "
            "this file, give events: {gamma: 2} in the study"
        )


def test_a_reconstruction_runs_in_a_worker_and_loses_events_there_too(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, reco_file: Path
) -> None:
    stack.install(monkeypatch)  # the fake ddsim and podio, here and in the workers
    install_k4run(monkeypatch)
    outcome = evaluate(reco_file, tmp_path / "run", workers=1)
    assert outcome.candidate.status == "valid"
    install_k4run(monkeypatch, drop=1)
    outcome = evaluate(reco_file, tmp_path / "lost", workers=1)
    assert outcome.candidate.status == "failed"
    record = json.loads((tmp_path / "lost" / SUMMARY_NAME).read_text())
    stage = record["samples"]["gamma"]["stages"]["reconstruction"]
    assert stage["message"].startswith("incomplete reconstruction: 2 of the 3 simulated events")


def test_the_variable_that_names_a_job_s_directory_stops_a_session_when_it_changes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    reco_file: Path,
    fake: simulation.FakeDdsim,
    job: Path,
) -> None:
    other = tmp_path / "elsewhere" / "CLDConfig"
    other.mkdir(parents=True)
    (other / "CLDReconstruction.py").write_text("# another job\n")
    monkeypatch.setenv("K4OPT_TEST_CONFIG", str(job.parent))
    doc = yaml.safe_load(reco_file.read_text())
    doc["samples"]["gamma"]["reconstruction"]["directory"] = "$K4OPT_TEST_CONFIG/CLDConfig"
    reco_file.write_text(yaml.safe_dump(doc))
    with EvaluationSession.open(reco_file, {"test.reco_cells": reco_cells()}) as session:
        outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "run", statistics(session.spec))
        assert outcome.candidate.status == "valid"
        # the variable points elsewhere now: no candidate runs in another environment
        monkeypatch.setenv("K4OPT_TEST_CONFIG", str(other.parent))
        with pytest.raises(RunError, match="differs in K4OPT_TEST_CONFIG"):
            session.evaluate({RADIUS: 500.0}, tmp_path / "other", statistics(session.spec))
    assert not (tmp_path / "other").exists()
    summary = json.loads((tmp_path / "run" / SUMMARY_NAME).read_text())
    files = summary["samples"]["gamma"]["stages"]["reconstruction"]["files"]
    assert files["directory/CLDReconstruction.py"]["path"] == str(job / "CLDReconstruction.py")
    copied = accepted(tmp_path / "run", "samples/gamma/reconstruction") / "job"
    assert (copied / "CLDReconstruction.py").read_text() == "# the job\n"


def test_a_candidate_whose_value_the_job_does_not_take_is_rejected_before_anything_runs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim
) -> None:
    doc = yaml.safe_load(reco_file.read_text())
    del doc["samples"]["gamma"]["reconstruction"]["cms"]
    # the ends of the domain are taken, a value between them is not: they decide nothing
    doc["parameters"]["cms"] = {
        "type": "integer",
        "targets": {"reconstruction": "cms"},
    }
    reco_file.write_text(yaml.safe_dump(doc))
    install_k4run(monkeypatch, refuse_args={"--cms=250": "argument --cms: invalid choice: '250'"})
    with EvaluationSession.open(reco_file, {"test.reco_cells": reco_cells()}) as session:
        rejected = session.evaluate(
            {RADIUS: 450.0, "cms": 250}, tmp_path / "a", statistics(session.spec)
        )
        assert rejected == Rejected(
            "gamma/reconstruction",
            "the job does not take its arguments: k4run: error: argument --cms: invalid choice: "
            "'250' (with cms = 250, as the candidate sets them)",
        )
        assert fake.calls == [] and not (tmp_path / "a").exists()
        outcome = session.evaluate(
            {RADIUS: 450.0, "cms": 240}, tmp_path / "b", statistics(session.spec)
        )
    assert not isinstance(outcome, Rejected) and outcome.candidate.status == "valid"
    record = json.loads((tmp_path / "b" / SUMMARY_NAME).read_text())
    assert "--cms=240" in record["samples"]["gamma"]["stages"]["reconstruction"]["argv"]


def test_a_standalone_session_tries_the_job_with_each_candidate_s_values_not_the_defaults(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim
) -> None:
    # the default is one the job refuses: a candidate evaluated alone that gives its own value
    # is evaluated, and only one that takes the default is rejected
    doc = yaml.safe_load(reco_file.read_text())
    del doc["samples"]["gamma"]["reconstruction"]["cms"]
    doc["parameters"][RADIUS]["default"] = 450.0
    doc["parameters"]["cms"] = {
        "type": "integer",
        "default": 250,
        "targets": {"reconstruction": "cms"},
    }
    reco_file.write_text(yaml.safe_dump(doc))
    install_k4run(monkeypatch, refuse_args={"--cms=250": "argument --cms: invalid choice: '250'"})
    with EvaluationSession.open(reco_file, {"test.reco_cells": reco_cells()}) as session:
        outcome = session.evaluate({"cms": 240}, tmp_path / "a", statistics(session.spec))
        assert not isinstance(outcome, Rejected) and outcome.candidate.status == "valid"
        rejected = session.evaluate({}, tmp_path / "b", statistics(session.spec))
    assert isinstance(rejected, Rejected) and "with cms = 250" in rejected.message
    assert not (tmp_path / "b").exists()


def test_a_parameter_reaches_a_key_of_a_map_and_the_record_says_what_it_varied(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim
) -> None:
    key = "Pandora.Parameters[Cut]"
    doc = yaml.safe_load(reco_file.read_text())
    doc["parameters"]["cut"] = {
        "type": "continuous",
        "targets": {"reconstruction": key},
    }
    reco_file.write_text(yaml.safe_dump(doc))
    install_k4run(monkeypatch)
    with EvaluationSession.open(reco_file, {"test.reco_cells": reco_cells()}) as session:
        for name, cut in (("a", 0.5), ("b", 2.0)):
            outcome = session.evaluate(
                {RADIUS: 450.0, "cut": cut}, tmp_path / name, statistics(session.spec)
            )
            assert not isinstance(outcome, Rejected) and outcome.candidate.status == "valid"
    assert len(fake.calls) == 1  # the threshold does not reach the simulation, which is reused
    for name, cut in (("a", 0.5), ("b", 2.0)):
        record = json.loads((tmp_path / name / SUMMARY_NAME).read_text())
        stage = record["samples"]["gamma"]["stages"]["reconstruction"]
        assert stage["definition"][key] == cut
        assert stage["varies"] == ["cut", RADIUS]  # in problem order: the document's is sorted
        assert record["samples"]["gamma"]["stages"]["simulation"]["varies"] == [RADIUS]
        assert not any("Cut" in argument for argument in stage["argv"])
        written = (tmp_path / name / stage["logs"]["options"]).read_text()
        assert f"_set('Pandora', 'Parameters', 'Cut', {cut!r})" in written
        assert properties((tmp_path / name / stage["logs"]["joboptions"]).read_text())[
            "Pandora.Parameters"
        ] == {"Cut": [str(cut)]}


def test_a_reconstruction_of_a_simulation_made_again_otherwise_is_not_reused(
    tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim
) -> None:
    """Two simulations of one signature need not be one file (a program that is not deterministic,
    an output made again after the first went): a reconstruction is made from the file it reads,
    so that of another file runs again, however alike the simulations were made."""
    with EvaluationSession.open(reco_file, {"test.reco_cells": reco_cells()}) as session:
        session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
        a = json.loads((tmp_path / "a" / SUMMARY_NAME).read_text())["samples"]["gamma"]["stages"]
        (tmp_path / "a" / a["simulation"]["outputs"]["events"]["path"]).unlink()
        fake.content = b"other events"  # simulated again, it makes another file
        second = session.evaluate({RADIUS: 450.0}, tmp_path / "b", statistics(session.spec))
        CheckedRecord.from_summary(session.spec, dict(second.summary))  # the record holds up
    b = json.loads((tmp_path / "b" / SUMMARY_NAME).read_text())["samples"]["gamma"]["stages"]
    assert len(fake.calls) == 2
    assert b["simulation"]["signature"] == a["simulation"]["signature"]
    assert "reused" not in b["reconstruction"]  # it ran on b's own events
    assert b["reconstruction"]["signature"] != a["reconstruction"]["signature"]
    events = b["simulation"]["outputs"]["events"]
    assert b["reconstruction"]["signature"]["document"]["reads"]["simulation"] == {
        "signature": b["simulation"]["signature"]["sha256"],
        "bytes": events["bytes"],
        "sha256": events["sha256"],
    }


def test_a_reconstruction_of_a_reused_simulation_is_reused_too(
    tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim
) -> None:
    with EvaluationSession.open(reco_file, {"test.reco_cells": reco_cells()}) as session:
        session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
        second = session.evaluate({RADIUS: 450.0}, tmp_path / "b", statistics(session.spec))
        CheckedRecord.from_summary(session.spec, dict(second.summary))
    b = json.loads((tmp_path / "b" / SUMMARY_NAME).read_text())["samples"]["gamma"]["stages"]
    assert len(fake.calls) == 1
    assert b["simulation"]["reused"]["run_dir"] == "../a"  # the same study: where it is from b
    assert b["reconstruction"]["reused"]["run_dir"] == "../a"


def test_the_data_a_job_reads_is_passed_and_identified_and_a_change_is_caught(
    tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim
) -> None:
    calibration = tmp_path / "calibration"
    calibration.mkdir()
    (calibration / "noise.root").write_text("noise")
    doc = yaml.safe_load(reco_file.read_text())
    doc["samples"]["gamma"]["reconstruction"]["data"] = {"dataFolder": f"{calibration}/"}
    reco_file.write_text(yaml.safe_dump(doc))
    with EvaluationSession.open(reco_file, {"test.reco_cells": reco_cells()}) as session:
        label = "samples.gamma.reconstruction.data.dataFolder/noise.root"
        assert session.identity()["inputs"][label]["bytes"] == len("noise")
        outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "run", statistics(session.spec))
        assert outcome.candidate.status == "valid"
        record = json.loads((tmp_path / "run" / SUMMARY_NAME).read_text())
        stage = record["samples"]["gamma"]["stages"]["reconstruction"]
        assert f"--dataFolder={calibration}/" in stage["argv"]
        assert stage["files"]["data.dataFolder/noise.root"]["bytes"] == len("noise")
        (calibration / "noise.root").write_text("other noise")
        with pytest.raises(ProvenanceError, match=r"noise\.root"):
            session.evaluate({RADIUS: 450.0}, tmp_path / "again", statistics(session.spec))


def test_missing_data_and_a_job_s_link_loop_are_refused_when_the_session_opens(
    tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim, job: Path
) -> None:
    doc = yaml.safe_load(reco_file.read_text())
    doc["samples"]["gamma"]["reconstruction"]["data"] = {"dataFolder": str(tmp_path / "none")}
    reco_file.write_text(yaml.safe_dump(doc))
    with pytest.raises(
        EvaluationContractError, match=r"reconstruction\.data\.dataFolder: .* is no"
    ):
        EvaluationSession.open(reco_file, {"test.reco_cells": reco_cells()})
    del doc["samples"]["gamma"]["reconstruction"]["data"]
    reco_file.write_text(yaml.safe_dump(doc))
    (job / "loop").symlink_to(".")
    with pytest.raises(EvaluationContractError, match="is a link to a directory it lies in"):
        EvaluationSession.open(reco_file, {"test.reco_cells": reco_cells()})


@pytest.mark.parametrize("where", ["data", "job"])
def test_a_file_added_to_a_directory_the_job_reads_stops_the_next_candidate(
    tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim, job: Path, where: str
) -> None:
    calibration = tmp_path / "calibration"
    calibration.mkdir()  # empty when the session opens
    doc = yaml.safe_load(reco_file.read_text())
    doc["samples"]["gamma"]["reconstruction"]["data"] = {"dataFolder": f"{calibration}/"}
    reco_file.write_text(yaml.safe_dump(doc))
    with EvaluationSession.open(reco_file, {"test.reco_cells": reco_cells()}) as session:
        assert (
            session.evaluate(
                {RADIUS: 450.0}, tmp_path / "run", statistics(session.spec)
            ).candidate.status
            == "valid"
        )
        added = (calibration if where == "data" else job) / "maps.root"
        added.write_text("map")
        label = "data.dataFolder" if where == "data" else "directory"
        with pytest.raises(ProvenanceError, match=rf"reconstruction\.{label}/maps\.root appeared"):
            session.evaluate({RADIUS: 450.0}, tmp_path / "again", statistics(session.spec))
        assert not (tmp_path / "again").exists()
        added.unlink()  # as it was: the session goes on
        assert (
            session.evaluate(
                {RADIUS: 450.0}, tmp_path / "third", statistics(session.spec)
            ).candidate.status
            == "valid"
        )


def test_a_link_in_the_job_s_directory_that_leads_nowhere_is_refused_when_the_session_opens(
    tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim, job: Path
) -> None:
    (job / "PandoraSettingsCLD" / "old.xml").symlink_to(tmp_path / "removed.xml")
    with pytest.raises(EvaluationContractError, match=r"old\.xml is a link to .*which does not"):
        EvaluationSession.open(reco_file, {"test.reco_cells": reco_cells()})


def test_the_same_job_in_another_directory_makes_the_same_reconstruction(
    tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim, job: Path
) -> None:
    # it runs from a copy: where its files were never reaches it, so it is signed by them
    def signature(output: Path) -> str:
        with EvaluationSession.open(reco_file, {"test.reco_cells": reco_cells()}) as session:
            outcome = session.evaluate({RADIUS: 450.0}, output, statistics(session.spec))
        assert outcome.candidate.status == "valid"
        reco = outcome.summary["samples"]["gamma"]["stages"]["reconstruction"]  # type: ignore[index]
        return str(reco["signature"]["sha256"])

    first = signature(tmp_path / "a")
    moved = shutil.copytree(job, tmp_path / "moved" / "CLDConfig")
    doc = yaml.safe_load(reco_file.read_text())
    doc["samples"]["gamma"]["reconstruction"]["directory"] = str(moved)
    reco_file.write_text(yaml.safe_dump(doc))
    assert signature(tmp_path / "b") == first
    (moved / "CLDReconstruction.py").write_text("# another job\n")
    assert signature(tmp_path / "c") != first
