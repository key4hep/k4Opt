"""A study with the real ddsim and k4run goes on, and resumes, on what it was started with: the
command as a person gives it, with a k4geo, a library and a Python package of their own (needs the
Key4hep stack and Optuna; a few minutes, mostly ddsim).

Skipped without ``$K4GEO``, ``$CLDCONFIG``, ``ddsim``, ``k4run``, ``podio`` or Optuna.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from tests.support.geometry import CLD_COMPACT
from tests.support.workspaces import copy_workspace, edit

pytestmark = pytest.mark.integration

EVENTS = 4
LIBRARY = "libk4geo.so"


def test_a_study_runs_on_its_copies_and_on_the_software_of_its_shell(tmp_path: Path) -> None:
    k4geo = os.environ.get("K4GEO")
    if not k4geo or not (Path(k4geo) / CLD_COMPACT).is_file() or not os.environ.get("CLDCONFIG"):
        pytest.skip("$K4GEO with the CLD geometry and $CLDCONFIG are required")
    if not all(shutil.which(p) for p in ("ddsim", "k4run")) or not importlib.util.find_spec(
        "podio"
    ):
        pytest.skip("ddsim, k4run and podio from the Key4hep stack are required")
    pytest.importorskip("optuna")
    searched = [Path(each) / LIBRARY for each in os.environ["LD_LIBRARY_PATH"].split(":")]
    library = next(path for path in searched if path.is_file())

    # a k4geo of one's own, whose compact file differs; a library first; a package, used by the
    # evaluator
    geometry = tmp_path / "k4geo"
    shutil.copytree(k4geo, geometry, ignore=shutil.ignore_patterns(".git"))
    compact = geometry / CLD_COMPACT
    compact.chmod(0o644)
    compact.write_text(compact.read_text() + "<!-- of my own -->\n")
    (tmp_path / "lib").mkdir()
    shutil.copy(library, tmp_path / "lib" / LIBRARY)
    package = tmp_path / "packages" / "of_my_own.py"
    package.parent.mkdir()
    package.write_text("WORKS = True\n")
    workspace = copy_workspace(tmp_path / "workspace")
    evaluator = workspace / "evaluators" / "pfo_pi0.py"
    evaluator.write_text(evaluator.read_text() + "\nimport of_my_own\nassert of_my_own.WORKS\n")

    def few(study: dict[str, Any]) -> None:
        study["events"] = {"pi0_50gev": EVENTS}

    study = edit(workspace / "studies" / "cld-ecal-pi0-reco.yaml", few)
    (tmp_path / "home").mkdir()
    environment = {
        **os.environ,
        "HOME": str(tmp_path / "home"),
        "XDG_CONFIG_HOME": str(tmp_path / "home" / ".config"),
        "K4GEO": str(geometry),
        "LD_LIBRARY_PATH": f"{tmp_path / 'lib'}:{os.environ['LD_LIBRARY_PATH']}",
        "PYTHONPATH": f"{package.parent}:{os.environ.get('PYTHONPATH', '')}",
    }
    output = tmp_path / "runs" / "study"
    output.parent.mkdir()
    command = [sys.executable, "-P", "-m", "k4opt", "optimize", str(study), "--trials", "2"]
    command += ["--workers", "1", "--output", str(output)]
    log = tmp_path / "log"
    with log.open("w") as said:
        running = subprocess.Popen(
            command, env=environment, cwd=tmp_path, stdout=said, stderr=subprocess.STDOUT
        )
        first = output / "trial-000000"

        def wait_for(path: Path) -> None:
            deadline = time.monotonic() + 1800
            while not path.exists():
                assert running.poll() is None and time.monotonic() < deadline, log.read_text()
                time.sleep(1)

        wait_for(first / "samples" / "pi0_50gev" / "simulation")
        # while it simulates: another version of the package, and an evaluator that fails
        package.write_text("WORKS = False\n")
        evaluator.write_text("raise RuntimeError('edited')\n")
        wait_for(first / "summary.json")
        running.send_signal(signal.SIGINT)
        assert running.wait(timeout=300) == 1, log.read_text()
    shutil.rmtree(workspace)
    shutil.rmtree(package.parent)
    # from a shell without any of it
    plain = {**os.environ, "HOME": environment["HOME"]}
    plain["XDG_CONFIG_HOME"] = environment["XDG_CONFIG_HOME"]
    resumed = subprocess.run(
        [*command, "--resume"], env=plain, cwd=tmp_path, capture_output=True, text=True, check=False
    )
    assert resumed.returncode == 0, resumed.stdout + resumed.stderr
    assert "trials:   2: 2 valid" in resumed.stdout, resumed.stdout
    assert str(tmp_path / "lib") in (output / "study.json").read_text()
    for number in range(2):
        summary = json.loads((output / f"trial-{number:06d}" / "summary.json").read_text())
        assert summary["geometry"]["source_root"] == str(geometry)
        stages = summary["samples"]["pi0_50gev"]["stages"]
        assert stages["simulation"]["events_read"] == EVENTS
        assert stages["reconstruction"]["events_read"] == EVENTS
