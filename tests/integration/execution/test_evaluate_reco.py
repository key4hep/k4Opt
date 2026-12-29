"""``k4opt evaluate`` of the reconstruction example: the real ddsim, then CLD's reconstruction
with k4run, on a modified CLD geometry (needs the Key4hep stack).

Skipped without ``$K4GEO``, ``$CLDCONFIG``, ``ddsim``, ``k4run`` and ``podio``. One candidate of a
few 50 GeV neutral pions in worker processes, then the same simulation supplied to reconstruct
again; a few minutes, mostly ddsim.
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
import yaml

from k4opt import event_files
from k4opt.cli import main
from k4opt.k4run import properties
from tests.support.geometry import CLD_COMPACT
from tests.support.studies import evaluation_study
from tests.support.workspaces import copy_workspace

pytestmark = pytest.mark.integration

EVENTS = 5


@pytest.fixture(scope="module")
def problem(tmp_path_factory: pytest.TempPathFactory) -> Path:
    k4geo = os.environ.get("K4GEO")
    if not k4geo or not (Path(k4geo) / CLD_COMPACT).is_file() or not os.environ.get("CLDCONFIG"):
        pytest.skip("$K4GEO with the CLD geometry and $CLDCONFIG are required")
    if not all(shutil.which(p) for p in ("ddsim", "k4run")) or not importlib.util.find_spec(
        "podio"
    ):
        pytest.skip("ddsim, k4run and podio from the Key4hep stack are required")
    root = copy_workspace(tmp_path_factory.mktemp("cld") / "workspace")
    return root / "problems" / "cld-ecal-pi0-reco.yaml"


def evaluate(
    problem: Path, output: Path, *extra: str, seed: int = 42
) -> tuple[str, dict[str, Any]]:
    """``k4opt evaluate`` of the 8 mm candidate of ``problem``, by a study (written beside it) of
    :data:`EVENTS` events from ``seed``."""
    out, err = io.StringIO(), io.StringIO()
    study = evaluation_study(problem, EVENTS, seed)
    argv = ["--param", "ecal_cell_size=8.0", "--output", str(output), *extra]
    code = main(["evaluate", str(study), *argv], stdout=out, stderr=err)
    assert code == 0, out.getvalue() + err.getvalue()
    return out.getvalue(), json.loads((output / "summary.json").read_text())


@pytest.fixture(scope="module")
def run(problem: Path, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    _, summary = evaluate(problem, tmp_path_factory.mktemp("runs") / "run", "--workers", "2")
    return summary


def test_the_candidate_is_reconstructed_on_its_own_geometry(run: dict[str, Any]) -> None:
    assert run["status"] == "valid"
    stage = run["samples"]["pi0_50gev"]["stages"]["reconstruction"]
    assert stage["status"] == "done" and stage["events_read"] == EVENTS
    root = Path(run["run_dir"])
    resolved = properties((root / stage["logs"]["joboptions"]).read_text())
    assert resolved["GeoSvc.detectors"] == [str(root / run["geometry"]["compact"])]
    assert "directory/CLDReconstruction.py" in stage["files"]
    k4run = run["environment"]["observed"]["programs"]["k4run"]
    assert stage["argv"][0] == k4run["path"] and k4run["path"].endswith("/k4run")
    measured = run["samples"]["pi0_50gev"]["evaluations"]["pfo.pi0"]["measurements"]
    resolved_fraction = next(m for m in measured if m["metric"] == "pi0.resolved")
    assert 0 <= resolved_fraction["value"] <= 1


def test_a_supplied_simulation_is_reconstructed_again(
    problem: Path, run: dict[str, Any], tmp_path: Path
) -> None:
    root = Path(run["run_dir"])
    simulated = (
        root / run["samples"]["pi0_50gev"]["stages"]["simulation"]["outputs"]["events"]["path"]
    )
    out, summary = evaluate(
        problem, tmp_path / "again", "--input", f"pi0_50gev/simulation={simulated}"
    )
    assert "supplied:    pi0_50gev/simulation" in out
    stage = summary["samples"]["pi0_50gev"]["stages"]["reconstruction"]
    assert stage["status"] == "done" and stage["events_read"] == EVENTS
    # the same events, reconstructed again: the same measurement
    assert measured(summary) == measured(run)


def stages(record: dict[str, Any]) -> dict[str, Any]:
    found: dict[str, Any] = record["samples"]["pi0_50gev"]["stages"]
    return found


def measured(record: dict[str, Any]) -> list[Any]:
    """The value of each measurement of each evaluation of ``record`` (a standalone one: no metric
    is picked out as an objective), in record order."""
    evaluations = [
        *record["samples"]["pi0_50gev"]["evaluations"].values(),
        *record["evaluations"].values(),
    ]
    found = [m["value"] for evaluation in evaluations for m in evaluation["measurements"]]
    assert found
    return found


def test_each_stage_says_what_it_used(run: dict[str, Any]) -> None:
    used = stages(run)
    simulation, reconstruction = used["simulation"]["observed"], used["reconstruction"]["observed"]
    for observed in (simulation, reconstruction):
        assert observed["level"] == "files" and observed["complete"] is True, observed
        assert observed["network"] == []
    assert {"DD4hep", "Geant4", "ROOT"} <= simulation["packages"].keys()
    assert {"Gaudi", "k4fwcore", "marlin"} <= reconstruction["packages"].keys()
    # what the simulation does not use is not asserted: ROOT's interpreter may read every library
    # on the path for a symbol (ROOT 6.42), and what it read is what it used (unit tests check that
    # registries and listings alone are not)


def test_another_run_reuses_stages_whose_footprints_hold(
    problem: Path, run: dict[str, Any], tmp_path: Path
) -> None:
    # nothing the jobs read differs from one run to the next, or nothing would ever be reused
    _, again = evaluate(problem, tmp_path / "again", "--reuse", run["run_dir"])
    used = stages(again)
    assert "not_reused" not in used["simulation"], used["simulation"]["not_reused"]
    assert used["simulation"]["reused"]["by_footprint"] is True
    assert used["reconstruction"]["reused"]["by_footprint"] is True
    assert measured(again) == measured(run)


@pytest.mark.parametrize("level", ["libraries", "none"])
def test_how_closely_a_candidate_is_watched_changes_nothing_it_measures(
    problem: Path, run: dict[str, Any], tmp_path: Path, level: str
) -> None:
    _, other = evaluate(problem, tmp_path / level, "--observe", level)
    assert measured(other) == measured(run)
    assert stages(other)["reconstruction"]["observed"]["level"] == level


def _hits(record: dict[str, Any], prefix: str) -> dict[str, list[list[tuple[float, ...]]]]:
    """Each collection of the reconstruction's output whose name starts with ``prefix``: per
    event, the position or energy of each of its items."""
    from podio.reading import get_reader

    root = Path(record["run_dir"])
    path = root / stages(record)["reconstruction"]["outputs"]["events"]["path"]
    found: dict[str, list[list[tuple[float, ...]]]] = {}
    for frame in get_reader(str(path)).get("events"):
        for name in frame.getAvailableCollections():
            if not name.startswith(prefix):
                continue
            items = []
            for item in frame.get(name):
                if hasattr(item, "getPosition"):
                    at = item.getPosition()
                    items.append((at.x, at.y, at.z))
                else:
                    items.append((item.getEnergy(),))
            found.setdefault(name, []).append(items)
    return found


def test_events_that_exist_already_are_reconstructed_in_turn(
    problem: Path, run: dict[str, Any], tmp_path: Path
) -> None:
    """A replicate of a study of ``files`` reconstructs the events after those of the study, here
    the last of one file and the first of the next: the very events that were simulated."""
    simulated = stages(run)["simulation"]["outputs"]["events"]["path"]
    for name, first, stop in (("a", 0, 3), ("b", 3, EVENTS)):
        part = tmp_path / f"part_{name}.root"
        event_files.copy_events([(Path(run["run_dir"]) / simulated, first, stop)], part)
    document = yaml.safe_load(problem.read_text())
    del document["evaluators"]["readout"], document["evaluators"]["pfo.pi0"]["settings"]
    targets = {"evaluators": {"pfo.pi0": "min_energy"}}
    cut = {"type": "continuous", "unit": "GeV", "default": 1.0, "targets": targets}
    document["parameters"] = {"min_energy": cut}
    document["geometry"] = {"file": CLD_COMPACT, "set": {"ECal_cell_size": "8.0*mm"}}
    sample = document["samples"]["pi0_50gev"]
    del sample["generation"]
    sample["simulation"] = {"files": f"{tmp_path}/part_*.root"}
    path = problem.with_name("existing.yaml")
    path.write_text(yaml.safe_dump(document))
    study = evaluation_study(path, 2)
    out, err = io.StringIO(), io.StringIO()
    argv = ["evaluate", str(study), "--replicate", "1", "--output", str(tmp_path / "r")]
    assert main(argv, stdout=out, stderr=err) == 0, out.getvalue() + err.getvalue()
    record = json.loads((tmp_path / "r" / "summary.json").read_text())
    read = stages(record)["simulation"]["files"]
    assert [file["events"] for file in read.values()] == [[2, 3], [0, 1]]
    hits = {name: events[2:4] for name, events in _hits(run, "ECAL").items()}
    assert _hits(record, "ECAL") == hits
    assert sum(len(items) for events in hits.values() for items in events) > 0


def test_another_evaluation_seed_smears_the_same_events_otherwise(
    problem: Path, run: dict[str, Any], tmp_path: Path
) -> None:
    """Two studies of other evaluation seeds reconstruct the same supplied simulation: the job
    draws its random numbers from the seed each gives it, so the smeared tracker hits differ,
    and the calorimeter hits, which no random number touches, are the same. The same seed
    again smears them as before."""
    root = Path(run["run_dir"])
    simulated = root / stages(run)["simulation"]["outputs"]["events"]["path"]
    given = ("--input", f"pi0_50gev/simulation={simulated}")
    _, first = evaluate(problem, tmp_path / "first", *given, seed=1)
    _, second = evaluate(problem, tmp_path / "second", *given, seed=2)
    _, again = evaluate(problem, tmp_path / "again", *given, seed=1)
    seeds = [stages(r)["reconstruction"]["definition"]["seed"] for r in (first, second, again)]
    assert seeds[0] != seeds[1] and seeds[0] == seeds[2]
    tracker = [_hits(r, "OTracker") for r in (first, second, again)]
    calorimeter = [_hits(r, "ECAL") for r in (first, second, again)]
    # hits to smear: the photons of the pi0s convert in the tracker's material (the simulation's
    # seed is the study's, so these events are the same in every run of this test)
    assert sum(len(items) for events in tracker[0].values() for items in events) > 0
    assert sum(len(items) for events in calorimeter[0].values() for items in events) > 0
    assert tracker[0] != tracker[1]  # smeared with other random numbers
    assert tracker[0] == tracker[2]  # and with the same ones alike
    assert calorimeter[0] == calorimeter[1] == calorimeter[2]
