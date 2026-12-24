"""``k4opt optimize`` on the CLD example with the real ddsim (needs the Key4hep stack and Optuna).

Skipped without ``$K4GEO``, ``ddsim``, ``podio`` or Optuna. Runs the example study
(``studies/cld-ecal-granularity.yaml``, in a copy of the example workspace) for two candidates of
a few events each, then resumes it for one more; for one, interrupted once it is simulated; then
for four candidates two at a time, resumed with one job; and a grid and a compass search of its
problem; about seven minutes, mostly ddsim start-up.
Verify by hand with::

    source setup.sh && pytest tests/integration/optimization -m integration -s
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import shutil
from pathlib import Path
from typing import Any

import pytest

from k4opt.cli import main
from k4opt.problem import load_problem
from k4opt.record import CheckedRecord
from tests.support.geometry import CLD_COMPACT
from tests.support.workspaces import copy_workspace, edit

pytestmark = pytest.mark.integration

EVENTS = 4


@pytest.fixture(scope="module")
def workspace(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A copy of the example workspace whose granularity study evaluates a few photons."""
    k4geo = os.environ.get("K4GEO")
    if not k4geo or not (Path(k4geo) / CLD_COMPACT).is_file():
        pytest.skip("$K4GEO with the CLD geometry is required")
    if shutil.which("ddsim") is None or importlib.util.find_spec("podio") is None:
        pytest.skip("ddsim and podio from the Key4hep stack are required")
    root = copy_workspace(tmp_path_factory.mktemp("cld") / "workspace")

    def few(study: dict[str, Any]) -> None:
        study["events"] = {"gamma_10gev": EVENTS}  # the study's: the problem holds none

    edit(root / "studies" / "cld-ecal-granularity.yaml", few)
    return root


@pytest.fixture
def problem(workspace: Path) -> Path:
    return workspace / "problems" / "cld-ecal-granularity.yaml"


@pytest.fixture
def study(workspace: Path) -> Path:
    return workspace / "studies" / "cld-ecal-granularity.yaml"


def study_of(workspace: Path, name: str, text: str) -> Path:
    """A study of the granularity problem in ``workspace``, of its cell size in [2.5, 20] mm
    (unless ``text`` says otherwise), its two objectives and what ``text`` adds to its
    ``optimization`` (indented by two)."""
    path = workspace / "studies" / f"{name}.yaml"
    path.write_text(
        "schema_version: k4opt.study/v1alpha1\n"
        "title: ECAL cells\ndescription: For a test.\ntopics: [tests]\n"
        "problem: problems/cld-ecal-granularity.yaml\n"
        f"seed: 42\nevents: {{gamma_10gev: {EVENTS}}}\n"
        "optimization:\n"
        f"{text}"
        "  objectives:\n"
        "    - {stage: simulation, metric: ecal_barrel.angular_residual, direction: minimize}\n"
        "    - {stage: simulation, metric: ecal_barrel.fired_cells, direction: minimize}\n",
        encoding="utf-8",
    )
    return path


def optimize(study: Path, output: Path, *argv: str) -> str:
    out, err = io.StringIO(), io.StringIO()
    code = main(["optimize", str(study), "--output", str(output), *argv], stdout=out, stderr=err)
    assert code == 0, out.getvalue() + err.getvalue()
    return out.getvalue()


