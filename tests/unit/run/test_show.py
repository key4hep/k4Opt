"""k4opt show: a study and one of its candidates, read from the directory of the study alone."""

from __future__ import annotations

import json
import shutil
import socket
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tests.unit.run.conftest import ONE, SCAN, command
from tests.unit.run.test_confirm import NOISY, study
from tests.unit.run.test_inner import CUT, nested

type Run = Callable[..., list[dict[str, Any]]]

STUDY_KEYS = {
    "study",
    "file",
    "title",
    "kind",
    "strategy",
    "started",
    "directory",
    "candidates",
    "best",
    "values",
    "confirmed",
    "to_finish",
    "running",
    "files",
}
CANDIDATE_KEYS = {
    "study",
    "directory",
    "results",
    "candidate",
    "values",
    "outcome",
    "why",
    "same_as",
    "objectives",
    "limits",
    "measured",
    "seconds",
    "inner",
    "confirmed",
    "tasks",
    "files",
}


@pytest.fixture
def bare(root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[], None]:
    """Takes Key4hep and the classes away, as on a laptop the study was copied to."""

    def take() -> None:
        empty = tmp_path / "no-stack"
        empty.mkdir()
        monkeypatch.setenv("PATH", str(empty))
        assert shutil.which("ddsim") is None and shutil.which("k4run") is None
        (root / "m.py").unlink()

    return take


def show(*argv: object) -> str:
    code, out, err = command("show", *argv)
    assert code == 0, err
    return out


def shown(*argv: object) -> dict[str, Any]:
    found: dict[str, Any] = json.loads(show(*argv, "--json"))
    return found


def test_a_scan(root: Path, run: Run, bare: Callable[[], None]) -> None:
    run(SCAN)
    bare()
    results = root / "runs/a/results.jsonl"  # --repeat-failed writes a candidate again at the end
    results.write_text("".join(results.read_text().splitlines(keepends=True)[::-1]))
    out = show(root / "runs/a")
    assert "8 of 8 ended: 2 complete, 2 inconclusive, 2 invalid, 2 failed" in out
    assert "to finish:  nothing" in out
    assert "\n            1          390 mm  70 keV  complete      1  " in out
    assert "candidates 4, 8: --repeat-failed runs again" in out
    assert f"{root}/runs/a/results.csv" in out
    found = shown(root / "runs/a")
    assert found.keys() == STUDY_KEYS
    assert (found["study"], found["kind"], found["best"]) == ("a", "scan", None)
    assert found["candidates"]["planned"] == 8
    assert found["values"]["columns"][:4] == ["candidate", "r", "t", "outcome"]
    rows = found["values"]["rows"]
    assert [row[0] for row in rows] == [1, 2, 3, 4, 5, 6, 7, 8]
    assert rows[0][:4] == [1, "390 mm", "70 keV", "complete"] and "value" in rows[0][4]
    assert found["to_finish"] == {"candidates": 0, "confirm": 0, "failed": [4, 8], "again": False}
    assert found["files"] == ["results.csv", "results.json", "candidates"]


def test_an_evaluation_has_no_table_of_values(root: Path, run: Run) -> None:
    run(ONE)
    found = shown(root / "runs/a")
    assert (found["kind"], found["values"]) == ("evaluation", None)
    assert "values:" not in show(root / "runs/a")


def test_a_candidate(root: Path, run: Run, bare: Callable[[], None]) -> None:
    run(SCAN)
    bare()
    found = shown(f"{root}/runs/a:1")
    assert found.keys() == CANDIDATE_KEYS
    assert (found["values"], found["outcome"], found["results"]) == (
        {"r": "390 mm", "t": "70 keV"},
        "complete",
        "",
    )
    [one, two] = found["measured"]
    assert (one["measurement"], one["metric"], one["at"]["energy"], one["entries"]) == (
        "hits",
        "count",
        "1 GeV",
        3,
    )
    assert two["at"]["energy"] == "2 GeV" and "uncertainty" in two
    tasks = {each["task"]: each for each in found["tasks"]}
    assert tasks.keys() == {"g_1/simulation", "g_2/simulation", "hits.1", "hits.2"}
    simulation = tasks["g_1/simulation"]
    assert simulation["status"] == "done" and simulation["reused_from"] is None
    assert (root / "runs/a" / simulation["logs"]).is_dir()
    files = found["files"]
    assert files["directory"] == "candidates/000001"
    for path in (files["record"], files["detector"], *files["events"].values()):
        assert (root / "runs/a" / path).is_file()
    out = show(f"{root}/runs/a:1")
    assert "outcome:    complete" in out
    assert "hits.count = 1 at energy 1 GeV" in out.replace("particle gamma, ", "")


def test_a_candidate_that_failed(root: Path, run: Run, bare: Callable[[], None]) -> None:
    run(SCAN)
    bare()
    found = shown(f"{root}/runs/a:4")
    assert found["outcome"] == "failed" and "cannot do this" in found["why"]
    failed = [each for each in found["measured"] if each["metric"] is None]
    assert len(failed) == 2 and all("cannot do this" in each["why"] for each in failed)
    tasks = {each["task"]: each for each in found["tasks"]}
    assert tasks["g_1/simulation"]["reused_from"] == "candidates/000001"
    assert tasks["hits.1"]["status"] == "failed"
    out = show(f"{root}/runs/a:4")
    assert "outcome:    failed: hits at energy 1 GeV: ValueError: cannot do this" in out
    assert f"taken from {root}/runs/a/candidates/000001" in out


