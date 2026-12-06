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
from k4opt.optimization import load_results, optimize
from tests.support.batch import FakeJobs, recipe_for_this_process
from tests.support.geometry import CLD_COMPACT
from tests.support.workspaces import copy_workspace

pytestmark = pytest.mark.integration

EVENTS = 4
SIZES = [5, 10]
SAMPLE = "gamma_10gev"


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


def test_a_cld_study_run_as_batch_jobs_is_the_study_its_workers_run(
    study: Path, jobs: FakeJobs, tmp_path: Path
) -> None:
    here, there = tmp_path / "here", tmp_path / "there"
    optimize(study, here, workers=2)
    timing = Timing(poll=1.0, patience=120.0, grace=20.0, overrun=600.0)
    batch = Batch(jobs, recipe_for_this_process(), 2, tmp_path / "batch", timing=timing)
    optimize(study, there, workers=batch)
    local, remote = load_results(here), load_results(there)
    documents = [json.loads((output / "study.json").read_text()) for output in (here, there)]
    # A: what was evaluated: the study, its candidates, the software and each stage's signature
    assert documents[0]["identity"] == documents[1]["identity"]
    assert documents[0]["scope"] == documents[1]["scope"]
    for a, b in zip(summaries(here), summaries(there), strict=True):
        assert a["candidate"] == b["candidate"]
        software = [s["environment"]["observed"]["software"]["id"] for s in (a, b)]
        assert software[0] == software[1]
        stages = [s["samples"][SAMPLE]["stages"]["simulation"] for s in (a, b)]
        assert stages[0]["signature"] == stages[1]["signature"]
        assert stages[0]["definition"] == stages[1]["definition"]
        assert a["geometry"]["fingerprint"] == b["geometry"]["fingerprint"]
        # B: what was measured: the same events of the same seed, simulated by the same ddsim
        assert stages[0]["events_read"] == stages[1]["events_read"] == EVENTS
        assert stages[0]["outputs"] == stages[1]["outputs"]  # the same bytes, by their hash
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
            "fake",
            2,
        )
        assert stages[1]["ran"]["job"] and stages[1]["ran"]["host"]
        assert "job" not in stages[0]["ran"] and "lost" not in stages[1]
    assert [(t.number, t.status, dict(t.candidate)) for t in local.trials] == [
        (t.number, t.status, dict(t.candidate)) for t in remote.trials
    ]
    assert [t.objectives for t in local.trials] == [t.objectives for t in remote.trials]
    assert local.pareto == remote.pareto
    # every simulation ran as a job that ended, in an environment no node variable reached
    simulated = [request for request in jobs.submitted if request.tags.task.endswith("simulation")]
    assert len(simulated) == len(SIZES) and not jobs.live() and not jobs.poisoned.exists()
