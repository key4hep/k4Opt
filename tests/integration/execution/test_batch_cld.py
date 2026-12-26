"""A study of the CLD example run as jobs of a batch system is the study its worker processes run,
with the real ddsim (needs the Key4hep stack).

Skipped without ``$K4GEO``, ``ddsim`` or ``podio``. A grid of two cell sizes of the example's
granularity problem, a few photons each, runs twice: by two local worker processes, and as jobs
of the fake batch system of :mod:`tests.support.batch`, each job in the environment a recipe makes
from a node's, checked against the session's software by the job itself. The two studies are
compared at four levels: what was evaluated (A), what was measured (B), how each task and trial
ended (C), and what the records say of how they ran (D). About ten minutes, mostly ddsim start-up.
Verify by hand with::

    source setup.sh && pytest tests/integration/execution/test_batch_cld.py -m integration -s
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from k4opt.execution.batch import Batch, Timing
from k4opt.execution.profiles import PROFILES, profiles_file
from k4opt.optimization import load_results, optimize
from tests.support.batch import FakeJobs, recipe_for_this_process
from tests.support.geometry import CLD_COMPACT
from tests.support.in_place import K4OPT
from tests.support.workspaces import copy_workspace

pytestmark = pytest.mark.integration

EVENTS = 4
SIZES = [5, 10]
SAMPLE = "gamma_10gev"
OWN_PROFILES = profiles_file()
"""Where the site's own profiles are, read before the tests hide them (tests/conftest.py)."""


