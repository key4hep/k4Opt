"""A study run in a container gives what the machine itself gives, on the same official build of
Key4hep (needs a container runtime, CVMFS and the real ddsim).

Skipped unless ``K4OPT_CONTAINER`` is the command that runs a program in the container, and k4opt
is set up to bring itself into it (``setup.sh --host``). Two cell sizes, four photons each, from an
environment without Key4hep. About three minutes. By hand::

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
from tests.support.workspaces import copy_workspace, edit

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[3]


def test_a_study_in_a_container_is_the_study_on_the_machine(tmp_path: Path) -> None:
    container = os.environ.get("K4OPT_CONTAINER")
    if not container:
        pytest.skip("K4OPT_CONTAINER, the command of a container with AlmaLinux 9, is required")
    try:
        _entry.payload()
    except RunError as exc:
        pytest.skip(str(exc))
    workspace = copy_workspace(tmp_path / "workspace")
    small = {"events_per_point": 4, "scan": {"cell_size": ["5.1 mm", "10 mm"]}}
    edit(workspace / "studies" / "cell_size.yaml", lambda study: study.update(small))
    local = {"backend": "local", "workers": 2, "software": {"key4hep": "nightly"}}
    profiles = tmp_path / "profiles.yaml"
    document = {"machine": local, "container": {**local, "container": container}}
    profiles.write_text(yaml.safe_dump({"schema_version": SCHEMA_VERSION, "profiles": document}))
    env = {name: os.environ[name] for name in ("HOME", "USER") if name in os.environ}
    env |= {"PATH": "/usr/bin:/bin", PROFILES: str(profiles)}
    lines: dict[str, list[dict[str, Any]]] = {}
    ran: dict[str, list[dict[str, Any]]] = {}
    for name in document:
        output = tmp_path / "runs" / name
        command = ["run", "studies/cell_size.yaml", f"--on={name}", f"--output={output}"]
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
        text = (output / "results.jsonl").read_text()
        lines[name] = sorted(map(json.loads, text.splitlines()), key=lambda x: x["candidate"])
        summaries = [output / line["directory"] / "summary.json" for line in lines[name]]
        ran[name] = [
            json.loads(path.read_text())["environment"]["observed"]["execution"]
            for path in summaries
        ]
    assert len(lines["machine"]) == 2
    for here, there in zip(lines["machine"], lines["container"], strict=True):
        assert here["outcome"] == there["outcome"] == "complete"
        assert here["measured"] == there["measured"]
    assert all("container" not in each for each in ran["machine"])
    assert all(each["container"][1:] == shlex.split(container)[1:] for each in ran["container"])
