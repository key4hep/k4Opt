"""``k4opt run`` on the CLD detector with the real ddsim and k4run (needs the Key4hep stack): the
study of a new workspace, and those of ``examples/workspace`` with a few events each. Skipped
without ``$K4GEO``, ``ddsim``, ``k4run`` or ``podio``. About ten minutes, mostly the programs
starting. Verify by hand with::

    source setup.sh && pytest tests/integration/run -m integration -s
"""

from __future__ import annotations

import csv
import io
import json
import os
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from k4opt.cli import main
from tests.support.geometry import CLD_COMPACT
from tests.support.workspaces import copy_workspace, edit, needs_cld

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def workspace(tmp_path_factory: pytest.TempPathFactory) -> Path:
    needs_cld("ddsim", "k4run")
    return copy_workspace(tmp_path_factory.mktemp("cld") / "workspace")


def few(workspace: Path, name: str, events: int, scan: dict[str, Any] | None = None) -> Path:
    """The example study ``name`` with ``events`` events, and the values of ``scan``."""
    changed = {"events_per_point": events} | ({"scan": scan} if scan else {})
    return edit(workspace / "studies" / f"{name}.yaml", lambda study: study.update(changed))


def run(study: Path, *options: str) -> tuple[Path, list[dict[str, Any]]]:
    """Where the results of ``study`` are, and what is known of each candidate, in order."""
    out, err = io.StringIO(), io.StringIO()
    status = main(["run", str(study), "--json", *options], stdout=out, stderr=err)
    assert status == 0, out.getvalue() + err.getvalue()
    said = json.loads(out.getvalue())
    return Path(said["output"]), said["candidates"]


def metric(line: dict[str, Any], measurement: str, name: str) -> list[float]:
    return [
        value["value"]
        for each in line["measured"].values()
        if each["measurement"] == measurement
        for value in each["metrics"][name]["values"]
    ]


def simulated(output: Path, line: dict[str, Any], sample: str) -> Path:
    return output / str(line["events"][f"{sample}/simulation"])


@pytest.fixture(scope="module")
def cells(workspace: Path) -> tuple[Path, list[dict[str, Any]]]:
    """The study of the cell size, on 4 photons."""
    study = few(workspace, "cell_size", 4, {"cell_size": ["5.1 mm", "20 mm"]})
    return run(study, "--workers", "2")


def test_each_candidate_is_simulated_in_its_own_detector_with_the_same_photons(
    cells: tuple[Path, list[dict[str, Any]]],
) -> None:
    from k4opt.evaluation.edm4hep import read_events

    output, lines = cells
    photons, cell_counts = [], []
    for line in lines:
        assert line["outcome"] == "complete"
        file = simulated(output, line, "photons")
        reads = {
            "particles": ("MCParticles", "MCParticle"),
            "hits": ("ECalBarrelCollection", "SimCalorimeterHit"),
        }
        first, counts = [], []
        for event in read_events(file, reads):
            momentum = event.particles[0].getMomentum()
            first.append([momentum.x, momentum.z])
            counts.append(len(event.hits))
        photons.append(first)
        cell_counts.append(counts)
        # what the class made of these events, seen from outside
        assert min(counts) <= metric(line, "shower", "cells_hit")[0] <= max(counts)
    assert photons[0] == photons[1]
    assert np.mean(cell_counts[0]) > np.mean(cell_counts[1])
    keys = [next(iter(line["measured"].values()))["key"] for line in lines]
    assert {part for part in keys[0] if keys[0][part] != keys[1][part]} == {"detector"}
    installed = Path(os.environ["K4GEO"]) / CLD_COMPACT
    assert installed.is_file() and not installed.is_relative_to(output)


def test_the_same_command_repeats_nothing(
    workspace: Path, cells: tuple[Path, list[dict[str, Any]]]
) -> None:
    output, lines = cells
    before = {path: path.stat().st_mtime_ns for path in output.rglob("events.edm4hep.root")}
    assert len(before) == 2
    _, again = run(workspace / "studies" / "cell_size.yaml", "--workers", "2")
    assert again == lines
    assert before == {p: p.stat().st_mtime_ns for p in output.rglob("events.edm4hep.root")}


def test_a_search_proposes_detectors_and_judges_them(workspace: Path) -> None:
    study = few(workspace, "fewest_channels", 4)
    limit = [{"metric": "shower.direction_error", "max": "100 mrad"}]
    edit(study, lambda s: s["optimize"].update(trials=3, constraints=limit))
    output, lines = run(study, "--workers", "3")
    assert [line["outcome"] for line in lines] == ["complete"] * 3
    channels = [line["objectives"][0]["value"] for line in lines]
    sizes = [float(line["values"]["cell_size"].removesuffix(" mm")) for line in lines]
    assert len(set(sizes)) == 3
    assert np.multiply(channels, np.square(sizes)) == pytest.approx([40 * 5.971e7] * 3, rel=1e-3)
    assert len((output / "proposals.jsonl").read_text().splitlines()) == 3


def test_a_resolution_is_fitted_over_energies(workspace: Path) -> None:
    study = few(workspace, "energy_resolution", 100)
    edit(study, lambda s: s["samples"]["photons"].update(energy=["1 GeV", "2 GeV", "5 GeV"]))
    _, (line,) = run(study, "--workers", "3")
    assert len(metric(line, "resolution", "resolution")) == 3
    (stochastic,) = metric(line, "resolution", "stochastic_term")
    assert 5 < stochastic < 40  # in % sqrt(GeV): that of a silicon-tungsten calorimeter


@pytest.fixture(scope="module")
def pions(workspace: Path) -> tuple[Path, list[dict[str, Any]]]:
    scan = {"cell_size": ["5.1 mm"], "mip_threshold": [0.5, 4]}
    return run(few(workspace, "pion_separation", 5, scan), "--workers", "2")


def test_a_threshold_of_the_reconstruction_is_varied_on_one_simulation(
    pions: tuple[Path, list[dict[str, Any]]],
) -> None:
    _, lines = pions
    assert [line["outcome"] for line in lines] == ["complete", "complete"]
    assert len({line["events"].get("pions/simulation") for line in lines} - {None}) == 1
    assert len({line["events"]["pions/reconstruction"] for line in lines}) == 2


def test_events_that_exist_already_are_reconstructed_as_those_made_here(
    workspace: Path, pions: tuple[Path, list[dict[str, Any]]], tmp_path: Path
) -> None:
    output, lines = pions
    study = workspace / "studies" / "existing.yaml"
    study.write_text((workspace / "studies" / "pion_separation.yaml").read_text())
    file = str(simulated(output, lines[0], "pions"))
    edit(study, lambda s: s["samples"].update(pions={"simulated": file}))
    edit(study, lambda s: s["scan"].pop("cell_size"))
    _, again = run(study, "--workers", "2", "--output", str(tmp_path / "existing"))
    assert [line["outcome"] for line in again] == ["complete", "complete"]
    for line in again:
        assert len(metric(line, "separation", "resolved")) == 1


def test_the_study_of_a_new_workspace_runs(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["init", "my study"], stdout=io.StringIO(), stderr=io.StringIO()) == 0
    monkeypatch.chdir("my study")
    study = edit(Path("studies/example.yaml"), lambda s: s.update(events_per_point=4))
    run(study, "--workers", "2")
    with Path("runs/example/results.csv").open() as table:
        rows = list(csv.DictReader(table))
    assert [row["cell_size [mm]"] for row in rows] == ["5.1", "5.1", "20", "20"]
    assert all(float(row["value"]) > 0 for row in rows)