def test_a_search_with_its_confirmation(root: Path, run: Run, bare: Callable[[], None]) -> None:
    with (root / "m.py").open("a") as file:
        file.write(NOISY)
    run(study("constraints: [{metric: n.size, max: 3}]"))
    bare()
    found = shown(root / "runs/a")
    assert (found["kind"], found["strategy"]) == ("search", "grid")
    [best] = found["best"]
    [again] = found["confirmed"]
    assert again["candidate"] == best["candidate"] and again["round"] == 1
    assert found["to_finish"] == {"candidates": 0, "confirm": 0, "failed": [], "again": False}
    out = show(root / "runs/a")
    assert f"best:       candidate {best['candidate']}  x=" in out
    assert f"again:      candidate {best['candidate']}  n.noise=" in out
    assert "σ within max 3" in out
    one = shown(f"{root}/runs/a:{best['candidate']}")
    assert one["confirmed"]["round"] == 1 and one["objectives"][0]["name"] == "n.noise"
    confirmation = shown(f"{root}/runs/a/confirm:{best['candidate']}")
    assert (confirmation["results"], confirmation["round"]) == ("confirm", 1)
    assert confirmation["limits"][0]["goal"] == "max 3"
    assert confirmation["files"]["directory"].startswith("confirm/candidates/")


def test_a_search_inside_each_candidate(root: Path, run: Run, bare: Callable[[], None]) -> None:
    with (root / "m.py").open("a") as file:
        file.write(CUT)
    run(nested())
    bare()
    found = shown(f"{root}/runs/a:2")
    assert found["inner"] == {"candidate": 3, "of": 3, "directory": "inner/000002"}
    assert found["values"] == {"r": "410 mm", "t": "3 GeV"}
    assert f"the best of 3 was candidate {root}/runs/a/inner/000002:3" in show(f"{root}/runs/a:2")
    inside = shown(f"{root}/runs/a/inner/000002:3")
    assert (inside["results"], inside["within"], inside["study"]) == ("inner/000002", 2, "a")
    assert inside["directory"] == str(root / "runs/a")
    assert inside["files"]["directory"] == "inner/000002/candidates/000003"
    code, _, err = command("show", root / "runs/a/inner/000002")
    assert code == 1 and "name a candidate" in err
    # the grid has nothing more, which its proposals say at their end
    assert (root / "runs/a/proposals.jsonl").read_text().splitlines()[-1] == '{"stopped":true}'
    assert "to finish:  nothing" in show(root / "runs/a")
    assert shown(root / "runs/a")["to_finish"]["candidates"] == 0
    kept = (root / "runs/a/study.json").read_text()
    study = json.loads(kept)
    study["search"]["trials"] = 20  # more than the grid has
    (root / "runs/a/study.json").write_text(json.dumps(study))
    out = show(root / "runs/a")
    assert "2 of 2 ended" in out and "to finish:  nothing" in out
    (root / "runs/a/study.json").write_text(kept)
    proposals = root / "runs/a/proposals.jsonl"
    proposals.write_text('{"candidate":1,"values":{"r":"390 mm"}}\n')
    assert "unknown, as the strategy decides" in show(root / "runs/a")
    for damaged in ("[1]", "null", "nonsense", '{"stopped": false}'):
        proposals.write_text(f'{{"candidate":1,"values":{{"r":"390 mm"}}}}\n{damaged}\n')
        code, _, err = command("show", root / "runs/a")
        assert code == 1 and err.strip().endswith(f"{proposals}:2 is damaged"), err


def test_what_is_left_and_who_runs_it(root: Path, run: Run, bare: Callable[[], None]) -> None:
    run(SCAN)
    bare()
    output = root / "runs/a"
    lines = (output / "results.jsonl").read_text().splitlines(keepends=True)
    (output / "results.jsonl").write_text("".join(lines[:3]))
    lock = {"host": "node7", "pid": 42, "started": "2026-12-30T10:00:00+00:00"}
    (output / ".lock").write_text(json.dumps(lock))
    found = shown(output)
    assert found["to_finish"]["candidates"] == 5 and found["running"] == lock | {"alive": None}
    out = show(output)
    assert "3 of 8 ended" in out and "to finish:  5 candidates" in out
    assert "running:    process 42 on node7, since 2026-12-30T10:00:00+00:00 (another" in out
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()  # an id of a process that no longer runs, on this machine
    lock |= {"host": socket.gethostname(), "pid": gone.pid}
    (output / ".lock").write_text(json.dumps(lock))
    assert shown(output)["running"]["alive"] is False
    assert f"which no longer runs: remove {output}/.lock to go on" in show(output)


def test_mistakes(root: Path, run: Run) -> None:
    run(SCAN)
    for given, said in (
        (root / "runs/none", "holds no study"),
        (f"{root}/runs/a:99", "has no candidate 99"),
    ):
        code, out, _ = command("show", given, "--json")
        assert code == 1 and said in json.loads(out)["error"]["message"]
