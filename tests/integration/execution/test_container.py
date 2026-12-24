"""A study of the CLD example run in a container is the study run on the machine itself, on the
same official build of Key4hep (needs a container runtime, CVMFS and the real ddsim).

Skipped unless ``K4OPT_CONTAINER`` is the command that runs a program in the container, and k4opt
is set up to bring itself into it (``setup.sh --host``). A grid of two cell sizes, four photons
each, runs twice from an environment without Key4hep: on a profile with the container, and on one
without. About three minutes. By hand::

    source setup.sh --host && source setup.sh
    K4OPT_CONTAINER="apptainer exec -B /cvmfs /path/to/el9.sif" \\
        pytest tests/integration/execution/test_container.py -m integration -s
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.execution import _entry
from k4opt.execution.errors import RunError
from k4opt.execution.profiles import PROFILES, SCHEMA_VERSION
from tests.support.workspaces import copy_workspace

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[3]
STUDY = """\
schema_version: k4opt.study/v1alpha1
title: ECAL cells in a container
description: For a test.
topics: [tests]
problem: problems/cld-ecal-granularity.yaml
seed: 42
events: {gamma_10gev: 4}
optimization:
  parameters:
    ecal_cell_size: {values: [5, 10]}
  strategy: {name: grid}
  objectives:
    - {stage: simulation, metric: ecal_barrel.angular_residual, direction: minimize}
"""


def test_a_study_in_a_container_is_the_study_on_the_machine(tmp_path: Path) -> None:
    container = os.environ.get("K4OPT_CONTAINER")
    if not container:
        pytest.skip("K4OPT_CONTAINER, the command of a container with AlmaLinux 9, is required")
    try:
        _entry.payload()
    except RunError as exc:
        pytest.skip(str(exc))
    workspace = copy_workspace(tmp_path / "workspace")
    (workspace / "studies" / "container.yaml").write_text(STUDY)
    local = {"backend": "local", "workers": 2, "software": {"key4hep": "nightly"}}
    profiles = tmp_path / "profiles.yaml"
    document = {"machine": local, "container": {**local, "container": container}}
    profiles.write_text(yaml.safe_dump({"schema_version": SCHEMA_VERSION, "profiles": document}))
    env = {name: os.environ[name] for name in ("HOME", "USER") if name in os.environ}
    env |= {"PATH": "/usr/bin:/bin", PROFILES: str(profiles)}
    trials: dict[str, list[dict[str, Any]]] = {}
    for name in document:
        output = tmp_path / "runs" / name
        command = ["optimize", "studies/container.yaml", f"--on={name}", f"--output={output}"]
        done = subprocess.run(
            [str(REPO / "py-venv-host" / "bin" / "k4opt"), *command],
            cwd=workspace,
            env=env,
            capture_output=True,
            text=True,
            timeout=1800,
            check=False,
        )
        assert done.returncode == 0, done.stderr
        trials[name] = [
            json.loads((output / f"trial-{number:06d}" / "summary.json").read_text())
            for number in range(2)
        ]
    for here, there in zip(trials["machine"], trials["container"], strict=True):
        assert here["status"] == there["status"] == "valid"
        stages, again = (each["samples"]["gamma_10gev"]["stages"] for each in (here, there))
        for stage in stages:
            assert stages[stage]["signature"]["sha256"] == again[stage]["signature"]["sha256"]
        assert "container" not in here["environment"]["observed"]["execution"]
        assert (
            there["environment"]["observed"]["execution"]["container"][1:]
            == (shlex.split(container)[1:])
        )
