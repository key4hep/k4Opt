"""A study that reads its events over XRootD measures what it measures of the same file read from
disk (needs the Key4hep stack and a file). Skipped unless ``K4OPT_XROOTD_FILE`` names a file of
simulated EDM4hep events, such as::

    K4OPT_XROOTD_FILE=root://eospublic.cern.ch//eos/.../events.edm4hep.root \\
        pytest tests/integration/run/test_xrootd.py -m integration -s

It reads its first 20 events, and copies the file once with ``xrdcp``.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from k4opt.cli import main

pytestmark = pytest.mark.integration

COUNTS = '''
from k4opt import Collection, Events, Measurement, Metric, Value


class Particles(Measurement):
    """How many particles the simulation knows of, in each event."""

    particles = Collection("MCParticle", default="MCParticles")
    events = Events("simulation", particles)
    count = Metric("1", "particles per event")

    def measure(self):
        return {"count": Value.mean([len(event.particles) for event in self.events])}
'''


def measured(workspace: Path, events: str, name: str) -> dict[str, Any]:
    study = workspace / f"{name}.yaml"
    study.write_text(
        "k4opt: 1\nevents_per_point: 20\n"
        f"samples: {{s: {{simulated: '{events}'}}}}\n"
        "measurements: {p: {use: 'counts.py:Particles', with: {events: s}}}\n"
    )
    out, err = io.StringIO(), io.StringIO()
    status = main(["run", str(study), "--json"], stdout=out, stderr=err)
    assert status == 0, out.getvalue() + err.getvalue()
    [line] = json.loads(out.getvalue())["candidates"]
    assert line["outcome"] == "complete", line["why"]
    return dict(line["measured"]["p"]["metrics"]["count"]["values"][0])


def test_events_read_over_xrootd(tmp_path: Path) -> None:
    url = os.environ.get("K4OPT_XROOTD_FILE")
    if not url or shutil.which("xrdcp") is None:
        pytest.skip("K4OPT_XROOTD_FILE and xrdcp are required")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / ".k4opt-root").touch()
    (workspace / "counts.py").write_text(COUNTS)
    local = tmp_path / "events.edm4hep.root"
    subprocess.run(["xrdcp", "--silent", url, str(local)], check=True)
    remote = measured(workspace, url, "remote")
    assert remote == measured(workspace, str(local), "local")
    assert remote["entries"] == 20