def test_a_study_interrupted_after_its_simulation_does_not_simulate_again(
    problem: Path, study: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.execution import _session

    pytest.importorskip("optuna")
    output = tmp_path / "study"

    def stopped(*args: Any) -> None:  # every task ended, and the record is not written yet
        raise KeyboardInterrupt

    def simulated() -> int:
        return len(list(output.glob("trial-000000/samples/*/simulation/attempts/*.claim")))

    with monkeypatch.context() as patched:
        patched.setattr(_session, "publish", stopped)
        command = ["optimize", str(study), "--output", str(output), "--trials", "1"]
        out, err = io.StringIO(), io.StringIO()
        assert main(command, stdout=out, stderr=err) == 1
    assert "--resume" in err.getvalue() and simulated() == 1
    optimize(study, output, "--trials", "1", "--resume")
    assert simulated() == 1
    summary = json.loads((output / "trial-000000" / "summary.json").read_text())
    CheckedRecord.from_summary(load_problem(problem), summary)
    stage = summary["samples"]["gamma_10gev"]["stages"]["simulation"]
    assert summary["status"] == "valid" and stage["events_read"] == EVENTS
    assert stage["reused"]["attempt"] and stage["reused"]["run_dir"] == "."
    assert stage["reused"]["observed"]["complete"] is True  # another study could reuse it too


def test_a_study_of_the_example_runs_resumes_and_keeps_its_records(
    problem: Path, study: Path, tmp_path: Path
) -> None:
    from k4opt.optimization import load_results
    from k4opt.optimization._ledger import read_ledger
    from k4opt.optimization._study import strategy_digest

    pytest.importorskip("optuna")
    output = tmp_path / "study"
    first = optimize(study, output, "--trials", "2")
    assert "trials:   2: 2 valid" in first
    resumed = optimize(study, output, "--trials", "3", "--resume")  # one more, three in all
    assert resumed.startswith("trial 2:") and "trials:   3: 3 valid" in resumed

    document = json.loads((output / "study.json").read_text())
    entries = read_ledger(output, document["id"], strategy_digest(document["strategy"])).entries
    read = load_results(output)
    spec = load_problem(problem)
    sizes = []
    for entry, trial in zip(entries, read.trials, strict=True):
        summary = json.loads((output / f"trial-{entry.number:06d}" / "summary.json").read_text())
        simulated = summary["samples"]["gamma_10gev"]["stages"]["simulation"]
        assert summary["status"] == "valid" and simulated["events_read"] == EVENTS
        assert entry.ending is not None and entry.ending.record["id"] == summary["id"]
        assessment = CheckedRecord.from_summary(spec, summary).assessment
        assert list(trial.objectives.values()) == [m.value for m in assessment.objectives or ()]
        (size,) = entry.values.values()
        assert 2.5 <= size <= 20.0
        assert summary["geometry"]["changes"][0]["new_value"] == f"{size!r}*mm"
        sizes.append(size)
    assert len(set(sizes)) == 3  # the resumed session proposed a new candidate

    # read back as it is, with the units, uncertainties and times its records hold
    shown, exported = io.StringIO(), io.StringIO()
    assert main(["study", "show", str(output)], stdout=shown, stderr=io.StringIO()) == 0
    assert "trials:     3: 3 valid" in shown.getvalue()
    assert (
        "gamma_10gev/calo.photon/simulation/ecal_barrel.angular_residual  minimize  (mrad)"
        in shown.getvalue()
    )
    command = ["study", "export", str(output), "--format", "json"]
    assert main(command, stdout=exported, stderr=io.StringIO()) == 0
    for entry in json.loads(exported.getvalue())["trials"]:
        record = output / f"trial-{entry['number']:06d}" / "summary.json"
        summary = json.loads(record.read_text())
        assert entry["record"]["sha256"] == hashlib.sha256(record.read_bytes()).hexdigest()
        assert entry["assessment"] == summary["assessment"]
        sample = summary["samples"]["gamma_10gev"]
        tasks = entry["tasks"]
        assert (
            tasks["gamma_10gev/simulation"]["elapsed_seconds"]
            == sample["stages"]["simulation"]["elapsed_seconds"]
        )
        # every measurement of the evaluation, as its record holds it
        measured = sample["evaluations"]["calo.photon"]["measurements"]
        assert tasks["gamma_10gev/calo.photon"]["measurements"] == measured
    assert [m["uncertainty"] is not None for m in entry["assessment"]["objectives"]] == [True, True]


def test_a_grid_scans_the_cell_size_in_order_without_optuna(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    monkeypatch.setitem(sys.modules, "optuna", None)  # importing it fails
    output = tmp_path / "grid"
    grid = study_of(
        workspace,
        "test-grid",
        "  parameters:\n    ecal_cell_size: {values: [5, 10]}\n  strategy: {name: grid}\n",
    )
    first = optimize(grid, output, "--trials", "1")
    said = [" ".join(line.split()) for line in first.splitlines()]
    assert any(line.startswith("ECAL cell size 5 · 10 mm →") for line in said), first
    assert "search ECAL cell size (1 of a grid of 2 points)" in said, first  # --trials 1
    assert "trials:   1: 1 valid" in first
    resumed = optimize(grid, output, "--trials", "4", "--resume")  # one point is left
    assert resumed.startswith("trial 1:") and "trials:   2: 2 valid" in resumed
    assert "strategy: exhausted" in resumed
    for number, size in ((0, 5), (1, 10)):  # as the values say them
        summary = json.loads((output / f"trial-{number:06d}" / "summary.json").read_text())
        assert summary["candidate"] == {"ecal_cell_size": size}
        assert summary["geometry"]["changes"][0]["new_value"] == f"{size!r}*mm"
    shown = io.StringIO()
    assert main(["study", "show", str(output)], stdout=shown, stderr=io.StringIO()) == 0
    assert "strategy:   grid of 2 points, exhausted" in shown.getvalue()


def test_the_documented_compass_search_runs_on_cld_resumes_and_reads_back_without_it(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess
    import sys

    monkeypatch.setitem(sys.modules, "optuna", None)  # a strategy of one's own needs no Optuna
    root = copy_workspace(tmp_path / "workspace")  # its strategies are removed once it ran
    shutil.copy(workspace / "problems" / "cld-ecal-granularity.yaml", root / "problems")
    compass = study_of(
        root,
        "test-compass",
        "  parameters:\n    ecal_cell_size: {range: [2.5, 20.0]}\n"
        "  strategy:\n    implementation: strategies/compass.py:CompassSearch\n"
        "    settings: !include strategies/compass.yaml\n",
    )
    output = tmp_path / "compass"
    first = optimize(compass, output, "--trials", "3", "--workers", "2")
    assert "trials:   3: 3 valid" in first
    resumed = optimize(compass, output, "--trials", "4", "--resume")
    assert resumed.startswith("trial 3:") and "trials:   4: 4 valid" in resumed
    sizes = [
        json.loads((output / f"trial-{n:06d}" / "summary.json").read_text())["candidate"]
        for n in range(4)
    ]
    # the middle of [2.5, 20], then its neighbors a quarter of the range away, then on
    assert [s["ecal_cell_size"] for s in sizes[:3]] == [11.25, 6.875, 15.625]
    shutil.rmtree(root)  # the strategy is nowhere any more: the study reads back without it
    shown = subprocess.run(
        [sys.executable, "-m", "k4opt", "study", "show", str(output)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert shown.returncode == 0, shown.stderr
    assert "CompassSearch, a strategy of its own" in shown.stdout


def test_a_study_runs_trials_at_once_and_resumes_with_another_number_of_workers(
    problem: Path, study: Path, tmp_path: Path
) -> None:
    pytest.importorskip("optuna")
    output = tmp_path / "study"
    first = optimize(study, output, "--trials", "4", "--workers", "2")
    assert "trials:   4: 4 valid" in first
    resumed = optimize(study, output, "--trials", "5", "--resume", "--workers", "1")
    assert resumed.startswith("trial 4:") and "trials:   5: 5 valid" in resumed
    spec = load_problem(problem)
    for number, workers in ((0, 2), (1, 2), (2, 2), (3, 2), (4, 1)):
        summary = json.loads((output / f"trial-{number:06d}" / "summary.json").read_text())
        assert summary["environment"]["observed"]["execution"] == {
            "backend": "process",
            "workers": workers,
        }
        assert summary["samples"]["gamma_10gev"]["stages"]["simulation"]["events_read"] == EVENTS
        CheckedRecord.from_summary(spec, summary)
    shown = io.StringIO()
    assert main(["study", "show", str(output)], stdout=shown, stderr=io.StringIO()) == 0
    assert "trials:     5: 5 valid" in shown.getvalue()
