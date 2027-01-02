"""A study run as jobs of a batch system gives what worker processes give, with the real ddsim
(needs the Key4hep stack; skipped without ``$K4GEO``, ``ddsim`` or ``podio``).

Two cell sizes of ``cell_size`` of the example workspace, a few photons each, run by two workers
and as jobs of the fake batch systems of :mod:`tests.support`. About ten minutes, mostly ddsim
starting. Verify by hand with::

    source setup.sh && pytest tests/integration/execution/test_batch_cld.py -m integration -s
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from k4opt.execution import _placement
from k4opt.execution.batch import (
    LAUNCH_NAME,
    SCHEDULERS_NAME,
    Batch,
    Timing,
    _mounts,
    manager_for,
    remove_owned,
)
from k4opt.execution.batch.slurm import SlurmJobs, SlurmSettings
from k4opt.execution.profiles import PROFILES, profiles_file
from k4opt.plan import check, plan_of
from k4opt.run.study import run
from k4opt.software.recipe import Recipe, launcher
from k4opt.study import load
from tests.support.batch import FakeJobs, recipe_for_this_process
from tests.support.fake_slurm import FakeSlurm
from tests.support.in_place import K4OPT
from tests.support.workspaces import copy_workspace, edit, needs_cld

pytestmark = pytest.mark.integration

EVENTS = 4
SIZES = ["5.1 mm", "10 mm"]
STUDY = "studies/cell_size.yaml"
TIMING = Timing(poll=1.0, patience=120.0, grace=20.0, overrun=600.0)
OWN_PROFILES = profiles_file()
"""Where the site's own profiles are, read before the tests hide them (tests/conftest.py)."""


def small(target: Path) -> Path:
    """A copy of the example workspace at ``target``, whose study is a small one."""
    changed = {"events_per_point": EVENTS, "scan": {"cell_size": SIZES}}
    edit(copy_workspace(target) / STUDY, lambda study: study.update(changed))
    return target


@pytest.fixture(scope="module")
def workspace(tmp_path_factory: pytest.TempPathFactory) -> Path:
    needs_cld("ddsim")
    return small(tmp_path_factory.mktemp("cld-batch") / "workspace")


