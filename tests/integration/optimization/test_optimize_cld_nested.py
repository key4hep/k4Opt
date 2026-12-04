"""The nested example with the real ddsim and k4run (needs the Key4hep stack and Optuna): for each
ECAL cell size, a study of Pandora's ECAL hit threshold, whose best trial is reconstructed again on
new events.

Skipped without ``$K4GEO``, ``$CLDCONFIG``, ``ddsim``, ``k4run``, ``podio`` or Optuna. Two cell
sizes of three tuning trials each on a few 50 GeV neutral pions, the second after a resume, in a
copy of the example workspace; about five minutes, mostly ddsim and k4run.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
from pathlib import Path
from typing import Any

import pytest

from k4opt.cli import main
from k4opt.k4run import properties
from k4opt.optimization import load_results
from k4opt.problem.candidate import replicate_seed
from tests.support.geometry import CLD_COMPACT
from tests.support.workspaces import copy_workspace, edit, replace

pytestmark = pytest.mark.integration

EVENTS = 6
TUNING = 3
SEED = 42  # the simulation's, and the reconstruction's
PANDORA = "MyDDMarlinPandora_10ns.Parameters"
THRESHOLD = f"{PANDORA}[ECalMipThreshold]"


@pytest.fixture(scope="module")
def study(tmp_path_factory: pytest.TempPathFactory) -> Path:
    k4geo = os.environ.get("K4GEO")
    if not k4geo or not (Path(k4geo) / CLD_COMPACT).is_file() or not os.environ.get("CLDCONFIG"):
        pytest.skip("$K4GEO with the CLD geometry and $CLDCONFIG are required")
    if not all(shutil.which(p) for p in ("ddsim", "k4run")) or not importlib.util.find_spec(
        "podio"
    ):
        pytest.skip("ddsim, k4run and podio from the Key4hep stack are required")
    pytest.importorskip("optuna")
    root = copy_workspace(tmp_path_factory.mktemp("cld") / "workspace")
    replace(root / "samples" / "pi0.yaml", "events: 200", f"events: {EVENTS}")

    def tuning(study: dict[str, Any]) -> None:
        study["optimization"]["inner"]["trials"] = TUNING

    return edit(root / "studies" / "cld-pi0-nested.yaml", tuning)


def optimize(study: Path, output: Path, *argv: str) -> str:
    out, err = io.StringIO(), io.StringIO()
    command = ["optimize", str(study), "--output", str(output), *argv]
    code = main(command, stdout=out, stderr=err)
    assert code == 0, out.getvalue() + err.getvalue()
    return out.getvalue()


def record(study: Path, number: int) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((study / f"trial-{number:06d}" / "summary.json").read_text())
    return data


def test_each_cell_size_is_judged_at_its_best_threshold_on_new_events(
    study: Path, tmp_path: Path
) -> None:
    output = tmp_path / "nested"
    first = optimize(study, output, "--trials", "1", "--workers", "4")
    assert first.startswith("For each ECAL cell size (1 trial):"), first
    assert "simulation 2 · reconstruction 4 · pi0 4 · readout 1" in first, first
    resumed = optimize(study, output, "--trials", "2", "--resume", "--workers", "4")
    assert "For each" not in resumed, resumed
    results = load_results(output)
    assert len(results.trials) == 2
    for trial in results.trials:
        inner, selected = trial.inner, trial.selected
        assert inner is not None and selected is not None, trial.message
        assert len(inner.trials) == TUNING
        assert inner.scope.fixed == {"ecal_cell_size": trial.candidate["ecal_cell_size"]}
        assert selected["values"] == {"ecal_mip_threshold": trial.candidate["ecal_mip_threshold"]}
        # the trial's record: the best threshold, reconstructed on new events
        summary = record(output, trial.number)
        stages = summary["samples"]["pi0_50gev"]["stages"]
        simulated, reconstructed = stages["simulation"], stages["reconstruction"]
        # judged by the study's own objectives, on new events
        judged = [o["metric"] for o in summary["criteria"]["objectives"]]
        assert (judged, summary["replicate"]) == (["pi0.resolved", "ecal_barrel.channels"], 1)
        assert simulated["definition"]["seed"] == replicate_seed(SEED, 1)
        assert reconstructed["definition"]["seed"] == replicate_seed(SEED, 1)  # new random numbers
        assert simulated["events_read"] == reconstructed["events_read"] == EVENTS
        assert reconstructed["definition"][THRESHOLD] == trial.candidate["ecal_mip_threshold"]
        run = output / f"trial-{trial.number:06d}"
        resolved = properties((run / reconstructed["logs"]["joboptions"]).read_text())
        held = resolved[PANDORA]
        assert isinstance(held, dict)
        assert held["ECalMipThreshold"] == [repr(trial.candidate["ecal_mip_threshold"])]
        # the tuning: one simulation, on the problem's seed, a reconstruction for each threshold
        made = []
        for tuned in inner.trials:
            assert inner.directory is not None
            stages = record(inner.directory, tuned.number)["samples"]["pi0_50gev"]["stages"]
            assert stages["simulation"]["definition"]["seed"] == SEED
            assert stages["reconstruction"]["definition"]["seed"] == SEED
            made.append("reused" not in stages["simulation"])
            assert "reused" not in stages["reconstruction"]
        assert sum(made) == 1, made
