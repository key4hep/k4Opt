"""The getting-started pages as a reader follows them, with the real ddsim (needs the stack).

Skipped without ``$K4GEO``, ``ddsim`` or ``podio``. In a copy of the example workspace, with a few
photons instead of the documented numbers: the quickstart study, read back as the pages show it,
the study of a new workspace (``k4opt init``), and the evaluator of the guide "Write a performance
metric" on one candidate. About five minutes, mostly ddsim start-up.
"""

from __future__ import annotations

import csv
import importlib.util
import io
import json
import os
import shutil
from pathlib import Path
from typing import Any

import pytest

from k4opt.cli import main
from k4opt.execution import _kerberos
from tests.support.geometry import CLD_COMPACT
from tests.support.workspaces import copy_workspace, edit

pytestmark = pytest.mark.integration

EVENTS = 4


def few(study: dict[str, Any]) -> None:
    study["events"] = {"gamma_10gev": EVENTS}


@pytest.fixture(scope="module")
def workspace(tmp_path_factory: pytest.TempPathFactory) -> Path:
    k4geo = os.environ.get("K4GEO")
    if not k4geo or not (Path(k4geo) / CLD_COMPACT).is_file():
        pytest.skip("$K4GEO with the CLD geometry is required")
    if shutil.which("ddsim") is None or importlib.util.find_spec("podio") is None:
        pytest.skip("ddsim and podio from the Key4hep stack are required")
    root = copy_workspace(tmp_path_factory.mktemp("docs") / "workspace")
    for name in ("quickstart.yaml", "hottest-cell-check.yaml"):
        edit(root / "studies" / name, few)
    return root


def run(*arguments: str | Path) -> str:
    out, err = io.StringIO(), io.StringIO()
    status = main([str(a) for a in arguments], stdout=out, stderr=err)
    assert status == 0, err.getvalue()
    return out.getvalue()


def export(study: Path, csv_file: Path) -> list[dict[str, str]]:
    run("study", "export", study, "--format", "csv", "--output", csv_file)
    with csv_file.open() as exported:
        return list(csv.DictReader(exported))


@pytest.fixture(scope="module")
def quickstart(workspace: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The study directory of the quickstart, run once for the tests that read or reuse it."""
    output = tmp_path_factory.mktemp("runs") / "quickstart"
    study = workspace / "studies" / "quickstart.yaml"
    with pytest.MonkeyPatch.context() as patch:
        # as tests/conftest.py has it for each test, which a fixture of the module runs before
        patch.setattr(_kerberos, "keep", lambda args, err: None)
        run("optimize", study, "--workers", "2", "--output", output)
    return output


def test_the_quickstart_runs_and_reads_back(
    workspace: Path, quickstart: Path, tmp_path: Path
) -> None:
    study = workspace / "studies" / "quickstart.yaml"
    said = [" ".join(line.split()) for line in run("explain", study).splitlines()]
    assert "ECAL cell size 5.1 · 20 mm → geometry ECal_cell_size" in said
    assert "search ECAL cell size (grid of 2 points)" in said

    shown = run("study", "show", quickstart)
    assert "trials:     2: 2 valid (2 feasible, 0 infeasible)" in shown
    assert "pareto:" in shown
    assert "ecal_cell_size = 5.1 mm" in run("study", "trial", quickstart, "0")
    rows = export(quickstart, tmp_path / "q.csv")
    assert [row["status"] for row in rows] == ["valid", "valid"]


def test_the_study_of_a_new_workspace_runs(
    quickstart: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The commands ``k4opt init`` prints, in the workspace it makes. The simulations are the
    quickstart's, reused: ddsim does not run again."""
    monkeypatch.chdir(tmp_path)
    run("init", "my study")
    monkeypatch.chdir("my study")
    edit(Path("studies/example.yaml"), few)
    assert "grid of 2 points" in run("explain", "studies/example.yaml")
    study = ("optimize", "studies/example.yaml", "--workers", "2", "--output", "runs/example")
    run(*study, "--reuse", quickstart)
    assert "2 valid (2 feasible, 0 infeasible)" in run("study", "show", "runs/example")

    summaries = sorted(Path("runs/example").glob("trial-*/summary.json"))
    assert len(summaries) == 2
    for summary in summaries:
        stages = json.loads(summary.read_text())["samples"]["gamma_10gev"]["stages"]
        assert "reused" in stages["simulation"], stages["simulation"].get("not_reused")

    rows = export(Path("runs/example"), tmp_path / "new.csv")
    assert [row["status"] for row in rows] == ["valid", "valid"]
    for metric in ("direction_error", "cells_hit"):
        (column,) = [key for key in rows[0] if key.endswith(f"simulation/{metric}")]
        assert all(float(row[column]) > 0 for row in rows)


def test_the_evaluator_of_the_guide_measures_one_candidate(workspace: Path, tmp_path: Path) -> None:
    study = workspace / "studies" / "hottest-cell-check.yaml"
    shown = run("evaluate", study, "--param", "ecal_cell_size=20", "--output", tmp_path / "one")
    assert "calo.hottest_cell 1 on gamma_10gev: valid" in shown
    assert "ecal_barrel.hottest_cell_fraction" in shown
