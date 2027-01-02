"""The commands to run a candidate's simulation and reconstruction again by hand, without k4opt.

``K4OPT_STUDIO_FIXTURES=1 python -m pytest tests/unit/run/test_run_again.py`` writes the
results.json of the reconstructed study into studio/tests/fixtures (run-again.json), which Studio's
tests read.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from k4opt.run import export
from k4opt.run.export import write_export
from tests.support import stack
from tests.unit.run.conftest import HEAD, SAMPLE, SCAN, command
from tests.unit.run.test_stages import RECONSTRUCTED

type Run = Callable[..., list[dict[str, Any]]]

FIXTURES = Path(__file__).parents[3] / "studio" / "tests" / "fixtures"
SETUP = "/cvmfs/sw.hsf.org/key4hep/releases/2026-04-08/setup.sh"
TRACKER = "geometry/compact/det_v1/tracker.xml"


@pytest.fixture(autouse=True)
def public(monkeypatch: pytest.MonkeyPatch) -> None:
    """A Key4hep setup anybody can source, as the runs record it."""
    monkeypatch.setenv("KEY4HEP_STACK", SETUP)


@pytest.fixture
def reconstructing(root: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """A scan of a value of the reconstruction, whose options file is the study's own."""
    stack.install_k4run(monkeypatch)
    with (root / "m.py").open("a") as file:
        file.write(RECONSTRUCTED)
    (root / "reco.py").write_text("# the job\n")
    return (
        f"{HEAD}{SAMPLE.replace(', 2 GeV', '')}"
        "reconstruction: {use: reco.py, input_option: inputFiles, geometry_option: compactFile}\n"
        "measurements:\n  seen: {use: 'm.py:Seen', with: {events: g}}\n"
        "parameters: {cut: {sets: reconstruction.Digi.Cut}}\nscan: {cut: [1, 2]}\n"
    )


def commands(root: Path, fixture: str = "") -> dict[str, Any]:
    text = (root / "runs" / "a" / "results.json").read_text()
    if fixture and os.environ.get("K4OPT_STUDIO_FIXTURES"):
        (FIXTURES / fixture).write_text(text.replace(str(root), "/space"))
    found: dict[str, Any] = json.loads(text)["commands"]
    return found


def runs(found: dict[str, Any]) -> dict[str, Any]:
    [study] = found["runs"].values()
    held: dict[str, Any] = study
    return held


def test_a_scan_names_only_files_in_the_folder_or_in_cvmfs(root: Path, run: Run) -> None:
    run(SCAN)
    found = commands(root)
    assert found["folders"] == [
        {"setup": SETUP, "detector": ["compact/common", "compact/det_v1"], "job": None}
    ]
    for argv in found["commands"]:
        assert argv[0] == "ddsim"
        assert "--compactFile=geometry/compact/det_v1/det_v1.xml" in argv
        assert "--outputFile=simulation.edm4hep.root" in argv
        assert not any("/tmp" in each or "=/" in each or each[0] == "/" for each in argv)
    assert sum(1 for argv in found["commands"] if "--random.seed=880130837" in argv) == 1
    first = runs(found)["1"]
    assert set(first) == {"g_1", "g_2"}  # each sample point
    changed = first["g_1"]["files"][TRACKER]
    text = found["files"][changed["text"]]
    assert hashlib.sha256(text.encode()).hexdigest() == changed["text"]
    assert 'value="390*mm"' in text or "390*mm" in text
    assert changed["values"] == [
        {"name": "InnerTracker_Barrel_radius_1", "old": "400*mm", "new": "390*mm"}
    ]
    # a candidate that reused a simulation runs it again from the same command
    [step] = runs(found)["2"]["g_1"]["steps"]
    assert step["reused"]["trial"] == 1 and step["command"] == first["g_1"]["steps"][0]["command"]


