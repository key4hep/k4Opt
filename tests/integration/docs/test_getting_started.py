"""The getting-started pages as a reader follows them, with the real ddsim (needs the stack).

Skipped without ``$K4GEO``, ``ddsim`` or ``podio``. In a copy of the example workspace, with a few
photons instead of the documented numbers: the quickstart study, read back as the pages show it,
and the evaluator of the guide "Write a performance metric" on one candidate. About five minutes,
mostly ddsim start-up.
"""

from __future__ import annotations

import csv
import importlib.util
import io
import os
import shutil
from pathlib import Path
from typing import Any

import pytest

from k4opt.cli import main
from tests.support.geometry import CLD_COMPACT
from tests.support.workspaces import copy_workspace, edit

pytestmark = pytest.mark.integration

EVENTS = 4


@pytest.fixture(scope="module")
def workspace(tmp_path_factory: pytest.TempPathFactory) -> Path:
    k4geo = os.environ.get("K4GEO")
    if not k4geo or not (Path(k4geo) / CLD_COMPACT).is_file():
        pytest.skip("$K4GEO with the CLD geometry is required")
    if shutil.which("ddsim") is None or importlib.util.find_spec("podio") is None:
        pytest.skip("ddsim and podio from the Key4hep stack are required")
    root = copy_workspace(tmp_path_factory.mktemp("docs") / "workspace")

    def few(study: dict[str, Any]) -> None:
        study["events"] = {"gamma_10gev": EVENTS}

    for name in ("quickstart.yaml", "hottest-cell-check.yaml"):
        edit(root / "studies" / name, few)
    return root


def run(*arguments: str | Path) -> str:
    out, err = io.StringIO(), io.StringIO()
    status = main([str(a) for a in arguments], stdout=out, stderr=err)
    assert status == 0, err.getvalue()
    return out.getvalue()


def test_the_quickstart_runs_and_reads_back(workspace: Path, tmp_path: Path) -> None:
    study = workspace / "studies" / "quickstart.yaml"
    said = [" ".join(line.split()) for line in run("explain", study).splitlines()]
    assert "ECAL cell size 5.1 · 20 mm → geometry ECal_cell_size" in said
    assert "search ECAL cell size (grid of 2 points)" in said
    run("optimize", study, "--workers", "2", "--output", tmp_path / "quickstart")

    shown = run("study", "show", tmp_path / "quickstart")
    assert "trials:     2: 2 valid (2 feasible, 0 infeasible)" in shown
    assert "pareto:" in shown
    assert "ecal_cell_size = 5.1 mm" in run("study", "trial", tmp_path / "quickstart", "0")

    csv_file = tmp_path / "q.csv"
    run("study", "export", tmp_path / "quickstart", "--format", "csv", "--output", csv_file)
    with csv_file.open() as exported:
        rows = list(csv.DictReader(exported))
    assert [row["status"] for row in rows] == ["valid", "valid"]


def test_the_evaluator_of_the_guide_measures_one_candidate(workspace: Path, tmp_path: Path) -> None:
    study = workspace / "studies" / "hottest-cell-check.yaml"
    shown = run("evaluate", study, "--param", "ecal_cell_size=20", "--output", tmp_path / "one")
    assert "calo.hottest_cell 1 on gamma_10gev: valid" in shown
    assert "ecal_barrel.hottest_cell_fraction" in shown