@pytest.fixture(scope="module")
def here(workspace: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The study as two workers run it."""
    output = tmp_path_factory.mktemp("cld-local") / "here"
    run(check(plan_of(load(workspace / STUDY))), output, workers=2)
    return output


@pytest.fixture
def jobs(tmp_path: Path) -> Iterator[FakeJobs]:
    fake = FakeJobs(tmp_path / "schedd")
    yield fake
    fake.shutdown()


def results(output: Path) -> list[dict[str, Any]]:
    lines = map(json.loads, (output / "results.jsonl").read_text().splitlines())
    return sorted(lines, key=lambda line: line["candidate"])


def summary(output: Path, line: dict[str, Any]) -> dict[str, Any]:
    found = json.loads((output / line["directory"] / "summary.json").read_text())
    assert isinstance(found, dict)
    return found


def hits(output: Path, line: dict[str, Any]) -> list[list[Any]]:
    """The cells hit and their energies, for each event: the files themselves also say when they
    were written."""
    from k4opt.evaluation.edm4hep import read_events

    file = output / line["events"]["photons/simulation"]
    events = read_events(file, {"hits": ("ECalBarrelCollection", "SimCalorimeterHit")})
    return [sorted((h.getCellID(), h.getEnergy()) for h in event.hits) for event in events]


def same_study(here: Path, there: Path, system: str) -> None:
    """Assert that ``there``, run by two jobs at a time of ``system``, has the results of ``here``,
    which two workers ran."""
    local, remote = results(here), results(there)
    assert len(local) == len(remote) == len(SIZES)
    for a, b in zip(local, remote, strict=True):
        assert a["outcome"] == b["outcome"] == "complete"
        assert a["values"] == b["values"]
        assert a["measured"] == b["measured"]  # with the keys: the same software and detector
        assert hits(here, a) == hits(there, b)
        ran = [summary(output, line) for output, line in ((here, a), (there, b))]
        by = [each["environment"]["observed"]["execution"] for each in ran]
        assert by[0] == {"backend": "process", "workers": 2}
        assert (by[1]["backend"], by[1]["jobs"], by[1]["capacity"]) == ("batch", system, 2)
        stages = [each["samples"]["photons"]["stages"]["simulation"] for each in ran]
        assert "job" not in stages[0]["ran"]
        assert stages[1]["ran"]["job"] and stages[1]["ran"]["host"]


def test_a_study_run_as_jobs(workspace: Path, here: Path, jobs: FakeJobs, tmp_path: Path) -> None:
    there = tmp_path / "there"
    recipe = recipe_for_this_process()
    batch = Batch(jobs, recipe, 2, tmp_path / "batch", timing=TIMING, preflight=False)
    run(check(plan_of(load(workspace / STUDY))), there, workers=batch)
    same_study(here, there, "fake")
    simulated = [request for request in jobs.submitted if request.tags.task.endswith("simulation")]
    assert len(simulated) == len(SIZES) and not jobs.live() and not jobs.poisoned.exists()


def test_a_study_run_as_slurm_jobs(
    workspace: Path, here: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The jobs are submitted with Slurm's commands, those of :mod:`tests.support.fake_slurm`."""
    monkeypatch.setattr(_mounts, "local_paths", lambda paths, mountinfo=None: [])  # one machine
    fake, there = FakeSlurm(tmp_path / "slurm"), tmp_path / "there"
    try:
        settings = SlurmSettings(tmp_path / "ops", commands=str(fake.bin), timeout=60.0)
        home = f"export HOME={shlex.quote(os.environ['HOME'])}"  # a node's own otherwise
        recipe = Recipe((home, *recipe_for_this_process().commands))
        jobs = SlurmJobs(settings, 7200, "cld")
        batch = Batch(jobs, recipe, 2, tmp_path / "batch", timing=TIMING)
        run(check(plan_of(load(workspace / STUDY))), there, workers=batch)
        same_study(here, there, "slurm")
        assert not fake.jobs.live() and not fake.jobs.poisoned.exists()
    finally:
        fake.shutdown()


@pytest.mark.parametrize(
    "system",
    [
        pytest.param("slurm", marks=pytest.mark.slurm),
        pytest.param("htcondor", marks=pytest.mark.htcondor),
    ],
)
def test_a_study_run_on_a_real_batch_system(system: str) -> None:
    """The same comparison on a site, for whoever can submit jobs there. The environment names a
    profile (``K4OPT_SLURM_PROFILE`` or ``K4OPT_HTCONDOR_PROFILE``) and a directory that the
    machines of the batch system share (``K4OPT_SLURM_DIR`` or ``K4OPT_HTCONDOR_DIR``)::

        K4OPT_SLURM_PROFILE=slurm K4OPT_SLURM_DIR=$SCRATCH/k4opt-smoke \\
            pytest tests/integration/execution/test_batch_cld.py -m "integration and slurm"

    About ten jobs, two at a time, each asking for an hour and 4 GB. Two workers then run the study
    in the same environment, from the same copies. However it ends, the jobs of this study are
    removed from the batch system, and no others."""
    names = (f"K4OPT_{system.upper()}_PROFILE", f"K4OPT_{system.upper()}_DIR")
    profile, shared = (os.environ.get(name) for name in names)
    if not profile or not shared:
        pytest.skip(f"{' and '.join(names)} are required")
    root = Path(shared) / f"k4opt-test-{uuid.uuid4().hex[:8]}"
    workspace, there, here = small(root / "workspace"), root / "there", root / "here"
    options = ["--on", profile, "--jobs", "2", "--runtime", "1h", "--memory", "4GB"]
    try:
        done = subprocess.run(
            [sys.executable, "-m", "k4opt", "run", STUDY, *options, "--output", str(there)],
            cwd=workspace,
            env={**os.environ, PROFILES: str(OWN_PROFILES)},
            stdin=subprocess.DEVNULL,
        )
        assert done.returncode == 0
        launch = json.loads((there / LAUNCH_NAME).read_text())
        recipe = _placement.profile_of(launch).recipe.write(root / "recipe")
        copy = Path(launch["snapshot"]["root"]) / launch["snapshot"]["workspace"]
        local = ["python", "-P", *K4OPT[1:], "run", str(copy / STUDY), "--workers", "2"]
        again = launcher(recipe, copy, [*local, "--output", str(here)])
        assert subprocess.run(again, stdin=subprocess.DEVNULL).returncode == 0
        same_study(here, there, system)
        ran = summary(there, results(there)[0])["environment"]["observed"]["execution"]
        assert ran["where"]["kind"] == system and ran["profile"] == profile
    finally:
        kept = there / SCHEDULERS_NAME
        for entry in json.loads(kept.read_text())["schedulers"] if kept.exists() else ():
            remove_owned(manager_for(entry["where"]), entry["owner"], Timing(poll=5.0, grace=30.0))
