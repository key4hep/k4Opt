"""A study that is killed at any stage of a candidate goes on, when started again, to the same
candidates and results as a study that was never killed, and simulates nothing again that had
ended. What stops a stage is told in no variable the software of a stage is compared by
(``PYTEST_*``): one that changed would make every stage of the study a new one. The fake stack
writes the same events for every candidate: which output a candidate takes is checked by the
simulations that ran, not by its values."""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
from pathlib import Path
from typing import Any

import pytest

from tests.support import stack
from tests.support.in_place import K4OPT
from tests.support.stack import eventually
from tests.unit.run.conftest import HEAD, RADIUS, results, workspace
from tests.unit.run.test_run import REPO, refused

SEEN = """
class Seen(Measurement):
    c = Collection("SimTrackerHit", default="InnerTrackerBarrelCollection")
    events = Events("reconstruction", c)
    count = Metric("1")

    def measure(self):
        import os, pathlib, time

        if os.environ.get("PYTEST_K4OPT_STALL") == "measurement":
            pathlib.Path(os.environ["PYTEST_K4OPT_MARK"]).touch()
            time.sleep(600)
        return {"count": Value.mean([len(event.c) for event in self.events])}
"""

# read by every process of the study: the worker that makes a geometry stops once it is made
STALL = """
import contextlib
import os

if os.environ.get("PYTEST_K4OPT_STALL") == "geometry":
    import pathlib, time

    from k4opt.execution import _work

    made = _work._geometry

    def _geometry(*args, **kwargs):
        found = made(*args, **kwargs)
        pathlib.Path(os.environ["PYTEST_K4OPT_MARK"]).touch()
        time.sleep(600)
        return found

    _work._geometry = _geometry
"""

STUDY = (
    f"{HEAD}samples:\n  g: {{particle: gamma, energy: 1 GeV, theta: 90 deg}}\n"
    "reconstruction: {use: reco.py, input_option: inputFiles, geometry_option: compactFile}\n"
    "measurements:\n  seen: {use: 'm.py:Seen', with: {events: g}}\n"
    f"parameters: {{r: {{sets: geometry.{RADIUS}}}, cut: {{sets: reconstruction.Digi.Cut}}}}\n"
    "scan: {r: [390 mm, 410 mm], cut: [1, 2]}\n"
)


def descendants(parent: int) -> list[int]:
    """``parent`` and every process below it, as they are now."""
    children: dict[int, list[int]] = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            ppid = int((entry / "stat").read_text().rpartition(")")[2].split()[1])
        except (OSError, ValueError):
            continue
        children.setdefault(ppid, []).append(int(entry.name))
    found, todo = [], [parent]
    while todo:
        pid = todo.pop()
        found.append(pid)
        todo += children.get(pid, [])
    return found


def reconstructing(parent: int) -> bool:
    """Whether a process below ``parent`` runs the fake ``k4run`` on events, not only to check
    its arguments."""
    for pid in descendants(parent):
        try:
            command = Path(f"/proc/{pid}/cmdline").read_bytes()
        except OSError:
            continue
        if b"bin/k4run" in command and b"--dry-run" not in command:
            return True
    return False


def comparable(lines: list[dict[str, Any]]) -> list[tuple[object, ...]]:
    """What a study found of its candidates, without where it keeps it."""
    return [
        (line["values"], line["outcome"], line["why"], line["measured"]["seen"]["metrics"])
        for line in lines
    ]


@pytest.mark.parametrize("stage", ["geometry", "simulation", "reconstruction", "measurement"])
def test_a_study_killed_at_any_stage_goes_on_to_the_same_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    told = {"sleep": 600, "once": str(tmp_path / "slept")} if stage == "simulation" else {}
    root, mark = workspace(tmp_path, monkeypatch, **told), tmp_path / "stalled"
    with (root / "m.py").open("a") as file:
        file.write(SEEN)
    (root / "reco.py").touch()
    (root / "a.yaml").write_text(STUDY)
    stack.install_k4run(monkeypatch, **({"sleep": 600} if stage == "reconstruction" else {}))
    (tmp_path / "site").mkdir()
    (tmp_path / "site" / "sitecustomize.py").write_text(STALL)
    path = [tmp_path / "site", stack.FAKE_STACK / "python", REPO]
    monkeypatch.setenv(
        "PYTHONPATH", os.pathsep.join([*map(str, path), os.environ.get("PYTHONPATH", "")])
    )
    monkeypatch.setenv("PYTEST_K4OPT_STALL", stage)
    monkeypatch.setenv("PYTEST_K4OPT_MARK", str(mark))
    process = subprocess.Popen(
        [*K4OPT, "run", str(root / "a.yaml"), "--workers", "2"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        stalled = {
            "simulation": lambda: (tmp_path / "slept").exists(),  # only the first one sleeps
            "reconstruction": lambda: reconstructing(process.pid),
        }.get(stage, mark.exists)
        assert eventually(stalled), stage
        everything = descendants(process.pid)  # as a machine that goes down: nothing ends well
        for pid in everything:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        process.wait(timeout=30)
    finally:
        process.kill()
        process.wait()
    monkeypatch.delenv("PYTEST_K4OPT_STALL")
    stack.install_k4run(monkeypatch)
    lock = root / "runs" / "a" / ".lock"
    assert "which no longer runs" in refused(root, STUDY)
    lock.unlink()  # as the message says, once nothing works on the study
    marks = tmp_path / "marks"
    done = {k: pid for k, pid in stack.started(marks).items() if (marks / f"{k}.ended").exists()}
    again = results(root, STUDY)
    assert len(stack.started(marks)) == 2  # one simulation for each radius
    assert bool(done) == (stage in ("reconstruction", "measurement"))
    assert done.items() <= stack.started(marks).items()  # what was simulated is not simulated again
    whole = results(root, STUDY, name="whole")
    assert [line["outcome"] for line in whole] == ["complete"] * 4
    assert comparable(again) == comparable(whole)
