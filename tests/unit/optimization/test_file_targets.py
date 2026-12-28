"""A study of values in files of the reconstruction: one simulation for every value, the values
in its identity, a resume that sees the files change, a nested study whose inner level tunes them,
and its snapshot read and published without the job's directory."""

from __future__ import annotations

import io
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt import program
from k4opt.cli import main
from k4opt.execution import _session
from k4opt.frozen import thaw
from k4opt.optimization import OptimizationError, load_results
from k4opt.optimization._identity import compared, differences, implementation
from k4opt.publication import local_paths, publish
from tests.support import simulation
from tests.support.common import accepted, tree_digest
from tests.support.evaluators import RECO_CELLS, reco_cells
from tests.support.stack import install_k4run
from tests.support.studies import optimize_problem, write_study
from tests.support.tracing import OBSERVE, needs_tracing
from tests.unit.optimization.conftest import GUN, RADIUS, document, problem_document, summary

SETTINGS = "PandoraSettingsCLD/Settings.xml"
CUT = "/pandora/algorithm[@type='A']/Cut"
XML = '<pandora>\n  <algorithm type = "A">\n    <Cut>1.5</Cut>\n  </algorithm>\n</pandora>\n'
CELLS = "ecal_barrel.mean_hit_cells"


def problem(tmp_path: Path, nested: bool = False) -> Path:
    """A problem whose evaluator reads a reconstruction (the fake k4run) of a simulation of the
    mini geometry, the radius of which ``radius`` sets, and whose cut ``cut`` sets in its
    settings; with ``nested``, a level below the radius tunes the cut."""
    job = tmp_path / "CLDConfig"
    (job / "PandoraSettingsCLD").mkdir(parents=True)
    (job / "CLDReconstruction.py").write_text("# the job\n")
    (job / SETTINGS).write_text(XML)
    doc = problem_document(
        evaluators=[
            {
                "name": "test.reco_cells",
                "stage": "reconstruction",
                "collections": {"hits": "ECalBarrelCollection"},
            }
        ],
        objectives=[(CELLS, "minimize")],
    )
    doc["parameters"]["cut"] = {
        "type": "continuous",
        "range": [0.5, 3.0],
        "targets": {"reconstruction": {"file": SETTINGS, "xpath": CUT}},
    }
    doc["samples"] = {
        "gamma": {
            "generation": GUN | {"particle": "gamma"},
            "simulation": {"executor": "ddsim"},
            "reconstruction": {
                "executor": "k4run",
                "directory": str(job),
                "options": "CLDReconstruction.py",
            },
        }
    }
    if nested:
        doc["optimization"] = {
            "parameters": [RADIUS],
            "inner": {
                "parameters": ["cut"],
                "trials": 2,
                "objective": {
                    "evaluator": "test.reco_cells",
                    "metric": CELLS,
                    "direction": "minimize",
                },
            },
        }
    path = tmp_path / "problem.yaml"
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return path


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> simulation.FakeDdsim:
    fake = simulation.install(monkeypatch)
    install_k4run(monkeypatch, read=[SETTINGS])
    return fake


def run(problem: Path, output: Path, grid: dict[str, list[Any]], **more: Any) -> Any:
    trials = 1
    for values in grid.values():
        trials *= len(values)
    more.setdefault("observe", OBSERVE)
    return optimize_problem(
        problem, [reco_cells()], output, trials=trials, strategy="grid", grid=grid, **more
    )


@needs_tracing
def test_a_study_of_values_in_files_simulates_once_and_identifies_them(
    tmp_path: Path, fake: simulation.FakeDdsim
) -> None:
    path = problem(tmp_path)
    output = tmp_path / "study"
    results = run(path, output, {RADIUS: [450.0], "cut": [1.0, 2.0, 3.0]})
    assert [trial.status for trial in results.trials] == ["valid"] * 3
    assert len(fake.calls) == 1  # one simulation: only the reconstruction varies
    (edit,) = document(output)["edits"]
    assert (edit["parameter"], edit["location"], edit["value"]) == (
        "cut",
        "/pandora/algorithm/Cut",
        "1.5",
    )
    values = [
        summary(output, number)["samples"]["gamma"]["stages"]["reconstruction"]["edits"][0]
        for number in range(3)
    ]
    assert [value["new_value"] for value in values] == ["1.0", "2.0", "3.0"]
    # its snapshot is read and published without the job's directory
    shutil.rmtree(tmp_path / "CLDConfig")
    for number in range(3):
        trial = output / f"trial-{number:06d}"
        shutil.rmtree(accepted(trial, "samples/gamma/reconstruction") / "job")
    loaded = load_results(output)
    assert thaw(loaded.document["edits"]) == document(output)["edits"]
    assert not [path for _, path in local_paths(loaded) if path.startswith("/pandora")]
    publish(loaded, tmp_path / "pub")


def command(study: Path, *argv: str) -> tuple[int, str]:
    """``k4opt optimize`` of ``study``: its exit code and what it wrote on stderr."""
    err = io.StringIO()
    given = f"test.reco_cells={RECO_CELLS}"
    argv = ("optimize", str(study), "--evaluator", given, *argv)
    return main(list(argv), stdout=io.StringIO(), stderr=err), err.getvalue()


@pytest.mark.copies  # a start makes this check before it copies anything
def test_a_dry_run_needs_the_programs_a_start_needs(
    tmp_path: Path, fake: simulation.FakeDdsim, monkeypatch: pytest.MonkeyPatch
) -> None:
    grid = {RADIUS: [450.0], "cut": [1.0, 2.0]}
    study, which = write_study(problem(tmp_path), strategy="grid", grid=grid), program.shutil.which
    monkeypatch.setattr(
        program.shutil, "which", lambda name, *a, **k: None if name == "ddsim" else which(name)
    )
    for argv in (["--dry-run"], ["--output", str(tmp_path / "s")]):
        code, err = command(study, *argv)
        assert code == 1 and "ddsim is not found on PATH" in err
    assert not (tmp_path / "s").exists()