def test_a_reconstruction_reads_the_study_s_own_file_by_its_name(
    root: Path, run: Run, reconstructing: str
) -> None:
    run(reconstructing)
    found = commands(root, "run-again.json")
    entry = runs(found)["1"]["g"]
    simulate, reconstruct = (found["commands"][step["command"]] for step in entry["steps"])
    assert reconstruct[:3] == ["k4run", "reco.py", "k4opt.opts.py"]
    assert "--inputFiles" in reconstruct and "simulation.edm4hep.root" in reconstruct
    assert simulate[0] == "ddsim" and "/tmp" not in json.dumps(found["commands"])
    own = hashlib.sha256((root / "reco.py").read_bytes()).hexdigest()
    assert entry["files"]["reco.py"] == {"text": None, "sha256": own, "check": "own"}
    options = found["files"][entry["files"]["k4opt.opts.py"]["text"]]
    assert "DUMPFILE = 'joboptions.txt'" in options and str(root) not in options


def test_a_file_that_changed_since_the_run_is_refused(
    root: Path, run: Run, reconstructing: str
) -> None:
    run(reconstructing)
    study = root / "runs" / "a"
    [options] = (study / "candidates" / "000001").glob(
        "samples/g/reconstruction/attempts/*/k4opt.opts.py"
    )
    options.write_text(options.read_text() + "# changed\n")
    write_export(study)
    found = runs(commands(root))
    assert found["1"]["g"] == {"none": "changed"}
    assert "steps" in found["2"]["g"]
    (root / "reco.py").write_text("# changed\n")
    write_export(study)
    assert runs(commands(root))["2"]["g"] == {"none": "changed"}


def test_publish_puts_the_commands_and_the_changed_files_beside_the_snapshot(
    root: Path, run: Run, tmp_path: Path
) -> None:
    run(SCAN + "title: A scan\ndescription: What it asks.\n")
    to = tmp_path / "publication"
    code, _, err = command("publish", root / "runs" / "a", "--to", to)
    assert code == 0, err
    [entry] = json.loads((to / "catalog.json").read_text())["studies"]
    held = to / "studies" / entry["id"] / "commands" / f"{entry['commands'][:16]}.json"
    data = held.read_bytes()
    assert hashlib.sha256(data).hexdigest() == entry["commands"]
    published = json.loads(data)
    assert published["format"] == "k4opt.commands/1"
    assert published["snapshot"] == entry["snapshot"]["sha256"]
    sha256 = runs(published)["1"]["g_1"]["files"][TRACKER]["text"]
    assert hashlib.sha256(published["files"][sha256].encode()).hexdigest() == sha256
    snapshot = (
        to / "studies" / entry["id"] / "snapshots" / f"{entry['snapshot']['sha256'][:16]}.json"
    )
    assert "commands" not in json.loads(snapshot.read_text())


def test_commands_too_large_lose_the_changed_files_first_then_all(
    root: Path, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    run(SCAN)
    study = root / "runs" / "a"
    whole = commands(root)
    texts = sum(len(text.encode()) for text in whole["files"].values())
    told: list[str] = []
    monkeypatch.setattr(export, "MOST_COMMAND_BYTES", len(json.dumps(whole)) - texts + 2**10)
    write_export(study, told.append)
    found = commands(root)
    assert found["files"] == {}
    changed = runs(found)["1"]["g_1"]["files"][TRACKER]
    assert changed["text"] is None and changed["check"] == "left_out"
    assert changed["values"] == runs(whole)["1"]["g_1"]["files"][TRACKER]["values"]
    assert found["commands"] == whole["commands"]
    [said] = told
    assert "changed files are left out" in said and "values are named" in said
    told.clear()
    monkeypatch.setattr(export, "MOST_COMMAND_BYTES", 100)
    write_export(study, told.append)
    assert commands(root) is None
    [said] = told
    assert "commands to run a candidate again are left out" in said


def test_a_record_not_as_k4opt_writes_it_marks_only_its_sample(root: Path, run: Run) -> None:
    run(SCAN)
    study = root / "runs" / "a"
    [summary] = (study / "candidates" / "000001").glob("**/summary.json")
    data = json.loads(summary.read_text())
    data["samples"]["g_2"]["stages"]["simulation"]["argv"] = 5
    summary.write_text(json.dumps(data))
    write_export(study)
    found = runs(commands(root))
    assert found["1"]["g_2"] == {"none": "record"}
    assert "steps" in found["1"]["g_1"] and "steps" in found["2"]["g_1"]


def test_results_written_at_once_hold_no_commands(root: Path, run: Run) -> None:
    run(SCAN)
    study = root / "runs" / "a"
    write_export(study, effects=False, commands=False)
    assert commands(root) is None