@pytest.fixture(scope="module")
def study(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A grid study of the granularity problem, in a copy of the example workspace."""
    k4geo = os.environ.get("K4GEO")
    if not k4geo or not (Path(k4geo) / CLD_COMPACT).is_file():
        pytest.skip("$K4GEO with the CLD geometry is required")
    if shutil.which("ddsim") is None or importlib.util.find_spec("podio") is None:
        pytest.skip("ddsim and podio from the Key4hep stack are required")
    root = copy_workspace(tmp_path_factory.mktemp("cld-batch") / "workspace")
    path = root / "studies" / "test-batch.yaml"
    path.write_text(
        "schema_version: k4opt.study/v1alpha1\n"
        "title: ECAL cells\ndescription: For a test.\ntopics: [tests]\n"
        "problem: problems/cld-ecal-granularity.yaml\n"
        f"seed: 42\nevents: {{{SAMPLE}: {EVENTS}}}\n"
        "optimization:\n"
        f"  parameters:\n    ecal_cell_size: {{values: {SIZES}}}\n"
        "  strategy: {name: grid}\n"
        "  objectives:\n"
        "    - {stage: simulation, metric: ecal_barrel.angular_residual, direction: minimize}\n"
        "    - {stage: simulation, metric: ecal_barrel.fired_cells, direction: minimize}\n",
        encoding="utf-8",
    )
    return path


@pytest.fixture
def jobs(tmp_path: Path) -> Iterator[FakeJobs]:
    fake = FakeJobs(tmp_path / "schedd")
    yield fake
    fake.shutdown()


def summaries(output: Path) -> list[dict[str, Any]]:
    return [
        json.loads((output / f"trial-{number:06d}" / "summary.json").read_text())
        for number in range(len(SIZES))
    ]


def _identities(outputs: dict[str, Any]) -> dict[str, Any]:
    """What each output of a stage is, apart from how it was made: its reference, and the SHA-256
    of one that is no ROOT file (which holds when and on which machine it was written, so the same
    events need not be the same bytes: they are compared by :func:`_hits`)."""
    return {
        name: {"ref": o["ref"], "sha256": None if o["path"].endswith(".root") else o["sha256"]}
        for name, o in outputs.items()
    }


def _hits(run: Path, stage: dict[str, Any]) -> list[list[Any]]:
    """The ECal barrel hits of each event of the simulation ``stage`` of the trial in ``run``, as
    cell and energy, sorted."""
    from k4opt.evaluation.edm4hep import read_collection

    events = read_collection(
        run / stage["outputs"]["events"]["path"], "ECalBarrelCollection", "SimCalorimeterHit"
    )
    return [sorted((hit.getCellID(), hit.getEnergy()) for hit in hits) for hits in events]


def same_study(here: Path, there: Path, system: str, capacity: int) -> None:
    """Assert that the study in ``there``, run as jobs of the batch system named ``system``
    (``capacity`` at once), is the one two local workers ran in ``here``, at levels A to D."""
    local, remote = load_results(here), load_results(there)
    documents = [json.loads((output / "study.json").read_text()) for output in (here, there)]
    # A: what was evaluated: the study, its candidates, the software and each stage's signature
    assert documents[0]["identity"] == documents[1]["identity"]
    assert documents[0]["scope"] == documents[1]["scope"]
    for number, (a, b) in enumerate(zip(summaries(here), summaries(there), strict=True)):
        runs = [output / f"trial-{number:06d}" for output in (here, there)]
        assert a["candidate"] == b["candidate"]
        software = [s["environment"]["observed"]["software"]["id"] for s in (a, b)]
        assert software[0] == software[1]
        stages = [s["samples"][SAMPLE]["stages"]["simulation"] for s in (a, b)]
        assert stages[0]["signature"] == stages[1]["signature"]
        assert stages[0]["definition"] == stages[1]["definition"]
        assert a["geometry"]["fingerprint"] == b["geometry"]["fingerprint"]
        # B: what was measured: the same events of the same seed, simulated by the same ddsim
        assert stages[0]["events_read"] == stages[1]["events_read"] == EVENTS
        # the same outputs, as what they are: not where each was made (in an attempt of its own)
        # nor their bytes (a ROOT file holds when it was written); the same events, hit by hit
        assert _identities(stages[0]["outputs"]) == _identities(stages[1]["outputs"])
        assert _hits(runs[0], stages[0]) == _hits(runs[1], stages[1])
        assert a["metrics"] == b["metrics"]
        # C: how each task ended
        assert a["status"] == b["status"] == "valid"
        statuses = [
            {name: e["status"] for name, e in s["samples"][SAMPLE]["evaluations"].items()}
            for s in (a, b)
        ]
        assert statuses[0] == statuses[1]
        # D: how they ran, each as it did
        assert a["environment"]["observed"]["execution"] == {"backend": "process", "workers": 2}
        execution = b["environment"]["observed"]["execution"]
        assert (execution["backend"], execution["jobs"], execution["capacity"]) == (
            "batch",
            system,
            capacity,
        )
        assert stages[1]["ran"]["job"] and stages[1]["ran"]["host"]
        assert "job" not in stages[0]["ran"] and "lost" not in stages[1]
    assert [(t.number, t.status, dict(t.candidate)) for t in local.trials] == [
        (t.number, t.status, dict(t.candidate)) for t in remote.trials
    ]
    assert [t.objectives for t in local.trials] == [t.objectives for t in remote.trials]
    assert local.pareto == remote.pareto


def test_a_cld_study_run_as_batch_jobs_is_the_study_its_workers_run(
    study: Path, jobs: FakeJobs, tmp_path: Path
) -> None:
    here, there = tmp_path / "here", tmp_path / "there"
    optimize(study, here, workers=2)
    timing = Timing(poll=1.0, patience=120.0, grace=20.0, overrun=600.0)
    batch = Batch(
        jobs, recipe_for_this_process(), 2, tmp_path / "batch", timing=timing, preflight=False
    )
    optimize(study, there, workers=batch)
    same_study(here, there, "fake", 2)
    # every simulation ran as a job that ended, in an environment no node variable reached
    simulated = [request for request in jobs.submitted if request.tags.task.endswith("simulation")]
    assert len(simulated) == len(SIZES) and not jobs.live() and not jobs.poisoned.exists()


def test_a_cld_study_run_as_slurm_jobs_is_the_study_its_workers_run(
    study: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same comparison, the jobs submitted through Slurm's commands (the fake ones of
    :mod:`tests.support.fake_slurm`, which run them on this machine)."""
    import shlex

    from k4opt.execution.batch import _mounts
    from k4opt.execution.batch.slurm import SlurmJobs, SlurmSettings
    from k4opt.software.recipe import Recipe
    from tests.support.fake_slurm import FakeSlurm

    monkeypatch.setattr(_mounts, "local_paths", lambda paths, mountinfo=None: [])  # one machine
    fake = FakeSlurm(tmp_path / "slurm")
    here, there = tmp_path / "here", tmp_path / "there"
    try:
        optimize(study, here, workers=2)
        timing = Timing(poll=1.0, patience=120.0, grace=20.0, overrun=600.0)
        settings = SlurmSettings(tmp_path / "ops", commands=str(fake.bin), timeout=60.0)
        home = f"export HOME={shlex.quote(os.environ['HOME'])}"  # a node's own otherwise
        recipe = Recipe((home, *recipe_for_this_process().commands))
        batch = Batch(
            SlurmJobs(settings, 7200, "cld"), recipe, 2, tmp_path / "batch", timing=timing
        )
        optimize(study, there, workers=batch)
        same_study(here, there, "slurm", 2)
        assert not fake.jobs.live() and not fake.jobs.poisoned.exists()
    finally:
        fake.shutdown()


@pytest.mark.slurm
def test_a_cld_study_run_on_slurm_is_the_study_its_workers_run(
    study: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """The same comparison with real Slurm jobs, through the command line (``--on``): a smoke
    test of a site, for whoever can submit there. Opt-in: ``K4OPT_SLURM_PROFILE`` names a Slurm
    profile (``slurm``: the built-in one; a site's own says its account, QoS and constraint), and
    ``K4OPT_SLURM_DIR`` a directory on a filesystem the site's nodes share (a scratch directory)
    for the workspace and the two studies. Run, from a login node, with::

        K4OPT_SLURM_PROFILE=perlmutter K4OPT_SLURM_DIR=$SCRATCH/k4opt-smoke \\
            pytest tests/integration/execution/test_batch_cld.py -m "integration and slurm"

    It submits at most two jobs at once, each asking for 1 h and 4 GB (one short job first, which
    checks where the jobs run), about ten jobs in all, and takes some 20 minutes once they start.
    It passes when the study on Slurm is the one two local workers run from the same copy of the
    workspace and environment: the same candidates, hits, metrics and statuses. Whatever happens,
    it cancels the jobs of its own study left on Slurm, and no other."""
    import subprocess
    import sys
    import uuid

    from k4opt.execution import _placement
    from k4opt.execution.batch import LAUNCH_NAME, Timing, manager_for, remove_owned
    from k4opt.software.recipe import launcher

    profile, shared = os.environ.get("K4OPT_SLURM_PROFILE"), os.environ.get("K4OPT_SLURM_DIR")
    if not profile or not shared:
        pytest.skip("K4OPT_SLURM_PROFILE and K4OPT_SLURM_DIR are required")
    root = Path(shared) / f"k4opt-test-{uuid.uuid4().hex[:8]}"
    workspace = copy_workspace(root / "workspace")
    shutil.copy(study, workspace / "studies" / study.name)
    there_study = workspace / "studies" / study.name
    here, there = root / "here", root / "there"
    command = [sys.executable, "-m", "k4opt", "optimize", str(there_study), "--on", profile]
    options = ["--jobs", "2", "--runtime", "1h", "--memory", "4GB", "--output", str(there)]
    env = {**os.environ, PROFILES: str(OWN_PROFILES)}
    try:
        done = subprocess.run(
            [*command, *options], cwd=workspace, env=env, stdin=subprocess.DEVNULL
        )
        assert done.returncode == 0
        launch = json.loads((there / LAUNCH_NAME).read_text())
        recipe = _placement.profile_of(launch).recipe.write(root / "recipe")
        copy = Path(launch["snapshot"]["root"]) / launch["snapshot"]["workspace"]
        local = ["python", "-P", *K4OPT[1:], "optimize", str(copy / "studies" / study.name)]
        reference = launcher(recipe, copy, [*local, "--workers", "2", "--output", str(here)])
        assert subprocess.run(reference, stdin=subprocess.DEVNULL).returncode == 0
        same_study(here, there, "slurm", 2)
        summary = summaries(there)[0]
        execution = summary["environment"]["observed"]["execution"]
        assert execution["where"]["kind"] == "slurm" and execution["profile"] == profile
    finally:  # the jobs of this test's study alone, wherever it stopped
        kept = there / "schedulers.json"
        if kept.exists():
            for entry in json.loads(kept.read_text())["schedulers"]:
                jobs = manager_for(entry["where"])
                remove_owned(jobs, entry["owner"], Timing(poll=5.0, grace=30.0))


@pytest.mark.htcondor
def test_a_cld_study_run_on_htcondor_is_the_study_its_workers_run(
    study: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """The same comparison with real HTCondor jobs, through the command line (``--on``), which
    starts k4opt again in the profile's environment, from a copy of the workspace and of the
    Python packages. Two local workers then run the same study under that environment, from
    that copy (as the batch study's launch.json says them): what is compared is where it ran,
    nothing else. Opt-in: ``K4OPT_HTCONDOR_PROFILE`` names a batch profile (``condor``: the
    built-in one), and ``K4OPT_HTCONDOR_DIR`` a directory on a shared filesystem for the
    workspace and the two studies. Run with ``-m "integration and htcondor"``."""
    import subprocess
    import sys
    import uuid

    from k4opt.execution import _placement
    from k4opt.execution.batch import LAUNCH_NAME
    from k4opt.software.recipe import launcher

    profile, shared = os.environ.get("K4OPT_HTCONDOR_PROFILE"), os.environ.get("K4OPT_HTCONDOR_DIR")
    if not profile or not shared:
        pytest.skip("K4OPT_HTCONDOR_PROFILE and K4OPT_HTCONDOR_DIR are required")
    root = Path(shared) / f"k4opt-test-{uuid.uuid4().hex[:8]}"
    workspace = copy_workspace(root / "workspace")
    shutil.copy(study, workspace / "studies" / study.name)
    there_study = workspace / "studies" / study.name
    here, there = root / "here", root / "there"
    command = [sys.executable, "-m", "k4opt", "optimize", str(there_study), "--on", profile]
    options = ["--jobs", "2", "--runtime", "2h", "--memory", "4GB", "--output", str(there)]
    env = {**os.environ, PROFILES: str(OWN_PROFILES)}
    done = subprocess.run([*command, *options], cwd=workspace, env=env, stdin=subprocess.DEVNULL)
    assert done.returncode == 0
    # the reference: the same study on two local workers, in the environment and from the copy
    # the batch study ran in
    launch = json.loads((there / LAUNCH_NAME).read_text())
    recipe = _placement.profile_of(launch).recipe.write(root / "recipe")
    copy = Path(launch["snapshot"]["root"]) / launch["snapshot"]["workspace"]
    local = ["python", "-P", *K4OPT[1:], "optimize", str(copy / "studies" / study.name)]
    reference = launcher(recipe, copy, [*local, "--workers", "2", "--output", str(here)])
    assert subprocess.run(reference, stdin=subprocess.DEVNULL).returncode == 0
    same_study(here, there, "htcondor", 2)
    summary = summaries(there)[0]
    where = summary["environment"]["observed"]["execution"]["where"]
    assert where["kind"] == "htcondor" and where["schedd"]
    assert summary["environment"]["observed"]["execution"]["profile"] == profile