def test_a_dry_run_is_refused_where_files_cannot_be_observed_unless_told(
    tmp_path: Path, fake: simulation.FakeDdsim, monkeypatch: pytest.MonkeyPatch
) -> None:
    grid = {RADIUS: [450.0], "cut": [1.0, 2.0]}
    study = write_study(problem(tmp_path), strategy="grid", grid=grid)
    monkeypatch.setattr(
        _session, "unobservable", lambda level: "no ptrace here" if level == "files" else None
    )
    code, err = command(study, "--dry-run")
    assert code == 1 and "no ptrace here" in err and "--observe libraries" in err
    code, err = command(study, "--dry-run", "--observe", "libraries")
    assert code == 0 and "stages are observed at the libraries level" in err
    assert not fake.calls


def test_a_resume_is_refused_after_the_job_s_settings_changed(
    tmp_path: Path, fake: simulation.FakeDdsim
) -> None:
    path = problem(tmp_path)
    output = tmp_path / "study"
    run(path, output, {RADIUS: [450.0], "cut": [1.0, 2.0]})
    settings = tmp_path / "CLDConfig" / SETTINGS
    settings.write_text(XML.replace("1.5", "1.7"))
    with pytest.raises(OptimizationError, match=f"directory/{SETTINGS}"):
        optimize_problem(path, [reco_cells()], output, more=3, resume=True, observe=OBSERVE)


def test_the_identity_holds_where_each_value_is_and_tells_another_apart() -> None:
    base = {
        "problem": {"definition": {"parameters": {}}},
        "inputs": {},
        "implementations": {},
        "geometry": {"fingerprint": "f", "targets": [], "externals": {}},
        "software": {"id": "s", "build": None, "system": None},
        "k4opt": {"sha256": "k"},
    }
    found = {"parameter": "cut", "sample": "gamma", "stage": "reconstruction", "file": SETTINGS}
    edited = base | {"edits": [found | {"location": "/pandora/algorithm/Cut", "value": "1.5"}]}
    moved = base | {"edits": [found | {"location": "/pandora/Cut", "value": "1.5"}]}
    assert "edits" not in compared(base)  # a study of none is as it was
    assert compared(edited)["edits"] == edited["edits"]
    assert differences(edited, moved) == [
        "the parameters set other values in the files of the stages, or those values are "
        "elsewhere in them or hold other values now"
    ]


def test_what_an_evaluator_says_in_words_is_not_its_identity() -> None:
    metric = {"metric": "rms", "unit": "mm"}
    entry = {"name": "e", "source": {"sha256": "s"}, "metrics": [metric]}
    told = entry | {
        "description": {
            "title": "Width",
            "summary": "How.",
            "metrics": {"rms": "What."},
            "diagnostics": {},
        }
    }
    assert implementation(told) == implementation(entry | {"description": None})
    for other in ({"metrics": [metric | {"unit": "cm"}]}, {"files": ["table"]}):
        assert implementation(entry | other) != implementation(entry)


def test_an_inner_level_that_tunes_values_in_files_shares_each_simulation(
    tmp_path: Path, fake: simulation.FakeDdsim
) -> None:
    path = problem(tmp_path, nested=True)
    output = tmp_path / "study"
    results = optimize_problem(
        path,
        [reco_cells()],
        output,
        trials=2,
        strategy="grid",
        grid={RADIUS: [300.0, 450.0], "cut": [1.0, 2.0]},
        observe=OBSERVE,
    )
    assert [trial.status for trial in results.trials] == ["valid", "valid"]
    # for each radius one simulation its two inner trials share, and one of the top level, on
    # events of its own: 4, not the 6 of a simulation for each trial of each level
    assert len(fake.calls) == 4
    inner = sorted(output.rglob("summary.json"))
    cuts = {
        json.loads(each.read_text())["samples"]["gamma"]["stages"]["reconstruction"]["definition"][
            "edits"
        ][0]["text"]
        for each in inner
    }
    assert cuts >= {"1.0", "2.0"}


def test_a_resume_observing_files_is_refused_where_earlier_trials_were_not(
    tmp_path: Path, fake: simulation.FakeDdsim, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = problem(tmp_path)
    output = tmp_path / "study"
    grid = {RADIUS: [450.0], "cut": [1.0, 2.0, 3.0]}
    optimize_problem(
        path, [reco_cells()], output, trials=2, strategy="grid", grid=grid, observe="none"
    )
    edited = summary(output, 0)["samples"]["gamma"]["stages"]["reconstruction"]["edited"]
    assert edited[SETTINGS]["opened"] is None  # whether k4run read it is not known
    before = tree_digest(output)
    with monkeypatch.context() as patched:
        patched.setattr(_session, "unobservable", lambda level: None)  # strace can trace
        with pytest.raises(
            OptimizationError,
            match=r"trials trial-000000 \(gamma/reconstruction: .*Settings\.xml\); trial-000001 "
            r".*--observe libraries or --observe none\), or start a new study",
        ):
            optimize_problem(path, [reco_cells()], output, more=1, resume=True, observe="files")
    assert tree_digest(output) == before  # nothing written, nothing run
    # as the study was made: its trials are held to what it observed of them
    results = optimize_problem(path, [reco_cells()], output, more=1, resume=True, observe="none")
    assert len(results.trials) == 3
