"""The nested example with the real ddsim and k4run (needs the Key4hep stack and Optuna): for each
ECAL cell size Optuna proposes, a grid of Pandora's ECAL hit thresholds, whose best trial is
reconstructed again on new events.

Skipped without ``$K4GEO``, ``$CLDCONFIG``, ``ddsim``, ``k4run``, ``podio`` or Optuna. Two cell
sizes, each with a grid of three thresholds, on a few 50 GeV neutral pions: the first run killed
during its grid, then resumed, then a second cell size after another resume, in a copy of the
example workspace; about five minutes, mostly ddsim and k4run.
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
from k4opt.optimization import _tree as tree
from k4opt.optimization import load_results
from k4opt.problem.statistics import stage_seed
from tests.support.geometry import CLD_COMPACT
from tests.support.workspaces import copy_workspace, edit

pytestmark = pytest.mark.integration

EVENTS = 6
THRESHOLDS = [0.1, 0.5, 2.0]
TUNING = len(THRESHOLDS)
SEED = (
    42  # the study's evaluation seed, from which the simulation's and the reconstruction's derive
)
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

    def tuning(study: dict[str, Any]) -> None:  # a smaller grid, every point of it
        assert study["seed"] == SEED
        study["events"] = {"pi0_50gev": EVENTS}  # the study's: the problem holds none
        study["optimization"]["inner"]["parameters"]["ecal_mip_threshold"] = {"values": THRESHOLDS}
        assert study["optimization"]["inner"]["strategy"] == {"name": "grid"}
        assert "trials" not in study["optimization"]["inner"]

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
    study: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "nested"
    settle, ended = tree.settle, []

    def killed(opened: Any, *args: Any) -> Any:  # Ctrl-C as the grid's second trial ended
        if opened.scope.level == 1:
            ended.append(1)
            if len(ended) == 2:
                raise KeyboardInterrupt
        return settle(opened, *args)

    with monkeypatch.context() as patched:
        patched.setattr(tree, "settle", killed)
        out, err = io.StringIO(), io.StringIO()
        command = ["optimize", str(study), "--output", str(output), "--trials", "1"]
        # one worker: the kill comes as a record was published, with nothing else under way (an
        # interrupted grid point is not tried again, so the inner study would select among fewer)
        assert main([*command, "--workers", "1"], stdout=out, stderr=err) == 1
    first = out.getvalue()
    said = [" ".join(line.split()) for line in first.splitlines()]
    assert said[said.index("Search") + 1 : said.index("Search") + 3] == [
        "for each ECAL cell size (1 trial of optuna, seed 42)",
        f"├── optimize Pandora ECAL hit threshold (grid of {TUNING} points)",
    ], first
    assert any(line.startswith("Pandora ECAL hit threshold 0.1 · 0.5 · 2 →") for line in said)
    assert f"simulation 2× ({2 * EVENTS} events) · reconstruction 4× · pi0 4× · readout 1×" in said
    assert "--resume" in err.getvalue()
    # the grid goes on from where it was, within the same inner study
    resumed = optimize(study, output, "--trials", "1", "--resume", "--workers", "4")
    assert "\nSearch\n" not in resumed, resumed
    optimize(study, output, "--trials", "2", "--resume", "--workers", "4")
    results = load_results(output)
    assert len(results.trials) == 2
    top = json.loads((output / "study.json").read_text())
    assert top["strategy"]["name"] == "optuna"
    assert top["optimization"]["inner"]["strategy"] == {"name": "grid", "inherited": False}
    for trial in results.trials:
        inner, selected = trial.inner, trial.selected
        assert inner is not None and selected is not None, trial.message
        assert len(inner.trials) == TUNING and inner.exhausted
        assert [t.candidate["ecal_mip_threshold"] for t in inner.trials] == THRESHOLDS
        assert inner.document["strategy"]["points"] == TUNING
        assert inner.scope.fixed == {"ecal_cell_size": trial.candidate["ecal_cell_size"]}
        assert selected["values"] == {"ecal_mip_threshold": trial.candidate["ecal_mip_threshold"]}
        # the trial's record: the best threshold, reconstructed on new events
        summary = record(output, trial.number)
        stages = summary["samples"]["pi0_50gev"]["stages"]
        simulated, reconstructed = stages["simulation"], stages["reconstruction"]
        # judged by the study's own objectives, on new events
        judged = [o["metric"] for o in summary["criteria"]["objectives"]]
        assert (judged, summary["replicate"]) == (["pi0.resolved", "ecal_barrel.channels"], 1)
        pi0 = results.study.problem.samples["pi0_50gev"]
        assert simulated["definition"]["seed"] == stage_seed(SEED, pi0, "simulation", 1)
        # new random numbers of the reconstruction too
        assert reconstructed["definition"]["seed"] == stage_seed(SEED, pi0, "reconstruction", 1)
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
            seeds = [
                stages[stage]["definition"]["seed"] for stage in ("simulation", "reconstruction")
            ]
            assert seeds == [
                stage_seed(SEED, pi0, stage) for stage in ("simulation", "reconstruction")
            ]
            made.append("reused" not in stages["simulation"])
            assert "reused" not in stages["reconstruction"]
        assert sum(made) == 1, made
